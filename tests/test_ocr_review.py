import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication,QDialog,QFileDialog
from perfume_studio.database import Database
from perfume_studio.services.formula_io import ImportedFormula,ImportedFormulaRow,store_imported_formulas,import_formula_file
from perfume_studio.services.ocr_review import normalized_txt,parse_review_txt
from perfume_studio.ui.ocr_import import OCRImportDialog

app=QApplication.instance() or QApplication([])


def draft():
    return ImportedFormula('Review',[ImportedFormulaRow('Hedione',90),ImportedFormulaRow('Vanillin',10,10,cas='121-33-5')],unit='analysis')


def test_normalized_txt_roundtrip_keeps_amounts_and_dilutions(tmp_path):
    formula=draft();text=normalized_txt(formula)
    assert 'Vanillin\t10\t10\t121-33-5' in text
    path=tmp_path/'Review.txt';path.write_text(text,encoding='utf-8')
    parsed=import_formula_file(path)[0]
    assert [(r.name,r.raw_value,r.predilution_pct,r.cas) for r in parsed.rows]==[(r.name,r.raw_value,r.predilution_pct,r.cas) for r in formula.rows]


@pytest.mark.parametrize('amount,stock',[('nan','100'),('inf','100'),('-1','100'),('0','100'),('2','0'),('2','101'),('2','nan'),('word','100')])
def test_review_rejects_invalid_quantities(amount,stock):
    with pytest.raises(ValueError):parse_review_txt(f'Ingredient\tAmount\tStock %\tCAS\nHedione\t{amount}\t{stock}\t\n',draft())


def test_preview_corrections_are_exactly_what_imports(tmp_path):
    db=Database(tmp_path/'review.sqlite');dialog=OCRImportDialog(draft=draft(),raw_text='Hedione 90\nVanillin 10% 10')
    assert db.query('SELECT * FROM formulas')==[]
    dialog.text.setPlainText('Ingredient\tAmount\tStock %\tCAS\nHedione\t80\t100\t\nVanillin\t20\t10\t121-33-5\n')
    dialog.name.setText('Corrected');dialog.accept()
    assert dialog.result()==QDialog.Accepted
    shown=[float(dialog.table.item(i,4).text()) for i in range(2)]
    result=store_imported_formulas(db,[dialog.formula]);fid=result['formula_ids'][0]
    stored=db.query('SELECT parts FROM formula_items WHERE formula_id=? ORDER BY sort_order',(fid,))
    assert [row['parts'] for row in stored]==pytest.approx(shown)
    assert db.query('SELECT name FROM formulas')[0]['name']=='Corrected'


def test_invalid_edit_disables_import_and_cannot_accept():
    dialog=OCRImportDialog(draft=draft())
    dialog.text.setPlainText('Ingredient\tAmount\tStock %\tCAS\nHedione\twrong\t100\t\n');dialog.accept()
    assert not dialog.import_button.isEnabled() and dialog.formula is None
    assert dialog.result()!=QDialog.Accepted
    dialog.reject()


def test_cancel_image_review_does_not_backup_or_import(tmp_path,monkeypatch):
    from perfume_studio.ui.main_window import FormulatorTab
    db=Database(tmp_path/'cancel.sqlite');db.execute("INSERT INTO formulas(name) VALUES('Existing')")
    tab=FormulatorTab(db,tmp_path)
    from perfume_studio.ui.import_box import ImportBox
    monkeypatch.setattr(ImportBox,'exec',lambda box: (box.add('screenshot.png'),1)[1])
    class CancelReview:
        def __init__(self,*args,**kwargs):pass
        def exec(self):return QDialog.Rejected
    import perfume_studio.ui.ocr_import as module
    monkeypatch.setattr(module,'OCRImportDialog',CancelReview)
    monkeypatch.setattr(tab,'_backup_existing_title',lambda *_:pytest.fail('Must not back up before approval'))
    tab.import_formula()
    assert [r['name'] for r in db.query('SELECT name FROM formulas')]==['Existing']
    assert not (tmp_path/'formula_backup').exists()
    tab.close()


def test_failed_sparse_retry_keeps_better_first_pass(monkeypatch):
    import perfume_studio.services.legacy_gcms_ocr as ocr
    word=lambda text,x:ocr.OCRWord(text,x,10,30,20,95)
    monkeypatch.setattr(ocr,'get_words',lambda image,psm:[word('Hedione',10),word('5',300)] if psm==6 else [])
    result=ocr.extract_image(None)
    assert len(result.rows)==1 and result.rows[0]['weight']==5
    assert 'Hedione' in result.text


def test_units_and_leading_decimal_are_parsed():
    from perfume_studio.services.legacy_gcms_ocr import parse_word_row,OCRWord
    words=[OCRWord(t,x,10,35,20,95) for t,x in [('Hedione',10),('.05',300),('g',360)]]
    assert parse_word_row(words)['weight']==.05
    words[-1].text='mg'
    assert parse_word_row(words)['weight']==.00005


def test_background_ocr_populates_review_without_importing(tmp_path,monkeypatch):
    from PySide6.QtTest import QTest
    import time
    import perfume_studio.ui.ocr_import as module
    monkeypatch.setattr(module,'read_image_draft',lambda path:(draft(),'raw recognized text'))
    dialog=OCRImportDialog(tmp_path/'screenshot.png');dialog.show()
    deadline=time.monotonic()+3
    while dialog.draft is None and time.monotonic()<deadline:QTest.qWait(20)
    assert dialog.draft is not None and dialog.raw.toPlainText()=='raw recognized text'
    assert dialog.import_button.isEnabled()
    assert dialog.result()!=QDialog.Accepted
    dialog.reject()
