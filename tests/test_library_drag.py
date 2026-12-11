import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt,QPoint,QPointF,QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from perfume_studio.database import Database
from perfume_studio.services.formula_library import create_folder
from perfume_studio.services.formula_text import write_formula_txt
from perfume_studio.ui.main_window import FormulatorTab

app=QApplication.instance() or QApplication([])


def library(tmp_path):
    db=Database(tmp_path/'drag.sqlite')
    a=create_folder(db,tmp_path,'A');b=create_folder(db,tmp_path,'B')
    child=create_folder(db,tmp_path,'Nested',a)
    fid=db.execute("INSERT INTO formulas(name,folder_id) VALUES('Recipe',?)",(child,))
    db.execute("INSERT INTO formula_items(formula_id,material_name,parts) VALUES(?,'Hedione',1000)",(fid,))
    write_formula_txt(db,fid,tmp_path)
    tab=FormulatorTab(db,tmp_path);tab.refresh_formulas(fid)
    browser=tab.formula;root=browser.root_menu;root.popup(QPoint(20,20));app.processEvents()
    return db,tab,browser,a,b,child,fid


def action(menu,kind,identifier):
    return next(a for a in menu.actions() if a.data() in ((kind,identifier),[kind,identifier]))


def open_folder(menu,identifier):
    entry=action(menu,'folder',identifier);child=entry.menu()
    child.popup(menu.mapToGlobal(menu.actionGeometry(entry).topRight()));app.processEvents()
    return child


def send_mouse(menu,event_type,position,button,buttons):
    event=QMouseEvent(event_type,QPointF(menu.mapFromGlobal(position)),QPointF(position),button,buttons,Qt.NoModifier)
    app.sendEvent(menu,event)


def drag(source,entry,target_menu,target_position):
    origin=source.mapToGlobal(source.actionGeometry(entry).center())
    send_mouse(source,QEvent.MouseButtonPress,origin,Qt.LeftButton,Qt.LeftButton)
    send_mouse(source,QEvent.MouseMove,target_position,Qt.NoButton,Qt.LeftButton)
    assert source.browser.dragging
    send_mouse(source,QEvent.MouseButtonRelease,target_position,Qt.LeftButton,Qt.NoButton)
    app.processEvents()


def test_drag_formula_out_of_nested_folder_to_another_folder(tmp_path):
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;source=open_folder(open_folder(root,a),nested)
    destination=root.mapToGlobal(root.actionGeometry(action(root,'folder',b)).center())
    drag(source,action(source,'formula',fid),root,destination)
    assert db.query('SELECT folder_id FROM formulas WHERE id=?',(fid,))[0]['folder_id']==b
    assert (tmp_path/'B/Recipe.txt').exists() and not (tmp_path/'A/Nested/Recipe.txt').exists()
    assert not browser.dragging and QApplication.overrideCursor() is None
    # Reopening repeatedly must not leave stale menu/source references behind.
    for _ in range(3):root.popup(QPoint(20,20));app.processEvents();root.close()
    browser.root_menu.close();tab.close()


def test_drag_folder_moves_nested_files_after_mouse_release(tmp_path):
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;source=open_folder(root,a)
    destination=root.mapToGlobal(root.actionGeometry(action(root,'folder',b)).center())
    drag(source,action(source,'folder',nested),root,destination)
    assert db.query('SELECT parent_id FROM formula_folders WHERE id=?',(nested,))[0]['parent_id']==b
    assert (tmp_path/'B/Nested/Recipe.txt').exists()
    assert db.query('SELECT relative_path FROM formula_files WHERE formula_id=?',(fid,))[0]['relative_path']=='B/Nested/Recipe.txt'
    browser.root_menu.close();tab.close()


def test_release_outside_menus_cancels_without_moving(tmp_path):
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;source=open_folder(open_folder(root,a),nested)
    drag(source,action(source,'formula',fid),root,QPoint(-500,-500))
    assert db.query('SELECT folder_id FROM formulas WHERE id=?',(fid,))[0]['folder_id']==nested
    assert QApplication.overrideCursor() is None
    root.close();browser.root_menu.close();tab.close()


def test_escape_cancels_drag_and_restores_cursor(tmp_path):
    from PySide6.QtTest import QTest
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;source=open_folder(open_folder(root,a),nested)
    entry=action(source,'formula',fid);origin=source.mapToGlobal(source.actionGeometry(entry).center())
    browser.remember_press(('formula',fid),origin)
    browser.track_drag(origin+QPoint(30,0),Qt.LeftButton)
    assert browser.dragging
    QTest.keyClick(source,Qt.Key_Escape);app.processEvents()
    assert not browser.dragging and QApplication.overrideCursor() is None
    assert db.query('SELECT folder_id FROM formulas WHERE id=?',(fid,))[0]['folder_id']==nested
    root.close();browser.root_menu.close();tab.close()


def test_menu_rebuild_retires_old_submenus_and_waits_during_drag(tmp_path):
    from perfume_studio.ui.formula_browser import LibraryMenu
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;root.close()
    for _ in range(10):
        browser.rebuild_menu();app.processEvents()
        assert len(root.findChildren(LibraryMenu))==2
    root.popup(QPoint(20,20));app.processEvents()
    source=open_folder(open_folder(root,a),nested)
    entry=action(source,'formula',fid);origin=source.mapToGlobal(source.actionGeometry(entry).center())
    browser.remember_press(('formula',fid),origin);browser.track_drag(origin+QPoint(30,0),Qt.LeftButton)
    browser.rebuild_menu()
    assert entry.text()=='Recipe' and source.isVisible()
    browser.cancel_drag();root.close();browser.root_menu.close();tab.close()


def test_drag_out_to_formula_bar_via_another_widget(tmp_path):
    from PySide6.QtWidgets import QWidget
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    browser.root_menu.close();tab.resize(1000,600);tab.show();app.processEvents()
    root=browser.root_menu;root.popup(browser.mapToGlobal(QPoint(0,browser.height())));app.processEvents()
    source=open_folder(open_folder(root,a),nested)
    origin=source.mapToGlobal(source.actionGeometry(action(source,'formula',fid)).center())
    send_mouse(source,QEvent.MouseButtonPress,origin,Qt.LeftButton,Qt.LeftButton)
    destination=browser.mapToGlobal(browser.rect().center())
    # The source popup does not receive this move/release. Real routing changes
    # the receiver while crossing menus; a zero-buttons forwarded move must not
    # erase a press that has not received its release yet.
    receiver=QWidget()
    send_mouse(receiver,QEvent.MouseMove,destination,Qt.NoButton,Qt.NoButton)
    assert browser.dragging and browser.property('rootDropTarget')
    send_mouse(receiver,QEvent.MouseButtonRelease,destination,Qt.LeftButton,Qt.NoButton)
    app.processEvents()
    assert db.query('SELECT folder_id FROM formulas WHERE id=?',(fid,))[0]['folder_id'] is None
    assert (tmp_path/'Recipe.txt').exists() and not (tmp_path/'A/Nested/Recipe.txt').exists()
    assert not browser.dragging and QApplication.overrideCursor() is None
    receiver.close();browser.root_menu.close();tab.close()


def test_drag_up_one_folder_then_into_another_folder(tmp_path):
    from PySide6.QtWidgets import QWidget
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;parent=open_folder(root,a);source=open_folder(parent,nested)
    origin=source.mapToGlobal(source.actionGeometry(action(source,'formula',fid)).center())
    send_mouse(source,QEvent.MouseButtonPress,origin,Qt.LeftButton,Qt.LeftButton)
    target=next(entry for entry in source.actions() if entry.data() in [('drop_parent',a),['drop_parent',a]])
    destination=source.mapToGlobal(source.actionGeometry(target).center())
    receiver=QWidget()
    send_mouse(receiver,QEvent.MouseMove,destination,Qt.NoButton,Qt.LeftButton)
    send_mouse(receiver,QEvent.MouseButtonRelease,destination,Qt.LeftButton,Qt.NoButton);app.processEvents()
    assert (tmp_path/'A/Recipe.txt').exists()
    root.popup(QPoint(20,20));app.processEvents();source=open_folder(root,a)
    destination=root.mapToGlobal(root.actionGeometry(action(root,'folder',b)).center())
    drag(source,action(source,'formula',fid),root,destination)
    assert (tmp_path/'B/Recipe.txt').exists() and not (tmp_path/'A/Recipe.txt').exists()
    receiver.close();browser.root_menu.close();tab.close()


def test_drag_into_folder_from_root_via_window_events(tmp_path):
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    db.execute('UPDATE formulas SET folder_id=NULL WHERE id=?',(fid,));write_formula_txt(db,fid,tmp_path)
    root=browser.root_menu;root.close();root.popup(QPoint(20,20));app.processEvents()
    origin=root.mapToGlobal(root.actionGeometry(action(root,'formula',fid)).center())
    destination=root.mapToGlobal(root.actionGeometry(action(root,'folder',b)).center())
    send_mouse(root,QEvent.MouseButtonPress,origin,Qt.LeftButton,Qt.LeftButton)
    receiver=root.windowHandle()
    move=QMouseEvent(QEvent.MouseMove,QPointF(root.mapFromGlobal(destination)),QPointF(destination),Qt.NoButton,Qt.LeftButton,Qt.NoModifier)
    app.sendEvent(receiver,move)
    release=QMouseEvent(QEvent.MouseButtonRelease,QPointF(root.mapFromGlobal(destination)),QPointF(destination),Qt.LeftButton,Qt.NoButton,Qt.NoModifier)
    app.sendEvent(receiver,release);app.processEvents()
    assert (tmp_path/'B/Recipe.txt').exists() and not (tmp_path/'Recipe.txt').exists()
    browser.root_menu.close();tab.close()


def test_menu_restores_source_folder_for_consecutive_moves(tmp_path):
    from perfume_studio.ui.formula_browser import LibraryMenu
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    second=db.execute("INSERT INTO formulas(name,folder_id) VALUES('Second',?)",(nested,))
    db.execute("INSERT INTO formula_items(formula_id,material_name,parts) VALUES(?,'Linalool',1000)",(second,))
    write_formula_txt(db,second,tmp_path)
    root=browser.root_menu;source=open_folder(open_folder(root,a),nested)
    position=QPoint(root.pos())
    destination=root.mapToGlobal(root.actionGeometry(action(root,'folder',b)).center())
    drag(source,action(source,'formula',fid),root,destination)
    assert root.isVisible() and root.pos()==position
    restored=next(menu for menu in root.findChildren(LibraryMenu) if menu.folder_id==nested and menu.isVisible())
    assert action(restored,'formula',second).text()=='Second'
    assert not any(entry.data() in [('formula',fid),['formula',fid]] for entry in restored.actions())
    target=next(entry for entry in root.actions() if entry.data() in [('drop_root',None),['drop_root',None]])
    drag(restored,action(restored,'formula',second),root,root.mapToGlobal(root.actionGeometry(target).center()))
    assert root.isVisible()
    assert db.query('SELECT folder_id FROM formulas WHERE id=?',(second,))[0]['folder_id'] is None
    assert (tmp_path/'B/Recipe.txt').exists() and (tmp_path/'Second.txt').exists()
    assert any(menu.folder_id==nested and menu.isVisible() for menu in root.findChildren(LibraryMenu))
    browser.root_menu.close();tab.close()


def test_escape_still_dismisses_restored_menu(tmp_path):
    from PySide6.QtTest import QTest
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;source=open_folder(open_folder(root,a),nested)
    target=next(entry for entry in root.actions() if entry.data() in [('drop_root',None),['drop_root',None]])
    drag(source,action(source,'formula',fid),root,root.mapToGlobal(root.actionGeometry(target).center()))
    assert root.isVisible()
    QTest.keyClick(root,Qt.Key_Escape);app.processEvents()
    assert not root.isVisible()
    tab.close()


def test_moves_never_hide_show_or_replace_open_menu_windows(tmp_path):
    from PySide6.QtTest import QSignalSpy
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    second=db.execute("INSERT INTO formulas(name,folder_id) VALUES('Second',?)",(nested,))
    write_formula_txt(db,second,tmp_path)
    browser.root_menu.close();tab.resize(1000,600);tab.show();app.processEvents()
    root=browser.root_menu;root.popup(browser.mapToGlobal(QPoint(0,browser.height())));app.processEvents()
    parent=open_folder(root,a);source=open_folder(parent,nested)
    menus=[root,parent,source]
    spies=[(QSignalSpy(menu.aboutToHide),QSignalSpy(menu.aboutToShow)) for menu in menus]
    handles=[int(menu.winId()) for menu in menus]
    untouched=action(source,'formula',second)
    destination=browser.mapToGlobal(browser.rect().center())
    drag(source,action(source,'formula',fid),root,destination)
    assert all(menu.isVisible() for menu in menus)
    assert [int(menu.winId()) for menu in menus]==handles
    assert all(hide.count()==0 and show.count()==0 for hide,show in spies)
    assert action(source,'formula',second) is untouched
    added=action(root,'formula',fid)
    assert root.rect().contains(root.actionGeometry(added).center())
    drag(source,untouched,root,destination)
    assert all(menu.isVisible() for menu in menus)
    assert all(hide.count()==0 and show.count()==0 for hide,show in spies)
    assert [int(menu.winId()) for menu in menus]==handles
    assert all(row['folder_id'] is None for row in db.query('SELECT folder_id FROM formulas'))
    browser.root_menu.close();tab.close()


def test_retired_entries_survive_submenu_navigation_until_session_ends(tmp_path):
    from PySide6.QtCore import QCoreApplication
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    root=browser.root_menu;parent=open_folder(root,a);source=open_folder(parent,nested)
    target=next(entry for entry in root.actions() if entry.data() in [('drop_root',None),['drop_root',None]])
    drag(source,action(source,'formula',fid),root,root.mapToGlobal(root.actionGeometry(target).center()))
    assert browser._retired_entries
    browser.populate_once(parent,a)
    QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
    root.close();root.popup(QPoint(20,20));app.processEvents()
    assert not browser._retired_entries and action(root,'formula',fid)
    browser.root_menu.close();tab.close()


def test_in_place_moves_inside_toolbutton_popup_loop(tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QSignalSpy
    db,tab,browser,a,b,nested,fid=library(tmp_path)
    browser.root_menu.close();tab.resize(1000,600);tab.show();app.processEvents()
    second=db.execute("INSERT INTO formulas(name,folder_id) VALUES('Second',?)",(nested,))
    write_formula_txt(db,second,tmp_path)
    root=browser.root_menu;errors=[];completed=[]
    def organize():
        try:
            source=open_folder(open_folder(root,a),nested)
            hidden=QSignalSpy(root.aboutToHide);shown=QSignalSpy(root.aboutToShow)
            destination=browser.mapToGlobal(browser.rect().center())
            drag(source,action(source,'formula',fid),root,destination)
            drag(source,action(source,'formula',second),root,destination)
            assert root.isVisible() and source.isVisible()
            assert hidden.count()==0 and shown.count()==0
            completed.append(True)
        except BaseException as error:errors.append(error)
        finally:root.close()
    guard=QTimer();guard.setSingleShot(True);guard.timeout.connect(root.close);guard.start(4000)
    QTimer.singleShot(0,organize)
    browser.showMenu()  # Exercise the real InstantPopup nested event loop.
    guard.stop();app.processEvents()
    assert not errors,errors
    assert completed
    browser.root_menu.close();tab.close()
