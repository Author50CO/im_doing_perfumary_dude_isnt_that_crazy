import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QTableWidget, QHeaderView
from perfume_studio.database import Database
from perfume_studio.ui.main_window import MainWindow
from perfume_studio.ui.cas_resolver import EnrichResolutionDialog

app = QApplication.instance() or QApplication([])


def assert_resizable(table):
    header = table.horizontalHeader()
    assert not header.stretchLastSection()
    for column in range(table.columnCount()):
        assert header.sectionResizeMode(column) == QHeaderView.Interactive
        if header.isSectionHidden(column):
            continue
        original = header.sectionSize(column)
        header.resizeSection(column, original + 37)
        assert header.sectionSize(column) == original + 37


def test_every_app_table_has_independent_resizable_columns(tmp_path):
    db = Database(tmp_path / 'tables.sqlite')
    window = MainWindow(db, tmp_path)
    resolver = EnrichResolutionDialog(db, [{'name': 'Unlisted', 'row': 0}])
    tables = window.findChildren(QTableWidget) + resolver.findChildren(QTableWidget)
    assert len(tables) >= 5
    for table in tables:
        assert_resizable(table)
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == ['Formulator', 'Analysis', 'IFRA', 'Inventory', 'Accord', 'Settings']
    resolver.reject()
    window.close()


def test_manual_cas_is_assigned_without_another_picker(tmp_path):
    db = Database(tmp_path / 'cas.sqlite')
    dialog = EnrichResolutionDialog(db, [{'name': 'My stock name', 'row': 0}])
    dialog.cas_search.setText('111-79-5')
    selections = dialog.selections()
    assert len(selections) == 1
    assert selections[0][1]['cas'] == '111-79-5'
    assert selections[0][1]['display_name'] == 'My stock name'
    assert selections[0][1]['known'] is False
    assert dialog.table.item(0, 2).font().italic()
    dialog.accept()


def test_resolver_column_boundary_can_be_dragged(tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    db = Database(tmp_path / 'drag.sqlite')
    dialog = EnrichResolutionDialog(db, [{'name': 'Unlisted', 'row': 0}])
    table = dialog.table
    table.setParent(None)
    table.resize(1100, 250)
    table.show()
    app.processEvents()
    header = table.horizontalHeader()
    width = header.sectionSize(0)
    edge = QPoint(header.sectionViewportPosition(0) + width - 1, header.height() // 2)
    QTest.mouseMove(header.viewport(), edge)
    QTest.mousePress(header.viewport(), Qt.LeftButton, Qt.NoModifier, edge)
    QTest.mouseMove(header.viewport(), edge + QPoint(60, 0), 20)
    QTest.mouseRelease(header.viewport(), Qt.LeftButton, Qt.NoModifier, edge + QPoint(60, 0))
    assert header.sectionSize(0) >= width + 50
    table.close()
    dialog.reject()
