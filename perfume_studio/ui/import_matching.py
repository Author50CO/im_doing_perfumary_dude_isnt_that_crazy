"""Per-import stock choices; never teaches name-to-CAS aliases."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QLabel,QTableWidget,QTableWidgetItem,
    QComboBox,QCompleter,QHeaderView,QDialogButtonBox)


class ImportMaterialMatchDialog(QDialog):
    def __init__(self,db,pending,parent=None):
        super().__init__(parent);self.pending=pending;self.combos=[]
        self.setWindowTitle('Match imported ingredients');self.resize(1150,600)
        layout=QVBoxLayout(self)
        info=QLabel('These ingredients could not be matched clearly by CAS or name. Search your Inventory and choose a stock, '
                    'or explicitly keep the original unmatched. Choices apply only to this import. Cancel saves nothing.')
        info.setWordWrap(True);layout.addWidget(info)
        self.table=QTableWidget(len(pending),4);self.table.setHorizontalHeaderLabels(['Formula','Imported ingredient','CAS','Inventory stock'])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers);self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for col,width in enumerate([180,290,150,460]):self.table.setColumnWidth(col,width)
        stocks=db.list_materials()
        for r,(formula,row,match) in enumerate(pending):
            for col,value in enumerate([formula.name,row.name,row.cas or 'Not found']):
                item=QTableWidgetItem(value);item.setToolTip(match.reason);self.table.setItem(r,col,item)
            combo=QComboBox();combo.setEditable(True);combo.setInsertPolicy(QComboBox.NoInsert)
            combo.addItem('Choose Inventory stock…',None);combo.addItem('Keep original (unmatched)','unmatched')
            for stock in stocks:
                label=f"{'[Accord] ' if stock['accord_formula_id'] is not None else ''}{stock['name']} | CAS {stock['cas'] or 'not set'} | {stock['predilutions'] or stock['concentration_pct'] or 100}%"
                combo.addItem(label,int(stock['id']))
            completer=QCompleter(combo.model(),combo);completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains);completer.setCompletionMode(QCompleter.PopupCompletion);combo.setCompleter(completer)
            combo.currentIndexChanged.connect(self.validate);combo.editTextChanged.connect(self.validate)
            self.combos.append(combo);self.table.setCellWidget(r,3,combo)
        layout.addWidget(self.table,1)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        self.confirm=buttons.button(QDialogButtonBox.Ok);self.confirm.setText('Continue import')
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        self.validate()

    def validate(self,*_):
        valid=all(combo.currentData() is not None and combo.currentText()==combo.itemText(combo.currentIndex()) for combo in self.combos)
        if hasattr(self,'confirm'):self.confirm.setEnabled(valid)
        return valid

    def accept(self):
        if not self.validate():return
        for (_,row,_),combo in zip(self.pending,self.combos):
            choice=combo.currentData()
            row.matched_material_id=None if choice=='unmatched' else int(choice)
            row.match_method='manual unmatched' if choice=='unmatched' else 'manual stock'
        super().accept()
