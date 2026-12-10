"""Render review screenshots using an isolated demonstration inventory."""
from pathlib import Path
import sys,os
os.environ['QT_QPA_PLATFORM']='offscreen'
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from PySide6.QtWidgets import QApplication,QLabel
from perfume_studio.database import Database
from perfume_studio.services.bundled_reference import ensure_bundled_reference_data
from perfume_studio.services.formula_library import create_folder
from perfume_studio.services.formula_io import normalize_values_to_1000
from perfume_studio.services.ingredient_catalogue import resolve_catalogue_identity
from perfume_studio.ui.main_window import MainWindow
from perfume_studio.ui.theme import apply_theme

app=QApplication([]);apply_theme(app)
folder=ROOT/'tmp/ui_preview/user_data';folder.mkdir(parents=True,exist_ok=True)
db=Database(folder/'demo.db');ensure_bundled_reference_data(db)
if not db.query('SELECT id FROM formulas'):
    research=create_folder(db,folder,'Research');woods=create_folder(db,folder,'Fresh woods',research)
    create_folder(db,folder,'Archive')
    fid=db.execute("INSERT INTO formulas(name,folder_id,batch_g,fragrance_load_pct,notes) VALUES('Green fig 03',?,10,20,'A dry, green opening over a soft woody base. Trial 03.')",(woods,))
    materials=[('Hedione',300,100),('Iso E Super',250,100),('Linalool',90,100),('Bacdanol',80,100),('Neofolione',50,100),('Bergamot Oil',80,100),('Ambroxan',40,100),('Ethylene Brassylate',60,100),('Vanillin',10,10),('cis-3-Hexenol',.3,1),('Stemone',.03,1)]
    normalized=normalize_values_to_1000([r[1] for r in materials])
    for i,((name,_parts,pct),parts) in enumerate(zip(materials,normalized)):
        identity=resolve_catalogue_identity(db,name)
        mid=db.execute('INSERT INTO materials(name,cas,concentration_pct,predilutions,purchase_price,stock_g,unit_cost_per_g,supplier) VALUES(?,?,?,?,?,?,?,?)',(name,identity['cas'] if identity else '',pct,str(pct),100+i*13,100,1+i*.13,'Studio inventory'))
        original='Bacdanol (Sandol)' if name=='Bacdanol' else name
        db.execute('INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,disabled,selected_predilution_pct,parts,sort_order) VALUES(?,?,?,?,?,?,?,?)',(fid,mid,name,original,int(name=='Bacdanol'),pct,parts,i))
    db.execute("INSERT INTO formulas(name,folder_id,notes) VALUES('Citrus study',?,'Next trial')",(research,))
    db.executemany('INSERT INTO app_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',[('bottling_enabled','1'),('pipette_price','100'),('bottle_price','250'),('solvent_price_per_g','0.5'),('low_weight_threshold_mg','3')])
window=MainWindow(db,folder);window.resize(1450,850);window.show()
formula=db.query("SELECT id FROM formulas WHERE name='Green fig 03'")[0]['id'];window.formulator.refresh_formulas(formula)
app.processEvents()
window.grab().save(str(ROOT/'tmp/ui_preview/formulator.png'))
window.formulator.formula.rebuild_menu();menu=window.formulator.formula.root_menu
menu.ensurePolished();menu.resize(menu.sizeHint());menu.grab().save(str(ROOT/'tmp/ui_preview/formula_library.png'))
context=window.formulator.formula.context_menu('formula',formula)
context.ensurePolished();context.resize(context.sizeHint());context.grab().save(str(ROOT/'tmp/ui_preview/formula_actions.png'))
window.tabs.setCurrentWidget(window.settings);app.processEvents();window.grab().save(str(ROOT/'tmp/ui_preview/settings.png'))
window.show_database();window.ingredient_database.search.setText('111-79-5');window.ingredient_database.timer.stop();window.ingredient_database.refresh();app.processEvents();window.reference_dialog.grab().save(str(ROOT/'tmp/ui_preview/ingredient_database.png'));window.reference_dialog.hide();window.tabs.setCurrentWidget(window.formulator);apply_theme(app,True);app.processEvents();window.grab().save(str(ROOT/'tmp/ui_preview/formulator_dark.png'))
for timer in [window.formulator.autosave_timer,window.inventory.autosave_timer,window.inventory.notify_timer]:timer.stop()
print('Screenshots saved in tmp/ui_preview. Demo recipes only; no user inventory used.')
window.close()
