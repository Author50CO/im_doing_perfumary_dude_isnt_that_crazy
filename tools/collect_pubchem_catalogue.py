"""Cache PubChem synonyms only for CAS identifiers already in the fragrance index."""
import concurrent.futures,json,sqlite3,threading,time,re
from pathlib import Path
from urllib.parse import quote
import requests
ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/'tmp/catalogue/pubchem';CACHE.mkdir(exist_ok=True)
lock=threading.Lock();last=0;blocked=False
conn=sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite')
rows=conn.execute("""SELECT i.identifier,p.name FROM catalogue_identifiers i JOIN catalogue_products p ON p.id=i.product_id
 WHERE i.scheme='CAS' AND i.role='identity' AND p.kind='chemical'
 AND p.source IN ('dsm-firmenich','Givaudan','Symrise','Bundled identity snapshot')
 ORDER BY CASE p.source WHEN 'Bundled identity snapshot' THEN 0 WHEN 'Givaudan' THEN 1 ELSE 2 END,p.name""").fetchall();conn.close()
seeds={}
for cas,name in rows:seeds.setdefault(cas,name)
limit=int(__import__('sys').argv[1]) if len(__import__('sys').argv)>1 else 200
jobs=list(seeds.items())[:limit]
def fetch(job):
 global last,blocked
 cas,name=job;path=CACHE/(cas+'.json')
 if path.exists():return 'cached'
 if blocked:return 'paused'
 url='https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/'+quote(cas,safe='')+'/synonyms/JSON'
 with lock:
  time.sleep(max(0,.4-(time.monotonic()-last)));last=time.monotonic()
 try:
  r=requests.get(url,timeout=20)
  if r.status_code in {403,429}:blocked=True
  r.raise_for_status()
  infos=r.json().get('InformationList',{}).get('Information',[])
  if len(infos)!=1:return 'ambiguous'
  info=infos[0];syns=info.get('Synonym',[])
  if cas not in syns:return 'CAS not confirmed in synonyms'
  aliases=[s for s in syns if 2<=len(s)<=140 and re.search('[A-Za-z]',s) and not re.match(r'^(?:CHEBI|CHEMBL|DTXSID|NSC|UNII|SCHEMBL|EINECS|MFCD|AKOS|CID|EC-|InChI)',s,re.I)][:200]
  item={'url':url,'cas':cas,'name':name,'cid':info['CID'],'synonyms':aliases,'retrieved_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
  path.write_text(json.dumps(item,ensure_ascii=False),encoding='utf-8');return 'collected'
 except (requests.RequestException,ValueError) as exc:
  return type(exc).__name__
counts={}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 for i,status in enumerate(pool.map(fetch,jobs),1):
  counts[status]=counts.get(status,0)+1
  if i%25==0:print(i,counts,flush=True)
print('PubChem finished',counts,flush=True)
(ROOT/'tmp/catalogue/pubchem_status.json').write_text(json.dumps({'requested':len(jobs),'results':counts}),encoding='utf-8')
