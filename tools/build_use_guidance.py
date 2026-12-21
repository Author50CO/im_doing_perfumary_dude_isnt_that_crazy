"""Build CAS-level use-guidance coverage with explicit unresolved status."""
import sqlite3,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
priority={'dsm-firmenich':0,'Givaudan':0,'Symrise':0,'IFF':0,'Synarome':0,'PerfumersWorld':1,"Perfumer's Apprentice":1,'Fraterworks':1}
with sqlite3.connect(root/'data/ingredient_catalogue.sqlite') as db:
 db.execute('''CREATE TABLE IF NOT EXISTS cas_use_guidance (cas TEXT PRIMARY KEY,status TEXT NOT NULL,evidence_json TEXT NOT NULL)''')
 result={}
 for cas,source,raw in db.execute("select i.identifier,p.source,p.metadata_json from catalogue_identifiers i join catalogue_products p on p.id=i.product_id where i.scheme='CAS' AND i.role NOT IN ('solvent','component','manufacturer alternate') AND p.kind IN ('chemical','natural') AND (p.dilution_pct IS NULL OR p.dilution_pct=100)"):
  result.setdefault(cas,[])
  meta=json.loads(raw)
  for claim in meta.get('use_level_evidence',[]):
   if claim.get('provider')=='Ladanon' and cas not in claim.get('cas_numbers',[]):continue
   provider=claim.get('provider') or source
   result[cas].append(dict(claim,provider=provider,priority=priority.get(provider,2)))
  if meta.get('manufacturer_fine_fragrance_usage'):
   result[cas].append(dict(meta['manufacturer_fine_fragrance_usage'],provider=source,priority=0,kind='manufacturer raw values; units unresolved'))
 for (cas,) in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'"):
  result.setdefault(cas,[])
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_external_usage'").fetchone():
  for cas,raw in db.execute('SELECT cas,evidence_json FROM catalogue_external_usage'):
   result.setdefault(cas,[]).append(dict(json.loads(raw),priority=2))
 counts={}
 db.execute('DELETE FROM cas_use_guidance')
 for cas,claims in result.items():
  unique={json.dumps(claim,sort_keys=True):claim for claim in claims}
  claims=sorted(unique.values(),key=lambda x:x['priority'])
  status='source collected' if any(x.get('kind')!='manufacturer raw values; units unresolved' for x in claims) else 'units unresolved' if claims else 'no published use level collected'
  counts[status]=counts.get(status,0)+1
  db.execute('insert or replace into cas_use_guidance values(?,?,?)',(cas,status,json.dumps(claims,ensure_ascii=False)))
 print(counts)
 db.execute("update catalogue_meta set value=value||'-usage-final' where key='version' and value not like '%-usage-final'")
