"""Read-only CAS-first browser for the same reference used by the application."""
import sqlite3
import json
from PySide6.QtCore import QTimer,Qt
from PySide6.QtWidgets import (
    QWidget,QVBoxLayout,QLineEdit,QLabel,QTableWidget,QTableWidgetItem,
    QAbstractItemView,QHeaderView,QDialog,QTextEdit,QDialogButtonBox,
)


class IngredientDatabaseTab(QWidget):
    HEADERS=['CAS','IFRA','NAMES','Source']

    def __init__(self,db):
        super().__init__();self.db=db
        layout=QVBoxLayout(self)
        self.search=QLineEdit();self.search.setPlaceholderText('Search CAS, ingredient name, synonym, or source…')
        layout.addWidget(self.search)
        self.status=QLabel();layout.addWidget(self.status)
        self.table=QTableWidget(0,4);self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setWordWrap(True);self.table.verticalHeader().setDefaultSectionSize(72)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for column,width in enumerate([130,390,450,320]):self.table.setColumnWidth(column,width)
        layout.addWidget(self.table)
        hint=QLabel('IFRA values refer to finished product; each rule includes its amendment. Double-click a row for full details. '
                    'Products without a CAS remain separate unresolved product records.')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.setInterval(180)
        self.timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda _:self.timer.start())
        self.table.cellDoubleClicked.connect(self.show_details)
        self.refresh()

    def refresh(self):
        term=self.search.text().strip()
        where='WHERE CAS LIKE ? ESCAPE \'\\\' OR NAMES LIKE ? ESCAPE \'\\\' OR Source LIKE ? ESCAPE \'\\\'' if term else ''
        escaped=term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        args=('%'+escaped+'%',)*3 if term else ()
        try:
            rows=self.db.query(f'SELECT CAS,IFRA,NAMES,Source FROM ingredients {where} ORDER BY CAS LIMIT 201',args)
            unresolved=self.db.query('SELECT count(*) n FROM unresolved_products')[0]['n']
        except sqlite3.OperationalError as exc:
            if 'no such table' not in str(exc):raise
            self.status.setText('Ingredient reference is not installed.');self.table.setRowCount(0);return
        self.table.setRowCount(min(200,len(rows)))
        for r,row in enumerate(rows[:200]):
            for col,key in enumerate(self.HEADERS):
                value=str(row[key] or '')
                item=QTableWidgetItem(value);item.setToolTip(value)
                self.table.setItem(r,col,item)
        self.status.setText(f'Showing {min(200,len(rows))} CAS entries'+(' (more available; narrow your search)' if len(rows)>200 else '')
                            +f' · {unresolved} source products have no CAS')

    def show_details(self,row,_column):
        if not self.table.item(row,0):return
        dialog=QDialog(self);dialog.setWindowTitle(self.table.item(row,0).text());dialog.resize(850,650)
        layout=QVBoxLayout(dialog);details=QTextEdit();details.setReadOnly(True)
        details.setPlainText('\n\n'.join(f'{key}\n{self.table.item(row,col).text()}' for col,key in enumerate(self.HEADERS)))
        properties=[]
        for product in self.db.query("""SELECT p.name,p.source,p.metadata_json FROM catalogue_products p
            JOIN catalogue_identifiers i ON i.product_id=p.id WHERE i.scheme='CAS' AND i.identifier=?""",(self.table.item(row,0).text(),)):
            meta=json.loads(product['metadata_json'])
            for field in ('Specific Gravity','density_range','Odor Life (Smelling Strip)','Tenacity on blotter'):
                value=meta.get(field)
                if value and any(c.isdigit() for c in str(value)):
                    properties.append(f"{product['name']} ({product['source']}) ? {field}: {value}")
            for field,claims in meta.get('pubchem_properties',{}).items():
                for claim in claims:
                    properties.append(f"{product['name']} ({product['source']}) ? {field}: {claim['value']}  {claim['url']}")
        if properties:
            details.setPlainText(details.toPlainText()+'\n\nPhysical properties and blotter life\n'+'\n'.join(dict.fromkeys(properties)))
        layout.addWidget(details)
        buttons=QDialogButtonBox(QDialogButtonBox.Close);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons)
        dialog.exec()
