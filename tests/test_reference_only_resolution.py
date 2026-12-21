import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication,QDialog
from perfume_studio.database import Database
from perfume_studio.services.bundled_reference import ensure_bundled_reference_data,enrich_existing_inventory_db
from perfume_studio.services.transparency_lookup import save_material_alias,resolve_local_identity,search_transparency_cache
from perfume_studio.services.resolution_candidates import get_resolution_candidates,search_resolution_candidates_by_cas,high_confidence_local_candidate
from perfume_studio.ui.main_window import InventoryTab

app=QApplication.instance() or QApplication([])


@pytest.fixture
def reference(tmp_path):
    db=Database(tmp_path/'stock.sqlite');ensure_bundled_reference_data(db)
    save_material_alias(db,'Geosmin','19700-21-1',source='User inventory')
    return db


def test_old_user_mapping_never_overrides_database(reference):
    match=high_confidence_local_candidate(reference,'Geosmin')
    assert match['cas']=='23333-91-7' and not match['source'].startswith('User')
    results=get_resolution_candidates(reference,'Geosmin',allow_online=False)
    assert any(item['cas']=='23333-91-7' for item in results)
    assert all(not item['source'].startswith('User') for item in results)
    assert all(item['cas']!='19700-21-1' for item in results)


def test_startup_ignores_old_mapping_but_preserves_existing_cas(reference):
    reference.execute("INSERT INTO materials(name,cas) VALUES('Geosmin','')")
    existing=reference.execute("INSERT INTO materials(name,cas) VALUES('Geosmin','19700-21-1')")
    result=enrich_existing_inventory_db(reference)
    assert result['resolved']==1
    assert reference.query('SELECT cas FROM materials WHERE id<>?',(existing,))[0]['cas']=='23333-91-7'
    assert reference.query('SELECT cas FROM materials WHERE id=?',(existing,))[0]['cas']=='19700-21-1'


def test_resolve_rechecks_filled_cas_and_saves_database_match(reference,monkeypatch):
    mid=reference.execute("INSERT INTO materials(name,cas) VALUES('Geosmin','19700-21-1')")
    import perfume_studio.ui.main_window as module
    seen=[]
    class Choice:
        def __init__(self,db,rows,parent):
            self.rows=rows;seen.extend(rows)
            assert parent.table.item(0,parent.COL_CAS).text()=='19700-21-1'
        def exec(self):return QDialog.Accepted
        def selections(self):return [(self.rows[0],{'cas':'23333-91-7','principal_name':'Geosmin','source':'Reference database'})]
    monkeypatch.setattr(module,'EnrichResolutionDialog',Choice)
    tab=InventoryTab(reference);tab.table.selectRow(0);tab.resolve_enrich_error()
    assert seen and seen[0]['name']=='Geosmin' 
    assert tab.table.item(0,tab.COL_CAS).text()=='23333-91-7'
    assert not tab.table.item(0,tab.COL_NAME).font().italic()
    assert tab.autosave_timer.isActive()
    tab.autosave_timer.stop();assert tab.save_all(silent=True)
    assert reference.query('SELECT cas FROM materials WHERE id=?',(mid,))[0]['cas']=='23333-91-7'
    # History remains available for recovery, but is never consulted or rewritten.
    assert reference.query("SELECT cas FROM material_aliases WHERE alias='Geosmin'")[0]['cas']=='19700-21-1'
    tab.close()


def test_unknown_stock_and_user_alias_are_not_identity_evidence(tmp_path):
    db=Database(tmp_path/'unknown.sqlite')
    save_material_alias(db,'Private Zzzzzz','111-79-5',source='User resolved from local candidates: manual')
    db.execute("INSERT INTO materials(name,cas) VALUES('Private Zzzzzz','111-79-5')")
    db.execute("INSERT INTO materials(name,cas) VALUES('Private Zzzzzz','')")
    tab=InventoryTab(db)
    assert tab.enrich_rows([1])==0 and not tab.table.item(1,tab.COL_CAS).text()
    assert resolve_local_identity(db,'Private Zzzzzz') is None
    assert get_resolution_candidates(db,'Private Zzzzzz',allow_online=False)==[]
    assert search_resolution_candidates_by_cas(db,'111-79-5',allow_online=False)==[]
    assert search_transparency_cache(db,'Private Zzzzzz')==[]
    tab.close()


def test_inventory_edits_and_manual_resolution_do_not_teach_aliases(tmp_path,monkeypatch):
    import perfume_studio.ui.main_window as module
    db=Database(tmp_path/'manual.sqlite');db.execute("INSERT INTO materials(name,cas) VALUES('Private Zzzzzz','')")
    tab=InventoryTab(db);tab.table.selectRow(0)
    class Choice:
        def __init__(self,db,rows,parent):self.rows=rows
        def exec(self):return QDialog.Accepted
        def selections(self):return [(self.rows[0],{'cas':'111-79-5','principal_name':'Reference result','source':'Manual CAS'})]
    monkeypatch.setattr(module,'EnrichResolutionDialog',Choice)
    tab.resolve_enrich_error();tab.autosave_timer.stop();assert tab.save_all(silent=True)
    assert db.query('SELECT cas FROM materials')[0]['cas']=='111-79-5'
    assert db.query('SELECT * FROM material_aliases')==[]
    tab.close()


def test_diluted_supplier_alias_does_not_block_pure_identity(reference):
    assert resolve_local_identity(reference,'Hedione')['cas']=='24851-98-7'
    assert high_confidence_local_candidate(reference,'Hedione High Cis 10% in TEC') is None


def test_old_user_mapping_cannot_return_through_pubchem_cache(reference,monkeypatch):
    import json
    import perfume_studio.services.resolution_candidates as resolver
    old=[{'display_name':'Geosmin','principal_name':'Geosmin','cas':'19700-21-1',
          'source':'PubChem name discovery → User inventory','score':1,'confidence':1,
          'match_type':'online exact-name candidate'}]
    reference.execute('INSERT INTO identity_search_cache(provider,normalized_query,payload_json) VALUES(?,?,?)',('PubChem','geosmin',json.dumps(old)))
    assert resolver._cached_pubchem(reference,'geosmin') is None
    monkeypatch.setattr(resolver,'_pubchem_http_get',lambda *args,**kwargs:None)
    rows=resolver.get_resolution_candidates(reference,'Geosmin',allow_online=True)
    assert all(row['cas']!='19700-21-1' for row in rows)


def test_reenrich_cancel_preserves_existing_cas_without_auto_resolving(tmp_path,monkeypatch):
    import perfume_studio.ui.main_window as module
    db=Database(tmp_path/'cancel.sqlite');db.execute("INSERT INTO materials(name,cas) VALUES('Example','111-79-5')")
    seen=[]
    class Choice:
        def __init__(self,db,rows,parent):seen.extend(rows)
        def exec(self):return QDialog.Rejected
    monkeypatch.setattr(module,'EnrichResolutionDialog',Choice)
    tab=InventoryTab(db);tab.table.selectRow(0)
    monkeypatch.setattr(tab,'enrich_rows',lambda rows,**kw: (_ for _ in ()).throw(AssertionError('Existing CAS must not auto-resolve')) if rows else 0)
    tab.resolve_enrich_error()
    assert seen and tab.table.item(0,tab.COL_CAS).text()=='111-79-5'
    tab.close()
