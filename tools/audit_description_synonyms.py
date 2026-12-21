"""Trace every description gap through catalogue aliases and downloaded TGSC pages."""
import collections,csv,hashlib,json,re,sqlite3,sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from lxml import html
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.report_catalogue_coverage import DESCRIPTIVE_FIELDS
from tools.export_ladanon_category_matches import active_label,research_label
from tools.enrich_tgsc_profiles import parse_page
from perfume_studio.services.ingredient_catalogue import cas_numbers

def read_tgsc(path):
    try:
        page=json.loads(path.read_bytes());body=page.get('html','')
        if page.get('status')!=200 or not body:return None
        parsed=parse_page(body);tree=html.fromstring(body)
        names={parsed['name']}
        names.update(tree.xpath('//h1//text()'))
        for row in tree.xpath('//tr[td[@itemprop="alternateName"]]'):
            names.add(' '.join(''.join(c.text_content() for c in row.xpath('./td')).split()))
        supplier_descriptions=[];provider=''
        for row in tree.xpath('//tr'):
            cells=row.xpath('./td')
            if cells and 'radw6' in cells[0].get('class',''):provider=' '.join(cells[0].text_content().split())
            if cells and 'radw5' in cells[0].get('class',''):
                content=' '.join(row.text_content().split())
                match=re.match(r'Odou?r Description:\s*(.+)',content,re.I)
                if match and provider:supplier_descriptions.append(dict(value=match[1],provider=provider))
            if cells and re.match(r'^(?:Synonyms|Other names|Name)\s*:',cells[0].text_content().strip(),re.I):
                names.update(re.split(r'[;\n]|\s{3,}',' '.join(c.text_content() for c in cells[1:])))
        # TGSC synonym entries are often separate linked rows in the synonym table.
        for a in tree.xpath('//a[contains(@href,"data/")]'):
            href=a.get('href','')
            if href.split('/')[-1] in page.get('url',''):names.add(a.text_content().strip())
        return dict(url=page.get('url',''),cas=sorted(parsed['cas']),names=sorted(n for n in names if n.strip()),
                    description=parsed['profile'].get('odor description',{}).get('value',''),
                    supplier_descriptions=supplier_descriptions,path=str(path.relative_to(ROOT)))
    except (ValueError,OSError):return None

def main():
    out=ROOT/'output/description_synonym_audit';out.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite')
    products={p:dict(id=p,name=n,source=s,url=u,meta=json.loads(m)) for p,n,s,u,m in db.execute('SELECT id,name,source,url,metadata_json FROM catalogue_products')}
    ids=collections.defaultdict(set);names=collections.defaultdict(set);bycas=collections.defaultdict(list);described=set()
    for p,c in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')"):ids[p].add(c);bycas[c].append(p)
    for p,a in db.execute('SELECT product_id,alias FROM catalogue_aliases'):names[p].add(a)
    candidates=[]
    for p,item in products.items():
        names[p].add(item['name'])
        e=[x for x in item['meta'].get('odor_profile_evidence',[]) if x.get('field') in DESCRIPTIVE_FIELDS and x.get('value') and x.get('source')]
        if e:
            described.update(ids[p]);candidates.append(dict(url=item['url'],cas=sorted(ids[p]),names=sorted(names[p]),description=e[0]['value'],path='catalogue:'+p))
    missing={r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}-described
    files=[p for p in (ROOT/'tmp/catalogue/tgsc').glob('*.json') if re.fullmatch(r'[0-9a-f]{64}',p.stem)]
    index_path=out/'downloaded_tgsc_index.json'
    if index_path.exists():downloaded=json.loads(index_path.read_text(encoding='utf8'))
    else:
        with ThreadPoolExecutor(max_workers=8) as pool:
            downloaded=[x for x in pool.map(read_tgsc,files) if x]
        index_path.write_text(json.dumps(downloaded,ensure_ascii=False),encoding='utf8')
    candidates.extend(x for x in downloaded if x['description'] or x.get('supplier_descriptions'))
    indexes=[collections.defaultdict(set) for _ in range(3)]
    for i,item in enumerate(candidates):
        for c in item['cas']:indexes[0][c].add(i)
        for name in item['names']:
            if len(active_label(name))>=5:indexes[1][active_label(name)].add(i)
            if len(research_label(name))>=5:indexes[2][research_label(name)].add(i)
    rows=[];details=[]
    for cas in sorted(missing):
        aliases={a for p in bycas[cas] for a in names[p]};found={i:'exact CAS in source' for i in indexes[0][cas]}
        for alias in aliases:
            for index,key,reason in [(1,active_label(alias),'exact source synonym/active name'),(2,research_label(alias),'parent/isomer name; identity review')]:
                for i in indexes[index].get(key,()):found.setdefault(i,reason)
        matched=[]
        for i,reason in sorted(found.items(),key=lambda x:(x[1]!='exact CAS in source',candidates[x[0]]['url'])):
            x=candidates[i];record=dict(x,target_cas=cas,target_names=sorted(aliases),match=reason);details.append(record);matched.append(record)
        rows.append(dict(cas=cas,names='; '.join(sorted(aliases)),original_sources='\n'.join(sorted({products[p]['url'] for p in bycas[cas]})),
                         matches=len(matched),match_urls='\n'.join(sorted({x['url'] for x in matched})),
                         source_cas='; '.join(sorted({c for x in matched for c in x['cas']}))))
    # Avoid overwriting the queried CAS with the candidate CAS list in the detail record.
    (out/'downloaded_tgsc_index.json').write_text(json.dumps(downloaded,ensure_ascii=False),encoding='utf8')
    (out/'candidates.json').write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf8')
    with (out/'all_description_gaps.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    summary=dict(missing_descriptions=len(missing),tgsc_pages_examined=len(downloaded),gaps_with_candidates=sum(bool(r['matches']) for r in rows),candidate_records=len(details))
    (out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8');print(json.dumps(summary))

if __name__=='__main__':main()
