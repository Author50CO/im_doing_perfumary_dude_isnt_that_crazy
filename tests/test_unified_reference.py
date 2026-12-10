from pathlib import Path
from perfume_studio.database import Database
from perfume_studio.services.bundled_reference import ensure_bundled_reference_data
from perfume_studio.services.ingredient_catalogue import install_catalogue
from perfume_studio.services.ifra_engine import check_formula
from tools.build_ingredient_catalogue import Builder


def reference(tmp_path):
    folder=tmp_path/'bundle';folder.mkdir()
    path=folder/'ingredient_catalogue.sqlite';b=Builder(path)
    b.add('Symrise','https://example.org/one','Example','98-86-2',aliases=['Alternate'],kind='chemical')
    b.add('Fraterworks','https://example.org/missing','Missing standard','111-79-5',kind='chemical')
    b.add('Synarome','https://example.org/base','Unidentified Base',kind='blend')
    b.conn.execute("INSERT INTO ifra_standards(id,std_key,amendment,name,cas_numbers,standard_type,notes) VALUES(1,'TEST',51,'Example Standard','98-86-2','RESTRICTION','Retain this condition')")
    b.conn.execute("INSERT INTO ifra_limits(standard_id,category,max_pct,raw_value) VALUES(1,'4',0.1,'0.1')")
    b.conn.execute("INSERT INTO ifra_limits(standard_id,category,max_pct,raw_value) VALUES(1,'9',1,'1')")
    b.conn.execute("INSERT INTO ifra_standards(id,std_key,amendment,name,cas_numbers,standard_type) VALUES(2,'PROHIBIT',49,'Prohibited example','100-52-7','PROHIBITION')")
    b.conn.execute("INSERT INTO ifra_limits(standard_id,category,raw_value) VALUES(2,'4','')")
    b.conn.execute("INSERT INTO ncs_contributions(ncs_name,principal_cas,constituent_name,constituent_cas,concentration_pct) VALUES('Natural example','8000-28-0','Example','98-86-2',2)")
    b.conn.execute("INSERT INTO identity_aliases VALUES(1,'Example alias','example alias','Example','98-86-2','Test source',1,'')")
    b.finish()
    return folder,path


def test_four_column_view_includes_limits_notes_names_and_sources(tmp_path):
    _,path=reference(tmp_path);db=Database(tmp_path/'app.sqlite');install_catalogue(db,path)
    row=db.query("SELECT * FROM ingredients WHERE CAS='98-86-2'")[0]
    assert list(row.keys())==['CAS','IFRA','NAMES','Source']
    assert '0.1% of finished product' in row['IFRA']
    assert 'Retain this condition' in row['IFRA'] and 'dataset 51' in row['IFRA']
    assert 'Alternate' in row['NAMES'] and 'https://example.org/one' in row['Source']
    assert 'PROHIBITION' in db.query("SELECT IFRA FROM ingredients WHERE CAS='100-52-7'")[0]['IFRA']
    assert 'No matching' in db.query("SELECT IFRA FROM ingredients WHERE CAS='111-79-5'")[0]['IFRA']
    assert 'constituent assessment required' in db.query("SELECT IFRA FROM ingredients WHERE CAS='8000-28-0'")[0]['IFRA']
    assert db.query('SELECT name FROM unresolved_products')[0]['name']=='Unidentified Base'


def test_startup_and_compliance_need_only_one_reference_file(tmp_path):
    folder,path=reference(tmp_path)
    assert list(folder.iterdir())==[path]
    db=Database(tmp_path/'app.sqlite')
    result=ensure_bundled_reference_data(db,folder)
    assert result['ifra']['imported'] is False
    assert result['identity']['available']==1
    mid=db.execute("INSERT INTO materials(name,cas) VALUES('Example','98-86-2')")
    fid=db.execute("INSERT INTO formulas(name,fragrance_load_pct,ifra_category) VALUES('Check',20,'4')")
    db.execute('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,1000)',(fid,mid))
    result=check_formula(db,fid)
    assert result[0].max_pct==0.1 and result[0].status=='OVER'
    assert db.query("SELECT max_pct FROM ifra_limits WHERE category='9'")[0]['max_pct']==1


def test_custom_ifra_data_survives_reference_upgrade(tmp_path):
    _,path=reference(tmp_path);db=Database(tmp_path/'app.sqlite')
    sid=db.execute("INSERT INTO ifra_standards(std_key,name,cas_numbers,standard_type) VALUES('CUSTOM','User standard','98-86-2','RESTRICTION')")
    db.execute("INSERT INTO ifra_limits(standard_id,category,max_pct,raw_value) VALUES(?,'4',0.01,'0.01')",(sid,))
    install_catalogue(db,path)
    assert db.query('SELECT count(*) n FROM ifra_standards')[0]['n']==1
    assert '0.01% of finished product' in db.query("SELECT IFRA FROM ingredients WHERE CAS='98-86-2'")[0]['IFRA']


def test_multiple_standards_for_one_cas_remain_visible(tmp_path):
    _,path=reference(tmp_path)
    import sqlite3
    from perfume_studio.services.unified_reference import rebuild_cas_links
    conn=sqlite3.connect(path)
    conn.execute("INSERT INTO ifra_standards(id,std_key,name,cas_numbers,standard_type) VALUES(3,'SECOND','Second standard','98-86-2','SPECIFICATION')")
    conn.execute("INSERT INTO ifra_limits(standard_id,category,raw_value) VALUES(3,'4','See Notebox')")
    rebuild_cas_links(conn);conn.commit()
    rule=conn.execute("SELECT IFRA FROM ingredients WHERE CAS='98-86-2'").fetchone()[0]
    conn.close()
    assert '0.1%' in rule and 'Second standard' in rule and 'See Notebox' in rule


def test_reload_bundled_ifra_needs_no_workbooks(tmp_path):
    from perfume_studio.services.bundled_reference import load_bundled_ifra
    folder,path=reference(tmp_path);db=Database(tmp_path/'app.sqlite')
    install_catalogue(db,path)
    db.execute("UPDATE ifra_limits SET max_pct=99 WHERE category='4'")
    result=load_bundled_ifra(db,folder)
    assert result['standards']==2 and result['ncs_contributions']==1
    assert db.query("SELECT max_pct FROM ifra_limits WHERE standard_id=1 AND category='4'")[0]['max_pct']==0.1
    assert '0.1%' in db.query("SELECT IFRA FROM ingredients WHERE CAS='98-86-2'")[0]['IFRA']
