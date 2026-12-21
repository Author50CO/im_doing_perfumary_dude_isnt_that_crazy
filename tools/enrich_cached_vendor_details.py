"""Recover descriptions and labelled performance fields from existing supplier HTML."""
import collections
import hashlib
import json
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from lxml import html

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.enrich_tgsc_profiles import persistence_estimate


def clean(element):
    return ' '.join(element.text_content().split())


def extract(body,source):
    root=html.fromstring(body)
    for node in root.xpath('//script|//style|//header|//footer|//nav'):
        node.drop_tree()
    flat=clean(root)
    if re.search(r'Please verify you are human|captchaPage|Access denied',flat,re.I):
        return [],{}
    selectors={
        'Givaudan':'//p[contains(concat(" ",normalize-space(@class)," ")," ingredient-intro ")] | //div[contains(@class,"field--name-field-olfactive-note")]',
        'PerfumersWorld':'//*[contains(concat(" ",normalize-space(@class)," ")," pw-description ") or contains(concat(" ",normalize-space(@class)," ")," pw-odour-description ")]',
        "Perfumer's Apprentice":'//*[@id="ex1-tabs-1"]',
    }
    descriptions=[]
    for node in root.xpath(selectors.get(source,'//nonexistent')):
        value=clean(node)
        if source=="Perfumer's Apprentice":
            value=re.split(r'Most odor descriptions come from|View wishlist|Shopping Cart:',value,1)[0].strip()
        if len(value)>12 and value not in descriptions:
            descriptions.append(value)
    fields={}
    if source=='Givaudan':
        for row in root.xpath('//tr'):
            cells=row.xpath('./td|./th')
            if len(cells)==2:
                label,value=map(clean,cells)
                if label in ('Use level','Tenacity on blotter') and value:
                    fields[label]=value
    return descriptions,fields


def main():
    counts=collections.Counter()
    with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT/'tmp/catalogue_before_vendor_detail_repair.sqlite') as backup:
            db.backup(backup)
        rows=db.execute("SELECT id,name,source,url,metadata_json FROM catalogue_products WHERE source IN ('Givaudan','PerfumersWorld',?)",("Perfumer's Apprentice",)).fetchall()
        def prepare(row):
            pid,name,source,url,raw=row
            file=ROOT/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
            try:
                page=json.loads(file.read_bytes())
                if page.get('status')!=200 or not page.get('html'):return row,[],{}
                descriptions,fields=extract(page['html'],source)
                return row,descriptions,fields
            except (OSError,ValueError):return row,[],{}
        with ThreadPoolExecutor(max_workers=8) as pool:
            prepared=list(pool.map(prepare,rows))
        for (pid,name,source,url,raw),descriptions,fields in prepared:
            if not descriptions and not fields:continue
            meta=json.loads(raw)
            evidence=meta.get('odor_profile_evidence',[])
            for value in descriptions:
                if not any(x.get('value')==value and x.get('source')==url for x in evidence):
                    evidence.append(dict(field='Manufacturer olfactive description' if source=='Givaudan' else 'Supplier product description',value=value,source=url,provider=source))
                    counts[source+' descriptions recovered']+=1
            meta['odor_profile_evidence']=evidence
            if fields.get('Tenacity on blotter'):
                meta['Tenacity on blotter']=fields['Tenacity on blotter']
                meta['manufacturer_tenacity_evidence']=dict(value=fields['Tenacity on blotter'],source=url)
                counts['manufacturer blotter durations recovered']+=1
            if fields.get('Use level'):
                value=fields['Use level']
                meta['Use level']=value
                meta['use_level_source']=url
                # The page labels this "Use level", but does not establish its
                # denominator. Preserve the recommendation without inventing one.
                claim=dict(basis='unspecified',kind='manufacturer recommendation',raw=value,source=url)
                match=re.search(r'(\d+(?:\.\d+)?)\s*%?\s*[-\u2013\u2014]\s*(\d+(?:\.\d+)?)\s*%',value)
                if match and 0<=float(match[1])<=float(match[2])<=100:
                    claim.update(minimum_pct=float(match[1]),maximum_pct=float(match[2]))
                claims=[x for x in meta.get('use_level_evidence',[]) if not (x.get('source')==url and x.get('kind')=='manufacturer recommendation')]
                claims.append(claim)
                meta['use_level_evidence']=claims
                counts['manufacturer use recommendations recovered']+=1
            db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),pid))
        db.execute("UPDATE catalogue_meta SET value=value||'-vendor-detail-repair-v1' WHERE key='version' AND value NOT LIKE '%-vendor-detail-repair-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    (ROOT/'output/vendor_detail_repair_report.json').write_text(json.dumps(counts,indent=2),encoding='utf8')
    print(json.dumps(counts,indent=2),flush=True)


if __name__=='__main__':main()
