import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication,QMessageBox
from perfume_studio.database import Database
from perfume_studio.services.formula_library import create_folder
from perfume_studio.services.formula_text import write_formula_txt
from perfume_studio.ui.main_window import MaterialDetailsDialog,InventoryTab,FormulatorTab

app=QApplication.instance() or QApplication([])


def test_explicit_none_clears_position_and_overrides_legacy_group(tmp_path,monkeypatch):
    db=Database(tmp_path/'notes.sqlite');mid=db.execute("INSERT INTO materials(name) VALUES('Material')")
    gid=db.execute("INSERT INTO note_groups(name,position,color_hex) VALUES('Fresh','Top','#55aa66')")
    db.execute('INSERT INTO material_note_groups(material_id,note_group_id) VALUES(?,?)',(mid,gid))
    monkeypatch.setattr(QMessageBox,'critical',lambda *args:(_ for _ in ()).throw(AssertionError(args)))
    dialog=MaterialDetailsDialog(db,db.material_by_id(mid))
    assert dialog.note_position.currentText()=='Top'
    assert dialog.note_position.itemText(0)=='Unknown'
    dialog.note_position.setCurrentIndex(0);dialog._save_and_accept()
    assert db.query('SELECT note_position FROM material_details WHERE material_id=?',(mid,))[0]['note_position']=='(none)'
    reopened=MaterialDetailsDialog(db,db.material_by_id(mid))
    assert reopened.note_position.currentText()=='Unknown' and reopened.scent_group.currentData()==gid
    inventory=InventoryTab(db)
    assert inventory.table.item(0,inventory.COL_POSITION).text()=='Fresh'
    reopened.reject();inventory.close()


def setup_library(tmp_path):
    db=Database(tmp_path/'moves.sqlite');mid=db.execute("INSERT INTO materials(name,predilutions) VALUES('Stock','10,100')")
    ids=[]
    for name in ['Working','Moving']:
        fid=db.execute('INSERT INTO formulas(name) VALUES(?)',(name,));ids.append(fid)
        db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,parts) VALUES(?,?,'Stock',1000)",(fid,mid))
        write_formula_txt(db,fid,tmp_path)
    folder=create_folder(db,tmp_path,'Destination');tab=FormulatorTab(db,tmp_path);tab.refresh_formulas(ids[0])
    return db,tab,ids,folder


def test_move_other_formula_does_not_save_select_or_rebuild_current_formula(tmp_path,monkeypatch):
    db,tab,ids,folder=setup_library(tmp_path)
    original_combo=tab.table.cellWidget(0,tab.COL_MATERIAL)
    tab.formula_note.setText('Still editing')
    def forbidden(*args,**kwargs):raise AssertionError('A folder move must not reload the formulator')
    monkeypatch.setattr(tab,'load_formula',forbidden);monkeypatch.setattr(tab,'refresh_formulas',forbidden)
    monkeypatch.setattr(tab,'save_formula',forbidden)
    tab.library_action('move',ids[1],folder)
    assert tab.formula.currentData()==ids[0]
    assert tab.table.cellWidget(0,tab.COL_MATERIAL) is original_combo
    assert tab.formula_note.text()=='Still editing'
    assert not db.query('SELECT notes FROM formulas WHERE id=?',(ids[0],))[0]['notes']
    assert (tmp_path/'Destination/Moving.txt').exists() and not (tmp_path/'Moving.txt').exists()
    tab.autosave_timer.stop();tab.close()


def test_move_active_formula_flushes_edits_without_recreating_widgets(tmp_path,monkeypatch):
    db,tab,ids,folder=setup_library(tmp_path);original_combo=tab.table.cellWidget(0,tab.COL_MATERIAL)
    tab.formula_note.setText('Saved at new location')
    def forbidden(*args,**kwargs):raise AssertionError('Must not rebuild the active formula')
    monkeypatch.setattr(tab,'load_formula',forbidden);monkeypatch.setattr(tab,'refresh_formulas',forbidden)
    tab.library_action('move',ids[0],folder)
    assert tab.formula.currentData()==ids[0] and tab.table.cellWidget(0,tab.COL_MATERIAL) is original_combo
    assert 'Saved at new location' in (tmp_path/'Destination/Working.txt').read_text(encoding='utf-8')
    assert tab.formula.text().startswith('Destination /')
    tab.autosave_timer.stop();tab.close()


def test_rehovering_unchanged_folder_reuses_actions(tmp_path,monkeypatch):
    from PySide6.QtCore import QPoint
    db,tab,ids,folder=setup_library(tmp_path);browser=tab.formula
    browser.root_menu.popup(QPoint(20,20));app.processEvents()
    entry=next(a for a in browser.root_menu.actions() if a.data() in [('folder',folder),['folder',folder]])
    menu=entry.menu();browser.populate_once(menu,folder);actions=menu.actions()
    monkeypatch.setattr(browser,'populate',lambda *args:(_ for _ in ()).throw(AssertionError('Do not rebuild on hover')))
    for _ in range(10):browser.populate_once(menu,folder)
    assert menu.actions()==actions
    browser.root_menu.close();tab.close()


def test_stale_cached_folder_updates_in_place_during_next_drag(tmp_path):
    from PySide6.QtCore import QPoint
    db,tab,ids,folder=setup_library(tmp_path);browser=tab.formula
    browser.root_menu.popup(QPoint(20,20));app.processEvents()
    entry=next(a for a in browser.root_menu.actions() if a.data() in [('folder',folder),['folder',folder]])
    menu=entry.menu();browser.populate_once(menu,folder);header=menu.actions()[0]
    db.execute('UPDATE formulas SET folder_id=? WHERE id=?',(folder,ids[1]))
    browser._revision+=1;browser.dragging=True
    browser.populate_once(menu,folder)
    assert menu.actions()[0] is header
    assert any(a.data() in [('formula',ids[1]),['formula',ids[1]]] for a in menu.actions())
    assert menu.revision==browser._revision
    browser.cancel_drag();browser.root_menu.close();tab.close()
