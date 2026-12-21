import sqlite3,json,re,shutil
from pathlib import Path
root=Path(__file__).resolve().parents[1]
reference=root/'data/ingredient_catalogue.sqlite'
with sqlite3.connect(reference) as db:
 evidence={}
 for cas,metadata in db.execute("select i.identifier,p.metadata_json from catalogue_products p join catalogue_identifiers i on p.id=i.product_id where p.source='Fraterworks' and i.scheme='CAS'"):
  meta=json.loads(metadata)
  if meta.get('Classification'):evidence.setdefault(cas,[]).append(meta)
 count=0
 for product,metadata in db.execute('select id,metadata_json from catalogue_products').fetchall():
  meta=json.loads(metadata)
  if meta.get('Classification'):continue
  cases=[r[0] for r in db.execute("select identifier from catalogue_identifiers where product_id=? and scheme='CAS'",(product,))]
  if len(cases)!=1:continue
  claims=evidence.get(cases[0],[])
  labels={x['Classification'] for x in claims}
  if len(labels)!=1:continue
  meta['Classification']=claims[0]['Classification'];meta['classification_source']=claims[0]['classification_source'];meta['classification_match']='CAS consensus'
  db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),product));count+=1
 db.execute("update catalogue_meta set value=value||'-casnotes' where key='version' and value not like '%-casnotes'")
 print('CAS-enriched catalogue records',count)
shutil.copy2(reference,root/'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
from perfume_studio.database import Database
from perfume_studio.services.ingredient_catalogue import install_catalogue
from perfume_studio.ui.analysis import suggested_positions
user=Database(root/'latest/PerfumeStudio/user_data/perfume_studio.db')
install_catalogue(user,reference)
print('Inventory suggestions',len(suggested_positions(user)),'of',len(user.list_materials()))
