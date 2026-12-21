from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox,QMenu,QInputDialog,QApplication,QTableWidget


def ensure_suppliers(db):
    db.execute('CREATE TABLE IF NOT EXISTS suppliers(name TEXT PRIMARY KEY COLLATE NOCASE)')
    db.execute("INSERT OR IGNORE INTO suppliers SELECT DISTINCT trim(supplier) FROM materials WHERE trim(coalesce(supplier,''))<>''")


class SupplierCombo(QComboBox):
    def __init__(self,db,parent=None,value=''):
        super().__init__(parent)
        self.db=db
        ensure_suppliers(db)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.reload(value)

    def reload(self,value=''):
        self.clear()
        self.addItem('')
        for row in self.db.query('SELECT name FROM suppliers ORDER BY name COLLATE NOCASE'):
            self.addItem(row['name'])
        if value and self.findText(value)<0:
            self.db.execute('INSERT OR IGNORE INTO suppliers VALUES(?)',(value,))
            self.addItem(value)
        self.setCurrentIndex(max(0,self.findText(value)))

    def text(self):
        return self.currentText()

    def setText(self,value):
        self.reload(value)

    def menu(self,point):
        menu=QMenu(self)
        add=menu.addAction('Add supplier...')
        rename=menu.addAction('Rename supplier...')
        rename.setEnabled(bool(self.currentText()))
        action=menu.exec(self.mapToGlobal(point))
        if action not in (add,rename):return
        old=self.currentText()
        value,ok=QInputDialog.getText(self,'Supplier','Supplier name',text=old if action==rename else '')
        value=value.strip()
        if not ok or not value:return
        if action==rename:
            with self.db.connect() as connection:
                connection.execute('INSERT OR IGNORE INTO suppliers VALUES(?)',(value,))
                connection.execute('UPDATE materials SET supplier=? WHERE supplier=? COLLATE NOCASE',(value,old))
                if value.casefold()!=old.casefold():connection.execute('DELETE FROM suppliers WHERE name=?',(old,))
            for widget in QApplication.allWidgets():
                if isinstance(widget,QTableWidget):
                    for column in range(widget.columnCount()):
                        header=widget.horizontalHeaderItem(column)
                        if header and header.text()=='Supplier':
                            blocked=widget.blockSignals(True)
                            try:
                                for row in range(widget.rowCount()):
                                    item=widget.item(row,column)
                                    if item and item.text().casefold()==old.casefold():item.setText(value)
                            finally:widget.blockSignals(blocked)
        else:self.db.execute('INSERT OR IGNORE INTO suppliers VALUES(?)',(value,))
        self.reload(value)
