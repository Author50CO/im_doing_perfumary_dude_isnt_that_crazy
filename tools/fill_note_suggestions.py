import sys,json,sqlite3
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from perfume_studio.services.note_suggestions import suggestion
with sqlite3.connect(root/'data/ingredient_catalogue.sqlite') as db:
 counts={}
 for id,name,url,raw in db.execute('select id,name,url,metadata_json from catalogue_products').fetchall():
  meta=json.loads(raw);value=suggestion(name,meta,url);meta['note_suggestion']=value
  counts[value['method']]=counts.get(value['method'],0)+1
  db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),id))
 db.execute("update catalogue_meta set value=value||'-suggestions1' where key='version' and value not like '%-suggestions1'")
 print(counts)
