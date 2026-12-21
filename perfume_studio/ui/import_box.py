from pathlib import Path
from html.parser import HTMLParser
from base64 import b64decode
from PySide6.QtGui import QImageReader,QIcon,QPixmap
from PySide6.QtCore import QSize,QUrl
from tempfile import TemporaryDirectory
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence,QShortcut,QImage
from PySide6.QtWidgets import (QApplication,QDialog,QVBoxLayout,QListWidget,QPushButton,
    QFileDialog,QDialogButtonBox,QInputDialog,QCheckBox,QListWidgetItem,QAbstractItemView,QLabel)

class ClipboardImages(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources=[]

    def handle_starttag(self,tag,attrs):
        src=dict(attrs).get('src','')
        if tag=='img' and src:self.sources.append(src)

class ImportBox(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.temp=TemporaryDirectory()
        self.serial=0
        self.setWindowTitle('Import formula')
        self.setAcceptDrops(True)
        layout=QVBoxLayout(self)
        layout.addWidget(QLabel('Drop files or paste images, copied files, or formula text.'))
        self.entries=QListWidget()
        self.entries.setIconSize(QSize(64,48))
        self.entries.setDragDropMode(QAbstractItemView.InternalMove)
        layout.addWidget(self.entries)
        self.combine=QCheckBox('Combine pages into one formula')
        layout.addWidget(self.combine)
        for title,action in [('Paste',self.paste),('Browse files',self.browse),('Remove selected',self.remove)]:
            button=QPushButton(title)
            button.clicked.connect(action)
            layout.addWidget(button)
        self.shortcut=QShortcut(QKeySequence.Paste,self)
        self.shortcut.activated.connect(self.paste)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(lambda:self.accept() if self.entries.count() else None)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add(self,value,kind='file'):
        item=QListWidgetItem(Path(value).name if kind=='file' else value.strip().splitlines()[0][:80])
        item.setData(Qt.UserRole,(kind,value))
        if kind=='file':
            reader=QImageReader(value)
            if reader.canRead() and reader.size().isValid():
                reader.setScaledSize(reader.size().scaled(64,48,Qt.KeepAspectRatio))
                item.setIcon(QIcon(QPixmap.fromImage(reader.read())))
        self.entries.addItem(item)

    def remove(self):
        if self.entries.currentRow()>=0:self.entries.takeItem(self.entries.currentRow())

    def browse(self):
        for path in QFileDialog.getOpenFileNames(self,'Import files')[0]:self.add(path)

    def paste(self):
        self.receive(QApplication.clipboard().mimeData())

    def receive(self,mime):
        if mime.hasHtml() and not mime.hasUrls():
            parser=ClipboardImages()
            parser.feed(mime.html())
            before=self.entries.count()
            for src in parser.sources:
                url=QUrl(src)
                if url.isLocalFile():
                    self.add(url.toLocalFile())
                elif src.startswith('data:image/') and ';base64,' in src:
                    try:image=QImage.fromData(b64decode(src.split(',',1)[1],validate=True))
                    except ValueError:continue
                    self.serial+=1
                    path=Path(self.temp.name)/f'Screenshot {self.serial}.png'
                    if image.save(str(path)):self.add(str(path))
            if self.entries.count()>before:return
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():self.add(url.toLocalFile())
        elif mime.hasImage():
            self.serial+=1
            path=Path(self.temp.name)/f'Screenshot {self.serial}.png'
            if QImage(mime.imageData()).save(str(path)):self.add(str(path))
        elif mime.text().strip():self.add(mime.text(),'text')

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() or event.mimeData().hasImage() or event.mimeData().hasText():event.acceptProposedAction()

    def dropEvent(self,event):
        self.receive(event.mimeData())
        event.acceptProposedAction()
