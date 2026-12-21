"""Ingest downloaded Fraterworks pages without making network requests."""
import collections,hashlib,html,json,re,sqlite3,sys,unicodedata
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers,normalize_alias
from perfume_studio.services.note_suggestions import suggestion

def clean(value):
 return re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',value))).strip()

def number(value):
 return float(value.replace(',','').rstrip('%'))

counts=collections.Counter();changed=[]
with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
 with sqlite3.connect(ROOT/'tmp/catalogue_before_frater_completed.sqlite') as backup:db.backup(backup)
 for id,name,url,kind,raw in db.execute("SELECT id,name,url,kind,metadata_json FROM catalogue_products WHERE source='Fraterworks'").fetchall():
  path=ROOT/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
  if not path.exists():counts['missing pages']+=1;continue
  try:page=json.loads(path.read_bytes())
  except (OSError,ValueError):counts['unreadable pages']+=1;continue
  if page.get('status')!=200 or not page.get('html'):counts['failed pages']+=1;continue
  body=page['html']
  if re.search(r'cf-chl-|captchaPage',body):counts['challenge pages']+=1;continue
  counts['successful pages']+=1;meta=json.loads(raw)
  meta['source_page_sha256']=hashlib.sha256(body.encode()).hexdigest()
  casfield=re.search(r'\bCAS:\s*([^<\n]{1,300})',body,re.I)
  if casfield:
   claim=clean(casfield[1]);meta['listed_cas_raw']=claim;cases=cas_numbers(claim)
   prior={r[0] for r in db.execute("SELECT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS'",(id,))}
   if cases:
    for cas in cases:db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,'listed')",(id,cas))
    if not prior:counts['new CAS product mappings']+=1
    meta['supplier_identity_evidence']=dict(cas=cases,raw=claim,source=url)
    review=db.execute('SELECT status FROM catalogue_identity_review WHERE product_id=?',(id,)).fetchone()
    if review and review[0]=='needs evidence':db.execute("UPDATE catalogue_identity_review SET status='linked',reason='Explicit CAS from completed Fraterworks page download' WHERE product_id=?",(id,))
   elif re.fullmatch(r'(?:mixture|proprietary|n/?a)',claim,re.I) and kind not in ('natural','dilution'):
    kind='blend';meta['composition_status']='Supplier-declared mixture'
    db.execute("UPDATE catalogue_identity_review SET status='mixture',reason='Supplier CAS field identifies mixture' WHERE product_id=?",(id,))
  classified=re.search(r'Classification:\s*([^<\n]+)',body,re.I)
  if classified:
   meta['Classification']=clean(classified[1]);meta['classification_source']=url;counts['note classifications']+=1
   if not meta.get('preferred_identity_source') or meta['preferred_identity_source']==url:meta['note_suggestion']=suggestion(name,meta,url)
  # Read the labelled statistic blocks so concentrate and base values stay distinct.
  statistics={};base_statistics={}
  for block in re.findall(r'<div class="fw-usage__stat">(.*?)</div>',body,re.S):
   label=re.search(r'class="fw-usage__stat-label"[^>]*>(.*?)</span>',block,re.S)
   value=re.search(r'class="fw-usage__stat-value"[^>]*>(.*?)</span>',block,re.S)
   if not label or not value:continue
   field={'median use in perfumes':'median','average use':'average','minimum observed':'minimum','maximum observed':'maximum'}.get(clean(label[1]).lower())
   if not field:continue
   text=clean(value[1])
   if text.lower().startswith('tr'):statistics[field+'_raw']='trace'
   elif re.fullmatch(r'[\d,.]+%',text):statistics[field+'_pct']=number(text)
   base=re.search(r'class="fw-usage__stat-bases-value"[^>]*>(.*?)</span>',block,re.S)
   if base:
    text=clean(base[1])
    if text.lower().startswith('tr'):base_statistics[field+'_raw']='trace'
    elif re.fullmatch(r'[\d,.]+%',text):base_statistics[field+'_pct']=number(text)
  if statistics:
   claims=[dict(basis='fragrance concentrate',kind='observed usage statistics',source=url,**statistics)]
   if base_statistics:claims.append(dict(basis='bases',kind='observed usage statistics',source=url,**base_statistics))
   meta['use_level_evidence']=claims;counts['usage statistics']+=1
  for field,css in [('strength','s'),('impact','i')]:
   match=re.search(r'class="fw-oscale__val--'+css+r'"[^>]*>(\d+)</',body)
   if match:meta.setdefault('fraterworks_odor_ratings',{})[field]=int(match[1])
  if meta.get('fraterworks_odor_ratings'):
   meta['fraterworks_odor_ratings'].update(scale='0-10',source=url);counts['strength / impact ratings']+=1
  description=re.search(r'<div[^>]*class="[^"]*product__description[^"]*"[^>]*>(.*?)</div>',body,re.S)
  profiles=[e for e in meta.get('odor_profile_evidence',[]) if e.get('source')!=url]
  if description:
   value=clean(description[1])
   if value:
    profiles.append(dict(field='Supplier product description',value=value,source=url));counts['product descriptions']+=1
    if re.search(r'\b(?:range of dyes|perfume colo[u]?rant)\b',value,re.I):
     meta['excluded_from_fragrance_catalogue']='Perfume dye / colorant';counts['excluded colorants']+=1
  text=clean(re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',body,flags=re.I|re.S))
  profile=re.search(r'Odour Profile\s+(.{3,1200}?)\s+Uses\b',text,re.I)
  if profile:profiles.append(dict(field='Odour profile',value=profile[1],source=url));counts['odor profiles']+=1
  lifetime=re.search(r'(?:Substantivity|Longevity)\s+(?:Lasts\s+)?([<>]?\s*[\d,.]+\s*(?:hours?|weeks?|days?))\s+on a smelling strip',text,re.I)
  if lifetime:meta['Tenacity on blotter']=lifetime[1];counts['blotter lifetimes']+=1
  synonyms=re.search(r'Synonyms:\s*([^<\n]{1,1000})',body,re.I)
  if synonyms:
   for alias in re.split('[;,]',clean(synonyms[1])):
    alias=alias.strip()
    if alias:db.execute('INSERT OR IGNORE INTO catalogue_aliases VALUES(?,?,?,?)',(id,alias,normalize_alias(alias),'supplier synonym'))
  if profiles:meta['odor_profile_evidence']=profiles
  db.execute('UPDATE catalogue_products SET kind=?,metadata_json=? WHERE id=?',(kind,json.dumps(meta,ensure_ascii=False),id))
 db.execute("UPDATE catalogue_meta SET value=value||'-fratercomplete1' WHERE key='version' AND value NOT LIKE '%-fratercomplete1'")
 assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
 print(dict(counts),flush=True)
 (ROOT/'tmp/frater_completed_ingest_report.json').write_text(json.dumps(dict(counts),indent=2),encoding='utf8')
