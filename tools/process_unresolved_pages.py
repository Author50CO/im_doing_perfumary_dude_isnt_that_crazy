"""Reprocess local supplier pages for unresolved identities and explicit mixture evidence."""
import sqlite3,json,re,html,hashlib,collections,sys,unicodedata,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers,install_catalogue
from perfume_studio.database import Database

def norm(s):
 s=unicodedata.normalize('NFKD',s).casefold()
 s=re.sub(r'\((?:natural|synthetic|iff|givaudan|firmenich|symrise|bedoukian|takasago|redistilled)\)','',s)
 s=re.sub(r'\b(?:fcc|pure|crystals|nat)\b','',s)
 return ' '.join(re.sub('[^a-z0-9]+',' ',s).split())

p=ROOT/'data/ingredient_catalogue.sqlite';counts=collections.Counter()
with sqlite3.connect(p) as db:
 lookup=collections.defaultdict(set);origins=collections.defaultdict(set)
 for id,n,u,kind in db.execute('select id,name,url,kind from catalogue_products'):
  if kind not in ('chemical','natural'):continue
  cases={r[0] for r in db.execute("select identifier from catalogue_identifiers where product_id=? and scheme='CAS' and role<>'solvent'",(id,))}
  if len(cases)!=1:continue
  for label in [n]+[r[0] for r in db.execute('select alias from catalogue_aliases where product_id=?',(id,))]:lookup[norm(label)].update(cases);origins[norm(label)].add(u)
 for id,n,source,u,kind,raw in db.execute("select p.id,p.name,p.source,p.url,p.kind,p.metadata_json from catalogue_products p join catalogue_identity_review r on r.product_id=p.id where r.status='needs evidence'").fetchall():
  meta=json.loads(raw);path=ROOT/'tmp/catalogue/details'/(hashlib.sha256(u.encode()).hexdigest()+'.json');text='';page_ok=False
  if path.exists():
   page=json.loads(path.read_bytes())
   if page.get('status')==200:
    page_ok=True;body=page.get('html','');body=re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',body,flags=re.I|re.S);text=re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',body)))
  # Restrict extraction to the product's technical description, before related listings.
  for heading in ['Often used alongside','Customer Reviews','Customers Also Purchased','Related Products']:
   i=text.find(heading)
   if i>=0:text=text[:i]
  matches=list(re.finditer(r'\bCAS\s*(?:number|no\.?|#)?\s*:?\s*(.{0,220})',text,re.I))
  claims=[];mixture=False
  for match in matches:
   value=match[1];leading=value[:60]
   if re.match(r'(?:\(?mixture\)?|proprietary|not applicable|n/?a\b)',leading,re.I):mixture=True
   # Never use constituent CAS from a paragraph after an explicit mixture marker.
   if not mixture:
    lead=re.match(r'[\d\s\-\u2010-\u2014\u2212,;/]+',value)
    if lead:claims.extend(cas_numbers(lead[0]))
  claims=set(claims)
  if len(claims)==1:
   cas=next(iter(claims));db.execute("insert or ignore into catalogue_identifiers values(?,'CAS',?,'listed')",(id,cas))
   meta['cas_mapping_evidence']=dict(method='labelled CAS extracted from cached supplier product page',source=u,cas=cas)
   status,reason='linked','Explicit supplier product CAS extracted';counts['source CAS recovered']+=1
  else:
   labels=[n]
   for field in ['Chemical Name','Alternate product name','Synonyms','Alternative Names']:
    value=meta.get(field,'')
    if isinstance(value,str) and value:labels.extend(re.split('[;|]',value))
   for heading in ['Chemical Name','Alternate product name']:
    match=re.search(re.escape(heading)+r'\s*:?\s*(.{3,250}?)(?=\s+(?:CAS|Vapou?r|Formula|Molecular|Fragrance Family|Odor Description|Appearance|Manufacturer))',text,re.I)
    if match:labels.append(match[1].strip())
   if kind=='dilution':labels.append(re.split(r'\s*@?\s*\(?\d+(?:\.\d+)?\s*%',n,1)[0])
   found=[(label,lookup[norm(label)]) for label in labels if len(lookup.get(norm(label),set()))==1]
   possibilities={cas for _,values in found for cas in values}
   if len(possibilities)==1:
    cas=next(iter(possibilities));label=found[0][0];role='active ingredient' if kind=='dilution' else 'identity'
    db.execute("insert or ignore into catalogue_identifiers values(?,'CAS',?,?)",(id,cas,role))
    meta['cas_mapping_evidence']=dict(method='unique chemical name/synonym from supplier product',cas=cas,source=u,matched_name=label,reference_sources=sorted(origins[norm(label)]))
    if role=='active ingredient':meta['active_ingredient_identity']=dict(name=label,cas=cas,source=u)
    status,reason='inferred identity','Unambiguous supplier chemical name or active-ingredient match';counts['name/synonym resolved']+=1
   elif mixture and kind!='dilution' and kind!='natural':
    kind='blend';status,reason='mixture','Supplier explicitly labels CAS as mixture';meta['composition_status']='Supplier-declared mixture';counts['explicit mixtures classified']+=1
   else:
    # Product-specific descriptive evidence, not mentions of how it is used in other bases.
    descriptions=' '.join(str(v.get('value','')) for v in meta.get('odor_profile_evidence',[]) if v.get('field')=='Supplier product description')
    blend=re.search(r'\b(?:is|are)\s+(?:a|an|our)\s+(?:[\w-]+\s+){0,5}(?:base|blend|mixture|reconstitution)\b',descriptions,re.I)
    if blend:
     kind='blend';status,reason='mixture','Supplier describes product as '+blend[0];meta['composition_status']='Supplier-described proprietary blend';counts['described mixtures classified']+=1
    else:
     status='needs evidence'
     reason='Product page not successfully downloaded' if not page_ok else 'Downloaded page checked: no unambiguous product CAS or matching chemical name; requires supplier documentation'
     counts['still needs evidence']+=1
  db.execute('update catalogue_products set kind=?,metadata_json=? where id=?',(kind,json.dumps(meta,ensure_ascii=False),id));db.execute('update catalogue_identity_review set status=?,reason=? where product_id=?',(status,reason,id))
 db.execute("update catalogue_meta set value=value||'-bulkpageprocessing' where key='version' and value not like '%-bulkpageprocessing'")
 assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
 print(dict(counts));print(db.execute('select status,count(*) from catalogue_identity_review group by status').fetchall())
 review=db.execute('select * from catalogue_identity_review').fetchall()
user=Database(ROOT/'latest/PerfumeStudio/user_data/perfume_studio.db');install_catalogue(user,p)
with user.connect() as c:c.executemany('insert or replace into catalogue_identity_review values(?,?,?)',review)
shutil.copy2(p,ROOT/'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
