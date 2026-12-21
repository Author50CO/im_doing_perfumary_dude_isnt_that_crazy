"""Standalone browser: render, validate, import, and delete its temporary page."""
import hashlib,json,time,logging
from PySide6.QtCore import Qt,QTimer,QUrl
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QPushButton,QDialogButtonBox,QMessageBox,QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineProfile,QWebEnginePage,QWebEngineScript
from perfume_studio.services.ladanon_data import material_url
from perfume_studio.services.ladanon_import import TemporaryCapture,find_shared_database

_profile=None

def private_profile():
    global _profile
    if _profile is None:
        _profile=QWebEngineProfile(QApplication.instance())
        _profile.setPersistentCookiesPolicy(QWebEngineProfile.NoPersistentCookies)
        QApplication.instance().aboutToQuit.connect(close_private_profile)
    return _profile


def close_private_profile():
    global _profile
    if _profile is not None:
        profile=_profile;_profile=None;profile.deleteLater()


SCRIPT=r'''(() => {
 const url=location.href;
 if(!/^https:\/\/(www\.)?ladanon\.com\/formulas\/material\/[^/?#]+\/?(?:[?#].*)?$/.test(url))return {pending:true,reason:'Sign in or navigate back to the selected material page.'};
 const body=(document.body?.innerText||'');
 if(/access.denied|too many requests|rate.limit|verify (?:that )?you are human|checking your browser|just a moment|captcha|\b429\b/i.test(body.slice(0,2500)))return {blocked:true,reason:'Access denied or verification required. Complete any verification manually, then click Try capture again.'};
 const scope=document.querySelector('app-material-page')||document.querySelector('main')||document.body;
 const text=scope?.innerText||'';
 const loading=/^\s*(loading(?:[.\u2026\s].*)?|please wait\b.*|calculating\b.*)\s*$/im.test(text);
 const busy=[...scope.querySelectorAll('[aria-busy="true"],.skeleton,.loading')].some(n=>n.getClientRects().length>0);
 if(/FUNCTIONAL MATERIAL|no dose statistics|not used in any formulas|no formulas (found|yet|use)/i.test(text))return {unavailable:true,reason:'This material page has no applicable usage statistics.'};
 const stats=/TYPICAL\s*\(MEDIAN\)\s*[\d.,]+\s*%/i.test(text)&&/AVERAGE\s*\(MEAN\)\s*[\d.,]+\s*%/i.test(text)&&/FULL SPAN\s*\(MIN\s*[-\u2013\u2014]\s*MAX\)\s*[\d.,]+\s*%\s*[-\u2013\u2014]\s*[\d.,]+\s*%/i.test(text);
 if(document.readyState!=='complete'||!scope.querySelector('h1')||loading||busy||!stats)return {pending:true,reason:'Waiting for the material heading and rendered usage statistics.'};
 const tables=[...scope.querySelectorAll('table')].map(t=>[...t.rows].map(r=>[...r.cells].map(c=>c.innerText.trim())));
 return {url,title:document.title,text:body,content_text:text,tables,html:INCLUDE_HTML?'<!doctype html>\n'+document.documentElement.outerHTML:'',readiness:{ready:true}};
})()'''


class LadanonImportDialog(QDialog):
    def __init__(self,db,material_id,name,cases,url,parent=None,known_link=False):
        super().__init__(parent);self.setWindowTitle('Enrich from Ladanon');self.resize(1100,780)
        self.session=TemporaryCapture(db,url,material_id,name,cases,find_shared_database(db.path.parent));self.known_link=known_link
        self._closing=False;self._busy=False;self._paused=False;self._signature=None;self._stable=0;self._started=time.monotonic()
        layout=QVBoxLayout(self);label=QLabel(f'{name} - CAS: '+(', '.join(cases) if cases else 'Not assigned; import will stay linked to this stock material.'));label.setWordWrap(True);layout.addWidget(label)
        row=QHBoxLayout();self.address=QLineEdit(self.session.url);self.address.setReadOnly(True);row.addWidget(self.address,1)
        retry=QPushButton('Try capture again');retry.clicked.connect(self.retry);row.addWidget(retry)
        reload=QPushButton('Reload page');reload.clicked.connect(self.reload);row.addWidget(reload);layout.addLayout(row)
        self.status=QLabel('Loading in the app. Usage imports automatically once the page has finished rendering.');self.status.setWordWrap(True);layout.addWidget(self.status)
        self.browser=QWebEngineView();self.page=QWebEnginePage(private_profile(),self.browser);self.browser.setPage(self.page);layout.addWidget(self.browser,1)
        self.page.featurePermissionRequested.connect(lambda origin,feature:self.page.setFeaturePermission(origin,feature,QWebEnginePage.PermissionDeniedByUser))
        self.page.certificateError.connect(lambda error:error.rejectCertificate())
        self.page.renderProcessTerminated.connect(self.renderer_stopped)
        self.browser.loadFinished.connect(self.loaded)
        self.buttons=QDialogButtonBox(QDialogButtonBox.Cancel);self.buttons.rejected.connect(self.reject);layout.addWidget(self.buttons)
        self.timer=QTimer(self);self.timer.setInterval(500);self.timer.timeout.connect(self.poll)
        self.browser.setUrl(QUrl(self.session.url))

    def renderer_stopped(self,status,code):
        if self._closing:return
        logging.error('Ladanon renderer stopped: %s, code %s',status,code)
        self.timer.stop();self._paused=True;self._busy=False
        self.status.setText('The in-app browser renderer stopped. Reload the page; if this persists, restart the app normally.')

    def loaded(self,ok):
        if self._closing:return
        if not ok:
            if not self._paused:self.status.setText('Page did not finish loading. Check the browser view; reload when ready.')
            return
        self.address.setText(self.browser.url().toString())
        if not self._paused:self.timer.start()

    def retry(self):
        self._paused=False;self._signature=None;self._started=time.monotonic();self.status.setText('Waiting for complete usage statistics...');self.timer.start()

    def reload(self):
        self.retry();self.browser.setUrl(QUrl(self.session.url))

    def poll(self):
        if self._closing or self._busy or self._paused:return
        if time.monotonic()-self._started>180:
            self.timer.stop();self.status.setText('Capture paused while waiting for the page. Sign in if needed, then click Try capture again.');return
        self._busy=True
        self.page.runJavaScript('JSON.stringify('+SCRIPT.replace('INCLUDE_HTML','false')+')',QWebEngineScript.ApplicationWorld,self.inspected)

    def inspected(self,item):
        self._busy=False
        if self._closing:return
        if isinstance(item,str):
            try:item=json.loads(item)
            except ValueError:return
        if not isinstance(item,dict):return
        if item.get('unavailable'):
            self._paused=True;self.timer.stop();self.status.setText(item['reason']);return
        if item.get('blocked'):
            self._paused=True;self.timer.stop();self.status.setText(item['reason']);return
        if item.get('pending'):
            self._signature=None;self.status.setText(item.get('reason','Waiting for page content.'));return
        try:
            if material_url(item.get('url',''))!=self.session.url:
                self.status.setText('Navigate back to the selected material page to import it.');return
        except ValueError:return
        signature=hashlib.sha256(json.dumps([item.get('content_text'),item.get('tables')],ensure_ascii=False).encode()).hexdigest()
        if signature!=self._signature:self._signature=signature;self._stable=time.monotonic();return
        if time.monotonic()-self._stable<2.5:return
        self.timer.stop();self._busy=True
        self.page.runJavaScript('JSON.stringify('+SCRIPT.replace('INCLUDE_HTML','true')+')',QWebEngineScript.ApplicationWorld,self.import_page)

    def import_page(self,item):
        self._busy=False
        if self._closing:return
        if isinstance(item,str):
            try:item=json.loads(item)
            except ValueError:self.retry();return
        if not isinstance(item,dict) or not item.get('html'):self.retry();return
        signature=hashlib.sha256(json.dumps([item.get('content_text'),item.get('tables')],ensure_ascii=False).encode()).hexdigest()
        if signature!=self._signature:self.retry();return
        try:
            record=self.session.capture(item);printed=set(record['source_cas']);target=set(self.session.cases)
            reference=bool(target and (not printed or not target<=printed))
            if reference and (printed or not self.known_link):
                answer=QMessageBox.question(self,'Check material identity','This page lists CAS '+(', '.join(sorted(printed)) or 'not provided')+'. Inventory lists '+', '.join(sorted(target))+'.\nUse the page as a linked usage reference? Inventory CAS will stay unchanged.')
                if answer!=QMessageBox.Yes:self.reject();return
            self.session.finish(reference);self.status.setText('Imported. Temporary page deleted.');self.accept()
        except Exception as error:
            self._paused=True;self.status.setText('Not completed: '+str(error)+'. You can retry or cancel.')

    def done(self,result):
        if self._closing:return
        self._closing=True;self.timer.stop();self.browser.stop()
        try:self.session.cleanup()
        except OSError:pass
        super().done(result)
