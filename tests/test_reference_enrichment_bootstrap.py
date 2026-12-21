import json,sqlite3
from contextlib import closing
from pathlib import Path
from perfume_studio.database import Database
from perfume_studio.services.ingredient_catalogue import install_catalogue
from perfume_studio.services.reference_enrichment import TABLES
from perfume_studio.services.ladanon_data import LadanonIndex
from test_ingredient_catalogue import make_catalogue


def reference(tmp_path):
    builder,path=make_catalogue(tmp_path)
    builder.add('Symrise','https://example.test/hedione','Hedione','24851-98-7',kind='chemical');builder.finish()
    claim=dict(product='Hedione',provider='Ladanon',source='https://ladanon.com/formulas/material/hedione',
               basis='fragrance concentrate',capture_dataset='ladanon_rendered_material_page',minimum_pct=1,maximum_pct=20,average_pct=8,median_pct=7,q1_pct=4,q3_pct=10)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('CREATE TABLE cas_usage_summary(cas TEXT PRIMARY KEY,evidence_json TEXT NOT NULL)')
        conn.execute('INSERT INTO cas_usage_summary VALUES(?,?)',('24851-98-7',json.dumps([claim])))
        conn.execute('CREATE TABLE catalogue_ladanon_materials(material_id TEXT,name TEXT,cas_json TEXT)')
        conn.execute('INSERT INTO catalogue_ladanon_materials VALUES(?,?,?)',('hedione','Hedione',json.dumps(['24851-98-7'])))
        conn.commit()
    return path,claim


def test_fresh_database_gets_enrichment_without_personal_stock_or_formulas(tmp_path):
    path,_=reference(tmp_path);db=Database(tmp_path/'new_user.sqlite')
    result=install_catalogue(db,path)
    assert result['enrichment']['copied']
    assert not db.query('SELECT * FROM materials') and not db.query('SELECT * FROM formulas')
    assert LadanonIndex(db).status('24851-98-7')['state']=='complete'
    assert db.query('SELECT count(*) n FROM catalogue_ladanon_materials')[0]['n']==1
    again=install_catalogue(db,path);assert not again['enrichment']['copied'] and again['installed']==0


def test_same_core_version_repairs_missing_enrichment_and_keeps_personal_data(tmp_path):
    path,claim=reference(tmp_path);db=Database(tmp_path/'existing.sqlite');install_catalogue(db,path)
    mid=db.execute("INSERT INTO materials(name,cas,notes) VALUES('Private stock','24851-98-7','Keep')")
    db.execute("INSERT INTO formulas(name,notes) VALUES('Private formula','Keep too')")
    db.execute('INSERT INTO usage_overrides VALUES(?,?)',('cas:24851-98-7',json.dumps({'maximum_pct':30})))
    db.execute('CREATE TABLE material_ladanon_usage(cas,url,scope,evidence_json)')
    db.execute('INSERT INTO material_ladanon_usage VALUES(?,?,?,?)',('24851-98-7',claim['source'],'perfumes',json.dumps(claim)))
    tables=('materials','formulas','usage_overrides','material_ladanon_usage')
    before={t:[tuple(r) for r in db.query('SELECT * FROM '+t)] for t in tables}
    db.execute('DROP TABLE cas_usage_summary')
    repaired=install_catalogue(db,path)
    assert repaired['installed']==0 and repaired['enrichment']['copied']
    assert LadanonIndex(db).status('24851-98-7')['state']=='complete'
    assert all([tuple(r) for r in db.query('SELECT * FROM '+t)]==rows for t,rows in before.items())


def test_actual_reference_defaults_include_every_shared_enrichment_table(tmp_path):
    path=Path(__file__).resolve().parents[1]/'data/ingredient_catalogue.sqlite'
    db=Database(tmp_path/'fresh_actual.sqlite');install_catalogue(db,path)
    with closing(sqlite3.connect(path)) as source:
        for table in TABLES:
            if source.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone():
                assert db.query(f'SELECT count(*) n FROM {table}')[0]['n']==source.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    assert db.query('SELECT count(*) n FROM catalogue_products')[0]['n']>6000
    assert LadanonIndex(db).status('24851-98-7')['state']=='complete'
    assert not db.query('SELECT * FROM materials') and not db.query('SELECT * FROM formulas')
