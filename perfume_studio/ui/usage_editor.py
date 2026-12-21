"""Usage override editor in the material Details dialog."""
import math
from PySide6.QtGui import QPalette,QColor
from PySide6.QtWidgets import QWidget,QVBoxLayout,QFormLayout,QLabel,QLineEdit,QPushButton
from perfume_studio.services.ingredient_catalogue import cas_numbers
from perfume_studio.services.usage_overrides import FIELDS,usage_key,database_usage,read_override,validate_usage,write_override


class UsageEditor(QWidget):
    def __init__(self,db,material_id,name,cas,parent=None):
        super().__init__(parent);self.db=db;self.material_id=material_id;self.name=name
        layout=QVBoxLayout(self)
        hint=QLabel('Usage in parts per 1,000 of active perfume concentrate. Blank means unavailable.\nEdits are saved separately from scraped data and shared by materials with the same CAS.');hint.setWordWrap(True);layout.addWidget(hint)
        self.source=QLabel();self.source.setWordWrap(True);self.source.setOpenExternalLinks(True);layout.addWidget(self.source)
        form=QFormLayout();self.fields={}
        for key,label in zip(FIELDS,('Minimum','Maximum','Average (mean)','Median','Middle 50% - lower (Q1)','Middle 50% - upper (Q3)')):
            edit=QLineEdit();edit.setPlaceholderText('Unavailable');palette=edit.palette();palette.setColor(QPalette.PlaceholderText,QColor('#a5b4aa' if palette.base().color().lightness()<128 else '#65736a'));edit.setPalette(palette);self.fields[key]=edit;form.addRow(label,edit)
        layout.addLayout(form)
        revert=QPushButton('Revert to database defaults');revert.clicked.connect(self.revert);layout.addWidget(revert)
        footer=QLabel('Revert loads the current database values. Save applies changes; Cancel keeps existing values.');footer.setWordWrap(True);layout.addWidget(footer)
        layout.addStretch();self.load(cas)

    def load(self,cas):
        self.cas_value=cas
        cases=cas_numbers(cas);self.key=usage_key(cases,self.material_id)
        self.base=database_usage(self.db,cases,[self.name],self.material_id) or {}
        self.overrides=read_override(self.db,self.key)
        self.defaults={k:self.base.get(k) for k in FIELDS}
        if self.base.get('minimum_raw')=='trace' and self.defaults['minimum_pct'] is None:self.defaults['minimum_pct']=0
        self.display(dict(self.defaults,**self.overrides))
        import html
        source=html.escape(str(self.base.get('source','')),quote=True)
        self.source.setText(('Database: '+html.escape(str(self.base.get('provider','')))+f' - <a style="color:#64a8db" href="{source}">Open source</a>') if source.startswith(('https://','http://')) else 'No database usage statistics for this identity.')

        self.source.setToolTip(str(self.base.get('source','')))

    def display(self,values):
        for key,edit in self.fields.items():
            v=values.get(key);edit.setText('' if v is None else 'trace' if key=='minimum_pct' and v==0 else f'{v*10:.15g}')

    def revert(self):
        self.load(self.cas_value);self.load_defaults()

    def load_defaults(self):
        # A revert must follow newly enriched catalogue values as well.
        self.display(self.defaults)

    def pending(self):
        values={}
        for key,edit in self.fields.items():
            text=edit.text().strip().lower()
            try:v=None if not text else 0.0 if text=='trace' and key=='minimum_pct' else float(text)/10
            except ValueError:raise ValueError('Enter numeric parts, trace for minimum, or leave unavailable values blank.')
            values[key]=v
        same=lambda a,b:a is b or (a is not None and b is not None and math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12))
        changed={k:v for k,v in values.items() if not same(v,self.defaults.get(k))}
        if changed:validate_usage(values)
        return changed

    def save(self,values):write_override(self.db,self.key,values)
