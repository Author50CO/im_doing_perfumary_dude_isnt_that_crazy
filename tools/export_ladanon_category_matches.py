"""Match the usage-gap queue against every saved ingredient-category HTML page."""
import collections
import csv
import json
import re
import sqlite3
import sys
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin, urlsplit, unquote, urlencode
from lxml import html

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers
from tools.export_missing_usage_scrape_list import normalized
from tools.report_catalogue_coverage import dosage_state

CATEGORY=ROOT/'tmp/ladanon_archive/ladanon_archive/formulas__ingredients_021b83d2ca'
OUT=ROOT/'output/ladanon_usage_review'
GENERIC={'amber','floral','woody','musk','green','citrus','rose','jasmine','jasmin','fresh','fruity'}
# Human-reviewed parent/product labels. These remain candidates, not CAS equivalences.
REVIEWED_CANDIDATES={
 '1340-11-0':{'Hydratropic Aldehyde'},'34713-70-7':{'Hydratropic Aldehyde'},
}
REVIEWED_LABELS={
 'benzoin essence':{'Benzoin Resinoid'},
 'jasmine officinale absolute':{'Jasmine Grandiflorum Absolute'},
 'jasminum officinale extract':{'Jasmine Grandiflorum Absolute'},
 'lemon terpenes natural':{'Lemon Terpenes'},
 'methyl cyclo pentenolone':{'Methyl Cyclopentenolone'},
 'muguet carbaldehyde':{'Muguet Aldehyde'},
 'opoponax resin oil':{'Opoponax Resinoid'},
 'pinene alpha perf':{'Alpha-Pinene'},
 'propenylguaethol':{'Propenyl Guaethol'},
 'salvia officinalis extract':{'Sage Dalmatian'},
 'vetiver acetate supra':{'Vetiveryl Acetate'},
 'vetiveryl acetate distilled':{'Vetiveryl Acetate'},
}


def active_label(name):
    name=re.sub(r'[,;\s]+(?:CAS\s*[:#]?\s*)?\d{2,7}-\d{2}-\d\s*$','',name,flags=re.I)
    name=re.sub(r'\((?:Givaudan|Firmenich|dsm-firmenich|IFF|Symrise|Takasago|Bedoukian|Fraterworks|Synarome)\)','',name,flags=re.I)
    name=re.sub(r'\s+\d+(?:\.\d+)?\s*%.*$','',name)
    name=re.sub(r'\b(?:synthetic|crystals|pure|neat)\b','',name,flags=re.I)
    return normalized(name)


def research_label(name):
    """A parent/isomer-grade lookup key for manual research, never a CAS merge."""
    name=re.sub(r'[,;\s]+(?:CAS\s*[:#]?\s*)?\d{2,7}-\d{2}-\d\s*$','',name,flags=re.I)
    name=re.sub(r'^\s*\((?:[+\-\u00b1]|[EeZzRrSs\d, /]+)\)[ -]*','',name)
    name=re.sub(r'^(?:cis|trans|dextro|laevo|levo)[ -]+','',name,flags=re.I)
    name=re.sub(r'\bessential\s+oil\b','oil',name,flags=re.I)
    return active_label(name)


def read_pages(folder):
    records={}
    pages=sorted(folder.glob('page_*.html'))
    for page in pages:
        root=html.fromstring(page.read_bytes())
        for table in root.xpath('//table'):
            heading=' '.join(table.xpath('.//th//text()'))
            if 'Material' not in heading or 'CAS' not in heading:continue
            for row in table.xpath('.//tr'):
                cells=row.xpath('./td')
                if len(cells)<5:continue
                anchors=cells[1].xpath('.//a[contains(@href,"/formulas/material/")]')
                if len(anchors)!=1:continue
                anchor=anchors[0]
                url=urljoin('https://ladanon.com/',anchor.get('href'))
                assert url.startswith('https://ladanon.com/formulas/material/')
                item=records.setdefault(url,dict(name=' '.join(anchor.text_content().split()),url=url,
                    cas=set(),pages=set(),cas_raw=set()))
                raw=' '.join(cells[2].text_content().split())
                item['cas'].update(cas_numbers(raw));item['cas_raw'].add(raw);item['pages'].add(page.name)
    return pages,list(records.values())


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    pages,library=read_pages(CATEGORY)
    with sqlite3.connect((ROOT/'data/ingredient_catalogue.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        usage={cas:json.loads(raw) for cas,raw in db.execute('SELECT cas,evidence_json FROM cas_usage_summary')}
        missing={cas for cas, in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'") if dosage_state(usage.get(cas,[]))!='complete'}
        products={pid:dict(name=name,source=source,kind=kind,url=url) for pid,name,source,kind,url in db.execute('SELECT id,name,source,kind,url FROM catalogue_products')}
        product_cas=collections.defaultdict(set)
        for pid,cas in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')"):
            if cas in missing:product_cas[pid].add(cas)
        literal=collections.defaultdict(lambda:collections.defaultdict(set))
        active=collections.defaultdict(lambda:collections.defaultdict(set))
        research=collections.defaultdict(lambda:collections.defaultdict(set))
        names=collections.defaultdict(set)
        for pid,p in products.items():
            for cas in product_cas[pid]:
                names[cas].add(p['name']);literal[normalized(p['name'])][cas].add(p['name'])
                active[active_label(p['name'])][cas].add(p['name'])
                research[research_label(p['name'])][cas].add(p['name'])
        for pid,alias in db.execute('SELECT product_id,alias FROM catalogue_aliases'):
            for cas in product_cas[pid]:
                literal[normalized(alias)][cas].add(alias)
                active[active_label(alias)][cas].add(alias)
                research[research_label(alias)][cas].add(alias)
        linked_products=collections.defaultdict(set)
        for mid,raw in db.execute('SELECT material_id,product_ids_json FROM catalogue_ladanon_materials'):
            for pid in json.loads(raw):linked_products[mid].update(product_cas[pid])
        regulatory_families=collections.defaultdict(lambda:collections.defaultdict(set))
        for cas,name in db.execute('SELECT i.cas,s.name FROM ifra_standard_cas i JOIN ifra_standards s ON s.id=i.standard_id'):
            if cas in missing:
                regulatory_families[active_label(name)][cas].add(name)
        matches=collections.defaultdict(dict)
        for item in library:
            def add(cas,reason,aliases=()):
                record=matches[cas].setdefault(item['url'],dict(item,reasons=set(),aliases=set()))
                record['reasons'].add(reason);record['aliases'].update(aliases)
            for cas in item['cas'] & missing:add(cas,'CAS printed on saved category page')
            label=normalized(item['name'])
            if label not in GENERIC:
                for cas,aliases in literal.get(label,{}).items():add(cas,'exact material name or catalogue synonym',aliases)
                for cas,aliases in active.get(active_label(item['name']),{}).items():
                    if 'exact material name or catalogue synonym' not in matches[cas].get(item['url'],{}).get('reasons',set()):
                        add(cas,'active-material name after removing supplier/dilution labels; review grade',aliases)
                family=research_label(item['name'])
                if len(family)>=5 and family not in GENERIC:
                    for cas,aliases in research.get(family,{}).items():
                        if item['url'] not in matches[cas]:
                            add(cas,'parent/isomer-grade research candidate only; do not transfer dosage without checking identity',aliases)
            mid=unquote(urlsplit(item['url']).path.removeprefix('/formulas/material/'))
            for cas in linked_products.get(mid,()):add(cas,'investigated supplier-product link; review identity')
            for cas,families in regulatory_families.get(active_label(item['name']),{}).items():
                if item['url'] not in matches[cas]:
                    add(cas,'named IFRA family reference for research; specific-isomer dosage is not automatically interchangeable',families)
        # Rank real saved links for review; never manufacture a material URL.
        fuzzy_keys=collections.defaultdict(set)
        for key,cases in active.items():
            if len(key)>=5 and key not in GENERIC:
                for cas in cases:fuzzy_keys[cas].add(key)
        for cas in missing:
            if matches.get(cas):continue
            approved=set(REVIEWED_CANDIDATES.get(cas,set()))
            for alias in names[cas]:
                for key,labels in REVIEWED_LABELS.items():
                    if key in active_label(alias):approved.update(labels)
            ranked=[]
            for item in library:
                if item['name'] not in approved:continue
                key=active_label(item['name'])
                if len(key)<5 or key in GENERIC:continue
                score=max((SequenceMatcher(None,key,alias).ratio() for alias in fuzzy_keys[cas]
                    if 2*min(len(key),len(alias))/(len(key)+len(alias))>=0.86),default=0)
                ranked.append((score,item))
            for score,item in sorted(ranked,key=lambda x:(-x[0],x[1]['url']))[:3]:
                matches[cas][item['url']]=dict(item,reasons={'approximate name candidate: reviewed parent/product label; manual identity review required'},aliases=set())
        primary=[];page_rows=[]
        priority={'Givaudan':0,'dsm-firmenich':0,'Symrise':0,'Synarome':0,'Fraterworks':1,"Perfumer's Apprentice":2,'PerfumersWorld':2,'The Good Scents Company':3}
        for cas in missing:
            pids=[pid for pid in products if cas in product_cas[pid]]
            pids.sort(key=lambda pid:(products[pid]['kind'] not in ('chemical','natural'),priority.get(products[pid]['source'],9),len(products[pid]['name'])))
            name=products[pids[0]]['name'] if pids else cas
            found=sorted(matches.get(cas,{}).values(),key=lambda x:(cas not in x['cas'],x['name'].casefold()))
            direct=[x for x in found if cas in x['cas']]
            fuzzy=bool(found) and all(any('approximate name candidate' in r for r in x['reasons']) for x in found)
            state='CAS printed on saved page' if direct else 'approximate name candidate; verify identity' if fuzzy else 'name/product candidate; verify CAS' if found else 'not found in saved category pages'
            primary.append(dict(material=name,cas=cas,current_usage=dosage_state(usage.get(cas,[])),
                match_status=state,ladanon_materials='; '.join(x['name'] for x in found),
                ladanon_material_urls='\n'.join(x['url'] for x in found),
                saved_category_pages='; '.join(sorted({p for x in found for p in x['pages']})),
                matched_synonyms='; '.join(sorted({a for x in found for a in x['aliases']})),
                CAS_printed_on_matching_pages='; '.join(sorted({c for x in found for c in x['cas']})),
                source_urls='\n'.join(sorted({products[pid]['url'] for pid in pids if products[pid]['url']})),
                ladanon_search_if_unmatched='https://www.google.com/search?'+urlencode({'q':'site:ladanon.com/formulas/material/ "'+cas+'" OR "'+name+'"'}),
                manual_ladanon_url='',manual_minimum='',manual_maximum='',manual_median_or_average='',
                notes='No guessed URLs or search-page substitutions.' if not found else 'Name/product matches with a different printed CAS require identity review.'))
            for item in found:
                conflict=bool(item['cas']) and cas not in item['cas']
                page_rows.append(dict(material=name,cas=cas,ladanon_material=item['name'],url=item['url'],
                    match='CAS printed on page' if cas in item['cas'] else 'candidate: different printed CAS' if conflict else 'candidate: name/product link only',
                    printed_cas='; '.join(sorted(item['cas'])),
                    matched_synonyms='; '.join(sorted(item['aliases'])),
                    evidence='; '.join(sorted(item['reasons'])),
                    saved_pages='; '.join(sorted(item['pages']))))
        primary.sort(key=lambda x:(x['material'].casefold(),x['cas']))
        page_rows.sort(key=lambda x:(x['material'].casefold(),x['cas'],x['url']))
        assert len(primary)==len(missing)
        for filename,rows in [('missing_complete_usage.csv',primary),('ladanon_matched_pages.csv',page_rows)]:
            with (OUT/filename).open('w',encoding='utf-8-sig',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=tuple(rows[0]));writer.writeheader();writer.writerows(rows)
        unmatched=[row for row in primary if row['match_status']=='not found in saved category pages']
        if unmatched:
            with (OUT/'not_found_in_saved_category.csv').open('w',encoding='utf-8-sig',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=tuple(unmatched[0]));writer.writeheader();writer.writerows(unmatched)
        exact_urls={row['url'] for row in page_rows if row['match']=='CAS printed on page'}
        candidate_urls={row['url'] for row in page_rows}-exact_urls
        for filename,urls in [('ladanon_all_material_urls.txt',sorted(exact_urls|candidate_urls)),('ladanon_verified_material_urls.txt',sorted(exact_urls)),('ladanon_candidate_material_urls.txt',sorted(candidate_urls))]:
            (OUT/filename).write_text('\n'.join(urls)+'\n',encoding='utf8')
        # Remove the obsolete discovery queue: these exports now use only actual saved hrefs.
        search=OUT/'ladanon_search_urls.txt'
        if search.exists():search.write_text('Superseded: use the material URLs extracted from the saved category pages. Unmatched CAS are listed in the CSV.\n',encoding='utf8')
        lines=['# Usage gaps matched against saved Ladanon ingredient-category pages','',
            f'Read {len(pages)} saved HTML pages containing {len(library):,} material links. All links below were extracted from those files; no guessed slugs or search URLs.',
            '','Name/synonym and supplier-product matches are research candidates when the printed CAS differs or is absent. They are not automatic identity assignments.','']
        for index,row in enumerate(primary,1):
            lines.append(f"{index}. **{row['material']}** — CAS **{row['cas']}** — {row['current_usage']} usage.")
            if not matches.get(row['cas']):lines.append('   Not found in the saved ingredient-category pages.')
            for match in sorted(matches.get(row['cas'],{}).values(),key=lambda x:x['name'].casefold()):
                label='CAS printed on page' if row['cas'] in match['cas'] else 'candidate; verify identity'
                lines.append(f"   [{match['name']}]({match['url']}) — {label}; saved in {', '.join(sorted(match['pages']))}.")
            lines.append('')
        (OUT/'missing_complete_usage_list.md').write_text('\n'.join(lines),encoding='utf8')
        summary=dict(category_folder=str(CATEGORY),saved_pages_read=len(pages),material_links_read=len(library),
            missing_cas=len(primary),cas_with_printed_CAS_match=sum(x['match_status']=='CAS printed on saved page' for x in primary),
            cas_with_name_or_product_candidate_only=sum(x['match_status']=='name/product candidate; verify CAS' for x in primary),
            cas_with_approximate_candidate_only=sum(x['match_status']=='approximate name candidate; verify identity' for x in primary),
            cas_not_found_in_saved_category=sum(x['match_status']=='not found in saved category pages' for x in primary),
            matched_material_urls=len(exact_urls|candidate_urls))
        (OUT/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
        print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
