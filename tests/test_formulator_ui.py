import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from perfume_studio.database import Database
from perfume_studio.ui.main_window import FormulatorTab

_app = QApplication.instance() or QApplication([])


def test_ingredient_database_browser_has_requested_columns_and_search(tmp_path):
    from perfume_studio.ui.ingredient_database import IngredientDatabaseTab
    from perfume_studio.services.ingredient_catalogue import install_catalogue
    from tools.build_ingredient_catalogue import Builder
    b=Builder(tmp_path/'reference.sqlite')
    b.add('Fraterworks','https://example.org/neofolione','Neofolione','111-79-5',kind='chemical')
    b.finish();db=Database(tmp_path/'app.sqlite');install_catalogue(db,tmp_path/'reference.sqlite')
    tab=IngredientDatabaseTab(db)
    assert [tab.table.horizontalHeaderItem(i).text() for i in range(4)]==['CAS','IFRA','NAMES','Source']
    tab.search.setText('neofolione');tab.timer.stop();tab.refresh()
    assert tab.table.rowCount()==1 and tab.table.item(0,0).text()=='111-79-5'
    assert 'No matching' in tab.table.item(0,1).text()
    tab.search.setText('no_such%name');tab.timer.stop();tab.refresh()
    assert tab.table.rowCount()==0
    tab.deleteLater()


def test_ingredient_search_matches_inside_stock_labels(tmp_path):
    db=Database(tmp_path/'search.db')
    mid=db.execute("INSERT INTO materials(name,concentration_pct,predilutions) VALUES(?,?,?)",('Hedione',10,'10,100'))
    tab=FormulatorTab(db,tmp_path)
    combo=tab._new_combo(mid)
    completer=combo.completer()
    completer.setCompletionPrefix('hED')
    assert completer.completionCount()==2
    completer.setCurrentRow(0)
    assert 'Hedione' in completer.currentCompletion()
    assert completer.filterMode()==Qt.MatchContains
    tab.deleteLater()


def test_automatic_override_does_not_persist_or_change_inventory(tmp_path):
    db=Database(tmp_path/'override.db')
    mid=db.execute("INSERT INTO materials(name,concentration_pct,predilutions) VALUES(?,?,?)",('Hedione',10,'10'))
    fid=db.execute("INSERT INTO formulas(name,batch_g,fragrance_load_pct) VALUES(?,?,?)",('Test',100,20))
    db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,parts,selected_predilution_pct) VALUES(?,?,?,?,?,?)",(fid,mid,'Hedione','Hedione',1000,10))
    tab=FormulatorTab(db,tmp_path)
    assert tab.table.item(0,tab.COL_OVERRIDE).text()=='100'
    assert tab.current_records()[0]['manual_override_pct'] is None
    tab.save_formula(show_message=False)
    assert db.query('SELECT manual_override_pct FROM formula_items')[0]['manual_override_pct'] is None
    tab.loadpct.setValue(5)
    assert tab.table.item(0,tab.COL_OVERRIDE).text()==''
    assert tab.current_records()[0]['selected_predilution_pct']==10
    item=tab.table.item(0,tab.COL_OVERRIDE)
    item.setText('50')
    assert tab.current_records()[0]['manual_override_pct']==50
    item.setText('')
    assert tab.current_records()[0]['manual_override_pct'] is None
    mat=db.material_by_id(mid)
    assert mat['predilutions']=='10' and mat['concentration_pct']==10
    assert len(db.list_materials())==1
    tab.autosave_timer.stop()
    tab.deleteLater()


def test_pasted_approximate_stock_match_is_italic_and_survives_reload(tmp_path):
    from perfume_studio.services.formula_io import parse_pasted_formula_text, store_imported_formulas
    db=Database(tmp_path/'approx.db')
    mid=db.execute("INSERT INTO materials(name,concentration_pct) VALUES(?,?)",('Bergamot Essential Oil',100))
    result=store_imported_formulas(db,[parse_pasted_formula_text('Bergamot FCF 100','Approx')])
    item=db.query('SELECT * FROM formula_items')[0]
    assert item['material_id']==mid
    assert item['original_material_name']=='Bergamot FCF'
    tab=FormulatorTab(db,tmp_path)
    combo=tab.table.cellWidget(0,tab.COL_MATERIAL)
    assert combo.font().italic()
    assert 'Bergamot FCF' in combo.toolTip()
    tab.save_formula(show_message=False)
    tab.load_formula()
    assert tab.table.cellWidget(0,tab.COL_MATERIAL).font().italic()
    tab.autosave_timer.stop()
    tab.deleteLater()


def test_relaxed_matching_prefers_exact_and_declines_ambiguous_names(tmp_path):
    from perfume_studio.services.formula_io import _find_material
    from perfume_studio.services.inventory_enrichment import approximate_formula_candidates
    db=Database(tmp_path/'priority.db')
    db.execute("INSERT INTO materials(name,concentration_pct) VALUES(?,?)",('Bergamot Oil',100))
    exact=db.execute("INSERT INTO materials(name,concentration_pct) VALUES(?,?)",('Bergamot FCF',100))
    assert _find_material(db,'Bergamot FCF',100)['id']==exact
    assert approximate_formula_candidates('Hedion',[{'name':'Hedione'}])[0]['name']=='Hedione'
    assert approximate_formula_candidates('Material A',[{'name':'Material B'},{'name':'Material C'}])==[]
    assert approximate_formula_candidates('Bergamot FCF',[{'name':'Cedarwood Oil'}])==[]


def working_formula(db):
    a=db.execute("INSERT INTO materials(name,concentration_pct,predilutions) VALUES('Bacdanol',10,'10,100')")
    b=db.execute("INSERT INTO materials(name,concentration_pct) VALUES('Linalool',100)")
    fid=db.execute("INSERT INTO formulas(name,batch_g,fragrance_load_pct) VALUES('Working',1,20)")
    db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,parts,selected_predilution_pct,manual_override_pct) VALUES(?,?,'Bacdanol (Sandol)','Bacdanol (Sandol)',999,10,50)",(fid,a))
    db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,parts,selected_predilution_pct) VALUES(?,?,'Linalool Synthetic','Linalool Synthetic',1,100)",(fid,b))
    return fid,a,b


def test_suppression_keeps_stock_link_excludes_cost_and_can_be_restored(tmp_path):
    from perfume_studio.ui.main_window import SettingsTab
    db=Database(tmp_path/'suppression.db');fid,stock,_=working_formula(db)
    tab=FormulatorTab(db,tmp_path);settings=SettingsTab(db,tab.recalc)
    settings.pipette_price.setValue(100);settings.bottle_price.setValue(250);settings.bottling_enabled.setChecked(True)
    assert tab.last_cost.pipettes==200 and tab.last_cost.bottle==250
    tab.table.selectRow(0);tab.suppress_rows(True)
    item=db.query('SELECT * FROM formula_items WHERE formula_id=? AND material_id=?',(fid,stock))[0]
    assert item['disabled']==1 and item['selected_predilution_pct']==10 and item['manual_override_pct']==50
    assert tab.last_cost.pipettes==100
    assert tab.table.item(0,tab.COL_PARTS).foreground().color().name()==tab.GRAY
    tab.load_formula()
    assert tab.current_records()[0]['material_id']==stock and tab.current_records()[0]['disabled']
    tab.table.selectRow(0);tab.suppress_rows(False)
    assert not tab.current_records()[0]['disabled'] and tab.last_cost.pipettes==200
    local=(tmp_path/'Working.txt').read_text(encoding='utf-8')
    assert '(Sandol)' not in local and 'Synthetic' not in local
    tab.autosave_timer.stop();tab.deleteLater();settings.deleteLater()


def test_settings_weight_threshold_controls_highlighting(tmp_path):
    from perfume_studio.ui.main_window import SettingsTab
    db=Database(tmp_path/'threshold.db');working_formula(db)
    tab=FormulatorTab(db,tmp_path);settings=SettingsTab(db,tab.recalc)
    assert tab.table.item(1,tab.COL_WEIGHT).foreground().color().name()==tab.ORANGE
    settings.low_weight_threshold.setValue(0)
    assert 'below' not in tab.warning.text()
    assert tab.table.item(1,tab.COL_WEIGHT).foreground().color().name()!=tab.ORANGE
    reloaded=SettingsTab(db)
    assert reloaded.low_weight_threshold.value()==0
    tab.autosave_timer.stop();tab.deleteLater();settings.deleteLater();reloaded.deleteLater()


def test_enter_commits_last_cell_and_adds_one_compact_row(tmp_path):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit
    db=Database(tmp_path/'enter.db');working_formula(db)
    tab=FormulatorTab(db,tmp_path);tab.show();_app.processEvents()
    tab.table.setCurrentCell(1,tab.COL_PARTS);tab.table.editItem(tab.table.item(1,tab.COL_PARTS));_app.processEvents()
    editor=_app.focusWidget()
    assert isinstance(editor,QLineEdit)
    editor.setText('0.5');QTest.keyClick(editor,Qt.Key_Return);_app.processEvents()
    assert tab.table.rowCount()==3
    assert tab.table.item(1,tab.COL_PARTS).data(Qt.UserRole)==0.5
    tab.append_line();assert tab.table.rowCount()==3
    assert tab.table.rowHeight(0)<=28 and tab.table.cellWidget(0,0).height()<=24
    tab.autosave_timer.stop();tab.close();tab.deleteLater()


def test_library_switch_flushes_note_and_actions_live_in_menu(tmp_path):
    from PySide6.QtWidgets import QPushButton
    from perfume_studio.services.formula_library import create_folder
    db=Database(tmp_path/'menu.db');fid,_,_=working_formula(db)
    folder=create_folder(db,tmp_path,'Trials');other=db.execute("INSERT INTO formulas(name,folder_id) VALUES('Other',?)",(folder,))
    tab=FormulatorTab(db,tmp_path);tab.refresh_formulas(fid)
    assert not tab.findChildren(QPushButton)
    assert not hasattr(tab,'bottom_summary')
    tab.formula_note.setText('pending change');tab.schedule_autosave()
    tab.formula.setCurrentIndex(tab.formula.findData(other))
    assert db.query('SELECT notes FROM formulas WHERE id=?',(fid,))[0]['notes']=='pending change'
    tab.formula.rebuild_menu()
    assert any(action.text()=='Trials' for action in tab.formula.root_menu.actions())
    context=tab.formula.context_menu('formula',fid)
    labels=[a.text() for a in context.actions()]
    assert labels[-1]=='Convert to accord'
    assert labels[:-1]==['Copy…','Rename…','Export TXT…','Remove']
    tab.autosave_timer.stop();tab.deleteLater()


def test_compact_parts_and_normalization_preserve_exact_values(tmp_path):
    db=Database(tmp_path/'parts.db');fid,_,_=working_formula(db)
    tab=FormulatorTab(db,tmp_path)
    assert tab._fmt_parts(12.345)=='12'
    assert tab._fmt_parts(.345)=='0.3' and tab._fmt_parts(.0001)=='<0.1'
    tab.table.item(0,tab.COL_PARTS).setText('3')
    tab.table.item(1,tab.COL_PARTS).setText('2')
    assert tab.save_formula()
    assert sum(r['parts'] for r in tab.current_records())==1000
    assert sum(r['parts'] for r in db.query('SELECT parts FROM formula_items WHERE formula_id=?',(fid,)))==1000
    tab.autosave_timer.stop();tab.deleteLater()
