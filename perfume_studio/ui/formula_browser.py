"""Cascading bookmark-style formula selector with right-click library actions."""
from PySide6.QtCore import Signal,Qt,QTimer,QPoint,QEvent
from PySide6.QtWidgets import QToolButton,QMenu,QStyle,QSizePolicy,QStylePainter,QStyleOptionToolButton,QApplication
from PySide6.QtGui import QPalette,QPolygon,QPen
from perfume_studio.services.formula_library import folder_parts


class LibraryMenu(QMenu):
    def __init__(self,browser,folder_id=None,parent=None):
        super().__init__(parent);self.browser=browser;self.folder_id=folder_id
        self.revision=-1
        self.setMouseTracking(True)

    def mousePressEvent(self,event):
        action=self.actionAt(event.position().toPoint())
        if event.button()==Qt.LeftButton:
            self.browser.remember_press(action.data() if action else None,event.globalPosition().toPoint())
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self.browser.track_drag(event.globalPosition().toPoint(),event.buttons()):
            event.accept();return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.LeftButton and self.browser.dragging:
            self.browser.finish_drag(event.globalPosition().toPoint());event.accept();return
        self.browser.cancel_drag();super().mouseReleaseEvent(event)

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape:self.browser.cancel_drag()
        super().keyPressEvent(event)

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

    def __init__(self,db,parent=None,kind='formula'):
        super().__init__(parent);self.db=db;self.entries=[];self.index=-1;self.folder_id=None
        self.kind=kind
        self._press=None;self._drag_item=None;self.dragging=False;self._drag_cursor=False
        self._retired_entries=[]
        self._revision=0
        self.setObjectName('formulaBrowser')
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setPopupMode(QToolButton.InstantPopup);self.setMinimumWidth(300)
        self.setToolTip('Drag between folders, or drop on this bar to move to the library root. Right-click for copy, rename, export, or remove.')
        self.root_menu=LibraryMenu(self,parent=self);self.setMenu(self.root_menu)
        self.root_menu.aboutToShow.connect(self.rebuild_menu);self._update_text()
        self.root_menu.aboutToHide.connect(self.cancel_drag)
        # Popup menus hand mouse ownership between windows as submenus open or
        # close. Observe the original application events, not just source-menu
        # callbacks, so a held drag survives crossing those window boundaries.
        QApplication.instance().installEventFilter(self)

    def eventFilter(self,watched,event):
        if self._press is not None:
            if event.type()==QEvent.MouseMove:
                if self.track_drag(event.globalPosition().toPoint(),Qt.LeftButton):return True
            elif event.type()==QEvent.MouseButtonRelease and event.button()==Qt.LeftButton:
                if self.dragging:
                    self.finish_drag(event.globalPosition().toPoint());return True
                self.cancel_drag()
            elif event.type()==QEvent.KeyPress and event.key()==Qt.Key_Escape:
                self.cancel_drag();self.root_menu.close();return True
            elif event.type()==QEvent.ApplicationDeactivate:self.cancel_drag();self.root_menu.close()
        return False

    def remember_press(self,item,position):
        self.cancel_drag()
        if isinstance(item,(tuple,list)) and len(item)==2 and item[0] in {'formula','folder'}:
            self._drag_item=tuple(item);self._press=position

    def cancel_drag(self):
        self._press=None;self._drag_item=None;self.dragging=False
        self.setProperty('rootDropTarget',False);self.update()
        if self._drag_cursor:QApplication.restoreOverrideCursor();self._drag_cursor=False

    def menu_at(self,position):
        # Deepest submenu wins where popup frame rectangles overlap.
        menus=[self.root_menu]+self.root_menu.findChildren(LibraryMenu)
        matches=[menu for menu in menus if menu.isVisible() and menu.rect().contains(menu.mapFromGlobal(position))]
        def depth(menu):
            value=0;parent=menu.parentWidget()
            while parent is not None:value+=1;parent=parent.parentWidget()
            return value
        return max(matches,key=depth) if matches else None

    def track_drag(self,position,buttons):
        if not buttons & Qt.LeftButton:
            return False
        if self._press is None or self._drag_item is None:return False
        if not self.dragging and (position-self._press).manhattanLength()<QApplication.startDragDistance():return False
        if not self.dragging:
            self.dragging=True;QApplication.setOverrideCursor(Qt.ClosedHandCursor);self._drag_cursor=True
        menu=self.menu_at(position)
        over_root=self.rect().contains(self.mapFromGlobal(position))
        if bool(self.property('rootDropTarget'))!=over_root:
            self.setProperty('rootDropTarget',over_root);self.update()
        if menu is not None:
            action=menu.actionAt(menu.mapFromGlobal(position))
            if menu.activeAction() is not action:menu.setActiveAction(action)
            if action is not None and action.menu() is not None and not action.menu().isVisible():
                child=action.menu();child.popup(menu.mapToGlobal(menu.actionGeometry(action).topRight()))
        return True

    def finish_drag(self,position):
        item=self._drag_item;menu=self.menu_at(position);destination=None
        over_bar=self.rect().contains(self.mapFromGlobal(position)) and self.isVisible()
        valid=(menu is not None or over_bar) and item is not None
        if valid and menu is not None:
            destination=menu.folder_id;action=menu.actionAt(menu.mapFromGlobal(position))
            data=action.data() if action is not None else None
            if isinstance(data,(tuple,list)) and len(data)==2 and data[0] in {'folder','drop_parent','drop_root'}:destination=data[1]
            if item[0]=='folder' and destination==item[1]:valid=False
        self.cancel_drag()
        if valid:self.request('move_folder' if item[0]=='folder' else 'move',item[1],destination,keep_open=True)
        else:self.root_menu.close()

    def currentData(self):return self.entries[self.index][1] if 0<=self.index<len(self.entries) else None
    def currentText(self):return self.entries[self.index][0] if 0<=self.index<len(self.entries) else ''
    def count(self):return len(self.entries)
    def currentIndex(self):return self.index

    def paintEvent(self,event):
        option=QStyleOptionToolButton();self.initStyleOption(option)
        title='Move to library root' if self.property('rootDropTarget') and self.dragging else option.text;option.text=''
        painter=QStylePainter(self);painter.drawComplexControl(QStyle.CC_ToolButton,option)
        painter.setPen(self.palette().color(QPalette.ButtonText))
        label=self.fontMetrics().elidedText(title,Qt.ElideMiddle,max(0,self.width()-38))
        painter.drawText(self.rect().adjusted(12,0,-24,0),Qt.AlignLeft|Qt.AlignVCenter,label)
        painter.setPen(QPen(self.palette().color(QPalette.ButtonText),2))
        x=self.width()-18;y=self.height()//2
        painter.drawPolyline(QPolygon([QPoint(x-4,y-2),QPoint(x,y+2),QPoint(x+4,y-2)]))
        if self.property('rootDropTarget'):
            painter.setPen(QPen(self.palette().color(QPalette.HighlightedText),2))
            painter.drawRoundedRect(self.rect().adjusted(1,1,-2,-2),4,4)
    def findData(self,data):return next((i for i,entry in enumerate(self.entries) if entry[1]==data),-1)
    def clear(self):self.entries=[];self.index=-1;self._revision+=1;self._update_text()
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
        noun='accord' if self.kind=='accord' else 'formula'
        self.setText(prefix+self.currentText() if fid else f'{noun.capitalize()} library — create or import an {noun}' if self.kind=='accord' else 'Formula library — create or import a formula')

    def request(self,operation,identifier=None,folder_id=None,*,keep_open=False):
        self.cancel_drag()
        if keep_open:
            def move_and_refresh():
                # The release must unwind first. Keep popup windows and all
                # unchanged actions alive while applying the resulting diff.
                self._revision+=1;self.libraryAction.emit(operation,identifier,folder_id)
                self.refresh_open_menus()
            QTimer.singleShot(0,self,move_and_refresh)
        else:
            self.root_menu.close()
            QTimer.singleShot(0,self,lambda:self.libraryAction.emit(operation,identifier,folder_id))

    def refresh_open_menus(self,extra=None):
        menus=[self.root_menu]+self.root_menu.findChildren(LibraryMenu)
        for menu in menus:
            if (not menu.isVisible() and menu is not extra) or menu.revision==self._revision:continue
            desired=[('folder',row['id'],row['name']) for row in self.db.query('SELECT id,name FROM formula_folders WHERE parent_id IS ? ORDER BY name COLLATE NOCASE',(menu.folder_id,))]
            desired += [('formula',row['id'],row['name']) for row in self.db.query('SELECT id,name FROM formulas WHERE folder_id IS ? AND kind=? ORDER BY name COLLATE NOCASE',(menu.folder_id,self.kind))]
            wanted={(kind,identifier) for kind,identifier,_ in desired};existing={}
            for action in menu.actions():
                data=action.data()
                if not isinstance(data,(tuple,list)) or len(data)!=2 or data[0] not in {'formula','folder'}:continue
                key=tuple(data)
                if key in wanted:existing[key]=action
                else:
                    menu.removeAction(action)
                    # Keep removed actions alive until the popup session ends:
                    # Qt may still hold its original pressed-action pointer.
                    self._retired_entries.append(action)
                    if action.menu() is not None:
                        child=action.menu();child.hide();child.setParent(self.root_menu,Qt.Popup)
                    else:action.setParent(self)
            before=None
            for kind,identifier,name in reversed(desired):
                key=(kind,identifier);action=existing.get(key)
                if action is None:
                    if kind=='folder':
                        child=LibraryMenu(self,identifier,menu);child.setTitle(name)
                        action=child.menuAction();action.setData(key)
                        action.setIcon(self.style().standardIcon(QStyle.SP_DirIcon))
                        child.aboutToShow.connect(lambda m=child,folder=identifier:self.populate_once(m,folder))
                    else:
                        from PySide6.QtGui import QAction
                        action=QAction(name,menu);action.setData(key);action.setCheckable(True)
                        action.setIcon(self.style().standardIcon(QStyle.SP_FileIcon))
                        action.triggered.connect(lambda _=False,fid=identifier:self.setCurrentIndex(self.findData(fid)))
                    menu.insertAction(before,action)
                if kind=='formula':action.setChecked(identifier==self.currentData())
                before=action
            menu.update()
            menu.revision=self._revision

    def rebuild_menu(self):
        if self.dragging:return
        for entry in self._retired_entries:
            child=entry.menu()
            if child is not None:child.setParent(None);child.deleteLater()
            else:entry.deleteLater()
        self._retired_entries=[]
        self.clear_menu(self.root_menu);self.populate(self.root_menu,None)

    @staticmethod
    def clear_menu(menu):
        # QMenu.clear() removes actions but retains parented submenu widgets.
        # Retire those widgets after the current event returns; never during a drag.
        children=[action.menu() for action in menu.actions() if action.menu() is not None]
        menu.clear()
        for child in children:
            child.hide();child.setParent(None);child.deleteLater()

    def populate(self,menu,folder_id):
        menu.revision=self._revision
        if folder_id is None:
            target=menu.addAction('Library root');target.setData(('drop_root',None))
        else:
            rows=self.db.query('SELECT parent_id FROM formula_folders WHERE id=?',(folder_id,))
            parent_id=rows[0]['parent_id'] if rows else None
            target=menu.addAction('↑ Parent folder' if parent_id is not None else '↑ Library root')
            target.setData(('drop_parent',parent_id))
        target.setToolTip('Drag a formula or folder here to move it out of this folder.')
        menu.addSeparator()
        noun='accord' if self.kind=='accord' else 'formula'
        for label,operation in [(f'New {noun}…','new'),('New folder…','new_folder'),(f'Import {noun}…','import')]:
            action=menu.addAction(label);action.triggered.connect(lambda _=False,op=operation,folder=folder_id:self.request(op,None,folder))
        menu.addSeparator()
        for row in self.db.query('SELECT * FROM formula_folders WHERE parent_id IS ? ORDER BY name COLLATE NOCASE',(folder_id,)):
            child=LibraryMenu(self,row['id'],menu);child.setTitle(row['name'])
            child.setIcon(self.style().standardIcon(QStyle.SP_DirIcon))
            child.menuAction().setData(('folder',row['id']));menu.addMenu(child)
            child.aboutToShow.connect(lambda m=child,folder=row['id']:self.populate_once(m,folder))
        rows=self.db.query('SELECT id,name FROM formulas WHERE folder_id IS ? AND kind=? ORDER BY name COLLATE NOCASE',(folder_id,self.kind))
        for row in rows:
            action=menu.addAction(row['name']);action.setData(('formula',row['id']));action.setCheckable(True)
            action.setIcon(self.style().standardIcon(QStyle.SP_FileIcon))
            action.setChecked(row['id']==self.currentData())
            action.triggered.connect(lambda _=False,fid=row['id']:self.setCurrentIndex(self.findData(fid)))

    def populate_once(self,menu,folder_id):
        if menu.revision==self._revision:return
        if self.dragging and menu.actions():self.refresh_open_menus(extra=menu);return
        self.clear_menu(menu);self.populate(menu,folder_id)

    def context_menu(self,kind,identifier,folder_id=None):
        menu=QMenu(self)
        if kind=='formula':
            for label,op in [('Copy…','copy'),('Rename…','rename'),('Export TXT…','export'),('Remove','remove')]:
                action=menu.addAction(label);action.triggered.connect(lambda _=False,operation=op:self.request(operation,identifier,folder_id))
            if self.kind=='formula':
                action=menu.addAction('Convert to accord');action.triggered.connect(lambda:self.request('convert_accord',identifier,folder_id))
        else:
            for label,op in [('New accord…' if self.kind=='accord' else 'New formula…','new'),('New folder…','new_folder')]:
                action=menu.addAction(label);action.triggered.connect(lambda _=False,operation=op:self.request(operation,None,identifier))
            if identifier is not None:
                menu.addSeparator()
                for label,op in [('Rename folder…','rename_folder'),('Remove empty folder','remove_folder')]:
                    action=menu.addAction(label);action.triggered.connect(lambda _=False,operation=op:self.request(operation,identifier,identifier))
        return menu
