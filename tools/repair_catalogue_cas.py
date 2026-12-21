"""Repair missing product CAS links using explicit source claims and unique aliases."""
import collections,hashlib,html,json,re,sqlite3,sys,unicodedata
from pathlib import Path
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers

def key(value):
    value=unicodedata.normalize('NFKD',value).casefold()
    value=value.replace('®','').replace('™','')
    value=re.sub(r'\((?:iff|givaudan|firmenich|symrise|bedoukian|takasago)\)\s*\**$','',value)
    return ' '.join(re.sub('[^a-z0-9]+',' ',value).split())

def main():
    path=ROOT/'data/ingredient_catalogue.sqlite'
    with sqlite3.connect(path) as db:
        backup=ROOT/'tmp/catalogue_before_cas_cleanup.sqlite'
        if not backup.exists():
            with sqlite3.connect(backup) as destination:db.backup(destination)
        products=db.execute('SELECT id,name,source,url,kind,metadata_json FROM catalogue_products').fetchall()
        linked=collections.defaultdict(set)
        for product,cas in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS'"):
            linked[product].add(cas)
        before=sum(not linked[row[0]] for row in products)
        recovered=collections.Counter()
        for product,name,source,url,kind,raw in products:
            if linked[product]:continue
            meta=json.loads(raw)
            claims=cas_numbers(meta.get('listed_cas_raw',''))
            evidence=url
            cache=ROOT/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
            if cache.exists():
                page=json.loads(cache.read_bytes())
                if page.get('status')==200:
                    body=page.get('html','')
                    # Use only labelled CAS content, excluding recommendations and related products.
                    match=re.search(r'CAS:\s*([^<\n]{1,250})',body,re.I)
                    if match:claims=cas_numbers(html.unescape(match[1])) or claims
            if claims:
                for cas in claims:
                    db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,'listed')",(product,cas));linked[product].add(cas)
                meta['cas_mapping_evidence']=dict(method='supplier CAS field',source=evidence,cas=claims)
                db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),product))
                recovered['explicit source CAS']+=1
        aliases=collections.defaultdict(set)
        evidence=collections.defaultdict(set)
        for product,name,source,url,kind,raw in products:
            if kind=='blend':continue
            if linked[product]:
                aliases[key(name)].update(linked[product]);evidence[key(name)].add(url)
        for product,alias in db.execute('SELECT product_id,alias FROM catalogue_aliases'):
            if linked[product]:
                aliases[key(alias)].update(linked[product])
        # TGSC CAS indexes provide independent, labelled name-to-CAS associations.
        for index in (ROOT/'tmp/catalogue/tgsc').glob('index-*.json'):
            data=json.loads(index.read_bytes())
            soup=BeautifulSoup(data.get('html',''),'html.parser')
            for row in soup.find_all('tr'):
                cells=row.find_all('td',recursive=False)
                if len(cells)<2:continue
                cases=cas_numbers(cells[0].get_text(' ',strip=True))
                if len(cases)!=1:continue
                for anchor in cells[1].find_all('a'):
                    label=key(anchor.get_text(' ',strip=True))
                    if not label:continue
                    aliases[label].update(cases)
                    match=re.search(r"openMainWindow\(['\"]([^'\"]+)",anchor.get('onclick',''))
                    if match:evidence[label].add('https://www.thegoodscentscompany.com'+match[1])
        unresolved=[]
        for product,name,source,url,kind,raw in products:
            if linked[product]:continue
            meta=json.loads(raw)
            if re.search(r'\bmixture\b',str(meta.get('listed_cas_raw','')),re.I):
                db.execute("UPDATE catalogue_products SET kind='blend' WHERE id=?",(product,))
                kind='blend'
            if kind=='blend':unresolved.append((name,source,'mixture'));continue
            matches=aliases.get(key(name),set())
            if len(matches)!=1:
                unresolved.append((name,source,'ambiguous' if matches else 'no exact identity evidence'));continue
            cas=next(iter(matches))
            db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,'identity')",(product,cas));linked[product].add(cas)
            current=db.execute('SELECT metadata_json FROM catalogue_products WHERE id=?',(product,)).fetchone()[0]
            meta=json.loads(current)
            meta['cas_mapping_evidence']=dict(method='unique normalized name / reference alias',cas=cas,sources=sorted(evidence.get(key(name),set())))
            db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),product))
            recovered['unique identity match']+=1
        db.execute("UPDATE catalogue_meta SET value=value||'-cascleanup2' WHERE key='version' AND value NOT LIKE '%-cascleanup2'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        report=dict(before_unmapped=before,after_unmapped=sum(not linked[r[0]] for r in products),recovered=dict(recovered),unresolved=unresolved)
        (ROOT/'tmp/cas_cleanup_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print({k:v for k,v in report.items() if k!='unresolved'},flush=True)
if __name__=='__main__':main()
