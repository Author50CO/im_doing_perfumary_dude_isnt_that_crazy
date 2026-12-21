from __future__ import annotations
import sys
import argparse
import os
import json
from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt,QCoreApplication
from perfume_studio.database import Database
from perfume_studio.ui.main_window import MainWindow
from perfume_studio.services.bundled_reference import ensure_bundled_reference_data, enrich_existing_inventory_db, resource_data_dir
from perfume_studio.services.formula_io import normalize_all_formulas_to_1000
from perfume_studio.logging_utils import install_crash_logging
from perfume_studio.ui.theme import apply_theme


def runtime_dir() -> Path:
    if getattr(sys,'frozen',False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def main():
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument('--smoke-test',action='store_true');parser.add_argument('--smoke-ladanon-browser',action='store_true');parser.add_argument('--check-reference',action='store_true');parser.add_argument('--data-dir')
    args,_=parser.parse_known_args()
    if (args.smoke_test or args.smoke_ladanon_browser or args.check_reference) and not args.data_dir:parser.error('--smoke-test requires an isolated --data-dir')
    if args.smoke_test or args.smoke_ladanon_browser:os.environ['QT_QPA_PLATFORM']='offscreen'
    root=runtime_dir(); data=Path(args.data_dir).resolve() if args.data_dir else root/'user_data'; data.mkdir(parents=True,exist_ok=True)
    install_crash_logging(data)
    db=Database(data/'perfume_studio.db')
    # Install the bundled IFRA 51 data and offline fragrance identity aliases before UI startup.
    # This performs no network requests and is idempotent across launches.
    ensure_bundled_reference_data(db, resource_data_dir())
    enrich_existing_inventory_db(db)
    normalize_all_formulas_to_1000(db)
    if args.check_reference:
        import sqlite3
        from contextlib import closing
        from perfume_studio.services.reference_enrichment import TABLES
        from perfume_studio.services.ladanon_data import LadanonIndex
        counts={}
        with closing(sqlite3.connect(resource_data_dir()/'ingredient_catalogue.sqlite')) as reference:
            for table in TABLES:
                if reference.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone():
                    expected=reference.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                    actual=db.query(f'SELECT count(*) n FROM "{table}"')[0]['n'];assert actual==expected,(table,actual,expected)
                    counts[table]=actual
        personal={table:db.query(f'SELECT count(*) n FROM "{table}"')[0]['n'] for table in ('materials','formulas','usage_overrides')}
        assert not any(personal.values()),personal
        report=dict(ok=True,products=db.query('SELECT count(*) n FROM catalogue_products')[0]['n'],
            unique_cas=db.query("SELECT count(DISTINCT identifier) n FROM catalogue_identifiers WHERE scheme='CAS'")[0]['n'],
            reference_tables=counts,personal_tables=personal,hedione_detailed_usage=LadanonIndex(db).status('24851-98-7')['state']=='complete')
        assert report['hedione_detailed_usage']
        (data/'reference_check.json').write_text(json.dumps(report,indent=2));return
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app=QApplication(sys.argv); app.setApplicationName('Perfume Studio')
    from perfume_studio.services.cost_settings import setting_number
    apply_theme(app,dark=bool(setting_number(db,'dark_mode')))
    if args.smoke_ladanon_browser:
        from perfume_studio.ui.ladanon_smoke import run
        run(app,db,data);return
    win=MainWindow(db,data)
    if args.smoke_test:
        win.show();app.processEvents();win.grab().save(str(data/'window_preview.png'))
        from perfume_studio.services.formula_library import create_folder
        folder=create_folder(db,data,'Smoke test')
        mid=db.execute("INSERT INTO materials(name,cas) VALUES('Smoke material','111-79-5')")
        fid=db.execute("INSERT INTO formulas(name,folder_id) VALUES('Smoke formula',?)",(folder,))
        db.execute('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,1000)',(fid,mid))
        win.formulator.refresh_formulas(fid)
        win.settings.pipette_price.setValue(100);win.settings.bottle_price.setValue(250);win.settings.bottling_enabled.setChecked(True)
        assert win.formulator.last_cost.total==350
        win.formulator.table.selectRow(0);win.formulator.suppress_rows(True)
        assert db.query('SELECT disabled FROM formula_items WHERE formula_id=?',(fid,))[0]['disabled']==1
        assert 'suppressed - 1000 - Smoke material' in (data/'Smoke test/Smoke formula.txt').read_text(encoding='utf-8')
        # Exercise a move out of a submenu without a native QDrag event loop.
        from PySide6.QtCore import QPoint
        browser=win.formulator.formula;root_menu=browser.root_menu
        root_menu.popup(QPoint(20,20));app.processEvents()
        folder_action=next(action for action in root_menu.actions() if action.data() in [('folder',folder),['folder',folder]])
        submenu=folder_action.menu();submenu.popup(root_menu.mapToGlobal(root_menu.actionGeometry(folder_action).topRight()));app.processEvents()
        formula_action=next(action for action in submenu.actions() if action.data() in [('formula',fid),['formula',fid]])
        origin=submenu.mapToGlobal(submenu.actionGeometry(formula_action).center())
        destination=root_menu.mapToGlobal(root_menu.actionGeometry(root_menu.actions()[0]).center())
        browser.remember_press(('formula',fid),origin);assert browser.track_drag(destination,Qt.LeftButton)
        transitions=[]
        root_menu.aboutToHide.connect(lambda:transitions.append('hide'))
        root_menu.aboutToShow.connect(lambda:transitions.append('show'))
        browser.finish_drag(destination);app.processEvents()
        assert db.query('SELECT folder_id FROM formulas WHERE id=?',(fid,))[0]['folder_id'] is None
        assert (data/'Smoke formula.txt').exists() and not (data/'Smoke test/Smoke formula.txt').exists()
        assert root_menu.isVisible() and transitions==[];root_menu.close()
        # Import the optional file readers so missing packaged dependencies fail here.
        import pypdf,pdfplumber,pymupdf,pytesseract
        from PIL import Image
        from perfume_studio.ui.ocr_import import OCRImportDialog
        from perfume_studio.services.formula_io import ImportedFormula,ImportedFormulaRow
        review=OCRImportDialog(draft=ImportedFormula('OCR review smoke',[ImportedFormulaRow('Smoke material',10)]))
        review.accept();assert review.formula.rows[0].raw_value==10
        # Legacy user alias history must not override the shipped reference.
        db.execute("INSERT INTO material_aliases(alias,normalized_alias,principal_name,cas,source) VALUES('Geosmin','geosmin','Geosmin','19700-21-1','User inventory')")
        geosmin=db.execute("INSERT INTO materials(name,cas) VALUES('Geosmin','19700-21-1')")
        win.inventory.refresh()
        row=next(r for r in range(win.inventory.table.rowCount()) if win.inventory.table.item(r,win.inventory.COL_NAME).text()=='Geosmin')
        win.inventory.table.selectRow(row);win.inventory.enrich_rows([row],quiet=True,recheck=True)
        assert win.inventory.table.item(row,win.inventory.COL_CAS).text()=='23333-91-7'
        win.inventory.autosave_timer.stop();assert win.inventory.save_all(silent=True)
        assert db.query('SELECT cas FROM materials WHERE id=?',(geosmin,))[0]['cas']=='23333-91-7'
        assert db.query("SELECT cas FROM material_aliases WHERE normalized_alias='geosmin'")[0]['cas']=='19700-21-1'
        from perfume_studio.services.formula_io import prepare_import_matches,store_imported_formulas
        from perfume_studio.ui.import_matching import ImportMaterialMatchDialog
        cas_import=ImportedFormula('CAS-first import',[ImportedFormulaRow('Supplier synonym',100,cas='23333-91-7')])
        assert prepare_import_matches(db,[cas_import])==[]
        imported=store_imported_formulas(db,[cas_import])
        assert db.query('SELECT material_id FROM formula_items WHERE formula_id=?',(imported['formula_ids'][0],))[0]['material_id']==geosmin
        manual_import=ImportedFormula('Manual import',[ImportedFormulaRow('Unknown supplier ingredient',100)])
        pending=prepare_import_matches(db,[manual_import]);assert pending
        matching=ImportMaterialMatchDialog(db,pending);matching.combos[0].setCurrentIndex(matching.combos[0].findData(geosmin));matching.accept()
        assert manual_import.rows[0].matched_material_id==geosmin
        from perfume_studio.ui.main_window import MaterialDetailsDialog
        details=MaterialDetailsDialog(db,db.material_by_id(mid))
        assert details.note_position.itemText(0)=='Unknown'
        details.note_position.setCurrentIndex(0);details._save_and_accept()
        assert db.query('SELECT note_position FROM material_details WHERE material_id=?',(mid,))[0]['note_position']=='(none)'
        active=win.formulator.formula.currentData();combo=win.formulator.table.cellWidget(0,win.formulator.COL_MATERIAL)
        win.formulator.library_action('move',imported['formula_ids'][0],folder)
        assert win.formulator.formula.currentData()==active and win.formulator.table.cellWidget(0,win.formulator.COL_MATERIAL) is combo
        accord_id=imported['formula_ids'][0]
        win.formulator.library_action('convert_accord',accord_id,folder)
        assert win.tabs.currentWidget() is win.accords and win.accords.formula.currentData()==accord_id
        assert win.formulator.formula.findData(accord_id)==-1
        accord_material=db.query('SELECT id,cas FROM materials WHERE accord_formula_id=?',(accord_id,))[0]
        assert not accord_material['cas']
        parent=db.execute("INSERT INTO formulas(name) VALUES('Accord parent smoke')")
        db.execute("INSERT INTO formula_items(formula_id,material_id,material_name,parts) VALUES(?,?,'CAS-first import',1000)",(parent,accord_material['id']))
        win.formulator.refresh_formulas(parent)
        assert win.formulator.current_lines()[0].material_id==accord_material['id']
        from perfume_studio.services.ifra_engine import formula_exposures
        _,exposures=formula_exposures(db,parent)
        assert any(exposure.cas=='23333-91-7' and abs(exposure.finished_product_pct-20)<1e-9 for exposure in exposures)
        result={'ok':True,'cas_rows':db.query('SELECT count(*) n FROM ingredients')[0]['n'],
                'tabs':win.tabs.count(),'formula_folder_and_suppression':True,'cost_with_fees':350,
                'pdf_and_image_readers':True,'ocr_preview':True,'library_drag':True,'library_stays_open':True,'reference_only_cas':True,'cas_first_import':True,'note_position_none':True,'folder_move_preserves_editor':True,'accord_conversion_and_ifra':True,'reference_files':[p.name for p in resource_data_dir().glob('*.sqlite')]}
        if getattr(sys,'frozen',False):assert result['reference_files']==['ingredient_catalogue.sqlite']
        (data/'smoke_result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        win.close();return
    win.show();sys.exit(app.exec())

if __name__=='__main__': main()
