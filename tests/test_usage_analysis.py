import os,json
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtWidgets import QApplication,QComboBox
from perfume_studio.database import Database
from perfume_studio.services.accords import sync_accord_materials
from perfume_studio.services.usage_analysis import usage_rows,choose_usage,axis_maximum,source_iqr,tooltip,warning,deviation,overdose_key
from perfume_studio.ui.analysis import AnalysisTab

app=QApplication.instance() or QApplication([])

def claim(name,minimum=1,mean=10,maximum=20,**extra):
    return dict(basis='fragrance concentrate',provider='Fraterworks',source='https://example.test/'+name,product=name,
                minimum_pct=minimum,average_pct=mean,median_pct=mean,maximum_pct=maximum,**extra)

def setup(db):
    a=db.execute("INSERT INTO materials(name,cas,concentration_pct) VALUES('A','111-79-5',10)")
    b=db.execute("INSERT INTO materials(name,cas) VALUES('B','121-33-5')")
    solvent=db.execute("INSERT INTO materials(name,cas,material_type) VALUES('Alcohol','64-17-5','solvent')")
    accord=db.execute("INSERT INTO formulas(name,kind) VALUES('Accord','accord')")
    db.executemany('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,?)',[(accord,a,600),(accord,b,400)])
    sync_accord_materials(db);mid=db.query('SELECT id FROM materials WHERE accord_formula_id=?',(accord,))[0]['id']
    formula=db.execute("INSERT INTO formulas(name,fragrance_load_pct) VALUES('Formula',20)")
    db.executemany('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,?)',[(formula,mid,500),(formula,b,500),(formula,solvent,1000)])
    db.execute('INSERT INTO formula_items(formula_id,material_id,parts,disabled) VALUES(?,?,10000,1)',(formula,a))
    db.execute('CREATE TABLE IF NOT EXISTS cas_usage_summary(cas TEXT PRIMARY KEY,evidence_json TEXT NOT NULL)')
    db.executemany('INSERT OR REPLACE INTO cas_usage_summary VALUES(?,?)',[
        ('111-79-5',json.dumps([claim('A')])),('121-33-5',json.dumps([claim('B',.1,5,10)]))])
    return a,b,formula

def test_dose_is_active_concentrate_with_accords_combined_and_solvents_suppression_excluded(tmp_path):
    db=Database(tmp_path/'active.sqlite');a,b,fid=setup(db)
    rows=usage_rows(db,fid)
    assert [r['name'] for r in rows]==['B','A']
    assert [r['dose'] for r in rows]==pytest.approx([70,30])
    assert rows[0]['ratio']==pytest.approx(7)
    assert len(rows[0]['contributions'])==2
    assert rows[1]['ratio']==pytest.approx(1.5) # stock's 10% is not multiplied again

def test_parent_stock_identity_and_underdose(tmp_path):
    db=Database(tmp_path/'parent.sqlite');a,b,fid=setup(db)
    child=db.execute("INSERT INTO materials(name,cas,parent_material_id,concentration_pct) VALUES('A 10%','',?,10)",(a,))
    db.execute('DELETE FROM formula_items WHERE formula_id=?',(fid,))
    db.executemany('INSERT INTO formula_items(formula_id,material_id,parts) VALUES(?,?,?)',[(fid,child,1),(fid,b,999)])
    rows=usage_rows(db,fid);under=next(r for r in rows if r['name']=='A 10%')
    assert under['dose']==pytest.approx(.1) and under['status']=='Underdosed'

def test_source_choice_does_not_pool_sources_or_turn_median_into_average():
    base=claim('A');base['basis']='bases'
    full=claim('Parent material',identity_specificity='priority-linked material reference')
    partial=dict(basis='fragrance concentrate',maximum_pct=3,source='https://example.test/partial')
    assert choose_usage([base,partial,full],['A'])['product']=='Parent material'
    direct=claim('A',maximum=25)
    assert choose_usage([direct,full],['A'])['maximum_pct']==25
    median=claim('A');median.pop('average_pct')
    assert choose_usage([median],['A'])['average_pct'] is None
    assert choose_usage([claim('A',maximum=0)],['A']) is None

def test_relative_axis_and_hover_information(tmp_path):
    assert axis_maximum(10,70)==100
    assert axis_maximum(.02,.01)==pytest.approx(.025)
    assert source_iqr(claim('A')) is None
    assert source_iqr(claim('A',q1_pct=2,q3_pct=15))==(2,15)
    assert source_iqr(claim('A',q1_pct=15,q3_pct=2)) is None
    db=Database(tmp_path/'tooltip.sqlite');_,_,fid=setup(db)
    text=tooltip(usage_rows(db,fid)[0])
    assert 'Max = 100 parts (600% overdose)' in text
    assert '<a href="https://example.test/B">' in text
    assert 'CAS:' not in text and 'Median:' not in text
    assert 'Average (mean) = 50 parts' in text and 'Dose = 700 parts' in text


def test_analysis_renders_usage_tracks_ranked_overdose_without_pyramid(tmp_path):
    db=Database(tmp_path/'ui.sqlite');_,_,fid=setup(db)
    class Editor:pass
    editor=Editor();editor.formula=QComboBox();editor.formula.addItem('Formula',fid)
    tab=AnalysisTab(db,editor);tab.resize(1200,850);tab.refresh();tab.show();app.processEvents()
    assert tab.table.item(0,0).text()=='B'
    assert 'Most overdosed: B' in tab.most_overdosed.text()
    assert tab.table.item(0,7).text()=='Overdosed'
    assert not hasattr(tab,'pyramid_view')
    image=tab.usage_chart.grab();assert not image.isNull() and tab.usage_chart.hits
    assert not hasattr(tab,'drydown_view') and not hasattr(tab,'show_drydown')
    tab.close();tab.deleteLater()


def test_single_observation_not_ranked_as_overdose_and_parts_warning(tmp_path):
    db=Database(tmp_path/'single.sqlite');_,_,fid=setup(db)
    db.execute('UPDATE cas_usage_summary SET evidence_json=? WHERE cas=?',
        (json.dumps([claim('B',minimum=10,mean=10,maximum=10,formula_count=1)]),'121-33-5'))
    rows=usage_rows(db,fid);single=next(r for r in rows if r['name']=='B')
    assert single['status']=='Insufficient data' and warning(single)==''
    assert rows[-1] is single and '(insufficient data)' in tooltip(single)
    ranged=rows[0];assert deviation(ranged)==pytest.approx(100)
    assert warning(ranged)=='+100 ppt'
    ranged['dose']=.1;ranged['status']='Underdosed'
    assert warning(ranged)=='-9 ppt'


def test_graph_click_selects_table_and_shows_labels(tmp_path):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    db=Database(tmp_path/'click.sqlite');_,_,fid=setup(db)
    class Editor:pass
    editor=Editor();editor.formula=QComboBox();editor.formula.addItem('Formula',fid)
    tab=AnalysisTab(db,editor);tab.resize(1200,850);tab.refresh();tab.show();app.processEvents()
    chart=tab.usage_chart;chart.grab()
    point=chart.hits[1][0].center().toPoint();QTest.mouseClick(chart,Qt.LeftButton,pos=point)
    assert tuple(tab.table.item(tab.table.currentRow(),0).data(Qt.UserRole))==chart.rows[1]['key']
    assert chart.selected_key==chart.rows[1]['key']
    tab.close()


def test_zero_minimum_display_and_clickable_hover_in_both_palettes(tmp_path):
    from PySide6.QtCore import QEvent,QPoint,Qt
    from PySide6.QtGui import QColor,QPalette,QHelpEvent
    db=Database(tmp_path/'trace.sqlite');_,_,fid=setup(db)
    db.execute('UPDATE cas_usage_summary SET evidence_json=? WHERE cas=?',
        (json.dumps([claim('B',minimum=0)]),'121-33-5'))
    class Editor:pass
    editor=Editor();editor.formula=QComboBox();editor.formula.addItem('Formula',fid)
    tab=AnalysisTab(db,editor);tab.resize(1200,850);tab.refresh();tab.show();app.processEvents()
    assert tab.table.item(0,2).text()=='trace'
    chart=tab.usage_chart
    for dark in (False,True):
        palette=QPalette();palette.setColor(QPalette.Base,QColor('#18221c' if dark else '#ffffff'))
        chart.setPalette(palette);assert not chart.grab().isNull()
    point=chart.hits[0][0].center().toPoint()
    QApplication.sendEvent(chart,QHelpEvent(QEvent.ToolTip,point,chart.mapToGlobal(point)))
    assert chart.popup.isVisible() and not chart.popup_label.openExternalLinks()
    assert '<a href=' in chart.popup_label.text()
    chart.popup.hide();tab.close()


def test_source_click_hides_popup_before_opening_browser(tmp_path,monkeypatch):
    from perfume_studio.ui.usage_chart import UsageChart,QDesktopServices
    chart=UsageChart();opened=[]
    def open_url(url):
        assert not chart.popup.isVisible()
        opened.append(url.toString());return True
    monkeypatch.setattr(QDesktopServices,'openUrl',open_url)
    chart.popup.show();chart.popup_label.linkActivated.emit('https://example.test/source')
    assert opened==['https://example.test/source'] and not chart.popup.isVisible()
    from PySide6.QtCore import QEvent
    chart.popup.show()
    QApplication.sendEvent(app,QEvent(QEvent.ApplicationDeactivate))
    assert not chart.popup.isVisible()
    chart.close()


def test_popup_dismisses_on_scroll_and_escape():
    from perfume_studio.ui.usage_chart import UsageChart
    from PySide6.QtCore import QEvent,Qt
    from PySide6.QtGui import QKeyEvent
    chart=UsageChart();chart.popup.show()
    QApplication.sendEvent(app,QKeyEvent(QEvent.KeyPress,Qt.Key_Escape,Qt.NoModifier))
    assert not chart.popup.isVisible()
    chart.popup.show();chart.eventFilter(chart,QEvent(QEvent.Wheel))
    assert not chart.popup.isVisible()
    chart.close()


def test_pink_box_requires_real_quartiles(tmp_path,monkeypatch):
    import perfume_studio.ui.usage_chart as module
    from PySide6.QtGui import QPainter
    drawn=[]
    class Painter(QPainter):
        def drawRect(self,*args):drawn.append(args);return super().drawRect(*args)
    monkeypatch.setattr(module,'QPainter',Painter)
    db=Database(tmp_path/'quartile_box.sqlite');_,_,fid=setup(db)
    row=usage_rows(db,fid)[0];chart=module.UsageChart();chart.resize(1100,160)
    chart.set_rows([row]);chart.grab();assert drawn==[]
    row['usage']['q1_pct']=2;row['usage']['q3_pct']=8
    chart.set_rows([row]);chart.grab();assert len(drawn)==1
    chart.close()


def test_source_selection_prefers_actual_quartiles_and_recent_capture_without_pooling():
    supplier=claim('Hedione',minimum=.01,mean=8,maximum=60)
    old=claim('Hedione',minimum=.02,mean=12,maximum=50,q1_pct=5,q3_pct=20)
    old.update(provider='Ladanon',application_scope='all formula types combined')
    fresh=claim('Hedione',minimum=.03,mean=14,maximum=45,q1_pct=6.52,q3_pct=22.31)
    fresh.update(provider='Ladanon',capture_dataset='ladanon_rendered_material_page',application_scope='perfumes')
    chosen=choose_usage([supplier,old,fresh],['Hedione'])
    assert chosen['q1_pct']==6.52 and chosen['q3_pct']==22.31
    assert chosen['maximum_pct']==45 and chosen['average_pct']==14 # same population, no pooling
    # An exact grade or direct identity still outranks other grades / mapped references.
    wrong=claim('Hedione HC',q1_pct=4,q3_pct=10)
    assert choose_usage([supplier,wrong],['Hedione'])['product']=='Hedione'
    mapped=dict(fresh,identity_specificity='priority-linked material reference')
    assert choose_usage([supplier,mapped],['Hedione'])['provider']=='Fraterworks'


def test_quartiles_match_spacing_variants_of_same_material():
    plain=claim('2-Acetyl Pyrazine')
    quartiles=claim('2-Acetylpyrazine',q1_pct=2,q3_pct=12)
    quartiles.update(provider='Ladanon',capture_dataset='ladanon_rendered_material_page')
    assert choose_usage([plain,quartiles],['2-Acetyl pyrazine'])['q1_pct']==2


def test_hover_persists_past_old_timeout_and_dismisses_after_motion(tmp_path,monkeypatch):
    from PySide6.QtCore import QEvent,QPointF,Qt
    from PySide6.QtGui import QHelpEvent,QMouseEvent,QCursor
    from PySide6.QtTest import QTest
    from perfume_studio.ui.usage_chart import UsageChart
    db=Database(tmp_path/'idle_popup.sqlite');_,_,fid=setup(db)
    chart=UsageChart();chart.resize(1100,200);chart.set_rows(usage_rows(db,fid));chart.show();app.processEvents();chart.grab()
    point=chart.hits[0][0].center().toPoint();origin=chart.mapToGlobal(point)
    QApplication.sendEvent(chart,QHelpEvent(QEvent.ToolTip,point,origin))
    assert chart.popup.isVisible()
    QTest.qWait(4300)
    assert chart.popup.isVisible() # no four-second expiry when stationary
    far=origin+type(origin)(1200,100)
    monkeypatch.setattr(QCursor,'pos',lambda:far)
    event=QMouseEvent(QEvent.MouseMove,QPointF(point),QPointF(far),Qt.NoButton,Qt.NoButton,Qt.NoModifier)
    chart.eventFilter(chart,event);QTest.qWait(200)
    assert not chart.popup.isVisible()
    chart.close()


def test_pointer_inside_popup_cancels_pending_dismissal_and_link_is_clickable(tmp_path,monkeypatch):
    from PySide6.QtCore import QEvent,QPoint,QPointF,Qt
    from PySide6.QtGui import QHelpEvent,QMouseEvent,QCursor
    from PySide6.QtTest import QTest
    from perfume_studio.ui.usage_chart import UsageChart,QDesktopServices
    db=Database(tmp_path/'popup_link.sqlite');_,_,fid=setup(db)
    chart=UsageChart();chart.resize(1100,220);chart.set_rows(usage_rows(db,fid));chart.show();app.processEvents();chart.grab()
    point=chart.hits[0][0].center().toPoint();origin=chart.mapToGlobal(point)
    QApplication.sendEvent(chart,QHelpEvent(QEvent.ToolTip,point,origin))
    inside=chart.popup.frameGeometry().center();monkeypatch.setattr(QCursor,'pos',lambda:inside)
    chart.dismiss_timer.start(50)
    move=QMouseEvent(QEvent.MouseMove,QPointF(1,1),QPointF(inside),Qt.NoButton,Qt.NoButton,Qt.NoModifier)
    chart.eventFilter(chart.popup_label,move)
    QTest.qWait(200);assert chart.popup.isVisible() and not chart.dismiss_timer.isActive()
    chart._dismiss_after_motion();assert chart.popup.isVisible()
    opened=[];monkeypatch.setattr(QDesktopServices,'openUrl',lambda url:opened.append(url.toString()) or True)
    label=chart.popup_label;hovered=[];label.linkHovered.connect(hovered.append);click=None
    for y in range(2,label.height(),4):
        for x in range(2,label.width(),6):
            position=QPoint(x,y)
            hover=QMouseEvent(QEvent.MouseMove,QPointF(position),QPointF(label.mapToGlobal(position)),Qt.NoButton,Qt.NoButton,Qt.NoModifier)
            QApplication.sendEvent(label,hover)
            if hovered and hovered[-1]=='https://example.test/B':click=position;break
        if click is not None:break
    assert click is not None,(label.size(),hovered)
    for kind,buttons in ((QEvent.MouseButtonPress,Qt.LeftButton),(QEvent.MouseButtonRelease,Qt.NoButton)):
        event=QMouseEvent(kind,QPointF(click),QPointF(label.mapToGlobal(click)),Qt.LeftButton,buttons,Qt.NoModifier)
        QApplication.sendEvent(label,event)
    app.processEvents()
    assert opened==['https://example.test/B'] and not chart.popup.isVisible()
    chart.close()


def test_popup_keeps_source_link_inside_screen_edges(tmp_path):
    from PySide6.QtCore import QEvent,QPoint
    from PySide6.QtGui import QHelpEvent
    from perfume_studio.ui.usage_chart import UsageChart
    db=Database(tmp_path/'popup_edge.sqlite');_,_,fid=setup(db)
    chart=UsageChart();chart.resize(1100,220);chart.set_rows(usage_rows(db,fid));chart.show();app.processEvents();chart.grab()
    point=chart.hits[0][0].center().toPoint();area=chart.screen().availableGeometry()
    QApplication.sendEvent(chart,QHelpEvent(QEvent.ToolTip,point,area.bottomRight()-QPoint(2,2)))
    assert area.contains(chart.popup.frameGeometry())
    chart.popup.hide();chart.close()
