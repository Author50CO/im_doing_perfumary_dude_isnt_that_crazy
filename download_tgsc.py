"""Click-to-run TGSC collector for CAS numbers in the local reference database."""
import hashlib
import json
import re
import sqlite3
import time
import tkinter as tk
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from html.parser import HTMLParser
from download_fraterworks import Downloader,ROOT,DATABASE,request_url
from scrape_paths import TGSC_CACHE

CACHE=TGSC_CACHE
BASE='https://www.thegoodscentscompany.com'

class CASIndex(HTMLParser):
    def __init__(self):
        super().__init__();self.records=[];self.cells=[];self.cell=None;self.links=[];self.rows=0
    def handle_starttag(self,tag,attrs):
        if tag=='tr':self.cells=[];self.cell=None;self.links=[];self.rows+=1
        elif tag=='td':self.cell=[]
        elif tag=='a':
            match=re.search(r"openMainWindow\(['\"](/data/[^'\"]+\.html)",dict(attrs).get('onclick',''))
            if match:self.links.append(BASE+match[1])
    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)
    def handle_endtag(self,tag):
        if tag=='td' and self.cell is not None:self.cells.append(''.join(self.cell).strip());self.cell=None
        elif tag=='tr' and self.cells:self.records.append((self.cells[0],list(self.links)))

class TGSCDownloader(Downloader):
    def __init__(self,window):
        super().__init__(window)
        window.title('Download TGSC material pages')
        self.status.set('Downloads one TGSC material page per CAS in your database. Index pages locate matches; cached pages are skipped.')
        self.last_request=0

    def retrieve(self,url,path,delay):
        if path.exists():
            try:
                value=json.loads(path.read_bytes())
                if value.get('status')==200 and value.get('html'):return value['html']
            except (OSError,ValueError):pass
        self.messages.put(('url',url))
        if self.stop.wait(max(0,delay-(time.monotonic()-self.last_request))):return None
        self.last_request=time.monotonic()
        request=Request(request_url(url),headers={'User-Agent':'FragranceCatalogueDownloader/1.0'})
        with urlopen(request,timeout=40) as response:
            body=response.read().decode(response.headers.get_content_charset() or 'utf-8',errors='replace')
        if re.search(r'cf-chl-|captchaPage|<title>\s*Just a moment',body,re.I):
            raise ValueError('Site verification required. Paused; resume later.')
        if '<html' not in body.lower():raise ValueError('Unexpected response. Paused without saving it as a product page.')
        temporary=path.with_suffix('.part')
        temporary.write_text(json.dumps(dict(url=url,status=200,html=body,error=''),ensure_ascii=False),encoding='utf-8')
        temporary.replace(path)
        return body

    def run(self,delay):
        try:
            CACHE.mkdir(parents=True,exist_ok=True)
            with sqlite3.connect(DATABASE.as_uri()+'?mode=ro',uri=True) as db:
                wanted={row[0] for row in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
            mapping={}
            for number in range(1,13):
                if self.stop.is_set():break
                self.messages.put(('status',f'Checking index {number}/12 for our {len(wanted)} CAS entries...' ))
                body=self.retrieve(f'{BASE}/allproc-{number}.html',CACHE/f'index-{number}.json',delay)
                if body is None:break
                index=CASIndex();index.feed(body)
                if not index.rows:raise ValueError('CAS index has an unexpected layout. Paused.')
                for cas,links in index.records:
                    if cas not in wanted:continue
                    for url in links:
                        if cas not in mapping:mapping[cas]=[url]
            if self.stop.is_set():
                self.messages.put(('status','Paused. Index pages are saved.'))
                return
            (CACHE/'cas_page_mapping.json').write_text(json.dumps(mapping,indent=2),encoding='utf-8')
            assert set(mapping).issubset(wanted)
            assert all(len(values)==1 for values in mapping.values())
            urls=sorted({url for values in mapping.values() for url in values})
            assert len(urls)<=len(wanted)
            self.messages.put(('total',len(urls)))
            completed=0
            for url in urls:
                if self.stop.is_set():break
                target=CACHE/(hashlib.sha256(url.encode()).hexdigest()+'.json')
                if self.retrieve(url,target,delay) is None:break
                completed+=1
                self.messages.put(('progress',completed))
            state='Paused' if self.stop.is_set() else 'Finished'
            self.messages.put(('status',f'{state}. {completed}/{len(urls)} pages available, matching {len(mapping)} CAS entries. Saved in {CACHE}.'))
        except HTTPError as error:
            self.messages.put(('status',f'HTTP {error.code}. Paused. Retry-After: {error.headers.get("Retry-After","not supplied")}. Resume later.'))
        except Exception as error:
            self.messages.put(('status',f'Paused: {error}'))
        finally:
            self.messages.put(('done',None))

if __name__=='__main__':
    window=tk.Tk()
    TGSCDownloader(window)
    window.mainloop()
