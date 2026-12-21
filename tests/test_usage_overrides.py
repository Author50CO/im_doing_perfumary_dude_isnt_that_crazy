import os,json
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication,QDialog
from perfume_studio.database import Database
from perfume_studio.services.usage_analysis import usage_rows,source_iqr
from perfume_studio.services.usage_overrides import read_override,usage_key,validate_usage
from perfume_studio.ui.usage_editor import UsageEditor
from perfume_studio.ui.main_window import MaterialDetailsDialog

app=QApplication.instance() or QApplication([])


def setup(tmp_path):
    db=Database(tmp_path/'usage.sqlite')
    mid=db.execute("INSERT INTO materials(name,cas) VALUES('Example','121-33-5')")
    fid=db.execute("INSERT INTO formulas(name) VALUES('Formula')")
    db.execute('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,1000)',(fid,mid))
    db.execute('CREATE TABLE IF NOT EXISTS cas_usage_summary(cas TEXT PRIMARY KEY,evidence_json TEXT NOT NULL)')
    source=dict(product='Example',provider='Ladanon',source='https://example.test/material',basis='fragrance concentrate',minimum_pct=1,maximum_pct=20,average_pct=8,median_pct=7,q1_pct=4,q3_pct=10)
    db.execute('INSERT INTO cas_usage_summary VALUES(?,?)',('121-33-5',json.dumps([source])))
    return db,mid,fid,source


def test_edit_changes_analysis_not_source_and_revert_tracks_enrichment(tmp_path):
    db,mid,fid,source=setup(tmp_path);before=db.query('SELECT evidence_json FROM cas_usage_summary')[0][0]
    editor=UsageEditor(db,mid,'Example','121-33-5');assert editor.pending()=={}
    editor.fields['maximum_pct'].setText('300');editor.fields['q1_pct'].setText('50');editor.fields['q3_pct'].setText('120')
    editor.save(editor.pending())
    row=usage_rows(db,fid)[0]
    assert row['usage']['maximum_pct']==30 and source_iqr(row['usage'])==(5,12)
    assert row['usage']['manual_override']
    assert db.query('SELECT evidence_json FROM cas_usage_summary')[0][0]==before
    # A new catalogue value updates the unedited mean but preserves the edited max.
    source['average_pct']=9;source['maximum_pct']=25
    db.execute('UPDATE cas_usage_summary SET evidence_json=?',(json.dumps([source]),))
    row=usage_rows(db,fid)[0];assert row['usage']['average_pct']==9 and row['usage']['maximum_pct']==30
    editor.revert();assert editor.fields['maximum_pct'].text()=='250'
    # Revert is staged until Save; cancellation cannot erase the old override.
    assert read_override(db,usage_key(['121-33-5'],mid))['maximum_pct']==30
    editor.save(editor.pending());assert read_override(db,usage_key(['121-33-5'],mid))=={}
    assert usage_rows(db,fid)[0]['usage']['maximum_pct']==25
    editor.close()


def test_override_is_cas_scoped_and_manual_quartiles_can_be_removed(tmp_path):
    db,mid,fid,_=setup(tmp_path)
    editor=UsageEditor(db,mid,'Example','121-33-5');editor.fields['q1_pct'].clear();editor.fields['q3_pct'].clear();editor.save(editor.pending())
    assert source_iqr(usage_rows(db,fid)[0]['usage']) is None
    alias=db.execute("INSERT INTO materials(name,cas) VALUES('Alias','121-33-5')")
    second=UsageEditor(db,alias,'Alias','121-33-5');assert second.fields['q1_pct'].text()==''
    second.load('111-79-5');assert second.pending()=={}
    editor.close();second.close()


@pytest.mark.parametrize('values',[
    {'minimum_pct':10,'maximum_pct':5},
    {'maximum_pct':101},
    {'maximum_pct':10,'q1_pct':2},
    {'maximum_pct':10,'q1_pct':8,'q3_pct':3},
    {'minimum_pct':2,'maximum_pct':10,'q1_pct':1,'q3_pct':4},
    {'maximum_pct':10,'q1_pct':2,'q3_pct':4,'median_pct':7},
    {'maximum_pct':float('nan')},
])
def test_invalid_usage_rejected(values):
    with pytest.raises(ValueError):validate_usage(values)


def test_details_save_persists_usage_and_cancel_does_not(tmp_path):
    db,mid,fid,_=setup(tmp_path)
    dlg=MaterialDetailsDialog(db,db.material_by_id(mid));dlg.usage_editor.fields['maximum_pct'].setText('400')
    dlg.reject();assert not read_override(db,usage_key(['121-33-5'],mid))
    dlg=MaterialDetailsDialog(db,db.material_by_id(mid));dlg.usage_editor.fields['maximum_pct'].setText('400');dlg._save_and_accept()
    assert dlg.result()==QDialog.Accepted
    assert usage_rows(db,fid)[0]['usage']['maximum_pct']==40
    dlg.close()
