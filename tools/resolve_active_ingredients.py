"""Resolve stock solutions through their active ingredient while retaining product composition."""
import collections,json,re,sqlite3,sys,unicodedata,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers,install_catalogue
from perfume_studio.database import Database

def normalized(name):
 name=unicodedata.normalize('NFKD',name).casefold()
 name=re.sub(r'\((?:natural|synthetic|iff|givaudan|firmenich|symrise|bedoukian|takasago)\)','',name)
 return ' '.join(re.sub('[^a-z0-9]+',' ',name).split())

p=ROOT/'data/ingredient_catalogue.sqlite'
verified=[('aurantiol','89-43-0','https://www.givaudan.com/fragrance-beauty/fragrance-ingredients-business/fragrance-molecules/aurantioltm-pure'),('cardamom aldehyde','21662-09-9','https://bedoukian.com/wp-content/uploads/BRI-381-Fragrance-Spec-2020.pdf'),('furaneol','3658-77-3','https://shop.perfumersapprentice.com/p-9387-furaneol-20-in-tec.aspx'),('indole','120-72-9','https://shop.perfumersapprentice.com/c-226-natural-isolates-molecules.aspx')]
with sqlite3.connect(p) as db:
 products=db.execute('select id,name,kind,url,metadata_json from catalogue_products').fetchall()
 count=collections.Counter()
 for id,name,kind,url,raw in products:
  match=next(((word,cas,source) for word,cas,source in verified if re.match(r'^'+re.escape(word)+r'\b',normalized(name))),None)
  if not match:continue
  word,cas,source=match
  if word=='indole' and not re.match(r'^indole(?:\s+(?:pure|crystals|natural|synthetic|1|10|20|50|100|in|alcohol))*(?:\s|$)',normalized(name)):continue
  if word=='aurantiol' and re.search('ultra|replacement|base',name,re.I):continue
  assert cas_numbers(cas)==[cas]
  existing={r[0] for r in db.execute("select identifier from catalogue_identifiers where product_id=? and scheme='CAS'",(id,))}
  dilution=re.search(r'(\d+(?:\.\d+)?)\s*%',name)
  meta=json.loads(raw)
  role='active ingredient' if dilution else 'identity'
  if not existing or cas not in existing:
   db.execute("insert or ignore into catalogue_identifiers values(?,'CAS',?,?)",(id,cas,role));count['verified product links']+=1
  meta['active_ingredient_identity']=dict(name=word,cas=cas,source=source)
  if dilution:
   meta['supplied_dilution_pct']=float(dilution[1]);db.execute("update catalogue_products set kind='dilution',dilution_pct=? where id=?",(float(dilution[1]),id))
  db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),id))
 # Unique pure-material names/aliases support other explicit stock solutions.
 lookup=collections.defaultdict(set);sources=collections.defaultdict(set)
 for id,name,kind,url,raw in products:
  if kind not in ('chemical','natural'):continue
  cases={r[0] for r in db.execute("select identifier from catalogue_identifiers where product_id=? and scheme='CAS'",(id,))}
  if len(cases)!=1:continue
  for label in [name]+[r[0] for r in db.execute('select alias from catalogue_aliases where product_id=?',(id,))]:
   lookup[normalized(label)].update(cases);sources[normalized(label)].add(url)
 for id,name,kind,url,raw in products:
  if db.execute("select 1 from catalogue_identifiers where product_id=? and scheme='CAS'",(id,)).fetchone():continue
  match=re.search(r'\s*@?\s*(\d+(?:\.\d+)?)\s*%\s*(.*)$',name)
  if not match or not 0<float(match[1])<=100:continue
  active=name[:match.start()].strip();label=normalized(active);cases=lookup.get(label,set())
  if len(cases)!=1:continue
  cas=next(iter(cases));meta=json.loads(raw)
  meta['active_ingredient_identity']=dict(name=active,cas=cas,sources=sorted(sources[label]),method='unambiguous active-ingredient name match')
  meta['supplied_dilution_pct']=float(match[1]);meta['supplied_solvent_label']=match[2].strip(' *')
  db.execute("insert into catalogue_identifiers values(?,'CAS',?,'active ingredient')",(id,cas))
  db.execute("update catalogue_products set kind='dilution',dilution_pct=?,metadata_json=? where id=?",(float(match[1]),json.dumps(meta,ensure_ascii=False),id));count['additional dilution links']+=1
 db.execute("update catalogue_meta set value=value||'-activecas1' where key='version' and value not like '%-activecas1'")
 assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
 print(dict(count))
install_catalogue(Database(ROOT/'latest/PerfumeStudio/user_data/perfume_studio.db'),p)
shutil.copy2(p,ROOT/'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
