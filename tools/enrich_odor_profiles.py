"""Extract attributable odor profiles from collected public catalogue data."""
import sqlite3,json,hashlib,re,html,collections,shutil,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
counts=collections.Counter()
with sqlite3.connect(root/'data/ingredient_catalogue.sqlite') as db:
 for id,name,source,url,raw in db.execute('select id,name,source,url,metadata_json from catalogue_products').fetchall():
  meta=json.loads(raw);evidence=[]
  for field in ['Odor Description','Odour','olfactive_description','olfactive_family','Olfactive Family','Fragrance Family','main_olfactive_family']:
   value=meta.get(field)
   if isinstance(value,dict):value=value.get('name','')
   if value and isinstance(value,str) and value.strip():evidence.append(dict(field=field,value=value.strip(),source=url))
  path=root/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
  if path.exists():
   page=json.loads(path.read_bytes())
   if page.get('status')==200:
    text=page.get('html','')
    text=re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',text,flags=re.I|re.S)
    text=re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',text)))
    if source=='Fraterworks':
     match=re.search(r'Odour\s+(.{3,400}?)\s+(?:Family|Substantivity|Common dilutions|Often used)',text,re.I)
     if match:evidence.append(dict(field='Odour profile',value=match[1].strip(),source=url))
    else:
     match=re.search(r'(?:Olfactive Description|Odor Description)\s*:?\s*(.{3,600}?)\s+(?:Use Level|CAS|Note Impact|Performance|Chemical Properties|Fragrance Family)',text,re.I)
     if match:evidence.append(dict(field='Odor description',value=match[1].strip(),source=url))
  if evidence:
   meta['odor_profile_evidence']=evidence;counts[source]+=1
   db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),id))
 db.execute("update catalogue_meta set value=value||'-odor1' where key='version' and value not like '%-odor1'")
print(dict(counts),flush=True)
from perfume_studio.database import Database
from perfume_studio.services.ingredient_catalogue import install_catalogue
p=root/'data/ingredient_catalogue.sqlite';install_catalogue(Database(root/'latest/PerfumeStudio/user_data/perfume_studio.db'),p)
shutil.copy2(p,root/'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
