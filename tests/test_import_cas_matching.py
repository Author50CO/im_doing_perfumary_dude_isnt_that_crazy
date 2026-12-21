import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication,QDialog,QFileDialog
from PySide6.QtCore import Qt
from perfume_studio.database import Database
from perfume_studio.services.formula_io import (ImportedFormula,ImportedFormulaRow,match_imported_material,
    prepare_import_matches,parse_pasted_formula_text,import_formula_file,store_imported_formulas)
from perfume_studio.ui.import_matching import ImportMaterialMatchDialog

app=QApplication.instance() or QApplication([])


def stock(db,name,cas='',pct=100):
    return db.execute('INSERT INTO materials(name,cas,concentration_pct,predilutions) VALUES(?,?,?,?)',(name,cas,pct,str(pct)))


def test_explicit_cas_wins_over_same_name_with_different_cas(tmp_path):
    db=Database(tmp_path/'priority.sqlite')
    stock(db,'Hedione','98-86-2')
    target=stock(db,'My methyl dihydrojasmonate','24851-98-7')
    result=match_imported_material(db,'Hedione',100,'24851-98-7')
    assert result.method=='CAS' and result.material['id']==target
    formula=ImportedFormula('CAS first',[ImportedFormulaRow('Hedione',100,cas='24851-98-7')])
    store_imported_formulas(db,[formula])
    assert db.query('SELECT material_id FROM formula_items')[0]['material_id']==target


def test_reference_cas_maps_synonym_without_learning_user_history(tmp_path):
    from perfume_studio.services.bundled_reference import ensure_bundled_reference_data
    from perfume_studio.services.transparency_lookup import save_material_alias
    db=Database(tmp_path/'reference.sqlite');ensure_bundled_reference_data(db)
    target=stock(db,'My geosmin bottle','23333-91-7')
    save_material_alias(db,'Geosmin','19700-21-1',source='User inventory')
    result=match_imported_material(db,'Geosmin')
    assert result.material['id']==target and result.method=='CAS' and result.cas=='23333-91-7'


def test_cas_tokens_are_exact_and_support_multiple_identifiers(tmp_path):
    db=Database(tmp_path/'tokens.sqlite')
    stock(db,'Wrong','124851-98-7')
    target=stock(db,'Right','98-86-2; 24851-98-7')
    result=match_imported_material(db,'Unrelated input',cas='0024851-98-7')
    assert result.material['id']==target and result.method=='CAS'


def test_name_fallback_and_ambiguous_cas_require_manual_choice(tmp_path):
    db=Database(tmp_path/'fallback.sqlite')
    target=stock(db,'Bergamot Essential Oil')
    result=match_imported_material(db,'Bergamot FCF',cas='111-79-5')
    assert result.material['id']==target and result.method=='approximate name'
    stock(db,'Grade A','24851-98-7');stock(db,'Grade B','24851-98-7')
    ambiguous=match_imported_material(db,'Imported synonym',cas='24851-98-7')
    assert ambiguous.material is None and ambiguous.method=='manual' and len(ambiguous.candidates)==2


def test_cas_match_prefers_requested_dilution(tmp_path):
    db=Database(tmp_path/'dilution.sqlite')
    stock(db,'Stock neat','121-33-5',100);target=stock(db,'Working stock','121-33-5',10)
    assert match_imported_material(db,'Vanillin',10,'121-33-5').material['id']==target


def test_pasted_tables_keep_cas_in_either_column_order(tmp_path):
    for text in ['Ingredient\tCAS\tParts\nImported synonym\t24851-98-7\t100',
                 'Material\tAmount\tCAS\nImported synonym\t100\t24851-98-7']:
        formula=parse_pasted_formula_text(text)
        assert formula.rows[0].cas=='24851-98-7' and formula.rows[0].raw_value==100
    p=tmp_path/'formula.csv';p.write_text('Name,Parts,CAS\nImported synonym,100,24851-98-7',encoding='utf-8')
    assert import_formula_file(p)[0].rows[0].cas=='24851-98-7'
    p=tmp_path/'formula.xml';p.write_text('<formula><rows><row><material>Imported synonym</material><part>100</part><cas>24851-98-7</cas></row></rows></formula>',encoding='utf-8')
    assert import_formula_file(p)[0].rows[0].cas=='24851-98-7'


def test_manual_choice_is_per_import_and_applies_only_after_accept(tmp_path):
    db=Database(tmp_path/'manual.sqlite');target=stock(db,'My bottle','111-79-5')
    formula=ImportedFormula('Manual',[ImportedFormulaRow('Unknown ingredient',100)])
    pending=prepare_import_matches(db,[formula]);assert len(pending)==1
    dialog=ImportMaterialMatchDialog(db,pending)
    combo=dialog.combos[0];combo.setCurrentIndex(combo.findData(target))
    assert db.query('SELECT * FROM formulas')==[]
    dialog.accept();assert dialog.result()==QDialog.Accepted
    store_imported_formulas(db,[formula])
    assert db.query('SELECT material_id FROM formula_items')[0]['material_id']==target
    assert db.query('SELECT * FROM material_aliases')==[]
    other=ImportedFormula('Next import',[ImportedFormulaRow('Unknown ingredient',100)])
    assert prepare_import_matches(db,[other])


def test_cancel_match_before_backup_or_database_import(tmp_path,monkeypatch):
    from perfume_studio.ui.main_window import FormulatorTab
    import perfume_studio.ui.import_matching as module
    db=Database(tmp_path/'cancel.sqlite');db.execute("INSERT INTO formulas(name) VALUES('Existing')")
    p=tmp_path/'recipe.txt';p.write_text('100 - Unknown ingredient',encoding='utf-8')
    tab=FormulatorTab(db,tmp_path)
    from perfume_studio.ui.import_box import ImportBox
    monkeypatch.setattr(ImportBox,'exec',lambda box: (box.add(str(p)),1)[1])
    class Cancel:
        def __init__(self,*args):pass
        def exec(self):return QDialog.Rejected
    monkeypatch.setattr(module,'ImportMaterialMatchDialog',Cancel)
    monkeypatch.setattr(tab,'_backup_existing_title',lambda *_:(_ for _ in ()).throw(AssertionError('No backup before approval')))
    tab.import_formula()
    assert [row['name'] for row in db.query('SELECT name FROM formulas')]==['Existing']
    assert not (tmp_path/'formula_backup').exists()
    tab.close()


def test_explicit_keep_unmatched_is_not_replaced_at_storage(tmp_path):
    db=Database(tmp_path/'unmatched.sqlite');stock(db,'Unrelated bottle','111-79-5')
    formula=ImportedFormula('Unmatched',[ImportedFormulaRow('Unknown ingredient',100)])
    pending=prepare_import_matches(db,[formula]);dialog=ImportMaterialMatchDialog(db,pending)
    dialog.combos[0].setCurrentIndex(dialog.combos[0].findData('unmatched'));dialog.accept()
    store_imported_formulas(db,[formula])
    assert db.query('SELECT material_id FROM formula_items')[0]['material_id'] is None


def test_manual_match_requires_an_actual_dropdown_selection(tmp_path):
    from PySide6.QtWidgets import QHeaderView
    db=Database(tmp_path/'picker.sqlite');target=stock(db,'My bottle','111-79-5')
    formula=ImportedFormula('Manual',[ImportedFormulaRow('Unknown ingredient',100)])
    dialog=ImportMaterialMatchDialog(db,prepare_import_matches(db,[formula]))
    assert not dialog.confirm.isEnabled()
    combo=dialog.combos[0];combo.setCurrentIndex(combo.findData(target));assert dialog.confirm.isEnabled()
    combo.setEditText('Unselected free text');dialog.accept()
    assert dialog.result()!=QDialog.Accepted and formula.rows[0].matched_material_id is None
    assert not dialog.confirm.isEnabled()
    assert combo.completer().filterMode()==Qt.MatchContains
    assert all(dialog.table.horizontalHeader().sectionResizeMode(i)==QHeaderView.Interactive for i in range(4))
    dialog.reject()


def test_name_fallback_handles_descriptors_when_stock_cas_is_blank(tmp_path):
    db=Database(tmp_path/'descriptors.sqlite');target=stock(db,'Linalool')
    assert match_imported_material(db,'Linalool Synthetic').material['id']==target
