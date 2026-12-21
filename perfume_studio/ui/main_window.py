from __future__ import annotations
from pathlib import Path
from perfume_studio.ui.analysis import AnalysisTab, POSITIONS, pyramid, effective_positions, suggested_positions
from perfume_studio.ui.suppliers import SupplierCombo
import webbrowser
import re
import logging

from PySide6.QtCore import Qt, QTimer, QEvent, Signal, QPersistentModelIndex
from PySide6.QtGui import QKeySequence, QColor, QBrush,QPalette
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget, QTableWidgetItem,
    QPushButton, QLabel, QLineEdit, QComboBox, QDoubleSpinBox, QMessageBox, QFileDialog,
    QDialog, QFormLayout, QTextEdit, QDialogButtonBox, QHeaderView, QAbstractItemView,
    QSpinBox, QGroupBox, QSplitter, QApplication, QMenu, QInputDialog, QColorDialog, QStyledItemDelegate, QCompleter, QCheckBox,QStyleOptionViewItem,QStyle,QTextBrowser
)

from perfume_studio.services.formula_engine import FormulaLine, calculate_manufacturing_plan
from perfume_studio.services.ifra_importer import import_ifra_overview, import_ncs_annex
from perfume_studio.services.ifra_engine import check_formula
from perfume_studio.services.inventory_enrichment import (
    parse_inventory_line, build_ifra_name_index, enrich_name_from_ifra, normalize_material_name,
    material_name_candidates, approximate_formula_candidates
)
from perfume_studio.services.transparency_lookup import (
    resolve_local_identity
)
from perfume_studio.services.bundled_reference import ensure_bundled_ifra51, resource_data_dir,load_bundled_ifra
from perfume_studio.services.transparency_lookup import unresolved_identity_reason
from perfume_studio.services.resolution_candidates import (
    get_resolution_candidates, high_confidence_local_candidate, search_resolution_candidates_by_cas
)
from perfume_studio.services.formula_io import import_formula_file, normalize_values_to_1000, parse_pasted_formula_text, store_imported_formulas
from perfume_studio.services.formula_text import (write_formula_txt, sync_all_formula_txt, backup_formula_txt, remove_formula_txt, formula_text_from_db)
from perfume_studio.services.formula_text import remove_managed_formula_file
from perfume_studio.services.formula_library import create_folder,rename_folder,remove_empty_folder,copy_formula,validate_name,move_folder
from perfume_studio.services.cost_settings import setting_number,batch_cost
from perfume_studio.services.cas_assignment import manual_cas_assignment
from perfume_studio.ui.formula_browser import FormulaBrowser
from perfume_studio.services.material_reference import ifra_details_for_cas, fetch_pubchem_by_cas, fetch_comptox_density_by_cas, save_reference_snapshot


def fnum(v, digits=4):
    try:
        return f'{float(v):.{digits}f}'
    except Exception:
        return ''


def material_label(material):
    name = material['name'] or ''
    try:
        pct = float(material['concentration_pct'] or 100)
    except Exception:
        pct = 100
    if abs(pct - 100.0) > 1e-9:
        return f'{name} [{pct:g}%]'
    return name


class MaterialDialog(QDialog):
    def __init__(self, db, material=None, parent=None):
        super().__init__(parent)
        self.db=db; self.material=material
        self.setWindowTitle('Material')
        form=QFormLayout(self)
        self.name=QLineEdit(); self.cas=QLineEdit(); self.type=QComboBox(); self.type.addItems(['raw','natural','dilution','base'])
        self.concentration=QDoubleSpinBox(); self.concentration.setRange(0,100); self.concentration.setDecimals(4); self.concentration.setValue(100)
        self.parent_combo=QComboBox(); self.parent_combo.addItem('(none)', None)
        for m in db.list_materials(): self.parent_combo.addItem(material_label(m), m['id'])
        self.solvent=QLineEdit(); self.density=QDoubleSpinBox(); self.density.setRange(0,10); self.density.setDecimals(5); self.density.setSpecialValueText('')
        self.supplier=SupplierCombo(db); self.cost=QDoubleSpinBox(); self.cost.setRange(0,1e9); self.cost.setDecimals(6)
        self.stock=QDoubleSpinBox(); self.stock.setRange(-1e9,1e9); self.stock.setDecimals(4)
        self.notes=QTextEdit(); self.notes.setMaximumHeight(80)
        for label,w in [('Name',self.name),('CAS',self.cas),('Type',self.type),('Concentration %',self.concentration),('Parent material',self.parent_combo),('Solvent',self.solvent),('Density g/mL',self.density),('Supplier',self.supplier),('Cost / g',self.cost),('Stock g',self.stock),('Notes',self.notes)]: form.addRow(label,w)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        if material:
            self.name.setText(material['name']); self.cas.setText(material['cas'] or ''); self.type.setCurrentText(material['material_type'])
            self.concentration.setValue(float(material['concentration_pct'] or 100));
            idx=self.parent_combo.findData(material['parent_material_id']); self.parent_combo.setCurrentIndex(max(0,idx))
            self.solvent.setText(material['solvent'] or ''); self.density.setValue(float(material['density'] or 0)); self.supplier.setText(material['supplier'] or '')
            self.cost.setValue(float(material['unit_cost_per_g'] or 0)); self.stock.setValue(float(material['stock_g'] or 0)); self.notes.setPlainText(material['notes'] or '')

    def values(self):
        # Legacy DB columns currency/location are kept only for backwards compatibility.
        # User-facing prices are unitless and are assumed to use one consistent currency.
        return (self.name.text().strip(), self.cas.text().strip(), self.type.currentText(), self.concentration.value(), self.parent_combo.currentData(), self.solvent.text().strip(), self.density.value() or None, self.supplier.text().strip(), self.cost.value(), '', self.stock.value(), '', self.notes.toPlainText().strip())


class NoteGroupDialog(QDialog):
    """Create a reusable scent group (name + color only)."""
    def __init__(self, parent=None, row=None):
        super().__init__(parent);self.setWindowTitle('Scent Group');self._color=(row['color_hex'] if row else '#7fbf7f') or '#7fbf7f'
        form=QFormLayout(self)
        self.name=QLineEdit((row['name'] if row else '') or '')
        self.color_button=QPushButton();self.color_button.clicked.connect(self.pick_color);self._update_color_button()
        form.addRow('Group name',self.name);form.addRow('Color',self.color_button)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(self._validate_accept);buttons.rejected.connect(self.reject);form.addRow(buttons)
    def _update_color_button(self):
        self.color_button.setText(self._color.upper());self.color_button.setStyleSheet(f'background:{self._color};')
    def pick_color(self):
        c=QColorDialog.getColor(QColor(self._color),self,'Choose scent group color')
        if c.isValid():self._color=c.name();self._update_color_button()
    def _validate_accept(self):
        if not self.name.text().strip():QMessageBox.warning(self,'Scent Group','Group name is required.');return
        self.accept()
    def values(self):return self.name.text().strip(),self._color


class MaterialDetailsDialog(QDialog):
    """Editable material card with IFRA, PubChem/CompTox and reusable note groups."""
    def __init__(self, db, material, parent=None):
        super().__init__(parent);self.db=db;self.material=material;self.material_id=int(material['id']);self._pubchem=None;self._comptox=None;self._ifra=None
        self.setWindowTitle(f"Material Details — {material['name']}");self.resize(860,760)
        root=QVBoxLayout(self);tabs=QTabWidget();root.addWidget(tabs,1)

        detail_rows=db.query('SELECT * FROM material_details WHERE material_id=?',(self.material_id,));detail=dict(detail_rows[0]) if detail_rows else {}

        basic=QWidget();form=QFormLayout(basic)
        self.name=QLineEdit(material['name'] or '');self.cas=QLineEdit(material['cas'] or '')
        self.pred=QLineEdit((material['predilutions'] if 'predilutions' in material.keys() else '') or f"{float(material['concentration_pct'] or 100):g}")
        self.pred.setPlaceholderText('example) 1, 10, 20')
        pred_palette=self.pred.palette();pred_palette.setColor(QPalette.PlaceholderText,QColor('#a5b4aa' if pred_palette.base().color().lightness()<128 else '#65736a'));self.pred.setPalette(pred_palette)
        self.supplier=SupplierCombo(db,self,material['supplier'] or '');self.supplier.setEditable(True);self.price=QDoubleSpinBox();self.price.setRange(0,1e12);self.price.setDecimals(6);self.price.setValue(float(material['purchase_price'] or 0))
        self.gram=QDoubleSpinBox();self.gram.setRange(0,1e12);self.gram.setDecimals(6);self.gram.setValue(float(material['stock_g'] or 0))
        self.price_per_g=QLineEdit();self.price_per_g.setReadOnly(True);self.price_per_g.setAlignment(Qt.AlignLeft)
        self.solvent=QLineEdit(material['solvent'] or '');self.density=QDoubleSpinBox();self.density.setRange(0,20);self.density.setDecimals(6);self.density.setSpecialValueText('');self.density.setValue(float(material['density'] or 0))
        self.density_hint=QLabel('');self.density_hint.setWordWrap(True);self.density.hide();self.density_hint.hide()
        self.note_position=QComboBox();self.note_position.addItem('Unknown','(none)')
        for position in POSITIONS:self.note_position.addItem(position,position)
        suggestion=suggested_positions(db).get(self.material_id)
        suggestion_label='Use Database Suggestion'
        if suggestion:
            import urllib.parse
            evidence=suggestion[1]
            if 'fraterworks.com' in evidence:source='Fraterworks'
            elif evidence.startswith('Estimated'):source='Estimated, low confidence'
            else:
                links=[line for line in evidence.splitlines() if line.startswith('http')]
                source=urllib.parse.urlparse(links[0]).netloc if links else 'Database'
            suggestion_label+=f' ({suggestion[0]} - source: {source})'
        self.note_position.addItem(suggestion_label,'')
        if suggestion:self.note_position.setToolTip(suggestion[1])
        saved_position=(detail.get('note_position') or '').strip()
        assigned=db.query('SELECT ng.id,ng.name,ng.color_hex,ng.position FROM material_note_groups mng JOIN note_groups ng ON ng.id=mng.note_group_id WHERE mng.material_id=? ORDER BY ng.sort_order,ng.name COLLATE NOCASE',(self.material_id,))
        if not saved_position and assigned:
            saved_position=(assigned[0]['position'] or '').strip()
        self.note_position.setCurrentIndex(max(0,self.note_position.findData(saved_position)))
        self.scent_group=QComboBox();self.scent_group.addItem('(none)',None)
        self._reload_scent_groups(select_id=(int(assigned[0]['id']) if assigned else None))
        scent_row=QWidget();scent_lay=QHBoxLayout(scent_row);scent_lay.setContentsMargins(0,0,0,0);scent_lay.addWidget(self.scent_group,1)
        add_scent=QPushButton('Add Scent Group');add_scent.clicked.connect(self.add_scent_group);scent_lay.addWidget(add_scent)
        self.notes=QTextEdit();self.notes.setMaximumHeight(72);self.notes.setPlainText(material['notes'] or '')
        self._odor_notes_original=detail.get('odor_notes') or ''
        pricing=QWidget();pricing_row=QHBoxLayout(pricing);pricing_row.setContentsMargins(0,0,0,0)
        for label,field in (('Price',self.price),('Gram',self.gram),('Price / gram',self.price_per_g)):
            pricing_row.addWidget(QLabel(label));pricing_row.addWidget(field,1)
        for label,w in [('Name',self.name),('CAS No.',self.cas),('Predilution %',self.pred),('Supplier',self.supplier),('',pricing),('Top / Mid / Base',self.note_position),('Scent Group',scent_row),('Notes',self.notes)]:form.addRow(label,w)

        from perfume_studio.services.material_descriptions import material_descriptions
        self.vendor_description=QTextBrowser()
        self.vendor_description.setOpenExternalLinks(True)
        self.vendor_description.document().setDefaultStyleSheet("a { color: #559cce; }")
        self.vendor_description.setMinimumHeight(120)
        self.vendor_description.setHtml(material_descriptions(db,self.cas.text()))
        self.cas.textChanged.connect(lambda value:self.vendor_description.setHtml(material_descriptions(db,value)))
        form.addRow('Vendor descriptions / sources',self.vendor_description)
        self.price.valueChanged.connect(self._recalc_price);self.gram.valueChanged.connect(self._recalc_price);self._recalc_price();tabs.addTab(basic,'Details')

        from perfume_studio.ui.usage_editor import UsageEditor
        self.usage_editor=UsageEditor(db,self.material_id,material['name'],self.cas.text(),self)
        tabs.addTab(self.usage_editor,'Usage')
        self.cas.textChanged.connect(self.usage_editor.load)

        ifra_tab=QWidget();iv=QVBoxLayout(ifra_tab);self.ifra_text=QTextEdit();self.ifra_text.setReadOnly(True);iv.addWidget(self.ifra_text,1)
        ib=QPushButton('Refresh from bundled IFRA 51');ib.clicked.connect(self.refresh_ifra);iv.addWidget(ib);tabs.addTab(ifra_tab,'IFRA')

        pub_tab=QWidget();pv=QVBoxLayout(pub_tab);self.pubchem_text=QTextEdit();self.pubchem_text.setReadOnly(True);pv.addWidget(self.pubchem_text,1)
        pb=QPushButton('Refresh PubChem + Density');pb.clicked.connect(self.refresh_pubchem);pv.addWidget(pb);tabs.addTab(pub_tab,'PubChem')

        comp_tab=QWidget();cv=QVBoxLayout(comp_tab);self.comptox_text=QTextEdit();self.comptox_text.setReadOnly(True);cv.addWidget(self.comptox_text,1)
        cb=QPushButton('Refresh CompTox Density');cb.clicked.connect(self.refresh_comptox);cv.addWidget(cb);tabs.addTab(comp_tab,'CompTox')

        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel);buttons.accepted.connect(self._save_and_accept);buttons.rejected.connect(self.reject);root.addWidget(buttons)
        self.refresh_ifra();self._show_cached_pubchem(detail);self._show_cached_comptox(detail)

    def _recalc_price(self):
        g=self.gram.value();self.price_per_g.setText(f'{self.price.value()/g:g}' if g>0 else '—')

    def refresh_ifra(self):
        self._ifra=ifra_details_for_cas(self.db,self.cas.text());self.ifra_text.setPlainText(self._ifra['summary'])

    def _reload_scent_groups(self, select_id=None):
        if not hasattr(self,'scent_group'):
            return
        current=select_id if select_id is not None else self.scent_group.currentData()
        self.scent_group.blockSignals(True)
        self.scent_group.clear();self.scent_group.addItem('(none)',None)
        for row in self.db.query('SELECT id,name,color_hex FROM note_groups ORDER BY sort_order,name COLLATE NOCASE'):
            self.scent_group.addItem(row['name'],int(row['id']))
            idx=self.scent_group.count()-1
            self.scent_group.setItemData(idx,QBrush(QColor(row['color_hex'] or '#d9d9d9')),Qt.BackgroundRole)
        idx=self.scent_group.findData(current)
        self.scent_group.setCurrentIndex(idx if idx>=0 else 0)
        self.scent_group.blockSignals(False)

    def add_scent_group(self):
        dlg=NoteGroupDialog(self)
        if dlg.exec()!=QDialog.Accepted:return
        name,color=dlg.values()
        try:
            gid=self.db.execute('INSERT INTO note_groups(name,position,color_hex) VALUES(?,?,?)',(name,'',color))
            self._reload_scent_groups(int(gid))
        except Exception as e:QMessageBox.warning(self,'Scent Group',str(e))

    def _show_cached_pubchem(self, detail):
        if not detail or not detail.get('pubchem_cid'):
            self.pubchem_text.setPlainText('No cached PubChem data. Click “Refresh PubChem + Density”.');return
        import json
        try:syn=json.loads(detail.get('pubchem_synonyms') or '[]')
        except Exception:syn=[]
        lines=[f"CID: {detail.get('pubchem_cid') or ''}",f"Title: {detail.get('pubchem_title') or ''}",f"IUPAC: {detail.get('pubchem_iupac_name') or ''}",f"Formula: {detail.get('molecular_formula') or ''}",f"Molecular weight: {detail.get('molecular_weight') or ''}",f"InChIKey: {detail.get('inchikey') or ''}",f"Canonical SMILES: {detail.get('canonical_smiles') or ''}",f"Isomeric SMILES: {detail.get('isomeric_smiles') or ''}",f"Fetched: {detail.get('pubchem_fetched_at') or ''}",'',detail.get('pubchem_description') or '']
        density=detail.get('pubchem_density');density_raw=detail.get('pubchem_density_raw') or ''
        if density:
            lines.extend(['',f'Preferred experimental density: {float(density):g} g/mL',density_raw]);self.density_hint.setText(f'PubChem experimental: {float(density):g} g/mL' + (f' — {density_raw}' if density_raw else ''))
        if syn:lines.extend(['','Synonyms:',', '.join(syn[:80])])
        self.pubchem_text.setPlainText('\n'.join(lines))

    def _show_cached_comptox(self, detail):
        if not detail or not detail.get('comptox_density'):
            self.comptox_text.setPlainText('No cached CompTox density. It is used automatically when PubChem has no usable experimental density.');return
        typ=detail.get('comptox_density_type') or ''
        lines=[f"DTXSID: {detail.get('comptox_dtxsid') or ''}",f"Density: {float(detail.get('comptox_density')):g} g/mL",f"Type: {typ}",f"Fetched: {detail.get('comptox_fetched_at') or ''}",'',detail.get('comptox_density_raw') or '']
        self.comptox_text.setPlainText('\n'.join(lines))
        if not self.density_hint.text().strip():self.density_hint.setText(f'CompTox {typ}: {float(detail.get("comptox_density")):g} g/mL')

    def refresh_comptox(self, quiet=False):
        if not self.cas.text().strip():
            if not quiet:QMessageBox.information(self,'CompTox','Enter or enrich a CAS number first.')
            return None
        try:
            self._comptox=fetch_comptox_density_by_cas(self.cas.text(),self._pubchem)
            typ=self._comptox.get('density_type') or 'unknown';val=self._comptox.get('density_g_ml')
            if val and self.density.value()<=0:self.density.setValue(float(val))
            self.comptox_text.setPlainText(f"DTXSID: {self._comptox.get('dtxsid','')}\nDensity: {float(val):g} g/mL\nType: {typ}\nFetched: {self._comptox.get('fetched_at','')}\n\n{self._comptox.get('raw','')}")
            self.density_hint.setText(f'CompTox {typ}: {float(val):g} g/mL')
            return self._comptox
        except Exception as e:
            if not quiet:QMessageBox.warning(self,'CompTox lookup failed',str(e))
            return None

    def refresh_pubchem(self):
        if not self.cas.text().strip():QMessageBox.information(self,'PubChem','Enter or enrich a CAS number first.');return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._pubchem=fetch_pubchem_by_cas(self.cas.text())
            d={'pubchem_cid':self._pubchem['cid'],'pubchem_title':self._pubchem['title'],'pubchem_iupac_name':self._pubchem['iupac_name'],'molecular_formula':self._pubchem['molecular_formula'],'molecular_weight':self._pubchem['molecular_weight'],'inchikey':self._pubchem['inchikey'],'canonical_smiles':self._pubchem['canonical_smiles'],'isomeric_smiles':self._pubchem['isomeric_smiles'],'pubchem_fetched_at':self._pubchem['fetched_at'],'pubchem_description':self._pubchem['description'],'pubchem_synonyms':__import__('json').dumps(self._pubchem['synonyms'],ensure_ascii=False),'pubchem_density':self._pubchem.get('preferred_density_g_ml'),'pubchem_density_raw':self._pubchem.get('preferred_density_raw','')}
            preferred=self._pubchem.get('preferred_density_g_ml')
            if preferred and self.density.value()<=0:self.density.setValue(float(preferred))
            self._show_cached_pubchem(d)
            if not preferred:
                self.refresh_comptox(quiet=True)
                if self._pubchem.get('density_candidates') and self._comptox is None:
                    vals=', '.join(f"{x['g_ml']:g}" for x in self._pubchem['density_candidates'][:6]);self.density_hint.setText('PubChem density annotations conflict ('+vals+' g/mL), and CompTox did not provide a fallback. Enter density manually.')
        except Exception as e:
            # A PubChem miss should not prevent the EPA CompTox fallback from being useful.
            fallback=self.refresh_comptox(quiet=True)
            if fallback is None:QMessageBox.warning(self,'Reference lookup failed',str(e))
        finally:QApplication.restoreOverrideCursor()

    @staticmethod
    def _pred_values(text):
        vals=[]
        for token in re.split(r'[,;/]+',text or ''):
            token=token.strip().replace('%','')
            if not token:continue
            v=float(token.replace(',','.'))
            if not (0<v<=100):raise ValueError('Predilution values must be >0 and <=100.')
            if not any(abs(v-x)<1e-9 for x in vals):vals.append(v)
        return vals or [100.0]

    def _save_group_assignment(self):
        gid=self.scent_group.currentData() if hasattr(self,'scent_group') else None
        with self.db.connect() as conn:
            conn.execute('DELETE FROM material_note_groups WHERE material_id=?',(self.material_id,))
            if gid is not None:
                conn.execute('INSERT INTO material_note_groups(material_id,note_group_id) VALUES(?,?)',(self.material_id,int(gid)))
        return (self.note_position.currentData() if hasattr(self,'note_position') else '') or ''

    def _save_and_accept(self):
        try:
            name=self.name.text().strip()
            if not name:raise ValueError('Name is required.')
            usage_values=self.usage_editor.pending()
            preds=self._pred_values(self.pred.text());pred_text=', '.join(f'{v:g}' for v in preds);price=self.price.value();gram=self.gram.value();unit=price/gram if gram>0 else 0
            mtype=self.material['material_type'] or 'raw'
            self.db.execute("""UPDATE materials SET name=?,cas=?,material_type=?,concentration_pct=?,predilutions=?,solvent=?,density=?,supplier=?,purchase_price=?,unit_cost_per_g=?,stock_g=?,notes=? WHERE id=?""",
                            (name,self.cas.text().strip(),mtype,preds[0],pred_text,self.solvent.text().strip(),self.density.value() or None,self.supplier.text().strip(),price if price>0 else None,unit,gram,self.notes.toPlainText().strip(),self.material_id))
            position=self._save_group_assignment();self.refresh_ifra();save_reference_snapshot(self.db,self.material_id,self._ifra,self._pubchem,position,self._odor_notes_original,self._comptox)
            self.usage_editor.save(usage_values)
            self.accept()
        except Exception as e:QMessageBox.critical(self,'Save failed',str(e))


class NoWheelComboBox(QComboBox):
    """Editable combo that ignores the mouse wheel.

    Formulator stock choices can have a verbose popup label (for example ``10% Vanillin``) while
    the closed editor intentionally shows only the clean material name (``Vanillin``).  The clean
    label is applied to the line edit by FormulatorTab without changing the selected item/data.
    """
    def wheelEvent(self, event):
        event.ignore()


class CompactDoubleSpinBox(QDoubleSpinBox):
    """Double spin box that keeps precision available but hides meaningless trailing zeroes."""
    def textFromValue(self, value):
        decimals = max(0, int(self.decimals()))
        text = f"{float(value):.{decimals}f}".rstrip('0').rstrip('.')
        return text or '0'


class CurrentRowTintDelegate(QStyledItemDelegate):
    """Paint a very light tint over the current row without changing cell selection semantics."""
    def __init__(self, view):
        super().__init__(view); self.view=view

    def paint(self, painter, option, index):
        if self.view.state()==QAbstractItemView.EditingState and index==self.view.currentIndex():
            clean=QStyleOptionViewItem(option);self.initStyleOption(clean,index);clean.text=''
            self.view.style().drawControl(QStyle.CE_ItemViewItem,clean,painter,self.view)
        else:super().paint(painter, option, index)
        if index.row() == self.view.currentRow():
            painter.save()
            painter.fillRect(option.rect, QColor(80, 140, 210, 22))
            painter.restore()


class SupplierDelegate(CurrentRowTintDelegate):
    def __init__(self,view,db):
        super().__init__(view)
        self.db=db

    def createEditor(self,parent,option,index):
        return SupplierCombo(self.db,parent,index.data() or '')

    def setEditorData(self,editor,index):
        editor.setText(index.data() or '')

    def setModelData(self,editor,model,index):
        model.setData(index,editor.currentText(),Qt.EditRole)


class SpreadsheetTable(QTableWidget):
    """Small Excel-like layer for copy/paste/cut/delete/Ctrl+S.

    Delete/Backspace works from selected indexes (including cells that use a cellWidget), rather
    than only selected QTableWidgetItems. A tab can provide clear_callback for custom behavior.
    """
    def __init__(self, *args, paste_callback=None, save_callback=None, clear_callback=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.paste_callback=paste_callback; self.save_callback=save_callback; self.clear_callback=clear_callback
        self.setItemDelegate(CurrentRowTintDelegate(self))
        self.currentCellChanged.connect(lambda *_: self.viewport().update())

    def keyPressEvent(self,event):
        if event.matches(QKeySequence.Paste):
            if self.paste_callback:self.paste_callback(QApplication.clipboard().text())
            return
        if event.matches(QKeySequence.Copy):self.copy_selection();return
        if event.matches(QKeySequence.Cut):self.copy_selection();self.clear_selection_cells();return
        if event.matches(QKeySequence.Save):
            if self.save_callback:self.save_callback()
            return
        if event.key() in (Qt.Key_Delete,Qt.Key_Backspace):
            self.clear_selection_cells();return
        super().keyPressEvent(event)

    def copy_selection(self):
        ranges=self.selectedRanges()
        if not ranges:return
        rg=ranges[0];lines=[]
        for r in range(rg.topRow(),rg.bottomRow()+1):
            vals=[]
            for c in range(rg.leftColumn(),rg.rightColumn()+1):
                if self.isColumnHidden(c):continue
                widget=self.cellWidget(r,c)
                if isinstance(widget,QComboBox):vals.append(widget.currentText())
                else:
                    item=self.item(r,c);vals.append(item.text() if item else '')
            lines.append('\t'.join(vals))
        QApplication.clipboard().setText('\n'.join(lines))

    def clear_selection_cells(self):
        indexes=list(self.selectedIndexes())
        if self.clear_callback:
            self.clear_callback(indexes);return
        old=self.blockSignals(True)
        try:
            for idx in indexes:
                item=self.item(idx.row(),idx.column())
                if item is not None and item.flags() & Qt.ItemIsEditable:
                    item.setText('')
        finally:self.blockSignals(old)


class FormulaItemDelegate(CurrentRowTintDelegate):
    def eventFilter(self,editor,event):
        table=self.parent()
        if event.type()==QEvent.Wheel:
            owner=table.parent()
            if isinstance(owner,FormulatorTab):owner.route_wheel(event);return True
        if event.type()==QEvent.KeyPress and event.key() in (Qt.Key_Return,Qt.Key_Enter) and table.currentRow()==table.rowCount()-1:
            self.commitData.emit(editor)
            self.closeEditor.emit(editor,QStyledItemDelegate.NoHint)
            QTimer.singleShot(0,table.append_from_enter)
            return True
        return super().eventFilter(editor,event)


class FormulaTable(SpreadsheetTable):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.append_row_callback=None
        self.setItemDelegate(FormulaItemDelegate(self))

    def append_from_enter(self):
        if self.append_row_callback:self.append_row_callback()

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter) and self.currentRow()==self.rowCount()-1:
            self.append_from_enter();return
        super().keyPressEvent(event)


from perfume_studio.ui.cas_resolver import EnrichResolutionDialog


class InventoryTab(QWidget):
    COL_ID = 0
    COL_GROUP = 1
    COL_POSITION = COL_GROUP
    COL_NAME = 2
    COL_PRED = 3
    COL_PRICE = 4
    COL_GRAM = 5
    COL_UNIT = 6
    COL_NOTES = 7
    COL_CAS = 8
    COL_SUPPLIER = 9
    COL_TYPE = 10
    COL_SOLVENT = 11
    COL_LADANON = 12

    HEADERS = ['ID', 'Group', 'Name', 'Predilution %', 'Price', 'Gram', 'Price / gram', 'Notes', 'CAS No.', 'Supplier', 'Type', 'Solvent', 'Ladanon']

    def __init__(self, db, changed_callback=None):
        super().__init__()
        self.db = db
        self.changed_callback = changed_callback
        self._loading = False
        self._updating = False
        self._dirty = False
        self._cas_reference_cache={}
        from perfume_studio.services.ladanon_data import LadanonIndex
        self._ladanon_index=LadanonIndex(db)

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search inventory…')
        self.search.textChanged.connect(self.apply_filter)
        top.addWidget(self.search, 1)

        actions = [
            ('Paste List', self.paste_button),
            ('Enrich CAS', self.resolve_enrich_error),
            ('+ Row', self.add_blank_row),
            ('Delete Row(s)', self.delete_rows),
        ]
        for text, fn in actions:
            b = QPushButton(text)
            b.clicked.connect(fn)
            top.addWidget(b)
        lay.addLayout(top)

        self.help = QLabel(
            'Paste one material per line or paste a table from Excel. '
            'Examples: “Evernyl 10%”, “Ambroxan (20% DPG)”. '
            'CAS is resolved automatically, offline, from the bundled fragrance identity database + official IFRA 51 data when a Name is entered. '
            'Enrich CAS suggests reference matches for missing CAS values. Run it again on an existing CAS to choose a replacement manually. '
            'Price / gram is calculated automatically and every edit auto-saves. Click a cell and type, or use Ctrl+V, Ctrl+C and Delete.'
        )
        self.help.setWordWrap(True)
        lay.addWidget(self.help)

        self.table = SpreadsheetTable(0, len(self.HEADERS), paste_callback=self.paste_text, save_callback=lambda:self.save_all(silent=True))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setColumnHidden(self.COL_GROUP, True)
        self.table.setColumnHidden(self.COL_ID, True)
        self.table.setColumnHidden(self.COL_TYPE, True)
        self.table.setColumnHidden(self.COL_SOLVENT, True)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setEditTriggers(
            QAbstractItemView.AnyKeyPressed |
            QAbstractItemView.DoubleClicked |
            QAbstractItemView.EditKeyPressed |
            QAbstractItemView.SelectedClicked
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(25)
        header = self.table.horizontalHeader()
        # Excel-like manual column resizing. Stretch/ResizeToContents modes prevent
        # the user from freely dragging the section boundaries.
        for c in range(len(self.HEADERS)):
            header.setSectionResizeMode(c, QHeaderView.Interactive)
        header.setStretchLastSection(False)
        self.table.setColumnWidth(self.COL_POSITION, 150)
        self.table.setColumnWidth(self.COL_NAME, 280)
        self.table.setColumnWidth(self.COL_PRED, 110)
        self.table.setColumnWidth(self.COL_PRICE, 100)
        self.table.setColumnWidth(self.COL_GRAM, 100)
        self.table.setColumnWidth(self.COL_UNIT, 110)
        self.table.setColumnWidth(self.COL_NOTES, 260)
        self.table.setColumnWidth(self.COL_CAS, 150)
        self.table.setColumnWidth(self.COL_LADANON, 145)
        header.moveSection(header.visualIndex(self.COL_LADANON),header.visualIndex(self.COL_CAS)+1)
        self.table.setColumnWidth(self.COL_SUPPLIER, 190)
        self.table.setItemDelegateForColumn(self.COL_SUPPLIER,SupplierDelegate(self.table,self.db))
        self.table.itemChanged.connect(self.on_item_changed)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)
        lay.addWidget(self.table)

        bottom = QHBoxLayout()
        self.status = QLabel()
        bottom.addWidget(self.status)
        bottom.addStretch()
        lay.addLayout(bottom)
        self.autosave_timer=QTimer(self);self.autosave_timer.setSingleShot(True);self.autosave_timer.setInterval(550);self.autosave_timer.timeout.connect(lambda:self.save_all(silent=True))
        # Notify Formulator only after the save stack has unwound. Refreshing its material
        # combos synchronously from an Inventory itemChanged/autosave callback can invalidate
        # editors/widgets that Qt is still processing.
        self.notify_timer=QTimer(self);self.notify_timer.setSingleShot(True);self.notify_timer.setInterval(80);self.notify_timer.timeout.connect(self._notify_materials_changed)
        self.refresh()

    @staticmethod
    def _float_text(value):
        if value is None:
            return ''
        try:
            v = float(value)
            if abs(v) < 1e-15:
                return ''
            return f'{v:g}'
        except Exception:
            return str(value)

    @staticmethod
    def _parse_predilutions(value):
        """Return unique 0-100 concentration options in the user's entered order."""
        if isinstance(value, (list, tuple)):
            raw_parts = list(value)
        else:
            text = '' if value is None else str(value).strip()
            if not text:
                return [100.0]
            raw_parts = re.split(r'[,;/]+', text)
        out=[]
        for raw in raw_parts:
            token=str(raw).strip().replace('%','')
            if not token:
                continue
            token=token.replace(',','.')
            try:v=float(token)
            except Exception:raise ValueError(f'Invalid predilution: {raw}')
            if not (0 < v <= 100):
                raise ValueError('Predilution values must be > 0 and <= 100')
            if not any(abs(v-x)<1e-9 for x in out):out.append(v)
        return out or [100.0]

    @classmethod
    def _pred_text(cls, value):
        try:
            vals=cls._parse_predilutions(value)
            if len(vals)==1 and abs(vals[0]-100.0)<1e-9:
                return ''
            return ', '.join(f'{v:g}' for v in vals)
        except Exception:
            return '' if value is None else str(value)

    @staticmethod
    def _cas_tokens(value):
        return set(re.findall(r'\b\d{2,7}-\d{2}-\d\b', str(value or '')))

    @staticmethod
    def _parse_number(text, default=0.0):
        s = (text or '').strip()
        if not s:
            return default
        s = re.sub(r'[^0-9,\.\-+Ee]', '', s)
        if ',' in s and '.' in s:
            s = s.replace(',', '')
        elif ',' in s and '.' not in s:
            s = s.replace(',', '.')
        try:
            return float(s)
        except Exception:
            raise ValueError(f'Not a number: {text}')

    def _set_item(self, row, col, value='', editable=True, tooltip=''):
        item = QTableWidgetItem('' if value is None else str(value))
        if not editable:
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        if tooltip:
            item.setToolTip(tooltip)
        self.table.setItem(row, col, item)
        return item

    def append_row(self, *, material_id=None, position='', position_color='', position_tip='', name='', pred=100, price=None, gram=None, unit=None,
                   notes='', cas='', supplier='', material_type='raw', solvent='', at_row=None):
        r = self.table.rowCount() if at_row is None else max(0, min(int(at_row), self.table.rowCount()))
        self.table.insertRow(r)
        self._set_item(r, self.COL_ID, '' if material_id is None else material_id, editable=False)
        pos_item=self._set_item(r, self.COL_POSITION, position, editable=False, tooltip=position_tip)
        if position_color:
            pos_item.setBackground(QBrush(QColor(position_color)))
        name_item=self._set_item(r, self.COL_NAME, name)
        name_item.setIcon(pyramid(next((label for label in reversed(sorted(POSITIONS,key=len)) if position.startswith(label)),None)))
        name_item.setToolTip(position_tip or "Unknown position")
        self._set_item(r, self.COL_PRED, self._pred_text(pred if pred is not None else 100))
        self._set_item(r, self.COL_PRICE, self._float_text(price))
        self._set_item(r, self.COL_GRAM, self._float_text(gram))
        self._set_item(r, self.COL_UNIT, self._float_text(unit), editable=False)
        self._set_item(r, self.COL_NOTES, notes or '')
        self._set_item(r, self.COL_CAS, cas)
        self._set_item(r, self.COL_SUPPLIER, supplier)
        self._set_item(r, self.COL_TYPE, material_type or 'raw', editable=False)
        self._set_item(r, self.COL_SOLVENT, solvent or '', editable=False)
        self.recalculate_row(r)
        self._style_cas(r)
        return r

    def _style_cas(self,row):
        cas_item=self.table.item(row,self.COL_CAS);name_item=self.table.item(row,self.COL_NAME)
        if cas_item is None:return
        value=cas_item.text().strip();unknown=False
        if value:
            if value not in self._cas_reference_cache:
                try:self._cas_reference_cache[value]=manual_cas_assignment(self.db,value,name_item.text() if name_item else '')
                except ValueError:self._cas_reference_cache[value]=None
            candidate=self._cas_reference_cache[value]
            unknown=bool(candidate and not candidate['known'])
            if candidate and candidate['cas']!=value:
                old=self.table.blockSignals(True);cas_item.setText(candidate['cas']);self.table.blockSignals(old)
            if unknown:cas_item.setToolTip('Unknown CAS ? retained for matching and IFRA lookup.')
        old=self.table.blockSignals(True)
        try:
            for item in [cas_item,name_item]:
                if item:
                    font=item.font();font.setItalic(unknown);item.setFont(font)
        finally:self.table.blockSignals(old)
        self._update_ladanon_row(row)

    def refresh(self):
        from perfume_studio.services.ladanon_data import LadanonIndex
        self._ladanon_index=LadanonIndex(self.db)
        self._loading = True
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            group_map={}
            for row in self.db.query("""SELECT mng.material_id,ng.name,ng.position,ng.color_hex
                                        FROM material_note_groups mng JOIN note_groups ng ON ng.id=mng.note_group_id
                                        ORDER BY ng.sort_order,ng.name COLLATE NOCASE"""):
                group_map.setdefault(int(row['material_id']),[]).append(dict(row))
            detail_pos=effective_positions(self.db)
            for m in self.db.list_materials():
                if m['accord_formula_id'] is not None:continue
                price = m['purchase_price']
                if price is None and float(m['unit_cost_per_g'] or 0) and float(m['stock_g'] or 0):
                    price = float(m['unit_cost_per_g']) * float(m['stock_g'])
                groups=group_map.get(int(m['id']),[])
                group=groups[0] if groups else None
                raw_position=(detail_pos.get(int(m['id']),'') or '').strip()
                position='' if raw_position=='(none)' else raw_position
                # Backward-compatible fallback for groups created in v0.9.8 where the
                # position lived on the group instead of the material detail.
                if not raw_position and group:
                    position=(group.get('position') or '').strip()
                group_name=(group.get('name') or '').strip() if group else ''
                compact=' · '.join(x for x in (position,group_name) if x)
                color=(group.get('color_hex') if group else '') or ''
                tip='\n'.join(x for x in (f'Position: {position}' if position else '',f'Scent group: {group_name}' if group_name else '') if x)
                self.append_row(
                    material_id=m['id'], position=compact,position_color=color,position_tip=tip,
                    name=m['name'], pred=(m['predilutions'] if 'predilutions' in m.keys() and m['predilutions'] else m['concentration_pct']), price=price,
                    gram=m['stock_g'], unit=m['unit_cost_per_g'], notes=m['notes'] or '', cas=m['cas'] or '',
                    supplier=m['supplier'] or '', material_type=m['material_type'], solvent=m['solvent'] or ''
                )
        finally:
            self.table.blockSignals(False)
            self._loading = False
            self._dirty = False
        self.apply_filter()
        self.update_status()

    def _update_ladanon_row(self,row):
        if row<0 or row>=self.table.rowCount():return
        cas=self.table.item(row,self.COL_CAS);name=self.table.item(row,self.COL_NAME);mid=self.table.item(row,self.COL_ID)
        material_id=int(mid.text()) if mid and mid.text().isdigit() else None
        state=self._ladanon_index.status(cas.text() if cas else '',name.text() if name else '',material_id)
        old=self.table.blockSignals(True)
        try:
            self.table.removeCellWidget(row,self.COL_LADANON)
            item=self._set_item(row,self.COL_LADANON,'',editable=False)
            if state['state']=='complete':
                item.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton));item.setText('Imported');item.setTextAlignment(Qt.AlignCenter);item.setForeground(QColor('#59b586'))
                claims=state['claims'];tip='Detailed Ladanon usage data imported.\n'
                tip+='\n'.join(dict.fromkeys(str(c.get('source',''))+' ['+str(c.get('application_scope',''))+']' for c in claims))
                tip+='\n'+('Middle 50% available.' if any(c.get('q1_pct') is not None and c.get('q3_pct') is not None for c in claims) else 'Middle 50% not provided.')
                item.setToolTip(tip+'\nRight-click to enrich again.')
            else:
                button=QPushButton('Enrich Ladanon' if state['state']=='known' else 'Add Ladanon link')
                button.setToolTip('Load, capture and import the page inside this app.' if state['state']=='known' else 'Paste a Ladanon material link; no matching detailed page is imported.')
                index=QPersistentModelIndex(self.table.model().index(row,self.COL_LADANON))
                button.clicked.connect(lambda checked=False,index=index:self.enrich_ladanon(index.row()) if index.isValid() else None)
                self.table.setCellWidget(row,self.COL_LADANON,button)
        finally:self.table.blockSignals(old)

    def enrich_ladanon(self,row):
        if row<0 or row>=self.table.rowCount():return
        if not self.save_all(silent=True):
            QMessageBox.information(self,'Ladanon','Finish editing the current inventory cell, then try again.');return
        mid=self.table.item(row,self.COL_ID);name=self.table.item(row,self.COL_NAME);cas=self.table.item(row,self.COL_CAS)
        if not mid or not mid.text().isdigit() or not name or not name.text().strip():return
        from perfume_studio.services.ingredient_catalogue import cas_numbers
        from perfume_studio.services.ladanon_data import material_url,LadanonIndex
        state=self._ladanon_index.status(cas.text(),name.text(),int(mid.text()))
        links=state['links'];known=False
        if len(links)==1:url=links[0][0];known=True
        elif links:
            choices=[f'{label} - {url}' for url,label in links]+['Paste a different Ladanon link...']
            choice,ok=QInputDialog.getItem(self,'Ladanon material','Choose the material page:',choices,0,False)
            if not ok:return
            index=choices.index(choice)
            if index<len(links):url=links[index][0];known=True
            else:links=[]
        if not links:
            url,ok=QInputDialog.getText(self,'Ladanon material','Paste the HTTPS Ladanon material link:')
            if not ok or not url.strip():return
        try:url=material_url(url)
        except ValueError as error:QMessageBox.warning(self,'Ladanon',str(error));return
        try:
            from perfume_studio.ui.ladanon_import import LadanonImportDialog
            dlg=LadanonImportDialog(self.db,int(mid.text()),name.text(),cas_numbers(cas.text()),url,self,known_link=known)
            result=dlg.exec();dlg.deleteLater()
            if result==QDialog.Accepted:
                self._ladanon_index=LadanonIndex(self.db)
                for index in range(self.table.rowCount()):self._update_ladanon_row(index)
                self.notify_timer.start();self.update_status('Ladanon usage imported; temporary page deleted.')
        except Exception as error:QMessageBox.warning(self,'Ladanon import',str(error))

    def _notify_materials_changed(self):
        if not self.changed_callback:
            return
        try:
            self.changed_callback()
        except Exception:
            logging.exception('Inventory post-save material refresh failed')
            self.update_status('material refresh deferred after an error; see PerfumeStudio.log')

    def update_status(self, extra=''):
        visible = 0
        total = 0
        for r in range(self.table.rowCount()):
            item = self.table.item(r, self.COL_NAME)
            has_name = bool(item and item.text().strip())
            if has_name:
                total += 1
                if not self.table.isRowHidden(r):
                    visible += 1
        loaded = self.db.query('SELECT COUNT(*) n FROM ifra_standards')[0]['n']
        aliases = self.db.query("SELECT COUNT(*) n FROM material_aliases WHERE source LIKE 'Bundled:%'")[0]['n']
        dirty = ' • saving…' if self._dirty else ' • saved'
        tail = f' • {extra}' if extra else ''
        self.status.setText(f'{visible}/{total} materials shown • offline identity aliases {aliases} • IFRA 51 standards {loaded}{dirty}{tail}')

    def apply_filter(self):
        q = normalize_material_name(self.search.text())
        for r in range(self.table.rowCount()):
            values = []
            for c in (self.COL_POSITION, self.COL_NAME, self.COL_NOTES, self.COL_CAS, self.COL_SUPPLIER):
                item = self.table.item(r, c)
                values.append(item.text() if item else '')
            hay = normalize_material_name(' '.join(values))
            self.table.setRowHidden(r, bool(q and q not in hay))
        self.update_status()

    def add_blank_row(self):
        current = self.table.currentRow()
        insert_at = current + 1 if current >= 0 else self.table.rowCount()
        r = self.append_row(pred=100, at_row=insert_at)
        self.table.setCurrentCell(r, self.COL_NAME)
        self._dirty = True
        self.schedule_autosave();self.update_status()

    def paste_button(self):
        self.paste_text(QApplication.clipboard().text())

    @staticmethod
    def _header_key(text):
        raw = (text or '').strip().lower().replace(' ', '')
        aliases = {
            'name': 'name', 'material': 'name', 'ingredient': 'name', 'materialname': 'name',
            'predilution': 'pred', 'predilution%': 'pred', 'concentration': 'pred', 'concentration%': 'pred', 'conc': 'pred', 'conc%': 'pred',
            'price': 'price', 'cost': 'price', 'purchaseprice': 'price',
            'gram': 'gram', 'grams': 'gram', 'g': 'gram', 'weight': 'gram', 'weightg': 'gram',
            'price/gram': 'unit', 'pricepergram': 'unit', 'cost/g': 'unit', 'costperg': 'unit',
            'cas': 'cas', 'casno': 'cas', 'casnumber': 'cas', 'casno.': 'cas',
            'supplier': 'supplier', 'vendor': 'supplier',
            'notes': 'notes', 'note': 'notes', 'description': 'notes',
        }
        return aliases.get(raw)

    def _first_paste_row(self):
        current = self.table.currentRow()
        if current >= 0:
            name = self.table.item(current, self.COL_NAME)
            if not name or not name.text().strip():
                return current
        return self.table.rowCount()

    def paste_text(self, text):
        text = (text or '').replace('\r\n', '\n').replace('\r', '\n').strip('\n')
        if not text.strip():
            return
        rows = [line.split('\t') for line in text.split('\n') if line.strip()]
        if not rows:
            return

        self.table.blockSignals(True)
        self._loading = True
        added_rows = []
        try:
            if max(len(x) for x in rows) == 1:
                target = self._first_paste_row()
                for cells in rows:
                    parsed = parse_inventory_line(cells[0])
                    if not parsed.name:
                        continue
                    while target >= self.table.rowCount():
                        self.append_row(pred=100)
                    self.table.item(target, self.COL_NAME).setText(parsed.name)
                    self.table.item(target, self.COL_PRED).setText(self._pred_text(parsed.predilution_pct))
                    if parsed.cas:
                        self.table.item(target, self.COL_CAS).setText(parsed.cas)
                    self.table.item(target, self.COL_SOLVENT).setText(parsed.solvent)
                    if parsed.predilution_pct < 99.999:
                        self.table.item(target, self.COL_TYPE).setText('dilution')
                    self.recalculate_row(target)
                    added_rows.append(target)
                    target += 1
            else:
                keys = [self._header_key(x) for x in rows[0]]
                recognized = sum(k is not None for k in keys)
                has_header = recognized >= 2
                data_rows = rows[1:] if has_header else rows
                target = self._first_paste_row()
                start_col = self.table.currentColumn()
                if start_col < self.COL_NAME or start_col > self.COL_SUPPLIER:
                    start_col = self.COL_NAME
                for cells in data_rows:
                    while target >= self.table.rowCount():
                        self.append_row(pred=100)
                    if has_header:
                        for i, value in enumerate(cells):
                            key = keys[i] if i < len(keys) else None
                            col = {'name': self.COL_NAME, 'pred': self.COL_PRED, 'price': self.COL_PRICE,
                                   'gram': self.COL_GRAM, 'unit': self.COL_UNIT, 'notes': self.COL_NOTES, 'cas': self.COL_CAS,
                                   'supplier': self.COL_SUPPLIER}.get(key)
                            if col is None or col == self.COL_UNIT:
                                continue
                            self.table.item(target, col).setText(value.strip())
                    else:
                        # If the user copied rows from this spreadsheet (or prepared the
                        # same seven visible columns in Excel) there is no header, but the
                        # read-only Price/gram column still occupies a clipboard field.
                        # Consume that field so CAS/Supplier do not shift left.
                        visible_cols = [
                            self.COL_NAME, self.COL_PRED, self.COL_PRICE, self.COL_GRAM,
                            self.COL_UNIT, self.COL_NOTES, self.COL_CAS, self.COL_SUPPLIER,
                        ]
                        if start_col == self.COL_NAME and len(cells) >= 6:
                            for i, value in enumerate(cells[:len(visible_cols)]):
                                col = visible_cols[i]
                                if col == self.COL_UNIT:
                                    continue
                                self.table.item(target, col).setText(value.strip())
                        else:
                            col = start_col
                            for value in cells:
                                while col in (self.COL_POSITION, self.COL_UNIT, self.COL_TYPE, self.COL_SOLVENT):
                                    col += 1
                                if col > self.COL_SUPPLIER:
                                    break
                                self.table.item(target, col).setText(value.strip())
                                col += 1
                    name_item = self.table.item(target, self.COL_NAME)
                    parsed = parse_inventory_line(name_item.text() if name_item else '')
                    if parsed.name:
                        name_item.setText(parsed.name)
                    pred_item = self.table.item(target, self.COL_PRED)
                    if parsed.predilution_pct != 100 and (not pred_item.text().strip() or pred_item.text().strip() == '100'):
                        pred_item.setText(self._float_text(parsed.predilution_pct))
                    if parsed.cas and not self.table.item(target, self.COL_CAS).text().strip():
                        self.table.item(target, self.COL_CAS).setText(parsed.cas)
                    if parsed.solvent:
                        self.table.item(target, self.COL_SOLVENT).setText(parsed.solvent)
                    try:
                        if self._parse_predilutions(pred_item.text())[0] < 99.999 or len(self._parse_predilutions(pred_item.text())) > 1:
                            self.table.item(target, self.COL_TYPE).setText('dilution')
                    except Exception:
                        pass
                    self.recalculate_row(target)
                    added_rows.append(target)
                    target += 1
        finally:
            self._loading = False
            self.table.blockSignals(False)

        self._dirty = True
        enriched = self.enrich_rows(added_rows, quiet=True)
        merged = self._merge_duplicate_cas_rows()
        self.schedule_autosave()
        self.apply_filter()
        self.update_status(f'pasted {len(added_rows)} rows; enriched {enriched} CAS; skipped {merged} duplicate CAS row(s)')

    def recalculate_row(self, row):
        if row < 0 or row >= self.table.rowCount():
            return
        try:
            price_item = self.table.item(row, self.COL_PRICE)
            gram_item = self.table.item(row, self.COL_GRAM)
            unit_item = self.table.item(row, self.COL_UNIT)
            if not price_item or not gram_item or not unit_item:
                return
            price = self._parse_number(price_item.text(), 0)
            gram = self._parse_number(gram_item.text(), 0)
            unit = price / gram if gram > 0 else 0
            old = self.table.blockSignals(True)
            try:
                unit_item.setText(self._float_text(unit))
            finally:
                self.table.blockSignals(old)
        except Exception:
            old = self.table.blockSignals(True)
            try:
                if self.table.item(row, self.COL_UNIT):
                    self.table.item(row, self.COL_UNIT).setText('')
            finally:
                self.table.blockSignals(old)

    def on_item_changed(self, item):
        if self._loading or self._updating:
            return
        try:
            self._dirty = True
            row, col = item.row(), item.column()
            if row < 0 or row >= self.table.rowCount():
                return
            if col == self.COL_NAME:
                cas_item = self.table.item(row, self.COL_CAS)
                if cas_item and cas_item.data(Qt.UserRole) in ('auto-ifra', 'auto-inventory', 'auto-resolved', 'auto-alias', 'auto-local', 'auto-reference'):
                    self._updating = True
                    try:
                        cas_item.setText(''); cas_item.setToolTip(''); cas_item.setData(Qt.UserRole, None)
                    finally:
                        self._updating = False
                parsed = parse_inventory_line(item.text())
                if parsed.name and (parsed.name != item.text() or parsed.predilution_pct != 100):
                    self._updating = True
                    try:
                        item.setText(parsed.name)
                        if parsed.predilution_pct != 100:
                            self.table.item(row, self.COL_PRED).setText(self._pred_text(parsed.predilution_pct))
                            self.table.item(row, self.COL_TYPE).setText('dilution')
                        if parsed.cas and not self.table.item(row, self.COL_CAS).text().strip():
                            self.table.item(row, self.COL_CAS).setText(parsed.cas)
                            self.table.item(row, self.COL_CAS).setData(Qt.UserRole, None)
                        if parsed.solvent:
                            self.table.item(row, self.COL_SOLVENT).setText(parsed.solvent)
                    finally:
                        self._updating = False
                self.enrich_rows([row], quiet=True)
            elif col == self.COL_CAS:
                if item.data(Qt.UserRole) is not None:
                    self._updating = True
                    try:item.setData(Qt.UserRole, None)
                    finally:self._updating = False
            if col in (self.COL_CAS,self.COL_NAME):self._style_cas(row)
            if col in (self.COL_PRICE, self.COL_GRAM):
                self.recalculate_row(row)
            self.schedule_autosave()
            self.apply_filter()
        except Exception:
            # A bad pasted/intermediate value should never take the Qt event loop down.
            logging.exception('Inventory item update failed at row=%s col=%s', getattr(item,'row',lambda:-1)(), getattr(item,'column',lambda:-1)())
            self.update_status('update error contained; see PerfumeStudio.log')

    def schedule_autosave(self):
        if self._loading or self._updating:return
        self._dirty=True;self.autosave_timer.start()
        self.update_status()

    def _selected_rows(self):
        return sorted({idx.row() for idx in self.table.selectedIndexes()})

    def _merge_duplicate_cas_rows(self):
        """Merge newly-added rows into an existing row when their CAS overlaps.

        Existing Inventory rows are never silently collapsed. This only prevents a fresh paste/new
        unsaved row from creating another material for a CAS already represented in the table.
        Predilution options are unioned in the user's existing order.
        """
        keeper_for_cas={}
        remove=[]
        for r in range(self.table.rowCount()):
            cas_item=self.table.item(r,self.COL_CAS)
            tokens=self._cas_tokens(cas_item.text() if cas_item else '')
            if not tokens:
                continue
            mid=(self.table.item(r,self.COL_ID).text().strip() if self.table.item(r,self.COL_ID) else '')
            target=None
            for cas in tokens:
                if cas in keeper_for_cas:
                    candidate=keeper_for_cas[cas]
                    candidate_mid=(self.table.item(candidate,self.COL_ID).text().strip() if self.table.item(candidate,self.COL_ID) else '')
                    # Only suppress the current row if it is unsaved. Preserve pre-existing duplicate DB rows.
                    if not mid:
                        target=candidate
                        break
            if target is None:
                for cas in tokens:
                    keeper_for_cas.setdefault(cas,r)
                continue

            # Merge predilutions and fill only blank metadata on the keeper.
            try:
                existing=self._parse_predilutions(self.table.item(target,self.COL_PRED).text())
                incoming=self._parse_predilutions(self.table.item(r,self.COL_PRED).text())
                merged=list(existing)
                for v in incoming:
                    if not any(abs(v-x)<1e-9 for x in merged):merged.append(v)
                self.table.item(target,self.COL_PRED).setText(self._pred_text(merged))
            except Exception:
                pass
            for col in (self.COL_PRICE,self.COL_GRAM,self.COL_NOTES,self.COL_SUPPLIER):
                dst=self.table.item(target,col);src=self.table.item(r,col)
                if dst is not None and src is not None and not dst.text().strip() and src.text().strip():
                    dst.setText(src.text())
            remove.append(r)

        for r in reversed(remove):
            self.table.removeRow(r)
        return len(remove)

    def resolve_enrich_error(self):
        """Resolve enrichment failures with ranked, algorithmic candidate suggestions.

        High-confidence local matches are retried first. Remaining names are normalized and
        fuzzily searched across local IFRA/identity data; PubChem name services are an automatic
        fallback and are cached. User edits and past choices are never identity evidence.
        """
        selected = self._selected_rows()
        if selected:
            rows = [r for r in selected if self.table.item(r, self.COL_NAME)
                    and self.table.item(r, self.COL_NAME).text().strip()
                    ]
        else:
            rows = [r for r in range(self.table.rowCount()) if self.table.item(r, self.COL_NAME)
                    and self.table.item(r, self.COL_NAME).text().strip()
                    and (not self.table.item(r, self.COL_CAS).text().strip() or self.table.item(r, self.COL_NAME).font().italic())]
        if not rows:
            QMessageBox.information(self, 'Enrich CAS', 'Select a material to recheck its CAS against the reference database.')
            return

        # First retry all safe automatic resolvers. The dialog is only for genuinely
        # ambiguous/not-quite-matching rows.
        # Existing identities are only replaced after an explicit choice.
        manual_rows={r for r in rows if self.table.item(r,self.COL_CAS) and self.table.item(r,self.COL_CAS).text().strip()}
        automatic_rows=[r for r in rows if r not in manual_rows]
        auto_count = self.enrich_rows(automatic_rows, quiet=True, recheck=True)
        if auto_count:
            self._dirty=True
            self.schedule_autosave()
        unresolved = []
        for r in rows:
            name_item = self.table.item(r, self.COL_NAME)
            cas_item = self.table.item(r, self.COL_CAS)
            if name_item and name_item.text().strip() and (r in manual_rows or r not in self._last_resolved_rows):
                unresolved.append({'table_row': r, 'name': name_item.text().strip()})

        if not unresolved:
            if auto_count:
                self._dirty = True
                self.schedule_autosave()
            self.update_status(f'resolved {auto_count} CAS automatically')
            return

        dlg = EnrichResolutionDialog(self.db, unresolved, self)
        if dlg.exec() != QDialog.Accepted:
            self.update_status(f'{auto_count} auto-resolved; {len(unresolved)} still unresolved')
            return

        chosen = dlg.selections()
        applied = 0
        self.table.blockSignals(True)
        try:
            for row_info, candidate in chosen:
                r = row_info['table_row']
                cas_item = self.table.item(r, self.COL_CAS)
                if cas_item is None:
                    cas_item = QTableWidgetItem('')
                    self.table.setItem(r, self.COL_CAS, cas_item)
                cas_item.setText(candidate['cas'])
                tooltip = f"Resolved as {candidate['principal_name']}\nSource: {candidate['source']}"
                if candidate.get('notes'):
                    tooltip += '\n' + candidate['notes']
                cas_item.setToolTip(tooltip)
                cas_item.setData(Qt.UserRole, None)

                self._style_cas(r)
                applied += 1
        finally:
            self.table.blockSignals(False)

        if auto_count or applied:
            self._dirty = True
            self.schedule_autosave()
        still_unresolved = len(unresolved) - applied
        self.update_status(
            f'{auto_count} auto-resolved; {applied} manually resolved; {still_unresolved} unresolved'
        )
    def enrich_selected_or_all(self):
        rows = self._selected_rows() or list(range(self.table.rowCount()))
        count = self.enrich_rows(rows, quiet=False)
        if count:
            self._dirty = True
            self.schedule_autosave()
        self.update_status(f'enriched {count} CAS')

    def enrich_rows(self, rows, quiet=True, recheck=False):
        self._last_resolved_rows=set()
        nstd = self.db.query('SELECT COUNT(*) n FROM ifra_standards')[0]['n']
        nncs = self.db.query('SELECT COUNT(*) n FROM ncs_contributions')[0]['n']
        index = build_ifra_name_index(self.db) if (nstd or nncs) else {}

        count = 0
        self.table.blockSignals(True)
        try:
            for r in rows:
                if r < 0 or r >= self.table.rowCount():
                    continue
                name_item = self.table.item(r, self.COL_NAME)
                cas_item = self.table.item(r, self.COL_CAS)
                if not name_item or not name_item.text().strip() or (not recheck and cas_item and cas_item.text().strip()):
                    continue
                match = None
                if not match:
                    local_candidate=high_confidence_local_candidate(self.db,name_item.text())
                    if local_candidate:
                        match={'cas':local_candidate['cas'],'source':local_candidate['source'],
                               'match_type':'high-confidence local','canonical':local_candidate['principal_name'],
                               'score':local_candidate['score']}
                if not match and index:
                    from perfume_studio.services.ingredient_catalogue import catalogue_identity_conflict
                    if not catalogue_identity_conflict(self.db,name_item.text()):match = enrich_name_from_ifra(name_item.text(), index)
                if not match:continue
                cas_item.setText(match['cas'])
                cas_item.setData(Qt.UserRole, 'auto-reference')
                cas_item.setToolTip(
                    f"{match['source']} • {match['match_type']} match • {match['canonical']} • score {match['score']:.3f}"
                )
                if 'NCS' in match['source'] and self.table.item(r, self.COL_TYPE).text() == 'raw':
                    self.table.item(r, self.COL_TYPE).setText('natural')
                self._style_cas(r)
                count += 1
                self._last_resolved_rows.add(r)
        finally:
            self.table.blockSignals(False)
        return count

    def ifra_data_changed(self):
        """Called after IFRA import so existing blank CAS cells enrich without a button."""
        self._cas_reference_cache.clear()
        for row in range(self.table.rowCount()):self._style_cas(row)
        count = self.enrich_rows(list(range(self.table.rowCount())), quiet=True)
        if count:
            self._dirty = True
            self.schedule_autosave()
        self.update_status(f'auto-enriched {count} CAS after IFRA import')

    def save_all(self, silent=False):
        # Never mutate/save the backing model while Qt still owns an active cell editor.
        # The editor commits on focus/Enter; then the restarted timer saves the stable value.
        try:
            if self.table.state() == QAbstractItemView.EditingState:
                self.autosave_timer.start()
                return False
        except Exception:
            pass
        old_signals=self.table.blockSignals(True)
        errors = []
        saved = 0
        try:
            with self.db.connect() as conn:
                for r in range(self.table.rowCount()):
                    name_item = self.table.item(r, self.COL_NAME)
                    name = (name_item.text() if name_item else '').strip()
                    if not name:
                        continue
                    try:
                        pred_item=self.table.item(r,self.COL_PRED); pred_values = self._parse_predilutions(pred_item.text() if pred_item else '')
                        pred = pred_values[0]
                        pred_text = ', '.join(f'{v:g}' for v in pred_values)
                        price_item=self.table.item(r,self.COL_PRICE); gram_item=self.table.item(r,self.COL_GRAM)
                        price_text = price_item.text() if price_item else ''
                        gram_text = gram_item.text() if gram_item else ''
                        price = self._parse_number(price_text, 0); gram = self._parse_number(gram_text, 0)
                        if price < 0 or gram < 0: raise ValueError('Price and gram cannot be negative')
                        unit = price / gram if gram > 0 else 0
                        cas_item=self.table.item(r,self.COL_CAS); notes_item=self.table.item(r,self.COL_NOTES); supplier_item=self.table.item(r,self.COL_SUPPLIER)
                        type_item=self.table.item(r,self.COL_TYPE); solvent_item=self.table.item(r,self.COL_SOLVENT); id_item=self.table.item(r,self.COL_ID)
                        cas = cas_item.text().strip() if cas_item else ''
                        notes = notes_item.text().strip() if notes_item else ''
                        supplier = supplier_item.text().strip() if supplier_item else ''
                        material_type = (type_item.text().strip() if type_item else '') or 'raw'
                        solvent = solvent_item.text().strip() if solvent_item else ''
                        if pred < 99.999 and material_type == 'raw': material_type = 'dilution'
                        mid_text = id_item.text().strip() if id_item else ''
                        if mid_text:
                            conn.execute("""UPDATE materials SET name=?, cas=?, concentration_pct=?, predilutions=?, supplier=?, purchase_price=?,
                                              unit_cost_per_g=?, stock_g=?, material_type=?, solvent=?, notes=? WHERE id=?""",
                                         (name, cas, pred, pred_text, supplier, price if price_text.strip() else None,
                                          unit, gram, material_type, solvent, notes, int(mid_text)))
                        else:
                            cur = conn.execute("""INSERT INTO materials(
                                name,cas,material_type,concentration_pct,predilutions,solvent,supplier,purchase_price,
                                unit_cost_per_g,currency,stock_g,notes
                            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (name, cas, material_type, pred, pred_text, solvent, supplier,
                             price if price_text.strip() else None, unit, 'USD', gram, notes))
                            if id_item:id_item.setText(str(cur.lastrowid))
                        saved += 1
                    except Exception as e:
                        errors.append(f'Row {r + 1} ({name or "blank"}): {e}')
                if errors:
                    raise ValueError('\n'.join(errors[:12]) + ('\n…' if len(errors) > 12 else ''))
        except Exception as e:
            logging.exception('Inventory autosave failed')
            self.update_status('autosave waiting for valid cell values; details in PerfumeStudio.log')
            if not silent: QMessageBox.critical(self, 'Save failed', str(e))
            return False
        finally:self.table.blockSignals(old_signals)

        self._dirty = False
        if self.changed_callback:self.notify_timer.start()
        self.update_status(f'auto-saved {saved} materials')
        return True

    def show_context_menu(self, pos):
        idx=self.table.indexAt(pos)
        if not idx.isValid():return
        row=idx.row()
        if idx.column()==self.COL_SUPPLIER:
            self.table.setCurrentCell(row,self.COL_SUPPLIER)
            self.table.editItem(self.table.item(row,self.COL_SUPPLIER))
            editor=self.table.findChild(SupplierCombo)
            if editor is not None:editor.menu(editor.mapFromGlobal(self.table.viewport().mapToGlobal(pos)))
            return
        self.table.setCurrentCell(row,self.COL_NAME)
        menu=QMenu(self);details=menu.addAction('Details');ladanon=menu.addAction('Enrich from Ladanon...')
        chosen=menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen==details:self.open_material_details(row)
        elif chosen==ladanon:self.enrich_ladanon(row)

    def open_material_details(self,row):
        if row<0 or row>=self.table.rowCount():return
        self.save_all(silent=True)
        id_item=self.table.item(row,self.COL_ID);mid=(id_item.text().strip() if id_item else '')
        if not mid:
            self.save_all(silent=True);mid=(self.table.item(row,self.COL_ID).text().strip() if self.table.item(row,self.COL_ID) else '')
        if not mid:return
        material=self.db.material_by_id(int(mid))
        if material is None:return
        dlg=MaterialDetailsDialog(self.db,material,self)
        if dlg.exec()==QDialog.Accepted:
            self.refresh()
            if self.changed_callback:self.notify_timer.start()

    def delete_rows(self):
        rows = self._selected_rows()
        if not rows:
            return
        if QMessageBox.question(self, 'Delete', f'Delete {len(rows)} selected inventory row(s)?') != QMessageBox.Yes:
            return
        try:
            with self.db.connect() as conn:
                for r in rows:
                    mid = self.table.item(r, self.COL_ID).text().strip() if self.table.item(r, self.COL_ID) else ''
                    if mid:
                        conn.execute('DELETE FROM materials WHERE id=?', (int(mid),))
            for r in reversed(rows):
                self.table.removeRow(r)
            if self.changed_callback:self.notify_timer.start()
            self._dirty = False
            self.update_status(f'deleted {len(rows)} rows')
        except Exception as e:
            QMessageBox.critical(self, 'Delete failed', str(e))

class PasteFormulaDialog(QDialog):
    def __init__(self,parent=None,default_name='Pasted Formula'):
        super().__init__(parent)
        accord=getattr(parent,'kind','formula')=='accord'
        if accord and default_name=='Pasted Formula':default_name='Pasted Accord'
        self.setWindowTitle('Paste Accord' if accord else 'Paste Formula')
        self.resize(720,560)
        lay=QVBoxLayout(self)
        name_row=QHBoxLayout();name_row.addWidget(QLabel('Formula name'))
        self.name=QLineEdit(default_name);name_row.addWidget(self.name,1);lay.addLayout(name_row)
        help_label=QLabel('Paste one material and one parts value per line. Excel/tab-separated text is supported. Values are normalized to 1000 active parts when imported.')
        help_label.setWordWrap(True);lay.addWidget(help_label)
        self.text=QTextEdit();self.text.setPlaceholderText('Iso E Super\t594.97\nEthylene Brassylate\t130.3\nCashmeran\t35.08')
        lay.addWidget(self.text,1)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Import')
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);lay.addWidget(buttons)


class FormulatorTab(QWidget):
    """Active parts-per-thousand formula editor with optional Inventory manufacturing links.

    Formula identity is preserved independently from Inventory. For an imported material that is
    unavailable, the row keeps a red "Original" choice, a "Don't use" choice, and every Inventory
    material as a possible substitute. Formula parts are always stored with a total of 1000.
    """
    COL_MATERIAL=0;COL_PARTS=1;COL_WEIGHT=2;COL_INV=3;COL_OVERRIDE=4;COL_COST=5
    HEADERS=['Material','Parts / 1000','Weight (mg)','Inventory %','Override %','Cost']
    ORIGINAL_SENTINEL='__FORMULA_ORIGINAL__'
    SKIP_SENTINEL='__FORMULA_SKIP__'
    RED='#d32f2f';ORANGE='#ef6c00';GRAY='#757575'

    def __init__(self, db, data_dir: Path, kind='formula'):
        self.kind=kind
        super().__init__();self.db=db;self.data_dir=Path(data_dir);self._loading=False;self._recalculating=False
        self.materials_changed_callback=None;self.formulas_changed_callback=None;self.active_formula_changed_callback=None;self.converted_to_accord_callback=None
        from perfume_studio.services.accords import editor_materials
        self._positions=effective_positions(db)
        self._suggestion_details=suggested_positions(db)
        self._material_rows=editor_materials(self.db);self._material_by_id={int(m["id"]):m for m in self._material_rows};self._saved_signature=None
        lay=QVBoxLayout(self)

        self.library_folder=None
        bar=QHBoxLayout();bar.addWidget(QLabel('Accord' if self.kind=='accord' else 'Formula'))
        self.formula=FormulaBrowser(db,kind=self.kind)
        self.formula.aboutToChange.connect(lambda:self.save_formula(show_message=False))
        self.formula.currentIndexChanged.connect(self.load_formula)
        self.formula.libraryAction.connect(self.library_action)
        bar.addWidget(self.formula,1);lay.addLayout(bar)

        controls=QHBoxLayout()
        self.batch=CompactDoubleSpinBox();self.batch.setRange(.001,1e9);self.batch.setValue(100);self.batch.setSuffix(' g');self.batch.setDecimals(4)
        self.loadpct=QDoubleSpinBox();self.loadpct.setRange(0,100);self.loadpct.setValue(20);self.loadpct.setSuffix(' %');self.loadpct.setDecimals(3)
        self.batch.valueChanged.connect(self.formula_changed);self.loadpct.valueChanged.connect(self.formula_changed)
        controls.addWidget(QLabel('Batch size'));controls.addWidget(self.batch);controls.addSpacing(20)
        controls.addWidget(QLabel('Accord strength' if self.kind=='accord' else 'Finished strength'));controls.addWidget(self.loadpct);controls.addStretch()
        self.ingredient_summary=QLabel('0 ingredients | 0 parts');controls.addWidget(self.ingredient_summary);lay.addLayout(controls)
        summary=QHBoxLayout();self.weight_summary=QLabel('Weight before solvent: ?')
        self.current_strength=QLabel('Strength before solvent: ?');self.solvent_summary=QLabel('Solvent to add: ?');self.cost_summary=QLabel('Total cost: ?')
        for widget in [self.weight_summary,self.current_strength,self.solvent_summary,self.cost_summary]:summary.addWidget(widget);summary.addSpacing(20)
        summary.addStretch();lay.addLayout(summary)

        note_row=QHBoxLayout();note_row.addWidget(QLabel('Note'))
        self.formula_note=QLineEdit();self.formula_note.setPlaceholderText('Optional formula note');self.formula_note.textEdited.connect(lambda _t:self.schedule_autosave())
        note_row.addWidget(self.formula_note,1);lay.addLayout(note_row)

        self.warning=QLabel('');self.warning.setWordWrap(True);self.warning.hide();lay.addWidget(self.warning)

        self.table=FormulaTable(0,len(self.HEADERS),save_callback=lambda:self.save_formula(show_message=False),clear_callback=self.clear_formula_cells)
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection);self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.AnyKeyPressed|QAbstractItemView.DoubleClicked|QAbstractItemView.EditKeyPressed|QAbstractItemView.SelectedClicked)
        hdr=self.table.horizontalHeader()
        for c in range(len(self.HEADERS)):hdr.setSectionResizeMode(c,QHeaderView.Interactive)
        self.table.setColumnWidth(self.COL_MATERIAL,370);self.table.setColumnWidth(self.COL_PARTS,150);self.table.setColumnWidth(self.COL_WEIGHT,190)
        self.table.setColumnWidth(self.COL_INV,150);self.table.setColumnWidth(self.COL_OVERRIDE,150);self.table.setColumnWidth(self.COL_COST,150)
        hdr.setSectionResizeMode(self.COL_MATERIAL,QHeaderView.Interactive)
        hdr.setStretchLastSection(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.verticalHeader().setMinimumSectionSize(26)
        self.table.append_row_callback=self.append_line
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.row_context_menu)
        self.table.itemChanged.connect(self.formula_changed);lay.addWidget(self.table)

        self.autosave_timer=QTimer(self);self.autosave_timer.setSingleShot(True);self.autosave_timer.setInterval(550)
        self.autosave_timer.timeout.connect(lambda:self.save_formula(show_message=False))
        for control in [self.batch,self.loadpct,self.batch.lineEdit(),self.loadpct.lineEdit()]:control.installEventFilter(self)
        if self.kind=='accord':
            self.loadpct.setValue(100);self.loadpct.setEnabled(False)
            self.loadpct.setToolTip('Accords are premixed concentrates. Set the finished perfume strength in Formulator.')
        self.refresh_formulas()
        try:sync_all_formula_txt(self.db,self.data_dir)
        except Exception:pass

    def route_wheel(self,event):
        delta=event.angleDelta().y() or event.pixelDelta().y()
        bar=self.table.verticalScrollBar()
        if delta:
            steps=max(1,round(abs(delta)/120*3))
            bar.setValue(bar.value()-(steps if delta>0 else -steps)*bar.singleStep())
        event.accept()

    def eventFilter(self,watched,event):
        if event.type()==QEvent.Wheel:
            self.route_wheel(event);return True
        return super().eventFilter(watched,event)

    @staticmethod
    def _predilution_options(material):
        raw=''
        try:
            if 'predilutions' in material.keys():raw=material['predilutions'] or ''
        except Exception:pass
        if not str(raw).strip():
            try:raw=str(float(material['concentration_pct'] or 100))
            except Exception:raw='100'
        out=[]
        for token in re.split(r'[,;/]+',str(raw)):
            token=token.strip().replace('%','')
            if not token:continue
            try:v=float(token)
            except Exception:continue
            if 0<v<=100 and not any(abs(v-x)<1e-9 for x in out):out.append(v)
        return out or [100.0]

    @staticmethod
    def _fmt_g(value, digits=4):
        if value is None:return '—'
        s=f'{float(value):.{digits}f}'.rstrip('0').rstrip('.')
        return s or '0'

    @staticmethod
    def _fmt_weight_mg(value):
        if value is None:return ''
        mg=float(value)
        if mg>=1.0:return f'{mg:.0f}'
        if mg<=0:return '0'
        return f'{mg:.3f}'.rstrip('0').rstrip('.')

    def _solvent_price_per_g(self):
        try:
            rows=self.db.query("SELECT value FROM app_meta WHERE key='solvent_price_per_g'")
            return max(0.0,float(rows[0]['value'])) if rows else 0.0
        except Exception:
            return 0.0

    @staticmethod
    def _fmt_parts(value):
        """Compact display only; exact recipe values remain in UserRole and TXT."""
        try:v=float(value)
        except Exception:return ''
        if v==0:return '0'
        if 0<abs(v)<0.1:return '<0.1' if v>0 else '>-0.1'
        return f'{v:.0f}' if abs(v)>=1 else f'{v:.1f}'.rstrip('0').rstrip('.')

    def schedule_autosave(self):
        if not self._loading and self.formula.currentData():self.autosave_timer.start()

    def _material_candidates(self,name):
        from perfume_studio.services.formula_io import match_imported_material
        rows=self._material_rows
        if self.kind=='accord':rows=[m for m in rows if self.formula.currentData() not in m.get('accord_dependencies',())]
        match=match_imported_material(self.db,name,materials=rows)
        return [match.material] if match.material is not None else []

    def _best_material_for_typed_name(self,name):
        candidates=self._material_candidates(name)
        if not candidates:return None
        if len(candidates)==1:return candidates[0]
        def key(m):
            try:stock=float(m['stock_g'] or 0)
            except Exception:stock=0
            conc=self._predilution_options(m)[0]
            return (stock>0,conc,stock)
        return sorted(candidates,key=key,reverse=True)[0]

    @staticmethod
    def _stock_choice(data):
        if isinstance(data, tuple) and len(data)==2:
            try:return int(data[0]),float(data[1])
            except Exception:return None,None
        if isinstance(data,int):return int(data),None
        return None,None

    @staticmethod
    def _find_stock_choice_index(combo, material_id, predilution_pct=None):
        for i in range(combo.count()):
            mid,pct=FormulatorTab._stock_choice(combo.itemData(i))
            if mid != material_id:continue
            if predilution_pct is None or pct is None or abs(float(pct)-float(predilution_pct))<1e-9:
                return i
        return -1

    def _clean_combo_display_text(self, combo):
        """Return the compact text shown while the stock selector is closed.

        Popup entries keep their predilution prefix so a user can choose between multiple stocks,
        but the Formulator Material cell itself only shows the material identity.
        """
        data=combo.currentData()
        if data==self.ORIGINAL_SENTINEL:
            original=str(combo.property('original_name') or '').strip()
            return f'⚠ Original: {original}' if original else combo.currentText()
        if data==self.SKIP_SENTINEL:
            return ''
        mid,_pct=self._stock_choice(data)
        if mid is not None:
            m=self._material_by_id.get(int(mid))
            if m is not None:return str(m['name'] or '').strip()
        return combo.currentText().strip()

    def _sync_combo_display(self, combo):
        """Show only the material name in the closed editable combo without losing currentData()."""
        if not isinstance(combo,QComboBox) or combo.currentIndex()<0 or combo.lineEdit() is None:return
        mid,_pct=self._stock_choice(combo.currentData())
        selected=self._material_by_id.get(int(mid)) if mid is not None else None
        original=str(combo.property('original_name') or '').strip()
        inferred=bool(selected is not None and original
                      and normalize_material_name(original)!=normalize_material_name(selected['name']))
        combo.setProperty('inferred_match',inferred)
        font=combo.font();font.setItalic(inferred);combo.setFont(font)
        if combo.lineEdit():combo.lineEdit().setFont(font)
        combo.setProperty('match_tooltip',f'Approximate/substitute match: {original} ? {selected["name"]}. Review this selection.' if inferred else '')
        combo.setToolTip(combo.property('match_tooltip') or '')
        text=self._clean_combo_display_text(combo)
        le=combo.lineEdit()
        marker=getattr(le,'position_action',None)
        if marker is None:
            marker=le.addAction(pyramid(None),QLineEdit.LeadingPosition)
            le.position_action=marker
        position=self._positions.get(mid)
        marker.setIcon(pyramid(position))
        marker.setToolTip(self._suggestion_details.get(mid,(position,'Unknown position'))[1])
        old=le.blockSignals(True)
        try:le.setText(text)
        finally:le.blockSignals(old)

    def _material_combo_changed(self, combo):
        """Persist a popup selection without letting editingFinished reinterpret its display text.

        v0.9.3 connected currentIndexChanged directly to formula_changed and also processed the
        editable lineEdit on focus loss.  Selecting e.g. ``10% Vanillin`` was therefore later
        re-read as typed free text, which could replace/reset a substitution when focus or scrolling
        closed the editor.  A real selected item is now authoritative; editingFinished only resolves
        genuinely free-typed text (currentIndex == -1).
        """
        if self._loading:return
        self._sync_combo_display(combo)
        self.recalc()
        # Material/substitution choices are important enough to commit immediately.  This also
        # prevents a fast focus/formula change from cancelling the normal 550 ms autosave timer.
        self.autosave_timer.stop()
        self.save_formula(show_message=False)

    def _material_combo_text_edited(self, combo, text):
        # A user typing over a selected stock is explicitly entering free text.  Detach the index;
        # programmatic setText() used for compact display does not emit textEdited.
        if self._loading:return
        if combo.currentIndex()>=0:
            old=combo.blockSignals(True)
            try:
                combo.setCurrentIndex(-1)
                if combo.lineEdit():combo.lineEdit().setText(text)
            finally:combo.blockSignals(old)

    def _populate_combo(self,combo,material_id=None,material_name='',original_name='',disabled=False,allow_auto_match=False,selected_predilution_pct=None):
        combo.blockSignals(True);combo.clear()
        original=(original_name or material_name or '').strip()
        selected=(material_name or '').strip()
        combo.setProperty('original_name',original)
        combo.setProperty('row_suppressed',bool(disabled))

        chosen=False
        m=self._material_by_id.get(int(material_id)) if material_id is not None else None
        needs_resolution=bool(original and (m is None or normalize_material_name(original)!=normalize_material_name(m['name'])))
        if needs_resolution:
            idx=combo.count();combo.addItem(f'⚠ Original: {original}',self.ORIGINAL_SENTINEL)
            combo.setItemData(idx,QBrush(QColor(self.RED)),Qt.ForegroundRole)
            combo.setItemData(idx,'Imported/original formula material. It is not currently linked to Inventory.',Qt.ToolTipRole)
            idx=combo.count();combo.addItem('',self.SKIP_SENTINEL)
            combo.setItemData(idx,'Leave blank to not use this original material in the current making plan.',Qt.ToolTipRole)

        if not needs_resolution:
            combo.addItem('',None)

        for mat in self._material_rows:
            if self.kind=='accord' and self.formula.currentData() in mat.get('accord_dependencies',()):continue
            opts=self._predilution_options(mat)
            for pct in opts:
                # Each predilution is a separate manufacturing choice even when stored on one Inventory row.
                combo.addItem(f'{pct:g}% {"[Accord] " if mat.get("accord_formula_id") is not None else ""}{mat["name"]}',(int(mat['id']),float(pct)));idx=combo.count()-1
                tip=f'Inventory stock: {pct:g}% {mat["name"]}'
                if mat['supplier']:tip+=f" | {mat['supplier']}"
                combo.setItemData(idx,tip,Qt.ToolTipRole)

        if m is not None:
            opts=self._predilution_options(m)
            preferred=selected_predilution_pct if selected_predilution_pct is not None else opts[0]
            i=self._find_stock_choice_index(combo,int(m['id']),preferred)
            if i<0:i=self._find_stock_choice_index(combo,int(m['id']),opts[0])
            if i>=0:combo.setCurrentIndex(i);chosen=True
        elif needs_resolution:
            i=combo.findData(self.ORIGINAL_SENTINEL);combo.setCurrentIndex(i);chosen=True
        elif allow_auto_match and selected:
            auto=self._best_material_for_typed_name(selected)
            if auto is not None:
                preferred=self._predilution_options(auto)[0]
                i=self._find_stock_choice_index(combo,int(auto['id']),preferred)
                if i>=0:combo.setCurrentIndex(i);chosen=True
        if not chosen:
            if selected:
                combo.setCurrentIndex(-1);combo.setEditText(selected)
            elif combo.count():combo.setCurrentIndex(0)
        combo.blockSignals(False)
        self._sync_combo_display(combo)

    def _new_combo(self,material_id=None,material_name='',original_name='',disabled=False,allow_auto_match=False,selected_predilution_pct=None):
        combo=NoWheelComboBox();combo.setEditable(True);combo.setInsertPolicy(QComboBox.NoInsert)
        combo.setFixedHeight(24);combo.setMinimumWidth(0);combo.installEventFilter(self)
        combo.lineEdit().installEventFilter(self)
        combo.setContextMenuPolicy(Qt.CustomContextMenu)
        combo.customContextMenuRequested.connect(lambda pos,c=combo:self.combo_row_menu(c,pos))
        self._populate_combo(combo,material_id,material_name,original_name,disabled,allow_auto_match,selected_predilution_pct)
        completer=combo.completer()
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        combo.lineEdit().setPlaceholderText('Search ingredients?')
        combo.currentIndexChanged.connect(lambda _idx,c=combo:self._material_combo_changed(c))
        if combo.lineEdit():
            combo.lineEdit().textEdited.connect(lambda text,c=combo:self._material_combo_text_edited(c,text))
            combo.lineEdit().editingFinished.connect(lambda c=combo:self._typed_material_finished(c))
        return combo

    def _typed_material_finished(self,combo):
        if self._loading:return
        data=combo.currentData()
        if data in (self.ORIGINAL_SENTINEL,self.SKIP_SENTINEL):return
        # If the user picked a real dropdown item, currentData is already the source of truth.
        # Do not reinterpret the compact closed-cell label as a newly typed material on focus loss.
        if combo.currentIndex()>=0 and self._stock_choice(data)[0] is not None:
            self._sync_combo_display(combo)
            return
        name=combo.currentText().strip()
        if not name:return
        m=self._best_material_for_typed_name(name)
        if m is not None:
            self._populate_combo(combo,m['id'],m['name'],combo.property('original_name') or name,bool(combo.property('row_suppressed')),False,self._predilution_options(m)[0])
        else:
            self._populate_combo(combo,None,name,combo.property('original_name') or name,bool(combo.property('row_suppressed')),False,None)
        self.formula_changed()

    def _row_record(self,r):
        combo=self.table.cellWidget(r,self.COL_MATERIAL)
        part_item=self.table.item(r,self.COL_PARTS)
        try:
            exact=part_item.data(Qt.UserRole) if part_item is not None else None
            parts=float(exact if exact is not None else ((part_item.text() if part_item else '').strip() or 0))
        except Exception:parts=0.0
        if parts<=0 or not isinstance(combo,QComboBox):return None
        override_item=self.table.item(r,self.COL_OVERRIDE)
        manual_override=None
        if override_item is not None:
            try:
                raw=override_item.data(Qt.UserRole)
                # UserRole stores explicit edits; the visible text may be an automatic
                # forced-neat suggestion and must never become a saved manual override.
                if raw is not None:manual_override=min(100.0,max(0.000001,float(raw)))
            except Exception:manual_override=None
        suppressed=bool(combo.property('row_suppressed'))
        original=str(combo.property('original_name') or '').strip()
        data=combo.currentData()
        if data==self.SKIP_SENTINEL:
            if not original:return None
            return {'row':r,'parts':parts,'material_id':None,'material_name':original,'original_name':original,'disabled':True,'selected_predilution_pct':None,'manual_override_pct':manual_override,'line':None}
        if data==self.ORIGINAL_SENTINEL:
            if not original:return None
            line=FormulaLine(None,original,parts,None,0.0,0.0,False,manual_override)
            return {'row':r,'parts':parts,'material_id':None,'material_name':original,'original_name':original,'disabled':suppressed,'selected_predilution_pct':None,'manual_override_pct':manual_override,'line':line}
        m=None;selected_pred=None
        mid,selected_pred=self._stock_choice(data)
        if mid is not None:m=self._material_by_id.get(int(mid))
        name=combo.currentText().strip()
        if m is None and name:
            auto=self._best_material_for_typed_name(name)
            if auto is not None:m=auto
        if m is not None:
            conc=float(selected_pred) if selected_pred is not None else self._predilution_options(m)[0]
            if not original:original=m['name']
            line=FormulaLine(int(m['id']),m['name'],parts,conc,float(m['unit_cost_per_g'] or 0),float(m['stock_g'] or 0),m.get('accord_available',True),manual_override)
            return {'row':r,'parts':parts,'material_id':int(m['id']),'material_name':m['name'],'original_name':original,'disabled':suppressed,'selected_predilution_pct':conc,'manual_override_pct':manual_override,'line':line}
        if not name:name=original
        if not name:return None
        if not original:original=name
        line=FormulaLine(None,name,parts,None,0.0,0.0,False,manual_override)
        return {'row':r,'parts':parts,'material_id':None,'material_name':name,'original_name':original,'disabled':suppressed,'selected_predilution_pct':None,'manual_override_pct':manual_override,'line':line}

    def current_records(self):
        out=[]
        for r in range(self.table.rowCount()):
            rec=self._row_record(r)
            if rec is not None:out.append(rec)
        return out

    def _resort_table_by_parts(self):
        """Keep the visible Formulator rows in descending Parts / 1000 order.

        The table contains combo-box cell widgets, so QTableWidget's text sorter is not used here.
        Instead, once every populated row has a positive parts value, rows are rebuilt from their
        current semantic records. This preserves substitutions, selected predilutions, disabled
        originals, and manual overrides while making the visual order deterministic.
        """
        if self._loading:
            return False
        records=self.current_records()
        # Do not make an unfinished '+ Material' row disappear while the user is still entering it.
        if len(records)!=self.table.rowCount() or len(records)<2:
            return False
        indexed=list(enumerate(records))
        ordered=sorted(indexed,key=lambda pair:(-float(pair[1]['parts']),pair[0]))
        if [i for i,_rec in ordered]==list(range(len(records))):
            return False

        current_row=self.table.currentRow();current_col=max(0,self.table.currentColumn())
        current_key=None
        if 0<=current_row<len(records):
            rec=records[current_row]
            current_key=(rec.get('original_name') or '',rec.get('material_name') or '',float(rec.get('parts') or 0),bool(rec.get('disabled')))

        old_loading=self._loading;old_block=self.table.blockSignals(True)
        self._loading=True
        try:
            self.table.setRowCount(0)
            selected_row=0
            for new_row,(_old_idx,rec) in enumerate(ordered):
                self.add_line(rec.get('material_id'),rec.get('parts',0.0),at_row=self.table.rowCount(),
                              material_name=rec.get('material_name',''),original_name=rec.get('original_name',''),
                              disabled=bool(rec.get('disabled')),allow_auto_match=False,
                              selected_predilution_pct=rec.get('selected_predilution_pct'),
                              manual_override_pct=rec.get('manual_override_pct'))
                key=(rec.get('original_name') or '',rec.get('material_name') or '',float(rec.get('parts') or 0),bool(rec.get('disabled')))
                if current_key is not None and key==current_key:selected_row=new_row
        finally:
            self._loading=old_loading
            self.table.blockSignals(old_block)
        if self.table.rowCount():self.table.setCurrentCell(min(selected_row,self.table.rowCount()-1),min(current_col,len(self.HEADERS)-1))
        self.recalc()
        return True

    def current_row_lines(self):
        return [(x['row'],x['line']) for x in self.current_records() if not x['disabled'] and x['line'] is not None]

    def current_lines(self):return [x[1] for x in self.current_row_lines()]

    def refresh_material_combos(self):
        previous_positions=self._positions
        self._positions=effective_positions(self.db)
        self._suggestion_details=suggested_positions(self.db)
        from perfume_studio.services.accords import editor_materials
        fresh=editor_materials(self.db)
        def choices(rows):return [(m['id'],m['name'],m['concentration_pct'],m['predilutions'],m['cas'],self.kind=='accord' and self.formula.currentData() in m.get('accord_dependencies',())) for m in rows]
        changed=choices(fresh)!=choices(self._material_rows) or previous_positions!=self._positions
        self._material_rows=fresh;self._material_by_id={int(m['id']):m for m in fresh}
        if changed:
            for r in range(self.table.rowCount()):
                rec=self._row_record(r);combo=self.table.cellWidget(r,self.COL_MATERIAL)
                if not isinstance(combo,QComboBox):continue
                if rec is None:self._populate_combo(combo,None,combo.currentText().strip(),str(combo.property('original_name') or ''),False,False,None)
                else:self._populate_combo(combo,rec['material_id'],rec['material_name'],rec['original_name'],rec['disabled'],False,rec.get('selected_predilution_pct'))
        self.recalc()

    def _signature(self,records=None):
        records=self.current_records() if records is None else records
        return (self.formula.currentData(),self.batch.value(),self.loadpct.value(),self.formula_note.text().strip(),
                tuple((r['material_id'],r['material_name'],r['original_name'],r['disabled'],r.get('selected_predilution_pct'),r.get('manual_override_pct'),r['parts']) for r in records))

    def refresh_formulas(self,select_id=None):
        self.formula.blockSignals(True);self.formula.clear();rows=self.db.query('SELECT * FROM formulas WHERE kind=? ORDER BY name COLLATE NOCASE',(self.kind,))
        for f in rows:self.formula.addItem(f['name'],f['id'])
        if select_id:
            i=self.formula.findData(select_id);self.formula.setCurrentIndex(i if i>=0 else 0)
        self.formula.blockSignals(False);self.load_formula()

    def _ask_name(self,title,label,default=''):
        from PySide6.QtWidgets import QInputDialog
        return QInputDialog.getText(self,title,label,text=default)

    def library_action(self,operation,identifier,folder_id):
        try:
            if operation=='move':
                existing=self.db.query('SELECT folder_id FROM formulas WHERE id=?',(identifier,))
                if not existing or existing[0]['folder_id']==folder_id:return
                if identifier==self.formula.currentData() and not self.save_formula(show_message=False):return
                self.db.execute('UPDATE formulas SET folder_id=? WHERE id=?',(folder_id,identifier))
                write_formula_txt(self.db,identifier,self.data_dir)
                self.formula._update_text();return
            if operation=='move_folder':
                move_folder(self.db,self.data_dir,identifier,folder_id);self.formula._update_text();return
            self.save_formula(show_message=False)
            self.library_folder=folder_id
            if operation=='convert_accord':
                from perfume_studio.services.accords import convert_to_accord
                active=self.formula.currentData()
                convert_to_accord(self.db,identifier);write_formula_txt(self.db,identifier,self.data_dir)
                self.refresh_formulas(active if active!=identifier else None)
                if self.converted_to_accord_callback:self.converted_to_accord_callback(identifier)
                return
            if operation in {'new_folder','rename_folder'}:
                default=self.db.query('SELECT name FROM formula_folders WHERE id=?',(identifier,))[0]['name'] if operation=='rename_folder' else ''
                name,ok=self._ask_name('Rename folder' if operation=='rename_folder' else 'New folder','Folder name',default)
                if not ok:return
                if operation=='new_folder':create_folder(self.db,self.data_dir,name,folder_id)
                else:rename_folder(self.db,self.data_dir,identifier,name)
                sync_all_formula_txt(self.db,self.data_dir)
                self.formula._update_text();return
            if operation=='remove_folder':
                remove_empty_folder(self.db,self.data_dir,identifier);return
            if identifier is not None:
                self.formula.setCurrentIndex(self.formula.findData(identifier))
            if operation=='new':self.new_formula(folder_id);return
            if operation=='import':self.import_formula();return
            if operation=='paste':self.paste_formula();return
            if operation=='export':self.export_formula();return
            if operation=='remove':self.delete_formula();return
            if operation in {'rename','copy'}:
                original=self.db.query('SELECT name,folder_id FROM formulas WHERE id=?',(identifier,))[0]
                name,ok=self._ask_name(('Copy ' if operation=='copy' else 'Rename ')+self.kind,self.kind.capitalize()+' name',original['name']+(' Copy' if operation=='copy' else ''))
                if not ok:return
                name=validate_name(name)
                if operation=='copy':identifier=copy_formula(self.db,identifier,name,original['folder_id'])
                else:
                    backup_formula_txt(self.db,identifier,self.data_dir)
                    self.db.execute('UPDATE formulas SET name=? WHERE id=?',(name,identifier))
                write_formula_txt(self.db,identifier,self.data_dir);self.refresh_formulas(identifier)
                if self.formulas_changed_callback:self.formulas_changed_callback()
        except Exception as exc:QMessageBox.warning(self,'Formula library',str(exc))

    def append_line(self):
        if not self.formula.currentData():return
        # Don't accumulate empty rows when Enter is pressed repeatedly.
        for row in range(self.table.rowCount()):
            if self._row_record(row) is None:
                self.table.setCurrentCell(row,self.COL_PARTS)
                combo=self.table.cellWidget(row,self.COL_MATERIAL)
                if combo:combo.setFocus()
                return
        row=self.add_line(at_row=self.table.rowCount())
        combo=self.table.cellWidget(row,self.COL_MATERIAL)
        if combo:combo.setFocus()

    def combo_row_menu(self,combo,pos):
        row=next((r for r in range(self.table.rowCount()) if self.table.cellWidget(r,self.COL_MATERIAL) is combo),-1)
        if row<0:return
        self._row_menu(row,combo.mapToGlobal(pos))

    def row_context_menu(self,pos):
        self._row_menu(self.table.indexAt(pos).row(),self.table.viewport().mapToGlobal(pos))

    def _row_menu(self,row,global_pos):
        if row>=0 and not any(i.row()==row for i in self.table.selectedIndexes()):self.table.selectRow(row)
        menu=QMenu(self)
        menu.addAction('Add ingredient row',lambda:self.add_line(at_row=self.table.rowCount()))
        rows=sorted({i.row() for i in self.table.selectedIndexes()})
        if rows:
            menu.addSeparator()
            menu.addAction('Suppress selected rows',lambda:self.suppress_rows(True))
            menu.addAction('Unsuppress selected rows',lambda:self.suppress_rows(False))
            menu.addSeparator();menu.addAction('Remove selected rows',self.remove_line)
        menu.exec(global_pos)

    def suppress_rows(self,suppressed):
        rows=sorted({i.row() for i in self.table.selectedIndexes()})
        for row in rows:
            combo=self.table.cellWidget(row,self.COL_MATERIAL)
            if combo:
                if not suppressed and combo.currentData()==self.SKIP_SENTINEL:
                    old=combo.blockSignals(True);combo.setCurrentIndex(combo.findData(self.ORIGINAL_SENTINEL));combo.blockSignals(old)
                combo.setProperty('row_suppressed',suppressed)
        self.recalc();self.autosave_timer.stop();self.save_formula(show_message=False)

    def _backup_existing_title(self,name):
        rows=self.db.query('SELECT id FROM formulas WHERE name=? AND kind=?',(name,self.kind))
        if not rows:return None
        fid=int(rows[0]['id']);backup_formula_txt(self.db,fid,self.data_dir);return fid

    def new_formula(self,folder_id=None):
        name,ok=self._ask_name('New accord' if self.kind=='accord' else 'New formula','Accord name' if self.kind=='accord' else 'Formula name')
        if not (ok and name):return
        try:
            name=validate_name(name)
            fid=self.db.execute('INSERT INTO formulas(name,batch_g,fragrance_load_pct,ifra_category,notes,folder_id,kind) VALUES(?,?,?,?,?,?,?)',(name,100,100 if self.kind=='accord' else 20,'4','',folder_id,self.kind))
            write_formula_txt(self.db,fid,self.data_dir)
            self.refresh_formulas(fid);self.formulas_changed_callback and self.formulas_changed_callback()
        except Exception as exc:QMessageBox.warning(self,'Create formula',str(exc))

    def import_formula(self):
        from perfume_studio.ui.import_box import ImportBox
        box=ImportBox(self)
        if box.exec()!=QDialog.Accepted:return
        try:
            from perfume_studio.services.ocr_review import IMAGE_EXTENSIONS
            from perfume_studio.ui.ocr_import import OCRImportDialog
            formulas=[]
            inputs=[box.entries.item(i).data(Qt.UserRole) for i in range(box.entries.count())]
            if box.combine.isChecked() and len(inputs)>1 and all(k=='file' and Path(p).suffix.lower() in IMAGE_EXTENSIONS for k,p in inputs):
                from PIL import Image,ImageOps
                pages=[]
                for _,path in inputs:
                    with Image.open(path) as page:pages.append(ImageOps.exif_transpose(page).convert('RGB'))
                sheet=Image.new('RGB',(max(page.width for page in pages),sum(page.height for page in pages)),'white')
                y=0
                for page in pages:
                    sheet.paste(page,(0,y))
                    y+=page.height
                path=str(Path(box.temp.name)/'Combined pages.png')
                sheet.save(path)
                inputs=[('file',path)]
            for kind,path in inputs:
                if kind=='text':
                    draft=parse_pasted_formula_text(path,'Imported Formula')
                    review=OCRImportDialog(parent=self,draft=draft,raw_text=path)
                    if review.exec()!=QDialog.Accepted:return
                    formulas.append(review.formula)
                    continue
                if Path(path).suffix.lower() in IMAGE_EXTENSIONS:
                    review=OCRImportDialog(path,self)
                    if review.exec()!=QDialog.Accepted:return
                    formulas.append(review.formula)
                else:
                    batch=import_formula_file(path)
                    if Path(path).suffix.lower()=='.pdf':
                        reviewed=[]
                        for formula in batch:
                            review=OCRImportDialog(path,self,draft=formula,raw_text='Embedded text / table extraction; check the source PDF.')
                            if review.exec()!=QDialog.Accepted:return
                            reviewed.append(review.formula)
                        batch=reviewed
                    formulas.extend(batch)
            if box.combine.isChecked() and len(formulas)>1:
                first,*rest=formulas
                for following in rest:
                    first.rows.extend(following.rows)
                    first.warnings.extend(following.warnings)
                formulas=[first]
            if not formulas:raise ValueError('No usable formula rows were detected.')
            if not self._match_imported_materials(formulas):return
            backed=set()
            for f in formulas:
                title=(f.name or 'Imported Formula').strip() or 'Imported Formula'
                if title not in backed:
                    self._backup_existing_title(title);backed.add(title)
            result=store_imported_formulas(self.db,formulas,create_missing_materials=False,overwrite_existing=True,kind=self.kind);ids=result.get('formula_ids') or []
            for fid in ids:
                if self.library_folder is not None and self.db.query('SELECT name FROM formulas WHERE id=?',(fid,))[0]['name'] not in result.get('overwritten',[]):
                    self.db.execute('UPDATE formulas SET folder_id=? WHERE id=?',(self.library_folder,fid))
                write_formula_txt(self.db,fid,self.data_dir)
            self.refresh_formulas(ids[-1] if ids else None);self.formulas_changed_callback and self.formulas_changed_callback()
            msg=f"Imported {result['formulas']} formula(s), normalized each to exactly 1000 active parts, and saved TXT recipe file(s) in user_data."
            if result.get('overwritten'):msg+=f"\nOverwrote {len(result['overwritten'])} same-title formula(s); the previous TXT version was copied to formula_backup."
            if result.get('unmatched'):msg+=f"\n{len(result['unmatched'])} material(s) are not in Inventory and remain as red Original choices."
            warnings=[w for f in formulas for w in f.warnings]
            if warnings: msg+='\n\nImport warnings:\n'+'\n'.join(warnings)
            QMessageBox.information(self,'Formula imported',msg)
        except Exception as e:QMessageBox.critical(self,'Formula import failed',str(e))

    def paste_formula(self):
        dlg=PasteFormulaDialog(self)
        if dlg.exec()!=QDialog.Accepted:return
        try:
            imported=parse_pasted_formula_text(dlg.text.toPlainText(),dlg.name.text())
            if not self._match_imported_materials([imported]):return
            self._backup_existing_title(imported.name)
            result=store_imported_formulas(self.db,[imported],create_missing_materials=False,overwrite_existing=True,kind=self.kind);ids=result.get('formula_ids') or []
            for fid in ids:
                if self.library_folder is not None and self.db.query('SELECT name FROM formulas WHERE id=?',(fid,))[0]['name'] not in result.get('overwritten',[]):
                    self.db.execute('UPDATE formulas SET folder_id=? WHERE id=?',(self.library_folder,fid))
                write_formula_txt(self.db,fid,self.data_dir)
            self.refresh_formulas(ids[-1] if ids else None);self.formulas_changed_callback and self.formulas_changed_callback()
            msg='Pasted formula normalized to 1000 parts and saved as TXT in user_data.'
            if result.get('overwritten'):msg+=' The previous same-title TXT was backed up first.'
            if result.get('unmatched'):msg+=f" {len(result['unmatched'])} material(s) are missing from Inventory and remain red."
            if imported.warnings: msg+='\n\nImport warnings:\n'+'\n'.join(imported.warnings)
            QMessageBox.information(self,'Formula pasted',msg)
        except Exception as e:QMessageBox.critical(self,'Paste Formula failed',str(e))

    def _match_imported_materials(self,formulas):
        from perfume_studio.services.formula_io import prepare_import_matches
        from perfume_studio.ui.import_matching import ImportMaterialMatchDialog
        pending=prepare_import_matches(self.db,formulas)
        return not pending or ImportMaterialMatchDialog(self.db,pending,self).exec()==QDialog.Accepted

    def export_formula(self):
        fid=self.formula.currentData()
        if not fid:return
        self.save_formula(show_message=False)
        default=(self.formula.currentText() or 'Formula')+'.txt'
        path,_=QFileDialog.getSaveFileName(self,'Export formula',default,'Formula TXT (*.txt)')
        if not path:return
        try:
            if not str(path).lower().endswith('.txt'):path=str(path)+'.txt'
            Path(path).write_text(formula_text_from_db(self.db,fid),encoding='utf-8')
            QMessageBox.information(self,'Exported','Exported as human-readable TXT using normalized active parts / 1000.')
        except Exception as e:QMessageBox.critical(self,'Export failed',str(e))

    def delete_formula(self):
        fid=self.formula.currentData();title=self.formula.currentText().strip()
        if fid and self.kind=='accord' and self.db.query('SELECT fi.id FROM formula_items fi JOIN materials m ON m.id=fi.material_id WHERE m.accord_formula_id=? LIMIT 1',(fid,)):
            QMessageBox.warning(self,'Accord in use','Remove this accord from the recipes using it before deleting it.');return
        if fid and QMessageBox.question(self,'Delete',f'Delete this {self.kind}?')==QMessageBox.Yes:
            backup_formula_txt(self.db,fid,self.data_dir)
            remove_managed_formula_file(self.db,fid,self.data_dir)
            self.db.execute('DELETE FROM formulas WHERE id=?',(fid,));self.refresh_formulas();self.formulas_changed_callback and self.formulas_changed_callback()

    def add_line(self,material_id=None,parts=0.0,at_row=None,material_name='',original_name='',disabled=False,allow_auto_match=True,selected_predilution_pct=None,manual_override_pct=None):
        if isinstance(material_id,bool):material_id=None
        if at_row is None:
            current=self.table.currentRow();r=current+1 if current>=0 else self.table.rowCount()
        else:r=max(0,min(int(at_row),self.table.rowCount()))
        self.table.insertRow(r);self.table.setCellWidget(r,self.COL_MATERIAL,self._new_combo(material_id,material_name,original_name,disabled,allow_auto_match,selected_predilution_pct))
        part_item=QTableWidgetItem(self._fmt_parts(parts));part_item.setData(Qt.UserRole,float(parts or 0));part_item.setToolTip(f'Exact parts: {float(parts or 0):.12g}');part_item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter);self.table.setItem(r,self.COL_PARTS,part_item)
        for c in range(self.COL_WEIGHT,len(self.HEADERS)):
            it=QTableWidgetItem('')
            it.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
            if c==self.COL_OVERRIDE:
                if manual_override_pct is not None:
                    try:
                        v=min(100.0,max(0.000001,float(manual_override_pct)));it.setData(Qt.UserRole,v);it.setText(f'{v:g}')
                    except Exception:it.setData(Qt.UserRole,None)
            else:
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r,c,it)
        if not self._loading:
            self.table.setCurrentCell(r,self.COL_PARTS);self.formula_changed()
        return r

    def remove_line(self):
        rows=sorted({x.row() for x in self.table.selectedIndexes()},reverse=True)
        old=self.table.blockSignals(True);loading=self._loading;self._loading=True
        try:
            for row in rows:self.table.removeRow(row)
        finally:self.table.blockSignals(old);self._loading=loading
        self.recalc();self.schedule_autosave()

    def clear_formula_cells(self,indexes):
        old=self.table.blockSignals(True)
        try:
            for idx in indexes:
                r,c=idx.row(),idx.column()
                if c==self.COL_MATERIAL:
                    combo=self.table.cellWidget(r,c)
                    if isinstance(combo,QComboBox):
                        original=str(combo.property('original_name') or '').strip()
                        if original and combo.findData(self.SKIP_SENTINEL)>=0:combo.setCurrentIndex(combo.findData(self.SKIP_SENTINEL))
                        else:combo.setCurrentIndex(0)
                elif c==self.COL_PARTS:
                    item=self.table.item(r,c)
                    if item:item.setText('');item.setData(Qt.UserRole,None)
                elif c==self.COL_OVERRIDE:
                    item=self.table.item(r,c)
                    if item:item.setText('');item.setData(Qt.UserRole,None)
        finally:self.table.blockSignals(old)
        self.formula_changed()

    def load_formula(self):
        fid=self.formula.currentData();self._loading=True;self.autosave_timer.stop();self.table.setRowCount(0)
        try:
            if not fid:
                self.formula_note.blockSignals(True);self.formula_note.clear();self.formula_note.blockSignals(False)
            if fid:
                f=self.db.query('SELECT * FROM formulas WHERE id=?',(fid,))[0]
                self.batch.blockSignals(True);self.loadpct.blockSignals(True);self.formula_note.blockSignals(True)
                self.batch.setValue(float(f['batch_g']));self.loadpct.setValue(float(f['fragrance_load_pct']));self.formula_note.setText(f['notes'] or '')
                self.batch.blockSignals(False);self.loadpct.blockSignals(False);self.formula_note.blockSignals(False)
                items=self.db.query("""SELECT fi.*, COALESCE(m.name,NULLIF(TRIM(fi.material_name),''),NULLIF(TRIM(fi.original_material_name),''),'') AS display_name
                                       FROM formula_items fi LEFT JOIN materials m ON m.id=fi.material_id
                                       WHERE fi.formula_id=? ORDER BY fi.parts DESC,fi.sort_order,fi.id""",(fid,))
                for x in items:
                    original=(x['original_material_name'] or x['material_name'] or x['display_name'] or '').strip()
                    selected=(x['display_name'] or x['material_name'] or original).strip()
                    self.add_line(x['material_id'],x['parts'],at_row=self.table.rowCount(),material_name=selected,
                                  original_name=original,disabled=bool(x['disabled']),allow_auto_match=False,selected_predilution_pct=x['selected_predilution_pct'],
                                  manual_override_pct=x['manual_override_pct'] if 'manual_override_pct' in x.keys() else None)
            if fid and self.table.rowCount()==0:self.add_line(at_row=0)
        finally:self._loading=False
        self.recalc()
        self._saved_signature=self._signature()
        if self.active_formula_changed_callback:self.active_formula_changed_callback()

    def formula_changed(self,*args):
        if self._loading:return
        if args and isinstance(args[0],QTableWidgetItem):
            item=args[0]
            if item.column()==self.COL_PARTS:
                try:item.setData(Qt.UserRole,float(item.text().strip().replace(',','.')) if item.text().strip() else None)
                except Exception:item.setData(Qt.UserRole,None)
            elif item.column()==self.COL_OVERRIDE:
                text=item.text().strip().replace(',','.')
                try:
                    v=float(text) if text else None
                    if v is not None:v=min(100.0,max(0.000001,v))
                    item.setData(Qt.UserRole,v)
                except Exception:item.setData(Qt.UserRole,None)
        self.recalc();self.schedule_autosave()

    def _neat_inventory_map(self):
        out={}
        for m in self._material_rows:
            opts=self._predilution_options(m)
            if not any(abs(x-100.0)<1e-9 for x in opts):continue
            key=str(m['name'] or '').casefold();candidate=FormulaLine(m['id'],m['name'],0.0,100.0,float(m['unit_cost_per_g'] or 0),float(m['stock_g'] or 0),True)
            if key not in out or candidate.stock_g>out[key].stock_g:out[key]=candidate
        return out

    def _clear_row_style(self,r):
        combo=self.table.cellWidget(r,self.COL_MATERIAL)
        if isinstance(combo,QComboBox):
            combo.setStyleSheet('QComboBox, QLineEdit { font-style: italic; }' if combo.property('inferred_match') else '')
            combo.ensurePolished();combo.setToolTip(combo.property('match_tooltip') or '')
        for c in range(1,len(self.HEADERS)):
            item=self.table.item(r,c)
            if item:
                if c>=self.COL_WEIGHT:item.setText('')
                item.setForeground(QBrush());item.setBackground(QBrush())

    def _color_row(self,r,color,tooltip=''):
        combo=self.table.cellWidget(r,self.COL_MATERIAL)
        if isinstance(combo,QComboBox):
            background=f'background: {self.palette().color(QPalette.AlternateBase).name()};' if color==self.GRAY else ''
            italic='italic' if combo.property('inferred_match') else 'normal'
            combo.setStyleSheet(f'QComboBox {{ color: {color}; font-weight: 600; font-style: {italic}; {background} }} QLineEdit {{ font-style: {italic}; }}')
            combo.ensurePolished()
            if tooltip:combo.setToolTip('\n'.join(x for x in [combo.property('match_tooltip'),tooltip] if x))
        for c in range(1,len(self.HEADERS)):
            item=self.table.item(r,c)
            if item:
                item.setForeground(QBrush(QColor(color)))
                if color==self.GRAY:item.setBackground(self.palette().brush(QPalette.AlternateBase))

    def recalc(self,*args):
        if self._loading or self._recalculating:return
        self._recalculating=True
        try:
            records=self.current_records();enabled=[x for x in records if not x['disabled'] and x['line'] is not None]
            lines=[x['line'] for x in enabled]
            plan=calculate_manufacturing_plan(lines,self.batch.value(),self.loadpct.value(),self._neat_inventory_map(),self._solvent_price_per_g())
            threshold=setting_number(self.db,'low_weight_threshold_mg',5)
            self.last_plan=plan
            self.last_cost=batch_cost(plan.cost_total,len(enabled),bool(setting_number(self.db,'bottling_enabled')),setting_number(self.db,'pipette_price'),setting_number(self.db,'bottle_price'))
            total_cost=self.last_cost.total
            self.cost_summary.setToolTip(f'Materials: {plan.material_cost_total:.2f}\nSolvent: {plan.solvent_cost:.2f}\nPipettes ({len(enabled)}): {self.last_cost.pipettes:.2f}\nBottle: {self.last_cost.bottle:.2f}')
            self.table.blockSignals(True)
            low_weight=[]
            try:
                for r in range(self.table.rowCount()):self._clear_row_style(r)
                for rec in records:
                    if rec['disabled']:
                        self._color_row(rec['row'],self.GRAY,'This formula material is intentionally not used in the current making plan.')
                for rec,x in zip(enabled,plan.lines):
                    r=rec['row'];mg=None if x.weight_g is None else x.weight_g*1000.0
                    values={
                        self.COL_WEIGHT:self._fmt_weight_mg(mg),
                        self.COL_INV:'' if x.inventory_concentration_pct is None else f'{x.inventory_concentration_pct:g}',
                        self.COL_OVERRIDE:(f'{rec.get("manual_override_pct"):g}' if rec.get('manual_override_pct') is not None else (f'{x.used_concentration_pct:g}' if x.forced_neat and x.used_concentration_pct is not None else '')),
                        self.COL_COST:'' if x.cost is None else f'{x.cost:.2f}',
                    }
                    for c,text in values.items():
                        item=self.table.item(r,c)
                        if item:item.setText(text)
                    if not x.inventory_available:
                        original=rec['original_name'] or rec['material_name']
                        self._color_row(r,self.RED,f'Original formula material: {original}. Not linked to Inventory. Choose a substitute or Don’t use from the dropdown.')
                    elif x.forced_neat:
                        self._color_row(r,self.RED,f'Too diluted at Inventory {x.inventory_concentration_pct:g}%; use 100% for this batch.')
                    elif mg is not None and 0 < mg < threshold:
                        low_weight.append((x.name,mg))
                        self._color_row(r,self.ORANGE,f'{self._fmt_weight_mg(mg)} mg is difficult to dose accurately. Consider a more diluted stock/override.')
            finally:self.table.blockSignals(False)

            if plan.current_strength_without_solvent_pct is None:
                self.current_strength.setText('Strength before solvent: —')
                self.solvent_summary.setText('Add — g solvent to match strength')
                suffix=' + unresolved material(s)' if plan.missing_inventory_names else ''
                self.cost_summary.setText(f'Total cost: {total_cost:.2f}{suffix}')
            else:
                self.current_strength.setText(f'Strength before solvent: {plan.current_strength_without_solvent_pct:.3f}%')
                self.solvent_summary.setText(f'Solvent to add: {self._fmt_g(plan.solvent_g)} g')
                self.cost_summary.setText(f'Total cost: {total_cost:.2f}')

            self.ingredient_summary.setText(f'{len(enabled)} active ingredients | {"1000" if records else "0"} parts')
            weight='?' if plan.weighed_material_total_g is None else f'{self._fmt_g(plan.weighed_material_total_g)} g'
            self.weight_summary.setText(f'Weight before solvent: {weight}')

            warnings=[]
            if plan.missing_inventory_names:warnings.append('Missing from Inventory: '+', '.join(plan.missing_inventory_names))
            if plan.forced_neat_count:warnings.append(f'{plan.forced_neat_count} row(s) require a 100% override to reach the requested strength.')
            if low_weight:warnings.append(f'{len(low_weight)} row(s) are below {threshold:g} mg; adjust the threshold in Settings.')
            self.warning.setText('   |   '.join(warnings));self.warning.setVisible(bool(warnings))
            self.warning.setStyleSheet('color:#d32f2f;font-weight:600;' if (plan.missing_inventory_names or plan.forced_neat_count) else ('color:#ef6c00;font-weight:600;' if low_weight else ''))
        finally:self._recalculating=False

    def save_formula(self,show_message=False):
        fid=self.formula.currentData()
        if not fid:return False
        records=self.current_records()
        if self._signature(records)==self._saved_signature:return True
        # Formula persistence and TXT export always use descending active Parts / 1000 order.
        records=sorted(enumerate(records),key=lambda pair:(-float(pair[1]['parts']),pair[0]))
        records=[rec for _old_index,rec in records]
        normalized=normalize_values_to_1000([x['parts'] for x in records]) if records else []
        try:
            if self.kind=='accord':
                from perfume_studio.services.accords import validate_accord_links
                validate_accord_links(self.db,fid,[rec['material_id'] for rec in records if not rec['disabled']])
            self.db.execute('UPDATE formulas SET batch_g=?,fragrance_load_pct=?,ifra_category=?,notes=? WHERE id=?',(self.batch.value(),self.loadpct.value(),'4',self.formula_note.text().strip(),fid))
            with self.db.connect() as conn:
                conn.execute('DELETE FROM formula_items WHERE formula_id=?',(fid,))
                for order,(rec,parts) in enumerate(zip(records,normalized)):
                    conn.execute("""INSERT INTO formula_items(formula_id,material_id,material_name,original_material_name,disabled,selected_predilution_pct,manual_override_pct,parts,sort_order)
                                    VALUES(?,?,?,?,?,?,?,?,?)""",
                                 (fid,rec['material_id'],rec['material_name'],rec['original_name'] or rec['material_name'],1 if rec['disabled'] else 0,rec.get('selected_predilution_pct'),rec.get('manual_override_pct'),parts,order))
            write_formula_txt(self.db,int(fid),self.data_dir)
            if self.kind=='accord':
                from perfume_studio.services.accords import sync_accord_materials
                sync_accord_materials(self.db)
            old_loading=self._loading;old_block=self.table.blockSignals(True);self._loading=True
            try:
                for rec,value in zip(records,normalized):
                    item=self.table.item(rec['row'],self.COL_PARTS)
                    if item:
                        item.setData(Qt.UserRole,value);item.setText(self._fmt_parts(value));item.setToolTip(f'Exact parts: {value:.12g}')
            finally:self._loading=old_loading;self.table.blockSignals(old_block)
            # Keep the editor stable. Storage/TXT stay sorted; reload applies the order.
            self._saved_signature=self._signature()
            self.recalc()
            if show_message:QMessageBox.information(self,'Saved','Formula saved as normalized 1000 active parts TXT.')
            if self.active_formula_changed_callback:self.active_formula_changed_callback()
            return True
        except Exception as e:
            if show_message:QMessageBox.critical(self,'Save failed',str(e))
            return False

class IFRATab(QWidget):
    'Category 4 analysis for the formula currently active in Formulator.'
    RED='#d32f2f'

    def __init__(self, db, formulator, data_dir: Path, imported_callback=None):
        super().__init__();self.db=db;self.formulator=formulator;self.data_dir=data_dir;self.imported_callback=imported_callback;self._running=False
        lay=QVBoxLayout(self)
        box=QGroupBox('IFRA 51 official data'); bl=QHBoxLayout(box)
        for text,fn in [('Reload bundled IFRA 51',self.reload_bundled),('Import Overview XLSX…',self.import_overview),('Import NCS Annex XLSX…',self.import_annex),('Open IFRA documentation',lambda:webbrowser.open('https://ifrafragrance.org/initiatives-positions/safe-use-fragrance-science/ifra-standards/ifra-standards-documentation'))]:
            b=QPushButton(text);b.clicked.connect(fn);bl.addWidget(b)
        lay.addWidget(box)

        row=QHBoxLayout();self.active_formula=QLabel('Active formula: —');self.active_formula.setStyleSheet('font-weight:600;')
        refresh=QPushButton('Refresh compliance');refresh.clicked.connect(self.run)
        row.addWidget(self.active_formula,1);row.addWidget(QLabel('Category 4'));row.addWidget(refresh);lay.addLayout(row)
        self.data_status=QLabel();lay.addWidget(self.data_status)
        self.status=QLabel();self.status.setWordWrap(True);lay.addWidget(self.status)

        self.table=QTableWidget(0,9)
        self.table.setHorizontalHeaderLabels(['Compliance','Status','IFRA Standard','Actual %','Max %','Excess (mg)','CAS','Type','Sources'])
        hdr=self.table.horizontalHeader()
        for c in range(8):hdr.setSectionResizeMode(c,QHeaderView.Interactive)
        hdr.setSectionResizeMode(8,QHeaderView.Interactive)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.table)
        self.refresh()

    def refresh(self):
        nstd=self.db.query('SELECT COUNT(*) n FROM ifra_standards')[0]['n'];nncs=self.db.query('SELECT COUNT(*) n FROM ncs_contributions')[0]['n'];aliases=self.db.query("SELECT COUNT(*) n FROM material_aliases WHERE source LIKE 'Bundled:%'")[0]['n']
        self.data_status.setText(f'Offline data loaded: {nstd} IFRA 51 standards | {nncs} NCS contribution rows | {aliases} fragrance-name aliases')
        self.run(save_current=False)

    def reload_bundled(self):
        try:
            data = resource_data_dir();result=load_bundled_ifra(self.db,data)
            if result:a={'standards':result['standards']};b={'ncs_contributions':result['ncs_contributions']}
            else:
                a=import_ifra_overview(self.db,data/'ifra-51st-amendment-ifra-standards-overview.xlsx')
                b=import_ncs_annex(self.db,data/'ifra-51st-amendment-annex-on-contributions-from-other-sources.xlsx')
            self.refresh();self.imported_callback and self.imported_callback()
            QMessageBox.information(self,'Bundled IFRA 51 reloaded',f"{a['standards']} standards; {b['ncs_contributions']} NCS contribution rows. No network request was used.")
        except Exception as e:QMessageBox.critical(self,'Bundled IFRA reload failed',str(e))

    def import_overview(self):
        p,_=QFileDialog.getOpenFileName(self,'IFRA Standards Overview','','Excel (*.xlsx)')
        if p:
            try:r=import_ifra_overview(self.db,p);self.refresh();self.imported_callback and self.imported_callback();QMessageBox.information(self,'Imported',str(r))
            except Exception as e:QMessageBox.critical(self,'Import failed',str(e))

    def import_annex(self):
        p,_=QFileDialog.getOpenFileName(self,'IFRA Annex','','Excel (*.xlsx)')
        if p:
            try:r=import_ncs_annex(self.db,p);self.refresh();self.imported_callback and self.imported_callback();QMessageBox.information(self,'Imported',str(r))
            except Exception as e:QMessageBox.critical(self,'Import failed',str(e))

    def run(self,*args,save_current=True):
        if self._running:return
        self._running=True
        try:
            fid=self.formulator.formula.currentData();name=self.formulator.formula.currentText().strip()
            if not fid:
                self.active_formula.setText('Active formula: —');self.table.setRowCount(0);self.status.setText('No active formula.');return
            self.active_formula.setText(f'Active formula: {name}')
            if save_current:self.formulator.save_formula(show_message=False)
            frows=self.db.query('SELECT batch_g,fragrance_load_pct FROM formulas WHERE id=?',(fid,))
            if not frows:return
            batch_g=float(frows[0]['batch_g'] or 0);strength=float(frows[0]['fragrance_load_pct'] or 0)
            try:res=check_formula(self.db,fid,'4')
            except Exception as e:QMessageBox.critical(self,'Compliance failed',str(e));return

            self.table.setRowCount(len(res));bad=0
            for r,x in enumerate(res):
                ratio=x.use_of_limit_pct
                if ratio==float('inf'):ratio_text='∞'
                else:ratio_text='—' if ratio is None else f'{ratio:.1f}%'
                excess=x.excess_mg(batch_g);excess_text='' if excess<=1e-12 else FormulatorTab._fmt_weight_mg(excess)
                vals=[ratio_text,x.status,x.name,fnum(x.actual_pct,6),'' if x.max_pct is None else fnum(x.max_pct,6),excess_text,x.cas,x.standard_type,'\n'.join(x.sources)]
                is_over=x.status in ('OVER','PROHIBITED') or ratio==float('inf') or (ratio is not None and ratio>100.0+1e-9)
                if is_over:bad+=1
                for c,v in enumerate(vals):
                    item=QTableWidgetItem(str(v));self.table.setItem(r,c,item)
                    if is_over:item.setForeground(QBrush(QColor(self.RED)))
                if is_over:
                    for c in range(self.table.columnCount()):
                        item=self.table.item(r,c)
                        if item:item.setBackground(QBrush(QColor('#ffebee')))

            from perfume_studio.services.accords import unresolved_constituents
            unresolved=len(unresolved_constituents(self.db,fid))
            detail=f'Active batch {batch_g:g} g at {strength:g}% finished strength. Results are sorted by percentage of the Category 4 limit used.'
            if bad:detail+=f' {bad} substance(s) exceed the limit; Excess (mg) is the excess restricted-substance mass in this finished batch.'
            if unresolved:detail+=f' {unresolved} active formula row(s) cannot be fully checked because Inventory/CAS identity is unresolved.'
            detail+=' This is a calculation aid, not IFRA certification.'
            self.status.setText(detail)
        finally:self._running=False


class SettingsTab(QWidget):
    """Currency-free costs, weighing and appearance."""
    open_database=Signal()
    def __init__(self,db,changed_callback=None):
        super().__init__();self.db=db;self.changed_callback=changed_callback
        layout=QVBoxLayout(self)
        box=QGroupBox('Cost');form=QFormLayout(box)
        self.solvent_price=QDoubleSpinBox();self.solvent_price.setRange(0,1e12);self.solvent_price.setDecimals(6)
        self.solvent_price.setValue(setting_number(db,'solvent_price_per_g'))
        form.addRow('Solvent price / g',self.solvent_price)
        self.bottling_enabled=QCheckBox('Enable bottling fee');self.bottling_enabled.setChecked(bool(setting_number(db,'bottling_enabled')))
        form.addRow(self.bottling_enabled)
        self.pipette_price=QDoubleSpinBox();self.pipette_price.setRange(0,1e12);self.pipette_price.setDecimals(2);self.pipette_price.setValue(setting_number(db,'pipette_price'))
        self.bottle_price=QDoubleSpinBox();self.bottle_price.setRange(0,1e12);self.bottle_price.setDecimals(2);self.bottle_price.setValue(setting_number(db,'bottle_price'))
        form.addRow('Pipette price / ingredient',self.pipette_price);form.addRow('Bottle price / batch',self.bottle_price)
        note=QLabel('Pipette price is multiplied by the number of active ingredient rows. One bottle price is added per batch. Suppressed ingredients incur no pipette fee. Use the same units as your Inventory prices.')
        note.setWordWrap(True);form.addRow(note);layout.addWidget(box)
        weighing=QGroupBox('Weighing');weighing_form=QFormLayout(weighing)
        self.low_weight_threshold=QDoubleSpinBox();self.low_weight_threshold.setRange(0,1e6);self.low_weight_threshold.setDecimals(2);self.low_weight_threshold.setSuffix(' mg')
        self.low_weight_threshold.setValue(setting_number(db,'low_weight_threshold_mg',5))
        self.low_weight_threshold.setSpecialValueText('Off')
        for field in [self.solvent_price,self.pipette_price,self.bottle_price,self.low_weight_threshold]:field.setMaximumWidth(240)
        weighing_form.addRow('Highlight weights below',self.low_weight_threshold);layout.addWidget(weighing)
        appearance=QGroupBox('Appearance');appearance_form=QFormLayout(appearance)
        self.dark_mode=QCheckBox('Dark mode');self.dark_mode.setChecked(bool(setting_number(db,'dark_mode')))
        appearance_form.addRow(self.dark_mode);layout.addWidget(appearance)
        self.database_button=QPushButton('Open Ingredient DB');self.database_button.clicked.connect(self.open_database.emit)
        reference=QGroupBox('Reference database');reference_layout=QVBoxLayout(reference);reference_layout.addWidget(self.database_button)
        layout.addWidget(reference);layout.addStretch()
        self.dark_mode.toggled.connect(self._save)
        for control in [self.solvent_price,self.pipette_price,self.bottle_price,self.low_weight_threshold]:control.valueChanged.connect(self._save)
        self.bottling_enabled.toggled.connect(self._save)
        self._enable_fee_fields()

    def _enable_fee_fields(self):
        self.pipette_price.setEnabled(self.bottling_enabled.isChecked());self.bottle_price.setEnabled(self.bottling_enabled.isChecked())

    def _save(self,*_):
        values={'solvent_price_per_g':self.solvent_price.value(),'bottling_enabled':int(self.bottling_enabled.isChecked()),
                'pipette_price':self.pipette_price.value(),'bottle_price':self.bottle_price.value(),'low_weight_threshold_mg':self.low_weight_threshold.value(),'dark_mode':int(self.dark_mode.isChecked())}
        self.db.executemany('INSERT INTO app_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',[(key,str(value)) for key,value in values.items()])
        self._enable_fee_fields()
        from perfume_studio.ui.theme import apply_theme
        apply_theme(QApplication.instance(),dark=self.dark_mode.isChecked())
        if self.changed_callback:self.changed_callback()


class MainWindow(QMainWindow):
    def __init__(self, db, data_dir: Path):
        super().__init__();self.db=db;self.data_dir=Path(data_dir);self.setWindowTitle('Perfume Studio');self.resize(1450,850)
        root=QWidget();layout=QVBoxLayout(root);layout.setContentsMargins(16,14,16,14);layout.setSpacing(14)
        tabs=QTabWidget();self.tabs=tabs;layout.addWidget(tabs);self.setCentralWidget(root)
        self.formulator=FormulatorTab(db,data_dir);self.inventory=InventoryTab(db,self.materials_changed);self.ifra=IFRATab(db,self.formulator,data_dir,self.inventory.ifra_data_changed)
        self.accords=FormulatorTab(db,data_dir,kind='accord');self._syncing_accords=False
        self.settings=SettingsTab(db,self._settings_changed)
        self._ifra_dirty=True
        self._ifra_timer=QTimer(self);self._ifra_timer.setSingleShot(True);self._ifra_timer.setInterval(120);self._ifra_timer.timeout.connect(self._update_ifra)
        self.formulator.materials_changed_callback=self.inventory.refresh
        self.formulator.formulas_changed_callback=self._queue_ifra
        self.formulator.active_formula_changed_callback=self._queue_ifra
        self.formulator.converted_to_accord_callback=self._converted_to_accord
        self.accords.formulas_changed_callback=self._accords_changed
        self.accords.active_formula_changed_callback=self._accords_changed
        self.analysis=AnalysisTab(db,self.formulator)
        tabs.addTab(self.formulator,'Formulator');tabs.addTab(self.analysis,'Analysis');tabs.addTab(self.ifra,'IFRA');tabs.addTab(self.inventory,'Inventory');tabs.addTab(self.accords,'Accord');tabs.addTab(self.settings,'Settings')
        from perfume_studio.ui.ingredient_database import IngredientDatabaseTab
        self.reference_dialog=QDialog(self);self.reference_dialog.setWindowTitle('Ingredient DB');self.reference_dialog.resize(1350,750)
        reference_layout=QVBoxLayout(self.reference_dialog)
        self.ingredient_database=IngredientDatabaseTab(db);reference_layout.addWidget(self.ingredient_database)
        self.settings.open_database.connect(self.show_database)
        tabs.currentChanged.connect(self._tab_changed)
        self._previous_tab=tabs.currentWidget()
        self._stock_names=[(m['id'],m['name']) for m in self.formulator._material_rows]
        from perfume_studio.ui.theme import apply_theme
        apply_theme(QApplication.instance(),dark=self.settings.dark_mode.isChecked())

    def show_database(self):
        self.ingredient_database.refresh();self.reference_dialog.show();self.reference_dialog.raise_();self.reference_dialog.activateWindow()

    def _settings_changed(self):
        self.formulator.recalc();self.accords.recalc()

    def _converted_to_accord(self,identifier):
        self.accords.save_formula(show_message=False)
        self._accords_changed();self.accords.refresh_formulas(identifier)
        self.tabs.setCurrentWidget(self.accords)

    def _accords_changed(self):
        if self._syncing_accords:return
        self._syncing_accords=True
        try:
            old_names=dict(getattr(self,'_stock_names',[]))
            self.formulator.refresh_material_combos();self.accords.refresh_material_combos()
            names=[(m['id'],m['name']) for m in self.formulator._material_rows]
            changed=[mid for mid,name in names if mid in old_names and old_names[mid]!=name]
            for mid in changed:
                for row in self.db.query('SELECT DISTINCT formula_id FROM formula_items WHERE material_id=?',(mid,)):
                    write_formula_txt(self.db,row['formula_id'],self.data_dir)
            self._stock_names=names;self._queue_ifra()
        finally:self._syncing_accords=False

    def _queue_ifra(self):
        self._ifra_dirty=True
        if self.tabs.currentWidget() is self.ifra:self._ifra_timer.start()

    def _update_ifra(self):
        if self._ifra_dirty and self.tabs.currentWidget() is self.ifra:
            self._ifra_dirty=False;self.ifra.refresh()

    def _tab_changed(self,index):
        previous=self._previous_tab;self._previous_tab=self.tabs.widget(index)
        if previous in (self.formulator,self.accords) and previous is not self._previous_tab:
            previous.autosave_timer.stop();previous.save_formula(show_message=False)
        if self._previous_tab in (self.formulator,self.accords):self._previous_tab.formula._update_text()
        if self.tabs.widget(index) is self.analysis:self.analysis.refresh()
        if self.tabs.widget(index) is self.ifra:
            self.formulator.save_formula(show_message=False);self._ifra_timer.stop();self._ifra_dirty=True;self._update_ifra()

    def materials_changed(self):
        self.formulator.refresh_material_combos()
        self.accords.refresh_material_combos()
        self.formulator.save_formula(show_message=False)
        names=[(m['id'],m['name']) for m in self.formulator._material_rows]
        if names!=self._stock_names:sync_all_formula_txt(self.db,self.data_dir)
        self._stock_names=names;self._queue_ifra()
