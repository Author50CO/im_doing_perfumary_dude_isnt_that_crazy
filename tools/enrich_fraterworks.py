import sys,json,hashlib,re,html,sqlite3,concurrent.futures,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from collect_catalogue_pages import fetch
root=Path(__file__).resolve().parents[1]
db=sqlite3.connect(root/'data/ingredient_catalogue.sqlite')
jobs=db.execute("select id,url,metadata_json from catalogue_products where source='Fraterworks'").fetchall()
def run(job):
 product,url,metadata=job
 item=fetch(url)
 return product,url,metadata,item
count=0
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
 for index,(product,url,metadata,item) in enumerate(pool.map(run,jobs),1):
  raw=item.get('html','')
  match=re.search(r'Classification:\s*([^<>]{1,50}?)\s*<span class="note-info"',raw,re.I)
  if match:
   meta=json.loads(metadata);meta['Classification']=html.unescape(match[1]).strip();meta['classification_source']=url
   text=html.unescape(re.sub('<[^>]+>',' ',raw))
   life=re.search(r'Substantivity\s+([<>]?\s*[\d,.]+\s+(?:hours|days|weeks))\s+on a smelling strip',text,re.I)
   if life:meta['Tenacity on blotter']=life[1].strip()
   db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),product));count+=1
  if index%100==0:db.commit();print(index,'checked',count,'classified',flush=True)
db.execute("update catalogue_meta set value=value||'-fwfull' where key='version' and value not like '%-fwfull'");db.commit()
print('Finished',len(jobs),count,flush=True)
