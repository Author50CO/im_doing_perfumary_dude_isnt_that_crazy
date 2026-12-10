"""Resolve a name, or enter one CAS and press OK. No second identity picker."""
from PySide6.QtCore import QObject,Signal,QRunnable,QThreadPool,Qt
from PySide6.QtWidgets import (
    QDialog,QVBoxLayout,QHBoxLayout,QLabel,QTableWidget,QTableWidgetItem,
    QComboBox,QLineEdit,QGroupBox,QDialogButtonBox,QHeaderView,QAbstractItemView,
)
from perfume_studio.services.resolution_candidates import get_resolution_candidates
from perfume_studio.services.cas_assignment import manual_cas_assignment,unique_cas_candidates


class LookupSignals(QObject):
    ready=Signal(int,object)


class OnlineLookup(QRunnable):
    def __init__(self,db,row,name):
        super().__init__();self.db=db;self.row=row;self.name=name;self.signals=LookupSignals()

    def run(self):
        try:rows=get_resolution_candidates(self.db,self.name,limit=8,allow_online=True)
        except Exception:rows=[]
        self.signals.ready.emit(self.row,rows)


class EnrichResolutionDialog(QDialog):
    COL_NAME=0;COL_MATCH=1;COL_CAS=2;COL_NOTES=3

    def __init__(self,db,unresolved_rows,parent=None):
        super().__init__(parent);self.db=db;self.unresolved_rows=unresolved_rows
        self.combos=[];self.manual={};self.pending=set();self.looked_up=set();self._closed=False
        self.setWindowTitle('Resolve CAS enrichment');self.resize(1150,600)
        layout=QVBoxLayout(self)
        info=QLabel('Choose a suggested match, or enter the material’s CAS manually below. Your Inventory name is kept. Unknown CAS numbers are retained in italics.')
        info.setWordWrap(True);layout.addWidget(info)
        self.table=QTableWidget(len(unresolved_rows),4)
        self.table.setHorizontalHeaderLabels(['Inventory name','Choose a match','CAS','Source / notes'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        header=self.table.horizontalHeader();header.setSectionResizeMode(QHeaderView.Interactive);header.setStretchLastSection(False)
        for col,width in enumerate([220,350,150,350]):self.table.setColumnWidth(col,width)
        for row,info in enumerate(unresolved_rows):
            for col,value in [(0,info['name']),(2,''),(3,'Choose a match or input a CAS.')]:self.table.setItem(row,col,QTableWidgetItem(value))
            combo=QComboBox();combo.setMaxVisibleItems(20);self.combos.append((combo,info))
            candidates=unique_cas_candidates(get_resolution_candidates(db,info['name'],limit=50,allow_online=False))
            combo.addItem('Choose a match…' if candidates else 'No local match — input CAS manually',None)
            for candidate in candidates:combo.addItem(self._candidate_label(candidate),candidate)
            combo.currentIndexChanged.connect(lambda _,r=row:self._combo_changed(r))
            self.table.setCellWidget(row,1,combo)
        layout.addWidget(self.table,1)
        box=QGroupBox('Input CAS manually');manual_layout=QVBoxLayout(box);fields=QHBoxLayout()
        self.cas_target=QComboBox()
        for row,info in enumerate(unresolved_rows):self.cas_target.addItem(info['name'],row)
        self.cas_search=QLineEdit();self.cas_search.setPlaceholderText('CAS number, e.g. 111-79-5')
        fields.addWidget(self.cas_target,1);fields.addWidget(self.cas_search,1);manual_layout.addLayout(fields)
        self.cas_status=QLabel('Enter CAS, then press OK. A known CAS is assigned directly.');self.cas_status.setWordWrap(True)
        manual_layout.addWidget(self.cas_status);layout.addWidget(box)
        self.cas_search.textChanged.connect(self._manual_changed)
        self.cas_target.currentIndexChanged.connect(self._target_changed)
        self.table.currentCellChanged.connect(self._sync_target)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        if unresolved_rows:self.table.selectRow(0)

    @staticmethod
    def _candidate_label(candidate):
        return f"{candidate.get('display_name') or candidate.get('principal_name')} | {candidate['cas']} | {candidate.get('score',0)*100:.0f}%"

    def _combo_changed(self,row):
        self.manual.pop(row,None)
        candidate=self.combos[row][0].currentData()
        self._show_assignment(row,candidate)
        if self.cas_target.currentData()==row:
            blocked=self.cas_search.blockSignals(True);self.cas_search.clear();self.cas_search.blockSignals(blocked)
            self.cas_status.setText('Match selected. Press OK to save.' if candidate else 'Enter CAS, then press OK.')

    def _show_assignment(self,row,candidate):
        cas=self.table.item(row,2);notes=self.table.item(row,3)
        cas.setText(candidate['cas'] if candidate else '')
        detail=(candidate.get('source','')+' — '+candidate.get('notes','')) if candidate else 'No match selected.'
        notes.setText(detail);notes.setToolTip(detail)
        font=cas.font();font.setItalic(bool(candidate and candidate.get('known') is False));cas.setFont(font)

    def _manual_changed(self,text):
        row=self.cas_target.currentData()
        if row is None:return
        if not text.strip():
            self.manual.pop(row,None);self._show_assignment(row,self.combos[row][0].currentData());return
        try:candidate=manual_cas_assignment(self.db,text,self.unresolved_rows[row]['name'])
        except ValueError as exc:
            self.manual.pop(row,None);self.cas_status.setText(str(exc));return
        self.manual[row]=candidate;self._show_assignment(row,candidate)
        self.cas_status.setText(f"CAS {candidate['cas']} found — press OK." if candidate['known'] else f"Unknown CAS {candidate['cas']} — will be kept in italics. Press OK.")

    def _target_changed(self,*_):
        row=self.cas_target.currentData();candidate=self.manual.get(row)
        blocked=self.cas_search.blockSignals(True);self.cas_search.setText(candidate['cas'] if candidate else '');self.cas_search.blockSignals(blocked)
        if candidate:self._manual_changed(candidate['cas'])
        else:self.cas_status.setText('Enter CAS, then press OK.')
        self._start_online(row)

    def _sync_target(self,row,*_):
        if row>=0:self.cas_target.setCurrentIndex(row)

    def showEvent(self,event):
        super().showEvent(event);self._start_online(self.cas_target.currentData())

    def _start_online(self,row):
        if not self.isVisible() or row is None or row in self.looked_up or len(self.pending)>=2:return
        if self.combos[row][0].count()>1:return
        self.looked_up.add(row);self.pending.add(row)
        worker=OnlineLookup(self.db,row,self.unresolved_rows[row]['name']);worker.signals.ready.connect(self._online_ready)
        QThreadPool.globalInstance().start(worker)

    def _online_ready(self,row,rows):
        self.pending.discard(row)
        if self._closed:return
        combo=self.combos[row][0];old=combo.blockSignals(True)
        try:
            for candidate in unique_cas_candidates(rows):combo.addItem(self._candidate_label(candidate),candidate)
        finally:combo.blockSignals(old)

    def selections(self):
        return [(info,self.manual.get(row) or combo.currentData()) for row,(combo,info) in enumerate(self.combos)
                if self.manual.get(row) or combo.currentData()]

    def accept(self):
        if self.cas_search.text().strip() and self.cas_target.currentData() not in self.manual:
            self.cas_status.setText('Correct the CAS number or clear it before pressing OK.');return
        self._closed=True;super().accept()

    def reject(self):self._closed=True;super().reject()
