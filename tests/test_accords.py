import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from perfume_studio.database import Database
from perfume_studio.services.accords import (sync_accord_materials,flatten_recipe,convert_to_accord,
    validate_accord_links,unresolved_constituents)
from perfume_studio.services.ifra_engine import formula_exposures,check_formula
from perfume_studio.services.formula_io import ImportedFormula,ImportedFormulaRow,store_imported_formulas
from perfume_studio.services.formula_library import copy_formula
from perfume_studio.ui.main_window import MainWindow

app=QApplication.instance() or QApplication([])


def setup(db):
    a=db.execute("INSERT INTO materials(name,cas,unit_cost_per_g) VALUES('A','111-79-5',4)")
    b=db.execute("INSERT INTO materials(name,cas,unit_cost_per_g) VALUES('B','121-33-5',2)")
    accord=db.execute("INSERT INTO formulas(name,kind,fragrance_load_pct) VALUES('Green accord','accord',100)")
    db.executemany('INSERT INTO formula_items(formula_id,material_id,material_name,parts,sort_order) VALUES(?,?,?,?,?)',[(accord,a,'A',600,0),(accord,b,'B',400,1)])
    sync_accord_materials(db)
    mid=db.query('SELECT id FROM materials WHERE accord_formula_id=?',(accord,))[0]['id']
    parent=db.execute("INSERT INTO formulas(name,batch_g,fragrance_load_pct) VALUES('Perfume',10,20)")
    db.executemany('INSERT INTO formula_items(formula_id,material_id,material_name,parts,sort_order) VALUES(?,?,?,?,?)',[(parent,mid,'Green accord',500,0),(parent,b,'B',500,1)])
    return a,b,accord,mid,parent


def test_accord_price_and_ifra_include_constituents(tmp_path):
    db=Database(tmp_path/'accord.sqlite');a,b,accord,mid,parent=setup(db)
    assert db.material_by_id(mid)['cas'] in ('',None)
    assert db.material_by_id(mid)['unit_cost_per_g']==pytest.approx(3.2)
    _,exposures=formula_exposures(db,parent)
    values={row.cas:row.finished_product_pct for row in exposures}
    assert values==pytest.approx({'111-79-5':6,'121-33-5':14})
    assert any('Green accord' in source for row in exposures for source in row.sources)
    sid=db.execute("INSERT INTO ifra_standards(std_key,name,cas_numbers,standard_type) VALUES('restricted','A','111-79-5','RESTRICTION')")
    db.execute("INSERT INTO ifra_limits(standard_id,category,max_pct,raw_value) VALUES(?, '4',5,'5%')",(sid,))
    assert check_formula(db,parent)[0].status=='OVER'


def test_nested_accords_suppression_and_cycles(tmp_path):
    db=Database(tmp_path/'nested.sqlite');a,b,accord,mid,parent=setup(db)
    nested=db.execute("INSERT INTO formulas(name,kind,fragrance_load_pct) VALUES('Nested accord','accord',100)")
    db.executemany('INSERT INTO formula_items(formula_id,material_id,material_name,parts) VALUES(?,?,?,?)',[(nested,mid,'Green accord',250),(nested,a,'A',750)])
    sync_accord_materials(db);nested_mid=db.query('SELECT id FROM materials WHERE accord_formula_id=?',(nested,))[0]['id']
    assert db.material_by_id(nested_mid)['unit_cost_per_g']==pytest.approx(3.8)
    leaves=flatten_recipe(db,nested)
    assert sum(x.fraction for x in leaves if x.material['id']==a)==pytest.approx(.9)
    with pytest.raises(ValueError,match='itself'):validate_accord_links(db,accord,[nested_mid])
    db.execute('UPDATE formula_items SET disabled=1 WHERE formula_id=? AND material_id=?',(accord,b))
    sync_accord_materials(db)
    assert db.material_by_id(nested_mid)['unit_cost_per_g']==pytest.approx(4)


def test_empty_and_unmatched_accords_are_not_complete(tmp_path):
    db=Database(tmp_path/'missing.sqlite')
    fid=db.execute("INSERT INTO formulas(name,kind) VALUES('Incomplete','accord')")
    status=sync_accord_materials(db);assert not next(iter(status.values()))['accord_available']
    assert unresolved_constituents(db,fid)
    db.execute("INSERT INTO formula_items(formula_id,material_name,parts) VALUES(?,'Missing ingredient',1000)",(fid,))
    assert unresolved_constituents(db,fid)[0].name=='Missing ingredient'


def test_convert_ui_separates_libraries_and_exposes_premix(tmp_path):
    db=Database(tmp_path/'ui.sqlite');a,b,accord,mid,parent=setup(db)
    normal=db.execute("INSERT INTO formulas(name,notes) VALUES('Convert me','Keep this note')")
    db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,parts) VALUES(?,?,'A',1000)",(normal,a))
    window=MainWindow(db,tmp_path)
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())]==['Formulator','Analysis','IFRA','Inventory','Accord','Settings']
    assert window.formulator.formula.findData(accord)==-1 and window.accords.formula.findData(parent)==-1
    menu=window.formulator.formula.context_menu('formula',normal)
    assert 'Convert to accord' in [action.text() for action in menu.actions()]
    window.formulator.library_action('convert_accord',normal,None)
    assert window.tabs.currentWidget() is window.accords
    assert window.accords.formula.currentData()==normal and window.formulator.formula.findData(normal)==-1
    assert db.query('SELECT notes FROM formulas WHERE id=?',(normal,))[0]['notes']=='Keep this note'
    converted_mid=db.query('SELECT id FROM materials WHERE accord_formula_id=?',(normal,))[0]['id']
    combo=window.formulator.table.cellWidget(0,window.formulator.COL_MATERIAL)
    assert window.formulator._find_stock_choice_index(combo,converted_mid,100.0)>=0
    assert not any(window.inventory.table.item(r,window.inventory.COL_NAME).text()=='Convert me' for r in range(window.inventory.table.rowCount()))
    assert not window.accords.loadpct.isEnabled() and window.accords.loadpct.value()==100
    window.close()


def test_accord_edits_refresh_parent_cost_without_reloading_parent(tmp_path):
    db=Database(tmp_path/'updates.sqlite');a,b,accord,mid,parent=setup(db)
    window=MainWindow(db,tmp_path);window.formulator.refresh_formulas(parent);window.accords.refresh_formulas(accord)
    before=window.formulator.table.cellWidget(0,window.formulator.COL_MATERIAL)
    assert window.formulator.last_plan.material_cost_total==pytest.approx(5.2)
    for r,record in enumerate(window.accords.current_records()):
        window.accords.table.item(record['row'],window.accords.COL_PARTS).setText('300' if record['material_id']==a else '700')
    window.accords.autosave_timer.stop();assert window.accords.save_formula(show_message=False)
    assert db.material_by_id(mid)['unit_cost_per_g']==pytest.approx(2.6)
    assert window.formulator.last_plan.material_cost_total==pytest.approx(4.6)
    assert window.formulator.table.cellWidget(0,window.formulator.COL_MATERIAL) is before
    window.close()


def test_import_copy_and_legacy_migration_keep_recipe_kind(tmp_path):
    db=Database(tmp_path/'import.sqlite');a,b,accord,mid,parent=setup(db)
    copied=copy_formula(db,accord,'Copied accord')
    assert db.query('SELECT kind FROM formulas WHERE id=?',(copied,))[0]['kind']=='accord'
    imported=store_imported_formulas(db,[ImportedFormula('Imported accord',[ImportedFormulaRow('A',100)])],kind='accord')
    assert db.query('SELECT kind,fragrance_load_pct FROM formulas WHERE id=?',(imported['formula_ids'][0],))[0]['fragrance_load_pct']==100
    original=list(db.query('SELECT material_id,parts FROM formula_items WHERE formula_id=?',(accord,)))
    cyclic=ImportedFormula('Green accord',[ImportedFormulaRow('Green accord',100,matched_material_id=mid)])
    with pytest.raises(ValueError,match='itself'):store_imported_formulas(db,[cyclic],kind='accord')
    assert [tuple(x) for x in db.query('SELECT material_id,parts FROM formula_items WHERE formula_id=?',(accord,))]==[tuple(x) for x in original]
    assert db.query('SELECT kind FROM formulas WHERE id=?',(parent,))[0]['kind']=='formula'


def test_accord_editor_excludes_self_and_recursive_dependencies(tmp_path):
    db=Database(tmp_path/'choices.sqlite');a,b,accord,mid,parent=setup(db)
    nested=db.execute("INSERT INTO formulas(name,kind,fragrance_load_pct) VALUES('Nested','accord',100)")
    db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,parts) VALUES(?,?,'Green accord',1000)",(nested,mid))
    sync_accord_materials(db);nested_mid=db.query('SELECT id FROM materials WHERE accord_formula_id=?',(nested,))[0]['id']
    window=MainWindow(db,tmp_path);window.accords.refresh_formulas(accord)
    combo=window.accords.table.cellWidget(0,window.accords.COL_MATERIAL)
    assert window.accords._find_stock_choice_index(combo,mid,100)==-1
    assert window.accords._find_stock_choice_index(combo,nested_mid,100)==-1
    assert window.accords._find_stock_choice_index(combo,a,100)>=0
    assert window.accords._material_candidates('Green accord')==[]
    assert window.accords._material_candidates('Nested')==[]
    window.close()


def test_accord_cost_refresh_uses_a_shared_snapshot(tmp_path,monkeypatch):
    db=Database(tmp_path/'batch.sqlite');a,b,accord,mid,parent=setup(db)
    for i in range(20):copy_formula(db,accord,f'Copy {i}')
    sync_accord_materials(db)
    queries=[];query=db.query
    def counted(sql,args=()):queries.append(sql);return query(sql,args)
    monkeypatch.setattr(db,'query',counted)
    status=sync_accord_materials(db)
    assert len(status)==21 and len(queries)<=7


def test_accord_in_use_cannot_be_deleted(tmp_path,monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    db=Database(tmp_path/'delete.sqlite');a,b,accord,mid,parent=setup(db)
    window=MainWindow(db,tmp_path);window.accords.refresh_formulas(accord);messages=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *args:messages.append(args[-1]))
    window.accords.delete_formula()
    assert messages and db.material_by_id(mid) is not None
    assert db.query('SELECT id FROM formulas WHERE id=?',(accord,))
    window.close()
