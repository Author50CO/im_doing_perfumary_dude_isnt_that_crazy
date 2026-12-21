"""Extract sourced concentrate-use levels without treating them as IFRA limits."""
import sqlite3,json,hashlib,re,collections,shutil,sys,html
from pathlib import Path
from bs4 import BeautifulSoup
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
counts=collections.Counter()
with sqlite3.connect(root/'data/ingredient_catalogue.sqlite') as db:
 for id,source,url,raw in db.execute('select id,source,url,metadata_json from catalogue_products').fetchall():
  meta=json.loads(raw);claims=[]
  path=root/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
  text=''
  if path.exists():
   raw_html=json.loads(path.read_bytes()).get('html','')
   raw_html=re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',raw_html,flags=re.I|re.S)
   text=re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',raw_html)))
  if source=='PerfumersWorld':
   m=re.search(r'Typical usage in perfume compounds:\s*([\d.]+)%\s*From\s*([\d.]+)%\s*Average\s*([\d.]+)%\s*Maximum',text,re.I)
   if m and 0<=float(m[1])<=float(m[2])<=float(m[3])<=100:
    claims.append(dict(basis='fragrance concentrate',kind='supplier typical usage',minimum_pct=float(m[1]),typical_pct=float(m[2]),maximum_pct=float(m[3]),raw=m[0],source=url))
  elif source=='Fraterworks':
   fields={}
   for key,label in [('median_pct','Median use in perfumes'),('average_pct','Average use'),('minimum_pct','Minimum observed'),('maximum_pct','Maximum observed')]:
    match=re.search(r'(tr\.?|[\d,.]+%)\s*'+label,text,re.I)
    if match:
     value=match[1]
     if value.lower().startswith('tr'):fields[key.replace('_pct','_raw')]='trace'
     else:fields[key]=float(value.rstrip('%').replace(',',''))
   if fields:
    claims.append(dict(basis='fragrance concentrate',kind='observed usage statistics',source=url,**fields))
  if not claims and text:
   patterns=[
    (r'(?:Typical Use Level|Recommended Use Level|Use Level)\s*:?\s*((?:[Uu]p to\s*|[Tt]races? to\s*)?(?:[<>]\s*)?[\d.]+\s*(?:[-?]\s*[\d.]+\s*)?%)([^.]{0,90})','supplier recommendation'),
    (r'(?:Recommended|Typical)\s+(?:usage|dosage|concentration)\s*:?\s*([\d.]+\s*(?:[-?]\s*[\d.]+\s*)?%)([^.]{0,90})','supplier recommendation')]
   for pattern,kind in patterns:
    match=re.search(pattern,text,re.I)
    if match:
     context=match[0]
     if re.search(r'flavou?r|food|ifra|category',context,re.I):continue
     basis='fragrance concentrate' if re.search(r'concentrate|perfume compound',context,re.I) else 'unspecified'
     claims.append(dict(basis=basis,kind=kind,raw=context.strip(),source=url))
     break
  if not claims:
   for field in ['Use Level','Use level','Typical Use Level']:
    value=str(meta.get(field,'')).strip()
    if re.search(r'\d',value) and '%' in value:
     claims.append(dict(basis='unspecified',kind='supplier use guidance',raw=value,source=url))
  if claims:
   meta['use_level_evidence']=claims
   meta['use_level_status']='sourced'
   db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),id));counts[source]+=1
  else:
   meta['use_level_status']='no published use level collected'
   db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),id))
 db.execute("update catalogue_meta set value=value||'-usage2' where key='version' and value not like '%-usage2'")
print(dict(counts),flush=True)
shutil.copy2(root/'data/ingredient_catalogue.sqlite',root/'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
from perfume_studio.database import Database
from perfume_studio.services.ingredient_catalogue import install_catalogue
install_catalogue(Database(root/'latest/PerfumeStudio/user_data/perfume_studio.db'),root/'data/ingredient_catalogue.sqlite')
