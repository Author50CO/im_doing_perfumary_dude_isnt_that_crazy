import os,json
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication
from perfume_studio.database import Database
from perfume_studio.services.ladanon_data import LadanonIndex,material_url,install_record
from perfume_studio.services.ladanon_import import TemporaryCapture
from perfume_studio.services.usage_analysis import usage_rows
from perfume_studio.ui.main_window import InventoryTab
from test_ladanon_usage_import import capture

app=QApplication.instance() or QApplication([])


def stock(tmp_path,cas='4602-84-0'):
    db=Database(tmp_path/'app.sqlite')
    mid=db.execute('INSERT INTO materials(name,cas) VALUES(?,?)',('Farnesol',cas))
    fid=db.execute("INSERT INTO formulas(name) VALUES('Formula')")
    db.execute('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,1000)',(fid,mid))
    return db,mid,fid


def test_unknown_manual_import_is_persistent_and_deletes_only_temp_page(tmp_path):
    db,mid,fid=stock(tmp_path)
    original=tmp_path/'user_archive.html';original.write_text('Keep this archive')
    db.execute('INSERT INTO usage_overrides VALUES(?,?)',('cas:4602-84-0',json.dumps({'maximum_pct':4})))
    before=db.query('SELECT * FROM usage_overrides')[0]['values_json']
    session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['4602-84-0'])
    session.capture(capture());assert session.path.is_file()
    session.finish();assert not session.folder.exists() and original.read_text()=='Keep this archive'
    assert LadanonIndex(db).status('4602-84-0')['state']=='complete'
    assert usage_rows(db,fid)[0]['usage']['q1_pct']==1.25
    assert usage_rows(db,fid)[0]['usage']['maximum_pct']==4
    assert db.query('SELECT * FROM usage_overrides')[0]['values_json']==before
    # A later reference refresh cannot erase the user capture.
    db.execute('DELETE FROM cas_usage_summary')
    assert LadanonIndex(db).status('4602-84-0')['state']=='complete'
    assert usage_rows(db,fid)[0]['usage']['q1_pct']==1.25
    assert db.material_by_id(mid)['cas']=='4602-84-0'


def test_summary_only_is_known_button_not_imported_check(tmp_path):
    db,mid,_=stock(tmp_path)
    db.execute('CREATE TABLE cas_usage_summary(cas TEXT PRIMARY KEY,evidence_json TEXT)')
    db.execute('INSERT INTO cas_usage_summary VALUES(?,?)',('4602-84-0',json.dumps([dict(source=capture()['url'],product='Farnesol',minimum_pct=1,maximum_pct=2,average_pct=1.5,basis='fragrance concentrate')])))
    tab=InventoryTab(db);index=tab.table.horizontalHeader()
    assert index.visualIndex(tab.COL_LADANON)==index.visualIndex(tab.COL_CAS)+1
    assert tab.table.cellWidget(0,tab.COL_LADANON).text()=='Enrich Ladanon'
    assert LadanonIndex(db).status('4602-84-0')['state']=='known'
    session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['4602-84-0']);session.capture(capture());session.finish()
    tab.refresh();assert tab.table.cellWidget(0,tab.COL_LADANON) is None
    assert tab.table.item(0,tab.COL_LADANON).text()=='Imported'
    tab.close()


def test_blank_cas_stays_material_local_and_usable_in_analysis(tmp_path):
    db,mid,fid=stock(tmp_path,'')
    session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',[]);session.capture(capture());session.finish()
    assert db.material_by_id(mid)['cas']==''
    assert LadanonIndex(db).status('',material_id=mid)['state']=='complete'
    assert usage_rows(db,fid)[0]['usage']['q3_pct']==1.75
    db.execute('UPDATE materials SET cas=? WHERE id=?',('111-79-5',mid))
    assert LadanonIndex(db).status('111-79-5',material_id=mid)['state']=='unknown'


def test_cas_mismatch_requires_confirmation_and_never_rewrites_stock_cas(tmp_path):
    db,mid,_=stock(tmp_path,'106-28-5')
    session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['106-28-5']);session.capture(capture())
    with pytest.raises(ValueError,match='confirmation'):session.finish()
    assert session.path.exists()
    session.finish(reference=True)
    assert db.material_by_id(mid)['cas']=='106-28-5'
    claim=LadanonIndex(db).status('106-28-5')['claims'][0]
    assert claim['identity_specificity']=='manual material reference' and claim['source_cas_numbers']==['4602-84-0']


def test_bad_loading_page_does_not_import_or_delete_other_files(tmp_path):
    db,mid,_=stock(tmp_path);session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['4602-84-0'])
    bad=dict(capture(),text='Loading...')
    with pytest.raises(ValueError):session.capture(bad)
    assert LadanonIndex(db).status('4602-84-0')['state']=='unknown'
    session.cleanup();assert not session.folder.exists()


def test_link_validation_and_identity_change_guard(tmp_path):
    for url in ['https://evil.test/formulas/material/hedione','http://ladanon.com/formulas/material/hedione','https://ladanon.com/formulas/formula/test','https://ladanon.com/formulas/material/%2fetc']:
        with pytest.raises(ValueError):material_url(url)
    db,mid,_=stock(tmp_path);session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['4602-84-0']);session.capture(capture())
    db.execute('UPDATE materials SET cas=? WHERE id=?',('111-79-5',mid))
    with pytest.raises(ValueError,match='identity changed'):session.finish()
    session.cleanup()


@pytest.mark.parametrize('known',[False,True])
def test_manual_button_uses_standalone_import_dialog(tmp_path,monkeypatch,known):
    import perfume_studio.ui.main_window as window
    import perfume_studio.ui.ladanon_import as browser
    from PySide6.QtWidgets import QDialog
    db,mid,_=stock(tmp_path)
    if known:
        db.execute('CREATE TABLE cas_usage_summary(cas TEXT PRIMARY KEY,evidence_json TEXT)')
        db.execute('INSERT INTO cas_usage_summary VALUES(?,?)',('4602-84-0',json.dumps([dict(source=capture()['url'],product='Farnesol')])))
    tab=InventoryTab(db)
    assert tab.table.cellWidget(0,tab.COL_LADANON).text()==('Enrich Ladanon' if known else 'Add Ladanon link')
    monkeypatch.setattr(window.QInputDialog,'getItem',lambda *a,**k:pytest.fail('One known page should open directly'))
    monkeypatch.setattr(window.QInputDialog,'getText',lambda *a,**k:(capture()['url'],True))
    used=[]
    class Standalone:
        def __init__(self,db,material_id,name,cases,url,parent,known_link=False):
            used.append((url,known_link));self.session=TemporaryCapture(db,url,material_id,name,cases)
        def exec(self):self.session.capture(capture());self.session.finish();return QDialog.Accepted
        def deleteLater(self):pass
    monkeypatch.setattr(browser,'LadanonImportDialog',Standalone)
    tab.enrich_ladanon(0)
    assert used==[(capture()['url'],known)]
    assert tab.table.item(0,tab.COL_LADANON).text()=='Imported'
    tab.autosave_timer.stop();tab.notify_timer.stop();tab.close()


def test_standalone_import_mirrors_reference_without_copying_stock(tmp_path):
    import sqlite3
    db,mid,_=stock(tmp_path);mirror=tmp_path/'reference.sqlite'
    with sqlite3.connect(mirror) as conn:conn.execute('CREATE TABLE catalogue_meta(key PRIMARY KEY,value)');conn.execute("INSERT INTO catalogue_meta VALUES('version','test')")
    session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['4602-84-0'],mirror=mirror)
    session.capture(capture());session.finish()
    with sqlite3.connect(mirror) as conn:
        assert conn.execute('SELECT count(*) FROM material_ladanon_usage').fetchone()[0]==1
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='materials'").fetchone()
        assert 'app-ladanon' in conn.execute('SELECT value FROM catalogue_meta').fetchone()[0]


def test_newer_catalogue_capture_beats_older_personal_capture(tmp_path):
    db,mid,fid=stock(tmp_path)
    session=TemporaryCapture(db,capture()['url'],mid,'Farnesol',['4602-84-0']);session.capture(capture());session.finish()
    old=LadanonIndex(db).status('4602-84-0')['claims'][0]
    fresh=dict(old,captured_at='2099-01-01T00:00:00Z',q1_pct=1.1,q3_pct=1.9)
    db.execute('UPDATE cas_usage_summary SET evidence_json=? WHERE cas=?',(json.dumps([fresh]),'4602-84-0'))
    assert LadanonIndex(db).status('4602-84-0')['claims'][0]['q1_pct']==1.1
    assert usage_rows(db,fid)[0]['usage']['q3_pct']==1.9
