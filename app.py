from __future__ import annotations
import sys
import argparse
import os
import json
from pathlib import Path
from PySide6.QtWidgets import QApplication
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
    parser.add_argument('--smoke-test',action='store_true');parser.add_argument('--data-dir')
    args,_=parser.parse_known_args()
    if args.smoke_test and not args.data_dir:parser.error('--smoke-test requires an isolated --data-dir')
    if args.smoke_test:os.environ['QT_QPA_PLATFORM']='offscreen'
    root=runtime_dir(); data=Path(args.data_dir).resolve() if args.data_dir else root/'user_data'; data.mkdir(parents=True,exist_ok=True)
    install_crash_logging(data)
    db=Database(data/'perfume_studio.db')
    # Install the bundled IFRA 51 data and offline fragrance identity aliases before UI startup.
    # This performs no network requests and is idempotent across launches.
    ensure_bundled_reference_data(db, resource_data_dir())
    enrich_existing_inventory_db(db)
    normalize_all_formulas_to_1000(db)
    app=QApplication(sys.argv); app.setApplicationName('Perfume Studio')
    from perfume_studio.services.cost_settings import setting_number
    apply_theme(app,dark=bool(setting_number(db,'dark_mode')))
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
        # Import the optional file readers so missing packaged dependencies fail here.
        import pypdf,pdfplumber,pymupdf,pytesseract
        from PIL import Image
        result={'ok':True,'cas_rows':db.query('SELECT count(*) n FROM ingredients')[0]['n'],
                'tabs':win.tabs.count(),'formula_folder_and_suppression':True,'cost_with_fees':350,
                'pdf_and_image_readers':True,'reference_files':[p.name for p in resource_data_dir().glob('*.sqlite')]}
        if getattr(sys,'frozen',False):assert result['reference_files']==['ingredient_catalogue.sqlite']
        (data/'smoke_result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        win.close();return
    win.show();sys.exit(app.exec())

if __name__=='__main__': main()
