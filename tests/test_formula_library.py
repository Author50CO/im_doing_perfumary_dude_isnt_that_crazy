from decimal import Decimal
import sqlite3
import pytest
from perfume_studio.database import Database
from perfume_studio.services.formula_library import create_folder,rename_folder,remove_empty_folder,copy_formula,validate_name
from perfume_studio.services.formula_text import write_formula_txt,sync_all_formula_txt,formula_text_from_db,remove_managed_formula_file
from perfume_studio.services.formula_io import import_formula_file,store_imported_formulas
from perfume_studio.services.cost_settings import batch_cost


def recipe(db,name='Recipe',folder=None):
    fid=db.execute('INSERT INTO formulas(name,folder_id,notes) VALUES(?,?,?)',(name,folder,'Example note'))
    mid=db.execute("INSERT INTO materials(name,concentration_pct,predilutions) VALUES('Bacdanol',10,'10,100')")
    db.execute('''INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,parts,selected_predilution_pct,manual_override_pct)
                  VALUES(?,?,?, ?,1000,10,50)''',(fid,mid,'Bacdanol (Sandol)','Bacdanol (Sandol)'))
    return fid,mid


def test_real_folders_follow_formula_and_folder_renames(tmp_path):
    db=Database(tmp_path/'app.db')
    folder=create_folder(db,tmp_path,'Trials');child=create_folder(db,tmp_path,'Citrus',folder)
    fid,_=recipe(db,folder=child)
    path=write_formula_txt(db,fid,tmp_path)
    assert path==tmp_path/'Trials/Citrus/Recipe.txt'
    assert '1000 - Bacdanol' in path.read_text(encoding='utf-8')
    assert '(Sandol)' not in path.read_text(encoding='utf-8')
    rename_folder(db,tmp_path,folder,'Working')
    assert not (tmp_path/'Trials').exists()
    assert sync_all_formula_txt(db,tmp_path)==[tmp_path/'Working/Citrus/Recipe.txt']
    db.execute("UPDATE formulas SET name='Revised',folder_id=NULL WHERE id=?",(fid,))
    new=write_formula_txt(db,fid,tmp_path)
    assert new==tmp_path/'Revised.txt' and new.exists()
    assert not (tmp_path/'Working/Citrus/Recipe.txt').exists()


def test_copy_preserves_stock_override_and_suppression(tmp_path):
    db=Database(tmp_path/'app.db');fid,mid=recipe(db)
    db.execute('UPDATE formula_items SET disabled=1 WHERE formula_id=?',(fid,))
    folder=create_folder(db,tmp_path,'Copies')
    copied=copy_formula(db,fid,'Copy',folder)
    item=db.query('SELECT * FROM formula_items WHERE formula_id=?',(copied,))[0]
    assert (item['material_id'],item['disabled'],item['selected_predilution_pct'],item['manual_override_pct'])==(mid,1,10,50)
    assert write_formula_txt(db,copied,tmp_path)==tmp_path/'Copies/Copy.txt'


def test_suppressed_local_txt_roundtrip_and_active_export(tmp_path):
    db=Database(tmp_path/'app.db');fid,mid=recipe(db)
    db.execute('UPDATE formula_items SET parts=600,disabled=1 WHERE formula_id=?',(fid,))
    db.execute("INSERT INTO formula_items(formula_id,material_name,parts,sort_order) VALUES(?,'Linalool',400,1)",(fid,))
    path=write_formula_txt(db,fid,tmp_path);local=path.read_text(encoding='utf-8')
    assert 'suppressed - 600 - Bacdanol' in local and '400 - Linalool' in local
    active=formula_text_from_db(db,fid)
    assert '1000 - Linalool' in active and 'Bacdanol' not in active
    parsed=import_formula_file(path)[0]
    assert parsed.rows[0].disabled and not parsed.rows[1].disabled
    clone=Database(tmp_path/'clone.db');out=store_imported_formulas(clone,[parsed])
    rows=clone.query('SELECT parts,disabled FROM formula_items WHERE formula_id=? ORDER BY sort_order',(out['formula_ids'][0],))
    assert [(r['parts'],r['disabled']) for r in rows]==[(600,1),(400,0)]


def test_sanitized_imported_titles_do_not_overwrite_each_other(tmp_path):
    db=Database(tmp_path/'app.db')
    a=db.execute("INSERT INTO formulas(name) VALUES('A/B')")
    b=db.execute("INSERT INTO formulas(name) VALUES('A?B')")
    pa=write_formula_txt(db,a,tmp_path);pb=write_formula_txt(db,b,tmp_path)
    assert pa!=pb and pa.exists() and pb.exists()
    remove_managed_formula_file(db,a,tmp_path)
    assert not pa.exists() and pb.exists()


def test_folder_removal_never_deletes_unmanaged_files(tmp_path):
    db=Database(tmp_path/'app.db');folder=create_folder(db,tmp_path,'Keep')
    (tmp_path/'Keep/private.txt').write_text('keep',encoding='utf-8')
    with pytest.raises(OSError):remove_empty_folder(db,tmp_path,folder)
    assert db.query('SELECT id FROM formula_folders WHERE id=?',(folder,))
    assert (tmp_path/'Keep/private.txt').read_text()=='keep'


@pytest.mark.parametrize('name',['../outside','A/B','CON','formula_backup','..'])
def test_folder_names_cannot_escape_or_use_reserved_paths(name):
    with pytest.raises(ValueError):validate_name(name)


def test_legacy_database_migrates_formulas_into_library_root(tmp_path):
    path=tmp_path/'legacy.db';conn=sqlite3.connect(path)
    conn.execute("CREATE TABLE formulas(id INTEGER PRIMARY KEY,name TEXT UNIQUE,batch_g REAL DEFAULT 100,fragrance_load_pct REAL DEFAULT 20,ifra_category TEXT DEFAULT '4',notes TEXT)")
    conn.execute("INSERT INTO formulas(id,name) VALUES(7,'Existing')");conn.commit();conn.close()
    db=Database(path)
    assert db.query('SELECT folder_id FROM formulas WHERE id=7')[0]['folder_id'] is None
    assert write_formula_txt(db,7,tmp_path)==tmp_path/'Existing.txt'


def test_pipette_fee_is_per_active_row_and_bottle_is_once():
    cost=batch_cost(500,20,True,100,300)
    assert (cost.pipettes,cost.bottle,cost.total)==(2000,300,2800)
    assert batch_cost(500,20,False,100,300).total==500
    assert batch_cost(500,19,True,100,300).total==2700


def test_compact_display_does_not_round_trace_recipe_out_of_txt(tmp_path):
    db=Database(tmp_path/'app.db');fid=db.execute("INSERT INTO formulas(name) VALUES('Trace')")
    db.executemany('INSERT INTO formula_items(formula_id,material_name,parts) VALUES(?,?,?)',[(fid,'Main',999.9999),(fid,'Trace',0.0001)])
    path=write_formula_txt(db,fid,tmp_path)
    values=[Decimal(line.split(' - ',1)[0]) for line in path.read_text().splitlines() if line and line[0].isdigit()]
    assert sum(values)==1000 and min(values)>0
