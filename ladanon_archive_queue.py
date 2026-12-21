"""Standard-library archive discovery and resumable capture priorities."""
import csv
import json
import re
import sqlite3
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin


class PageLinks(HTMLParser):
    def __init__(self):
        super().__init__(); self.links = {}; self.active = None; self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href', '')
            if re.search(r'^/formulas/(?:material|formula)/|^https://(?:www\.)?ladanon\.com/formulas/(?:material|formula)/', href):
                self.active = urljoin('https://ladanon.com', href); self.label = []

    def handle_data(self, data):
        if self.active: self.label.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.active:
            self.links[self.active] = ' '.join(' '.join(self.label).split())
            self.active = None; self.label = []


def read_links(body):
    parser = PageLinks(); parser.feed(body); return parser.links


def usage_state(claims):
    partial = False
    for claim in claims:
        if claim.get('basis') != 'fragrance concentrate': continue
        flags = [isinstance(claim.get('minimum_pct'), (int, float)) or claim.get('minimum_raw') == 'trace',
                 isinstance(claim.get('maximum_pct'), (int, float)),
                 isinstance(claim.get('average_pct'), (int, float)) or isinstance(claim.get('median_pct'), (int, float))]
        if all(flags): return 'complete'
        partial |= any(flags)
    return 'partial' if partial else 'none'


class CaptureQueue:
    def __init__(self, root, archive, canonical):
        self.root, self.archive, self.canonical = Path(root), archive, canonical
        self.pages = {}; self.usage_counts = {}; self.unmatched_cas = 0; self.frequency = {}
        self.refresh()

    def add(self, url, name=''):
        try: url = self.canonical(url)
        except (ValueError, TypeError): return None
        row = self.pages.setdefault(url, dict(url=url, name=name or unquote(url.rsplit('/', 1)[-1]).replace('_',' '),
            kind='material' if '/material/' in url else 'formula', priority=3 if '/material/' in url else 4,
            reason='Other material' if '/material/' in url else 'Formula archive', cas=set(), match=set(), formula_count=self.frequency.get(url)))
        if name and (not row['name'] or row['name']==unquote(url.rsplit('/',1)[-1]).replace('_',' ')): row['name']=name
        return row

    def load_frequency(self):
        """Use the downloaded catalogue's per-material formula count, never sum aliases."""
        counts={};rank={}
        def record(slug,value,quality):
            if isinstance(value,bool) or not isinstance(value,int) or value<0:return
            from urllib.parse import quote
            try:url=self.canonical('https://ladanon.com/formulas/material/'+quote(str(slug),safe=''))
            except (ValueError,TypeError):return
            if quality>=rank.get(url,0):counts[url]=value;rank[url]=quality
        for path in sorted(self.archive.folder.glob('formulas__ingredients*/json/*.json')):
            try:payload=json.loads(path.read_text(encoding='utf8'))
            except (OSError,ValueError):continue
            data=payload.get('data',{})
            if not isinstance(data,dict):continue
            if '/api/formulas/graph' in payload.get('source',''):
                for slug,item in data.get('materials',{}).items():
                    if isinstance(item,dict):record(slug,item.get('u'),1)
            if '/api/formulas/materials/search' in payload.get('source',''):
                for item in data.get('results',[]):
                    if isinstance(item,dict):record(item.get('data_id',''),item.get('formula_count'),2)
        self.frequency=counts

    def refresh(self):
        self.pages = {}
        self.load_frequency()
        folder = self.archive.folder
        # Read source manifest, category hrefs, and the original unfinished archive queue.
        try: manifest=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
        except (OSError, ValueError): manifest={}
        for page in manifest.get('pages', []):
            self.add(page.get('url',''), page.get('page_title',''))
            for url in page.get('links', []): self.add(url)
        try:
            coverage=json.loads((folder/'coverage.json').read_text(encoding='utf8'))
            for url in coverage.get('missing_urls', []): self.add(url)
        except (OSError, ValueError): pass
        for path in folder.glob('formulas__ingredients*/page_*.html'):
            for url,name in read_links(path.read_text(encoding='utf8',errors='replace')).items(): self.add(url,name)
        for url, item in list(self.archive.index.items()):
            self.add(url,item.get('title',''))
            for link in item.get('links',[]): self.add(link)
        queue=self.root/'database/ladanon/_queue_inputs/missing_complete_usage.csv'
        if not queue.exists():queue=self.root/'output/ladanon_usage_review/missing_complete_usage.csv'
        gaps=[]
        if queue.exists():
            with queue.open(encoding='utf-8-sig',newline='') as stream: gaps=list(csv.DictReader(stream))
        states={}; self.usage_counts={}
        database=self.root/'ingredient_catalogue.sqlite'
        if not database.exists():database=self.root/'data/ingredient_catalogue.sqlite'
        if database.exists():
            with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as db:
                try:
                    claims={c:json.loads(raw) for c,raw in db.execute('SELECT cas,evidence_json FROM cas_usage_summary')}
                    cases={r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
                    states={c:usage_state(claims.get(c,[])) for c in cases}
                    self.usage_counts={s:sum(v==s for v in states.values()) for s in ('complete','partial','none')}
                except sqlite3.Error: pass
        manual_path=folder/'watcher_manual_links.json'
        manual=json.loads(manual_path.read_text(encoding='utf8')) if manual_path.exists() else {}
        unmatched=set()
        for gap in gaps:
            state=states.get(gap['cas'],gap['current_usage'])
            if state=='complete':continue
            urls=list(dict.fromkeys(gap['ladanon_material_urls'].splitlines()+manual.get(gap['cas'],[])))
            if not urls:
                unmatched.add(gap['cas'])
            for url in urls:
                row=self.add(url)
                if not row:continue
                priority=0 if state=='none' else 1
                if priority<row['priority']:
                    row.update(priority=priority,reason='Missing usage statistics' if state=='none' else 'Partial usage statistics')
                row['cas'].add(gap['cas']);row['match'].add('User-provided page; verify CAS' if url in manual.get(gap['cas'],[]) else gap['match_status'])
        self.unmatched_cas=len(unmatched)

    def ordered(self, query='', mode='Pending'):
        query=query.casefold(); rows=[]
        saved=set(self.archive.index)
        for row in self.pages.values():
            done=row['url'] in saved
            if mode=='Pending' and done:continue
            if mode=='Priority materials' and row['priority']>1:continue
            if mode=='Materials' and row['kind']!='material':continue
            if mode=='Formulas' and row['kind']!='formula':continue
            if mode=='Saved' and not done:continue
            if query and query not in (' '.join([row['name'],row['url'],*row['cas']])).casefold():continue
            rows.append(dict(row,saved=done))
        def sort_key(r):
            previous=(r['saved'],r['priority'],any('printed' not in x for x in r['match']),r['name'].casefold(),r['url'])
            if r['kind']=='material':
                count=r.get('formula_count')
                return (0,count is None,-count if count is not None else 0,*previous)
            return (1,False,0,*previous)
        return sorted(rows,key=sort_key)

    def assign(self,cas,url):
        url=self.canonical(url)
        if '/material/' not in url:raise ValueError('Select a Ladanon material detail page, not a formula.')
        path=self.archive.folder/'watcher_manual_links.json'
        data=json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
        data[cas]=sorted(set(data.get(cas,[]))|{url})
        temp=path.with_suffix('.writing');temp.write_text(json.dumps(data,indent=2),encoding='utf8');temp.replace(path)
        self.refresh()

    def progress(self):
        saved=set(self.archive.index)
        groups={'priority':{u for u,r in self.pages.items() if r['priority']<2},
                'materials':{u for u,r in self.pages.items() if r['kind']=='material'},
                'formulas':{u for u,r in self.pages.items() if r['kind']=='formula'},'all':set(self.pages)}
        return {key:dict(saved=len(urls&saved),total=len(urls),percent=100*len(urls&saved)/len(urls) if urls else 0) for key,urls in groups.items()}

    def export(self):
        folder=self.archive.folder
        rows=self.ordered(mode='All')
        path=folder/'watcher_queue.csv'
        with path.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=['priority','name','formula_count','kind','saved','cas','reason','match','url']);writer.writeheader()
            for r in rows:writer.writerow({key:'; '.join(sorted(r[key])) if isinstance(r[key],set) else r[key] for key in writer.fieldnames})
        report=dict(pages=self.progress(),database_usage=self.usage_counts,usage_gaps_without_known_ladanon_link=self.unmatched_cas,
                    note='Page capture is not database enrichment. Usage candidates with a different CAS require identity review.')
        (folder/'watcher_progress.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        return report


class BatchCycle:
    """Only advance after every URL in the current batch is verified on disk."""
    def __init__(self):
        self.active=False;self.inflight=set();self.tab=None;self.remaining=None

    def begin(self,urls,tab,remaining=None):
        self.inflight=set(urls);self.tab=tab;self.remaining=remaining;self.active=bool(self.inflight)

    def ready(self,saved):return self.active and bool(self.inflight) and self.inflight<=set(saved)

    def pause(self):self.active=False
