"""Recover supplier classification and blotter evidence from cached product pages."""
import hashlib
import html
import json
import re
import sqlite3
from pathlib import Path

root=Path(__file__).resolve().parents[1]
with sqlite3.connect(root/'data/ingredient_catalogue.sqlite') as db:
    count=0
    for product,url,metadata in db.execute("select id,url,metadata_json from catalogue_products where source='Fraterworks'").fetchall():
        file=root/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
        if not file.exists():continue
        raw=json.loads(file.read_bytes()).get('html','')
        match=re.search(r'Classification:\s*([^<>]{1,32}?)\s*<span class="note-info"',raw,re.I)
        if not match:continue
        meta=json.loads(metadata)
        meta['Classification']=html.unescape(match[1]).strip()
        meta['classification_source']=url
        text=html.unescape(re.sub('<[^>]+>',' ',raw))
        life=re.search(r'Substantivity\s+([<>]?\s*[\d,.]+\s+(?:hours|days|weeks))\s+on a smelling strip',text,re.I)
        if life:meta['Tenacity on blotter']=life[1].strip()
        db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),product))
        count+=1
    if count:db.execute("update catalogue_meta set value=value||'-vendor' where key='version' and value not like '%-vendor'")
    print(count,'vendor classifications')
