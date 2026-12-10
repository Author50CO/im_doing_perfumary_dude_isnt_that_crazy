"""Cascading bookmark-style formula selector with right-click library actions."""
import json
from PySide6.QtCore import Signal,Qt,QMimeData,QPoint,QTimer
from PySide6.QtWidgets import QToolButton,QMenu,QStyle,QSizePolicy,QStylePainter,QStyleOptionToolButton,QApplication
from PySide6.QtGui import QPalette,QDrag,QPolygon,QPen
from perfume_studio.services.formula_library import folder_parts


class LibraryMenu(QMenu):
    def __init__(self,browser,folder_id=None,parent=None):
        super().__init__(parent);self.browser=browser;self.folder_id=folder_id
        self.setAcceptDrops(True);self._press=None;self._drag_item=None

    def mousePressEvent(self,event):
        action=self.actionAt(event.position().toPoint())
        self._press=event.position().toPoint()
        self._drag_item=action.data() if action else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if event.buttons() & Qt.LeftButton and self._press is not None and isinstance(self._drag_item,(tuple,list)):
            if (event.position().toPoint()-self._press).manhattanLength()>=QApplication.startDragDistance():
                payload=QMimeData();payload.setData('application/x-perfume-library-item',json.dumps(self._drag_item).encode())
                drag=QDrag(self);drag.setMimeData(payload);self._press=None
                drag.exec(Qt.MoveAction);return
        super().mouseMoveEvent(event)

    def dragEnterEvent(self,event):
        if event.mimeData().hasFormat('application/x-perfume-library-item'):event.acceptProposedAction()

    def dragMoveEvent(self,event):
        if not event.mimeData().hasFormat('application/x-perfume-library-item'):return
        action=self.actionAt(event.position().toPoint())
        if action:
            self.setActiveAction(action)
            if action.menu() and not action.menu().isVisible():
                child=action.menu();child.popup(self.mapToGlobal(self.actionGeometry(action).topRight()))
        event.acceptProposedAction()

    def dropEvent(self,event):
        if not event.mimeData().hasFormat('application/x-perfume-library-item'):return
        kind,identifier=json.loads(bytes(event.mimeData().data('application/x-perfume-library-item')).decode())
        target=self.actionAt(event.position().toPoint());destination=self.folder_id
        if target and isinstance(target.data(),(tuple,list)) and target.data()[0]=='folder':destination=target.data()[1]
        self.browser.request('move_folder' if kind=='folder' else 'move',identifier,destination)
        event.acceptProposedAction()

    def contextMenuEvent(self,event):
        action=self.actionAt(event.pos())
        kind,identifier=('folder',self.folder_id)
        if action and isinstance(action.data(),(tuple,list)):kind,identifier=action.data()
        menu=self.browser.context_menu(kind,identifier,self.folder_id)
        menu.exec(event.globalPos())


class FormulaBrowser(QToolButton):
    currentIndexChanged=Signal(int)
    aboutToChange=Signal()
    libraryAction=Signal(str,object,object)

    def __init__(self,db,parent=None):
        super().__init__(parent);self.db=db;self.entries=[];self.index=-1;self.folder_id=None
        self.setObjectName('formulaBrowser')
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setPopupMode(QToolButton.InstantPopup);self.setMinimumWidth(300)
        self.setToolTip('Browse formulas and folders. Right-click for copy, rename, move, export, or remove.')
        self.root_menu=LibraryMenu(self,parent=self);self.setMenu(self.root_menu)
        self.root_menu.aboutToShow.connect(self.rebuild_menu);self._update_text()

    def currentData(self):return self.entries[self.index][1] if 0<=self.index<len(self.entries) else None
    def currentText(self):return self.entries[self.index][0] if 0<=self.index<len(self.entries) else ''
    def count(self):return len(self.entries)
    def currentIndex(self):return self.index

    def paintEvent(self,event):
        option=QStyleOptionToolButton();self.initStyleOption(option)
        title=option.text;option.text=''
        painter=QStylePainter(self);painter.drawComplexControl(QStyle.CC_ToolButton,option)
        painter.setPen(self.palette().color(QPalette.ButtonText))
        label=self.fontMetrics().elidedText(title,Qt.ElideMiddle,max(0,self.width()-38))
        painter.drawText(self.rect().adjusted(12,0,-24,0),Qt.AlignLeft|Qt.AlignVCenter,label)
        painter.setPen(QPen(self.palette().color(QPalette.ButtonText),2))
        x=self.width()-18;y=self.height()//2
        painter.drawPolyline(QPolygon([QPoint(x-4,y-2),QPoint(x,y+2),QPoint(x+4,y-2)]))
    def findData(self,data):return next((i for i,entry in enumerate(self.entries) if entry[1]==data),-1)
    def clear(self):self.entries=[];self.index=-1;self._update_text()
    def addItem(self,text,data):
        self.entries.append((text,data))
        if self.index<0:self.index=0;self._update_text()

    def setCurrentIndex(self,index):
        if index==self.index:return
        if not self.signalsBlocked():self.aboutToChange.emit()
        self.index=index;self._update_text()
        if not self.signalsBlocked():self.currentIndexChanged.emit(index)

    def _update_text(self):
        fid=self.currentData();prefix=''
        if fid:
            rows=self.db.query('SELECT folder_id FROM formulas WHERE id=?',(fid,))
            if rows:
                parts=folder_parts(self.db,rows[0]['folder_id']);prefix=' / '.join(parts)+' / ' if parts else ''
        self.setText(prefix+self.currentText() if fid else 'Formula library — create or import a formula')

    def request(self,operation,identifier=None,folder_id=None):
        self.root_menu.close()
        QTimer.singleShot(0,lambda:self.libraryAction.emit(operation,identifier,folder_id))

    def rebuild_menu(self):
        self.root_menu.clear();self.populate(self.root_menu,None)

    def populate(self,menu,folder_id):
        for label,operation in [('New formula…','new'),('New folder…','new_folder'),('Import formula…','import'),('Paste formula…','paste')]:
            action=menu.addAction(label);action.triggered.connect(lambda _=False,op=operation,folder=folder_id:self.request(op,None,folder))
        menu.addSeparator()
        for row in self.db.query('SELECT * FROM formula_folders WHERE parent_id IS ? ORDER BY name COLLATE NOCASE',(folder_id,)):
            child=LibraryMenu(self,row['id'],menu);child.setTitle(row['name'])
            child.setIcon(self.style().standardIcon(QStyle.SP_DirIcon))
            child.menuAction().setData(('folder',row['id']));menu.addMenu(child)
            child.aboutToShow.connect(lambda m=child,folder=row['id']:self.populate_once(m,folder))
        rows=self.db.query('SELECT id,name FROM formulas WHERE folder_id IS ? ORDER BY name COLLATE NOCASE',(folder_id,))
        for row in rows:
            action=menu.addAction(row['name']);action.setData(('formula',row['id']));action.setCheckable(True)
            action.setIcon(self.style().standardIcon(QStyle.SP_FileIcon))
            action.setChecked(row['id']==self.currentData())
            action.triggered.connect(lambda _=False,fid=row['id']:self.setCurrentIndex(self.findData(fid)))

    def populate_once(self,menu,folder_id):
        menu.clear();self.populate(menu,folder_id)

    def context_menu(self,kind,identifier,folder_id=None):
        menu=QMenu(self)
        if kind=='formula':
            for label,op in [('Copy…','copy'),('Rename…','rename'),('Export TXT…','export'),('Remove','remove')]:
                action=menu.addAction(label);action.triggered.connect(lambda _=False,operation=op:self.request(operation,identifier,folder_id))
        else:
            for label,op in [('New formula…','new'),('New folder…','new_folder')]:
                action=menu.addAction(label);action.triggered.connect(lambda _=False,operation=op:self.request(operation,None,identifier))
            if identifier is not None:
                menu.addSeparator()
                for label,op in [('Rename folder…','rename_folder'),('Remove empty folder','remove_folder')]:
                    action=menu.addAction(label);action.triggered.connect(lambda _=False,operation=op:self.request(operation,identifier,identifier))
        return menu
