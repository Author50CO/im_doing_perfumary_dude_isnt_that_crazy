import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication,QCheckBox,QDialog,QStyle,QStyleOptionButton
from perfume_studio.ui import theme

app=QApplication.instance() or QApplication([])


def test_light_checkbox_has_visible_border_and_white_check():
    theme.apply_theme(app,False)
    box=QCheckBox('Dark mode');box.resize(220,40);box.show();app.processEvents()
    option=QStyleOptionButton();box.initStyleOption(option)
    rect=box.style().subElementRect(QStyle.SE_CheckBoxIndicator,option,box)
    image=box.grab().toImage()
    colors={image.pixelColor(x,y).name() for x in range(rect.left(),rect.right()+1) for y in range(rect.top(),rect.bottom()+1)}
    assert '#667c65' in colors
    box.setChecked(True);app.processEvents();image=box.grab().toImage()
    colors={image.pixelColor(x,y).name() for x in range(rect.left(),rect.right()+1) for y in range(rect.top(),rect.bottom()+1)}
    assert '#355b3e' in colors and '#ffffff' in colors
    box.close()


def test_native_frame_theme_follows_toggle_and_new_dialog(monkeypatch):
    calls=[]
    monkeypatch.setattr(theme,'style_window_frame',lambda widget,dark:calls.append((widget,dark)))
    theme.apply_theme(app,False)
    dialog=QDialog();dialog.show();app.processEvents()
    theme.apply_theme(app,True);app.processEvents()
    assert (dialog,True) in calls
    calls.clear();other=QDialog();other.show();app.processEvents()
    assert (other,True) in calls
    theme.apply_theme(app,False);app.processEvents()
    assert (dialog,False) in calls and (other,False) in calls
    other.close();dialog.close()
