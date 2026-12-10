"""A quiet, compact desktop palette for a working perfumery notebook."""
import os
import sys
from pathlib import Path
from PySide6.QtCore import QObject,QEvent,QTimer
from PySide6.QtGui import QColor,QFont,QFontDatabase,QPalette


def style_window_frame(widget,dark):
    """Theme Windows' native caption, which Qt stylesheets cannot reach."""
    if sys.platform!='win32' or widget.windowHandle() is None:return
    import ctypes
    from ctypes import wintypes
    dwm=ctypes.windll.dwmapi
    setter=dwm.DwmSetWindowAttribute
    setter.argtypes=[wintypes.HWND,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD]
    setter.restype=ctypes.c_long
    hwnd=int(widget.winId())
    enabled=ctypes.c_int(bool(dark))
    if setter(hwnd,20,ctypes.byref(enabled),ctypes.sizeof(enabled))!=0:
        setter(hwnd,19,ctypes.byref(enabled),ctypes.sizeof(enabled))
    # Explicit caption/text colors on Windows 11; older Windows ignores these.
    for attribute,value in [(35,0x000000 if dark else 0xffffffff),
                            (36,0xffffff if dark else 0xffffffff)]:
        color=wintypes.DWORD(value)
        setter(hwnd,attribute,ctypes.byref(color),ctypes.sizeof(color))
    position=ctypes.windll.user32.SetWindowPos
    position.argtypes=[wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.UINT]
    position(hwnd,None,0,0,0,0,0x0037)


class WindowFrameTheme(QObject):
    def eventFilter(self,widget,event):
        from PySide6.QtWidgets import QApplication,QWidget
        if event.type()==QEvent.Show and isinstance(widget,QWidget) and widget.isWindow():
            style_window_frame(widget,bool(QApplication.instance().property('dark_mode')))
            QTimer.singleShot(0,widget,lambda: style_window_frame(widget,bool(QApplication.instance().property('dark_mode'))))
        return False


def apply_theme(app,dark=False):
    if app.property('theme_applied') and app.property('dark_mode')==bool(dark):return
    app.setProperty('theme_applied',True);app.setProperty('dark_mode',bool(dark))
    if not hasattr(app,'_window_frame_theme'):
        app._window_frame_theme=WindowFrameTheme(app)
        app.installEventFilter(app._window_frame_theme)
    colors={
        '#f5f5ef':'#1c211f','#25332c':'#e1e9e2','#fffffc':'#252c28',
        '#f5f7f1':'#2b322e','#dce9dd':'#385445','#20392b':'#eef6ee',
        '#37463d':'#d0dcd1','#243f30':'#e0eddf','#788076':'#a1b0a4',
        '#778174':'#a1b0a4','#768071':'#b2beb1','#294f38':'#d8ead5',
        '#496d50':'#92b08c','#e9eee3':'#303f34','#d8ded0':'#49554b',
        '#799573':'#91ae8b','#d4dccd':'#49554b','#354b3b':'#d5e4d4',
        '#9aaf93':'#8ba387','#ccd8c4':'#4f6451','#e4e8de':'#3a463d',
        '#d9dfd1':'#4a574b','#e1ebdd':'#3c5742','#253b2b':'#e5f1e5',
        '#eef1e8':'#2b352e','#53634f':'#c3d5c0','#e0e5d9':'#3d493e',
        '#d8dfcf':'#485449','#fafbf6':'#222b25','#496447':'#afc9a8',
        '#cfd8c7':'#4d5d4e','#294632':'#e3f0e1','#e0e6d9':'#465247',
        '#fffff5':'#2b352b','#cad5c1':'#5b7059','#f1f3ec':'#242d27',
        '#c6d0bd':'#637660',
    }
    app.setStyle('Fusion')
    if app.platformName()=='offscreen' and not app.property('preview_font_loaded'):
        app.setProperty('preview_font_loaded',True)
        font_path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/segoeui.ttf'
        if font_path.exists():QFontDatabase.addApplicationFont(str(font_path))
    app.setFont(QFont('Segoe UI',10))
    palette=QPalette()
    for role,value in [(QPalette.Window,'#f5f5ef'),(QPalette.WindowText,'#25332c'),
                       (QPalette.Base,'#fffffc'),(QPalette.AlternateBase,'#f5f7f1'),
                       (QPalette.Text,'#25332c'),(QPalette.Button,'#fffffc'),
                       (QPalette.ButtonText,'#25332c'),(QPalette.Highlight,'#dce9dd'),
                       (QPalette.HighlightedText,'#20392b')]:palette.setColor(role,QColor(colors.get(value,value) if dark else value))
    app.setPalette(palette)
    stylesheet='''
        QMainWindow, QDialog { background: #f5f5ef; }
        QLabel { color: #37463d; }
        QLabel#brand { color: #243f30; font-size: 25px; font-weight: 600; }
        QLabel#workspace { color: #788076; font-size: 12px; }
        QLabel#subtitle { color: #778174; font-size: 12px; }
        QTabWidget::pane { border: none; background: transparent; }
        QTabBar::tab { padding: 10px 20px; margin-right: 5px; border-bottom: 2px solid transparent; color: #768071; }
        QTabBar::tab:selected { color: #294f38; border-bottom: 2px solid #496d50; font-weight: 600; }
        QTabBar::tab:hover { color: #294f38; background: #e9eee3; }
        QLineEdit, QTextEdit, QDoubleSpinBox, QSpinBox { background: #fffffc; border: 1px solid #d8ded0; border-radius: 4px; padding: 4px 7px; selection-background-color: #dce9dd; }
        QLineEdit:focus, QTextEdit:focus, QDoubleSpinBox:focus { border-color: #799573; }
        QPushButton, QToolButton { background: #fffffc; border: 1px solid #d4dccd; border-radius: 4px; padding: 5px 11px; color: #354b3b; }
        QPushButton:hover, QToolButton:hover { background: #e9eee3; border-color: #9aaf93; }
        QPushButton:pressed { background: #dce9dd; }
        QToolButton#formulaBrowser { text-align: left; padding: 7px 12px; font-size: 14px; font-weight: 600; background: #e9eee3; border-color: #ccd8c4; }
        QComboBox { background: #fffffc; border: 1px solid #d8ded0; border-radius: 3px; padding: 1px 6px; min-height: 19px; }
        QComboBox::drop-down { border: none; width: 17px; }
        QTableWidget { background: #fffffc; alternate-background-color: #f5f7f1; gridline-color: #e4e8de; border: 1px solid #d9dfd1; selection-background-color: #e1ebdd; selection-color: #253b2b; font-size: 13px; }
        QTableWidget QComboBox { border: none; background: transparent; padding: 0px 4px; min-height: 19px; }
        QTableWidget QLineEdit { padding: 0px 3px; border: none; border-radius: 0px; background: #fffffc; color: #25332c; }
        QHeaderView::section { background: #eef1e8; color: #53634f; border: none; border-right: 1px solid #e0e5d9; border-bottom: 1px solid #d9dfd1; padding: 6px 8px; font-weight: 600; font-size: 12px; }
        QGroupBox { border: 1px solid #d8dfcf; border-radius: 6px; margin-top: 15px; padding: 15px; background: #fafbf6; font-weight: 600; }
        QGroupBox::title { subcontrol-origin: margin; left: 13px; padding: 0px 5px; color: #496447; }
        QMenu { background: #fffffc; border: 1px solid #cfd8c7; padding: 5px; }
        QMenu::item { padding: 6px 28px 6px 12px; border-radius: 3px; }
        QMenu::item:selected { background: #e1ebdd; color: #294632; }
        QMenu::separator { height: 1px; background: #e0e6d9; margin: 5px 4px; }
        QToolTip { background: #fffff5; color: #25332c; border: 1px solid #cad5c1; padding: 5px; }
        QCheckBox { spacing: 7px; padding: 4px 0px; }
        QScrollBar:vertical { background: #f1f3ec; width: 11px; margin: 0px; }
        QScrollBar::handle:vertical { background: #c6d0bd; border-radius: 4px; min-height: 24px; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
    '''
    if dark:
        import re
        stylesheet=re.sub(r'#[a-fA-F0-9]{6}',lambda m:colors.get(m.group(0),m.group(0)),stylesheet)
    assets=Path(__file__).resolve().parent/'assets'
    mode='dark' if dark else 'light'
    down=(assets/f'down_{mode}.svg').as_posix();up=(assets/f'up_{mode}.svg').as_posix()
    check=(assets/'check.svg').as_posix()
    border='#9bb39f' if dark else '#667c65'
    fill='#252c28' if dark else '#fffffc'
    selected='#42654c' if dark else '#355b3e'
    stylesheet+=f'''
        QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {border}; border-radius: 3px; background: {fill}; }}
        QCheckBox::indicator:checked {{ background: {selected}; border-color: {selected}; image: url("{check}"); }}
        QCheckBox::indicator:hover {{ border: 2px solid {border}; width: 14px; height: 14px; }}
        QCheckBox::indicator:disabled {{ border-color: #8a928a; background: {fill}; }}
        QComboBox::down-arrow {{ image: url("{down}"); width: 12px; height: 8px; }}
        QDoubleSpinBox::up-button, QSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 18px; border: none; }}
        QDoubleSpinBox::down-button, QSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 18px; border: none; }}
        QDoubleSpinBox::up-arrow, QSpinBox::up-arrow {{ image: url("{up}"); width: 12px; height: 8px; }}
        QDoubleSpinBox::down-arrow, QSpinBox::down-arrow {{ image: url("{down}"); width: 12px; height: 8px; }}
        QToolButton#formulaBrowser::menu-indicator {{ image: none; }}
    '''
    app.setStyleSheet(stylesheet)
    for widget in app.topLevelWidgets():
        style_window_frame(widget,dark)
        QTimer.singleShot(0,widget,lambda w=widget: style_window_frame(w,bool(app.property('dark_mode'))))
