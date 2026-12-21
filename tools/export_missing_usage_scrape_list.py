"""Export every usage gap with evidence-linked Ladanon pages and search fallbacks.

Read-only against SQLite. Does not generate guessed material slugs or scrape sites.
"""
import collections
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote, urlencode

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers
from tools.report_catalogue_coverage import dosage_state


def normalized(value):
    # Strip trademarks BEFORE NFKD: NFKD turns the trademark glyph into "TM".
    value=value.replace('\u2122','').replace('\u00ae','').replace('\u2120','')
    value=value.translate(str.maketrans({'\u03b1':'alpha','\u03b2':'beta','\u03b3':'gamma','\u03b4':'delta'}))
    value=unicodedata.normalize('NFKD',value).casefold()
    value=''.join(c for c in value if not unicodedata.combining(c))
    value=re.sub(r'[\u00ae\u2122]','',value)
    return ' '.join(re.sub('[^a-z0-9]+',' ',value).split())


def page_url(material_id):
    return 'https://ladanon.com/formulas/material/'+quote(material_id,safe='')


def main():
    out=ROOT/'output/usage_scrape_queue'
    out.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect((ROOT/'data/ingredient_catalogue.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        all_cas={row[0] for row in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
        claims={cas:json.loads(raw) for cas,raw in db.execute('SELECT cas,evidence_json FROM cas_usage_summary')}
        missing={cas for cas in all_cas if dosage_state(claims.get(cas,[]))!='complete'}
        products={pid:dict(name=name,source=source,kind=kind,url=url) for pid,name,source,kind,url in db.execute('SELECT id,name,source,kind,url FROM catalogue_products')}
        by_cas=collections.defaultdict(set)
        for pid,cas in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS'"):
            if cas in missing:by_cas[cas].add(pid)
        source_priority={'Givaudan':0,'dsm-firmenich':0,'Symrise':0,'Synarome':0,
            'Fraterworks':1,"Perfumer's Apprentice":2,'PerfumersWorld':2,'The Good Scents Company':3}
        def product_score(pid):
            p=products[pid]
            return (p['kind'] not in ('chemical','natural'),source_priority.get(p['source'],9),len(p['name']),p['name'].casefold())
        archives={}
        exact=collections.defaultdict(set)
        candidates=collections.defaultdict(lambda:collections.defaultdict(set))
        product_cas=collections.defaultdict(set)
        name_cas=collections.defaultdict(set)
        for cas,pids in by_cas.items():
            for pid in pids:
                product_cas[pid].add(cas)
                name_cas[normalized(products[pid]['name'])].add(cas)
        for mid,name,status,raw_cases,raw_pids,raw_evidence,raw_stats in db.execute('SELECT * FROM catalogue_ladanon_materials'):
            cases=json.loads(raw_cases)
            evidence=json.loads(raw_evidence)
            stats=json.loads(raw_stats)
            archives[mid]=dict(name=name,status=status,url=page_url(mid),statistics=stats)
            for cas in cases:
                if cas in missing:exact[cas].add(mid)
            original={cas for value in evidence.get('original_cas',[]) for cas in cas_numbers(value)}
            for cas in original & missing:
                if mid not in exact[cas]:candidates[cas][mid].add('original archive CAS claim; identity review selected a different identity')
            for pid in json.loads(raw_pids):
                for cas in product_cas.get(pid,()):
                    if mid not in exact[cas]:candidates[cas][mid].add('linked supplier product; CAS equivalence requires review')
            for cas in name_cas.get(normalized(name),()):
                if mid not in exact[cas]:candidates[cas][mid].add('exact normalized product-name match; CAS equivalence requires review')
        rows=[]
        links=[]
        for cas in missing:
            pids=sorted(by_cas[cas],key=product_score)
            names=list(dict.fromkeys(products[pid]['name'] for pid in pids))
            material=names[0] if names else cas
            direct=sorted(exact.get(cas,()),key=lambda mid:archives[mid]['name'].casefold())
            related=sorted((mid for mid in candidates.get(cas,{}) if mid not in direct),key=lambda mid:archives[mid]['name'].casefold())
            current=[x for x in claims.get(cas,[]) if x.get('basis')=='fragrance concentrate']
            def available(x):
                return [isinstance(x.get('minimum_pct'),(int,float)) or x.get('minimum_raw')=='trace',
                    isinstance(x.get('maximum_pct'),(int,float)),
                    isinstance(x.get('median_pct'),(int,float)) or isinstance(x.get('average_pct'),(int,float))]
            best=max(current,key=lambda x:sum(available(x)),default={})
            missing_fields='; '.join(label for label,present in zip(('minimum','maximum','median or average'),available(best)) if not present)
            search='https://ladanon.com/formulas/ingredients?'+urlencode({'q':cas})
            functional=bool(direct) and all(archives[mid]['statistics'].get('stats_scope')=='functional' for mid in direct)
            notes=[]
            if functional:notes.append('Ladanon classifies this material as functional; fragrance dosage statistics may be intentionally absent.')
            if any('multiple CAS' in archives[mid]['status'] for mid in direct):notes.append('Archive carries multiple CAS claims; existing material-level statistics need identity review before CAS assignment.')
            prohibition=any(x.get('kind')=='source-reported fragrance prohibition' for x in current)
            if prohibition:notes.append('TGSC source reports a fragrance prohibition; inspect current regulatory evidence before treating this as a normal dosage research target.')
            if not direct and not related:notes.append('No material-page match found in investigated archive; search URL is a discovery link, not a verified material page.')
            row=dict(material=material,cas=cas,current_usage=dosage_state(claims.get(cas,[])),
                missing_from_best_single_source=missing_fields,
                ladanon_match='CAS-linked archive record' if direct else 'candidate only; review identity' if related else 'no investigated material-page match',
                ladanon_material_names='; '.join(archives[mid]['name'] for mid in direct),
                ladanon_material_urls='\n'.join(archives[mid]['url'] for mid in direct),
                candidate_material_names='; '.join(archives[mid]['name'] for mid in related),
                candidate_material_urls='\n'.join(archives[mid]['url'] for mid in related),
                candidate_reasons='; '.join(archives[mid]['name']+': '+', '.join(sorted(candidates[cas][mid])) for mid in related),
                ladanon_cas_search_url=search,
                functional_material=functional,source_reports_prohibition=prohibition,
                other_catalogue_names='; '.join(names[1:]),
                existing_usage_sources='\n'.join(sorted({x['source'] for x in current if x.get('source')})),
                investigated_supplier_urls='\n'.join(dict.fromkeys(products[pid]['url'] for pid in pids if products[pid]['source']!='The Good Scents Company')),
                notes=' '.join(notes))
            rows.append(row)
            for kind,mids in [('CAS-linked archive record',direct),('candidate only; review identity',related)]:
                for mid in mids:
                    links.append(dict(cas=cas,material=material,ladanon_material=archives[mid]['name'],
                        url=archives[mid]['url'],match_type=kind,archive_identity_status=archives[mid]['status']))
        rows.sort(key=lambda x:(x['material'].casefold(),x['cas']))
        assert len(rows)==len({x['cas'] for x in rows})==len(missing)
        expected=json.loads((ROOT/'output/catalogue_coverage_report.json').read_text(encoding='utf8'))['unique_cas']
        assert len(rows)==expected['usage_partial']+expected['usage_none']
        for name,data in [('missing_complete_usage_665.csv',rows),('ladanon_matched_pages.csv',links)]:
            if not data:continue
            with (out/name).open('w',encoding='utf-8-sig',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=tuple(data[0]));writer.writeheader();writer.writerows(data)
        exact_urls=sorted({x['url'] for x in links if x['match_type']=='CAS-linked archive record'})
        candidate_urls=sorted({x['url'] for x in links if x['match_type']!='CAS-linked archive record'}-set(exact_urls))
        (out/'ladanon_verified_material_urls.txt').write_text('\n'.join(exact_urls)+'\n',encoding='utf8')
        (out/'ladanon_candidate_material_urls.txt').write_text('\n'.join(candidate_urls)+ ('\n' if candidate_urls else ''),encoding='utf8')
        (out/'ladanon_all_material_urls.txt').write_text('\n'.join(exact_urls+candidate_urls)+'\n',encoding='utf8')
        (out/'ladanon_search_urls.txt').write_text('\n'.join(x['ladanon_cas_search_url'] for x in rows if not x['ladanon_material_urls'])+'\n',encoding='utf8')
        lines=['# Materials missing complete usage statistics','',
            f'{len(rows)} unique CAS. Complete = minimum + maximum + median or average within one sourced concentrate-usage dataset.',
            '', 'Material-page URLs come from investigated archive IDs. Candidate links are not confirmed CAS matches. Search URLs are discovery links only. Functional materials and source-reported prohibitions remain in this list and are flagged in the CSV.', '',]
        for index,row in enumerate(rows,1):
            name=row['material'].replace('[','\\[').replace(']','\\]')
            lines.append(f"{index}. **{name}** — CAS **{row['cas']}** — {row['current_usage']} usage; missing: {row['missing_from_best_single_source']}.")
            direct=sorted(exact.get(row['cas'],()))
            if direct:lines.append('   '+ ' · '.join(f"[Ladanon: {archives[mid]['name']}]({archives[mid]['url']})" for mid in direct))
            else:lines.append(f"   [Search Ladanon by CAS]({row['ladanon_cas_search_url']}) — no confirmed archived material-page match.")
            for mid in sorted(candidates.get(row['cas'],{})):
                if mid not in direct:lines.append(f"   Candidate, verify identity: [{archives[mid]['name']}]({archives[mid]['url']})")
            if row['notes']:lines.append('   '+row['notes'])
            lines.append('')
        (out/'missing_complete_usage_list.md').write_text('\n'.join(lines),encoding='utf8')
        summary=dict(missing_cas=len(rows),partial=sum(x['current_usage']=='partial' for x in rows),
            no_usage=sum(x['current_usage']=='none' for x in rows),
            cas_with_archived_cas_link=sum(bool(x['ladanon_material_urls']) for x in rows),
            cas_with_candidate_only=sum(not x['ladanon_material_urls'] and bool(x['candidate_material_urls']) for x in rows),
            cas_without_archived_page_match=sum(not x['ladanon_material_urls'] and not x['candidate_material_urls'] for x in rows),
            unique_cas_linked_urls=len(exact_urls),unique_additional_candidate_urls=len(candidate_urls))
        (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
        print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
