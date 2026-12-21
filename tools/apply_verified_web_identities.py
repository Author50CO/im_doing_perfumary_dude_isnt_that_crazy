"""Verified identity corrections from manufacturer/supplier web research."""
import json,re,sqlite3,sys,unicodedata,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers,install_catalogue
from perfume_studio.database import Database

def key(value):
 value=unicodedata.normalize('NFKD',value).casefold()
 return ' '.join(re.sub('[^a-z0-9]+',' ',value).split())

findings=[
 ('benzyl phenyl acetate', '102-16-9', 'https://www.vigon.com/product/benzyl-phenyl-acetate-fcc/?doc=MSDS%2F500030_vigon_sds_us_english.pdf&namee=BenzylPhenylAcetateFCCSDS', None),
 ('ebanol', '67801-20-1', 'https://olfatorium.com/wp-content/uploads/2026/01/4697403-EBANOL-SDS-EN.pdf', None),
 ('florhydral', '125109-85-5', 'https://www.vigon.com/product/florhydral//in-two-minutes/?doc=PACKET%2F501126packet.pdf&namee=FlorhydralAllDocuments', None),
 ('freskomenthe', '14765-30-1', 'https://www.givaudan.com/fragrance-beauty/fragrance-ingredients-business/fragrance-molecules/freskomenthetm', None),
 ('folione', '111-12-6', 'https://ies-ingredients.com/en/produit/folione/', None),
 ('cyclamen aldehyde extra', '103-95-7', 'https://www.givaudan.com/fragrance-beauty/fragrance-ingredients-business/fragrance-molecules/cyclamen-aldehyde-extra', None),
 ('cumin nitrile', '13816-33-6', 'https://ies-ingredients.com/app/uploads/2022/05/CATALOGUE-IES-FRAGRANCE-INGREDIENTS-2022.pdf', None),
 ('ethyl furaneol', '27538-10-9', 'https://static.cymitquimica.com/products/54/pdf/sds-OR912424.pdf', None),
 ('anise myrtle oil', '8008-46-6', 'https://shop.perfumersapprentice.com/p-9472-anise-myrtle-oil.aspx', 'natural'),
 ('myrrh absolute', '9000-45-7', 'https://fraterworks.com/products/myrrh-resinoid-50-tec', None),

 ('proflora','5205-11-8','https://shop.perfumersapprentice.com/msds/8580.pdf',None),
 ('sauvignone 100','851768-51-9','https://www.takasago.com/ja/node/707','dilution'),
 ('davana india','8016-03-3','https://pubchem.ncbi.nlm.nih.gov/compound/Oils_-davana','natural'),
 ('okoumal','131812-67-4','https://fraterworks.com/products/okoumal',None),
 ('sylvamber','54464-57-2','https://fraterworks.com/products/sylvamber',None),
 ('piperitone','89-81-6','https://fraterworks.com/products/piperitone',None),
 ('parmentier pyrazine','27043-05-6','https://fraterworks.com/products/parmentier-pyrazine',None),
 ('phenyl propyl cinnamate','122-68-9','https://fraterworks.com/products/phenyl-propyl-cinnamate',None),
 ('trans 2 octenal','2548-87-0','https://fraterworks.com/products/trans-2-octenal',None),
 ('theobromal','134-96-3','https://fraterworks.com/products/thoebromal',None),
 ('damarose alpha','24720-09-0','https://www.firmenich.com/sites/default/files/uploads/files/ingredients/marketing-sheet/perfumery/DAMAROSE_ALPHA_937449.pdf',None),
]
p=ROOT/'data/ingredient_catalogue.sqlite';added=0
with sqlite3.connect(p) as db:
 for product,name,kind,raw in db.execute('select id,name,kind,metadata_json from catalogue_products').fetchall():
  label=key(name);meta=json.loads(raw)
  for term,cas,source,new_kind in findings:
   if not (label==term or label.startswith(term+' ')):continue
   if 'replacement' in label or 'replacer' in label:continue
   assert cas_numbers(cas)==[cas]
   existing={r[0] for r in db.execute("select identifier from catalogue_identifiers where product_id=? and scheme='CAS'",(product,))}
   if existing and cas not in existing:
    db.execute("update catalogue_identity_review set status='conflicting evidence',reason=? where product_id=?",('Verified web source differs from stored CAS: '+source,product));continue
   if cas not in existing:
    db.execute("insert into catalogue_identifiers values(?,'CAS',?,?)",(product,cas,'active ingredient' if new_kind=='dilution' or kind=='dilution' else 'identity'));added+=1
   meta['cas_mapping_evidence']=dict(method='verified web manufacturer/supplier source',cas=cas,sources=[source])
   if term=='sauvignone 100':
    meta['supplied_dilution_pct']=0.01;meta['supplied_solvent_label']='Triethyl citrate';meta['active_ingredient_identity']=dict(name='5-Mercapto-5-methylhexan-3-one',cas=cas,source=source)
    db.execute('update catalogue_products set dilution_pct=0.01 where id=?',(product,))
   db.execute('update catalogue_products set metadata_json=?,kind=? where id=?',(json.dumps(meta,ensure_ascii=False),new_kind or kind,product))
   db.execute("update catalogue_identity_review set status='linked',reason=? where product_id=?",('Verified manufacturer/supplier source: '+source,product))
  if label=='parmantheme':
   db.execute("update catalogue_products set kind='blend' where id=?",(product,));meta['composition_status']='Undisclosed mixture';meta['composition_source']='https://perfumersupplyhouse.com/product/parmantheme-firmenich/'
   db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),product))
   db.execute("update catalogue_identity_review set status='mixture',reason='Supplier identifies proprietary base; no single CAS' where product_id=?",(product,))
  if label=='lorysia' and not meta.get('preferred_identity_source'):
   meta['identity_conflict_sources']=['https://www.vigon.com/product/lorysia/?doc=PACKET%2F508326packet.pdf&namee=LorysiaAllDocuments','https://fraterworks.com/products/lorysia']
   db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),product))
   db.execute("update catalogue_identity_review set status='conflicting evidence',reason='Supplier SDS identifies mixture; other suppliers list parent acetate CAS; product-specific composition verification required' where product_id=?",(product,))
 db.execute("update catalogue_meta set value=value||'-webverified1' where key='version' and value not like '%-webverified1'")
 print('New web-verified CAS links',added)
 print(db.execute('select status,count(*) from catalogue_identity_review group by status').fetchall())
 assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
install_catalogue(Database(ROOT/'latest/PerfumeStudio/user_data/perfume_studio.db'),p)
shutil.copy2(p,ROOT/'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
