"""OCR -> normalized TXT -> explicit preview approval -> caller imports."""
from pathlib import Path
from PySide6.QtCore import Qt,QObject,Signal,QRunnable,QThreadPool,QTimer
from PySide6.QtGui import QPixmap,QTextOption
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QPlainTextEdit,
    QTabWidget,QSplitter,QScrollArea,QTableWidget,QTableWidgetItem,QHeaderView,
    QDialogButtonBox,QFileDialog,QMessageBox)
from perfume_studio.services.ocr_review import read_image_draft,normalized_txt,parse_review_txt
from perfume_studio.services.formula_io import normalize_values_to_1000


class OCRSignals(QObject):
    finished=Signal(object,str,str)


class OCRWorker(QRunnable):
    def __init__(self,path):
        super().__init__();self.path=path;self.signals=OCRSignals()

    def run(self):
        try:
            draft,raw=read_image_draft(self.path)
            self.signals.finished.emit(draft,raw,'')
        except Exception as error:self.signals.finished.emit(None,'',str(error))


class OCRImportDialog(QDialog):
    def __init__(self,path=None,parent=None,draft=None,raw_text=''):
        super().__init__(parent);self.path=path;self.draft=None;self.formula=None;self._closed=False
        self.setWindowTitle('Review OCR import');self.resize(1300,850)
        layout=QVBoxLayout(self)
        help_text=QLabel('OCR → normalized TXT → preview → import. Edit the TXT before importing. '
                        'Amounts stay as read; the preview shows conversion to 1000 active parts. '
                        'Nothing is saved until you click Import.')
        help_text.setWordWrap(True);layout.addWidget(help_text)
        heading=QHBoxLayout();heading.addWidget(QLabel('Formula name'));self.name=QLineEdit();heading.addWidget(self.name,1);layout.addLayout(heading)
        split=QSplitter(Qt.Horizontal);layout.addWidget(split,1)
        self.image=QLabel();self.image.setAlignment(Qt.AlignTop|Qt.AlignLeft)
        scroll=QScrollArea();scroll.setWidget(self.image);split.addWidget(scroll)
        if path and Path(path).suffix.lower()=='.pdf':scroll.setToolTip('Source PDF preview shows its first page. Check other pages in your PDF viewer.')
        if path:
            pixmap=QPixmap(str(path))
            if pixmap.isNull() and Path(path).suffix.lower()=='.pdf':
                import fitz
                with fitz.open(str(path)) as document:
                    if len(document):pixmap.loadFromData(document[0].get_pixmap().tobytes('png'))
            if not pixmap.isNull():self.image.setPixmap(pixmap);self.image.resize(pixmap.size())
        tabs=QTabWidget();self.text=QPlainTextEdit();self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setPlaceholderText('Ingredient\tAmount\tStock %\tCAS')
        self.raw=QPlainTextEdit();self.raw.setReadOnly(True);self.raw.setLineWrapMode(QPlainTextEdit.NoWrap)
        tabs.addTab(self.text,'Normalized TXT (editable)');tabs.addTab(self.raw,'Raw OCR');split.addWidget(tabs);split.setSizes([600,650])
        self.warnings=QPlainTextEdit();self.warnings.setReadOnly(True);self.warnings.setMaximumHeight(80);layout.addWidget(self.warnings)
        self.table=QTableWidget(0,5);self.table.setHorizontalHeaderLabels(['Ingredient','Read amount','Stock %','CAS','Active parts / 1000'])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers);self.table.setMaximumHeight(210)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for column,width in enumerate([350,150,100,150,190]):self.table.setColumnWidth(column,width)
        layout.addWidget(self.table)
        self.status=QLabel('Reading image…');self.status.setWordWrap(True);layout.addWidget(self.status)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        self.import_button=buttons.button(QDialogButtonBox.Ok);self.import_button.setText('Import');self.import_button.setEnabled(False)
        self.save_button=buttons.addButton('Save normalized TXT…',QDialogButtonBox.ActionRole);self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save_txt)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.setInterval(180);self.timer.timeout.connect(self.refresh_preview)
        self.text.textChanged.connect(self.timer.start);self.name.textChanged.connect(lambda *_:self.timer.start())
        self.finished.connect(self._finished)
        if draft is not None:self._loaded(draft,raw_text,'')
        elif path:
            self._worker=OCRWorker(path);self._worker.signals.finished.connect(self._loaded)
            QThreadPool.globalInstance().start(self._worker)

    def _finished(self,*_):self._closed=True;self.timer.stop()

    def _loaded(self,draft,raw,error):
        if self._closed:return
        if error:self.status.setText('OCR failed: '+error);return
        self.draft=draft;self.name.setText(draft.name);self.raw.setPlainText(raw)
        self.text.setPlainText(normalized_txt(draft));self.warnings.setPlainText('\n'.join(draft.warnings))
        self.save_button.setEnabled(True);self.timer.stop();self.refresh_preview()

    def refresh_preview(self):
        self.formula=None;self.import_button.setEnabled(False);self.table.setRowCount(0)
        if self.draft is None:return
        try:formula=parse_review_txt(self.text.toPlainText(),self.draft,self.name.text())
        except ValueError as error:self.status.setText(str(error));return
        first=max(180,max(self.text.fontMetrics().horizontalAdvance(row.name) for row in formula.rows)+20)
        option=self.text.document().defaultTextOption();tabs=[]
        for position in [first,first+100,first+200]:
            tab=QTextOption.Tab();tab.position=position;tab.type=QTextOption.LeftTab;tabs.append(tab)
        option.setTabs(tabs);self.text.document().setDefaultTextOption(option)
        active=[row.raw_value if row.source_is_active else row.raw_value*row.predilution_pct/100 for row in formula.rows]
        parts=normalize_values_to_1000(active)
        self.table.setRowCount(len(formula.rows))
        for i,(row,part) in enumerate(zip(formula.rows,parts)):
            for j,value in enumerate([row.name,f'{row.raw_value:.12g}',f'{row.predilution_pct:g}',row.cas,f'{part:.12g}']):
                self.table.setItem(i,j,QTableWidgetItem(value))
        self.formula=formula;self.import_button.setEnabled(True)
        self.status.setText(f'{len(formula.rows)} ingredients · read total {sum(row.raw_value for row in formula.rows):.12g} · active parts total {sum(parts):.12g}. Check the image before importing.')

    def accept(self):
        self.timer.stop();self.refresh_preview()
        if self.formula is not None:super().accept()

    def save_txt(self):
        path,_=QFileDialog.getSaveFileName(self,'Save normalized TXT',(self.name.text() or 'OCR formula')+'.txt','Text files (*.txt)')
        if path:
            try:Path(path).write_text(self.text.toPlainText(),encoding='utf-8')
            except OSError as error:QMessageBox.warning(self,'Could not save TXT',str(error))
