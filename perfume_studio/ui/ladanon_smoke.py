"""Offline browser packaging check; explicit isolated --data-dir only."""
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
from perfume_studio.services.ladanon_data import LadanonIndex
import json


def run(app,db,data):
    from perfume_studio.ui import ladanon_import as module
    class Offline(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self,info):
            if info.requestUrl().scheme() in ('https','http'):info.block(True)
    blocker=Offline(app);module.private_profile().setUrlRequestInterceptor(blocker)
    assert module.private_profile().isOffTheRecord()
    module.find_shared_database=lambda _:None
    url='https://ladanon.com/formulas/material/farnesol'
    module.SCRIPT=module.SCRIPT.replace('const url=location.href;',"const url='"+url+"';")
    mid=db.execute("INSERT INTO materials(name,cas) VALUES('Standalone browser smoke','4602-84-0')")
    original=QWebEngineView.setUrl;QWebEngineView.setUrl=lambda self,url:None
    try:dlg=module.LadanonImportDialog(db,mid,'Standalone browser smoke',['4602-84-0'],url)
    finally:QWebEngineView.setUrl=original
    dlg.setAttribute(Qt.WA_DontShowOnScreen);app.setQuitOnLastWindowClosed(False)
    html='''<html><body><main><h1>Farnesol</h1><p>CAS 4602-84-0</p><p>Explore in Formulas</p><p>DOSAGE DISTRIBUTION &amp; WORKING RANGE (based on 2 perfumes)</p><p>TYPICAL (MEDIAN)</p><p>1.50%</p><p>AVERAGE (MEAN)</p><p>1.50%</p><p>CORE RANGE (IQR)</p><p>1.25% &ndash; 1.75%</p><p>FULL SPAN (MIN &ndash; MAX)</p><p>1.00% &ndash; 2.00%</p><table><tr><th>PERFUMES 2</th><th>NEAT DOSE (%)</th></tr><tr><td>F-1</td><td>1%</td></tr><tr><td>F-2</td><td>2%</td></tr></table></main></body></html>'''
    result=[];temporary=dlg.session.folder
    def done(code):
        result.append(dict(code=code,status=dlg.status.text()));dlg.deleteLater()
        QTimer.singleShot(200,module.close_private_profile);QTimer.singleShot(500,app.quit)
    dlg.finished.connect(done);dlg.browser.setHtml(html);dlg.show();QTimer.singleShot(20000,lambda:dlg.reject() if not result else None);app.exec()
    complete=LadanonIndex(db).status('4602-84-0')['state']=='complete'
    report=dict(ok=bool(result and result[0]['code']==1 and complete and not temporary.exists()),result=result,
                imported=complete,temporary_deleted=not temporary.exists(),external_network_blocked=True,private_browser=True)
    (data/'ladanon_browser_smoke.json').write_text(json.dumps(report,indent=2))
    assert report['ok'],report
