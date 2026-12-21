"""Fill genuine description gaps using CAS-labelled cached TGSC supplier prose."""
import collections,json,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.report_catalogue_coverage import DESCRIPTIVE_FIELDS
from tools.enrich_description_search import EMPTY
from perfume_studio.services.ingredient_catalogue import normalize_alias

def main():
    audit=ROOT/'output/description_synonym_audit'
    pages=json.loads((audit/'downloaded_tgsc_index.json').read_text(encoding='utf8'))
    counts=collections.Counter();changed=[]
    with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT/'tmp/catalogue_before_tgsc_supplier_descriptions.sqlite') as backup:db.backup(backup)
        ids=collections.defaultdict(set);bycas=collections.defaultdict(list)
        for p,c in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')"):ids[p].add(c);bycas[c].append(p)
        products={p:dict(name=n,source=s,url=u,meta=json.loads(m)) for p,n,s,u,m in db.execute('SELECT id,name,source,url,metadata_json FROM catalogue_products')}
        described={c for p,x in products.items() for c in ids[p] if any(e.get('field') in DESCRIPTIVE_FIELDS and e.get('value') and e.get('source') for e in x['meta'].get('odor_profile_evidence',[]))}
        for page in pages:
            # Persist the source's actual synonym table, so subsequent material
            # lookups benefit too. Keep synonyms attached to their original CAS.
            source_pid=next((p for p,x in products.items() if x['url']==page['url'] and x['source']=='The Good Scents Company' and ids[p]&set(page['cas'])),None)
            if source_pid:
                for alias in page['names']:
                    key=normalize_alias(alias)
                    if len(key)<3:continue
                    cur=db.execute('INSERT OR IGNORE INTO catalogue_aliases VALUES(?,?,?,?)',(source_pid,alias,key,'TGSC source synonym'))
                    counts['source synonyms added']+=cur.rowcount
            targets=set(page['cas'])-described
            if not targets:continue
            evidence=[]
            if page.get('description') and not EMPTY.fullmatch(page['description']):
                evidence.append(dict(field='Odor description',value=page['description'],source=page['url'],provider='The Good Scents Company'))
            for item in page.get('supplier_descriptions',[]):
                if EMPTY.fullmatch(item['value']):continue
                evidence.append(dict(field='Odor description',value=item['value'],source=page['url'],provider=item['provider'],
                                     attribution='Supplier description reproduced by The Good Scents Company'))
            if not evidence:continue
            for cas in sorted(targets):
                pids=sorted(bycas.get(cas,[]),key=lambda p:(products[p]['url']!=page['url'],products[p]['source']!='The Good Scents Company',p))
                if not pids:continue
                pid=pids[0];meta=products[pid]['meta'];existing=meta.setdefault('odor_profile_evidence',[])
                for item in evidence:
                    e=dict(item,identity_match='CAS explicitly listed on source page',source_cas=page['cas'],applicability='source-listed material; supplied grades retained in description')
                    if e not in existing:existing.append(e);counts['descriptions added']+=1
                db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),pid))
                changed.append(dict(cas=cas,name=products[pid]['name'],source=page['url'],evidence=evidence));described.add(cas)
        if changed or counts['source synonyms added']:db.execute("UPDATE catalogue_meta SET value=value||'-tgsc-supplier-descriptions-v1' WHERE key='version'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    counts['newly described CAS']=len(changed)
    (audit/'recovered_descriptions.json').write_text(json.dumps(changed,ensure_ascii=False,indent=2),encoding='utf8')
    (audit/'recovery_summary.json').write_text(json.dumps(counts,indent=2),encoding='utf8');print(json.dumps(counts))

if __name__=='__main__':main()
