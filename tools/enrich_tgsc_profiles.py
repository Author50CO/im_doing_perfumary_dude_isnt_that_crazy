"""Import organoleptic properties and fragrance guidance from local TGSC pages."""
import collections
import csv
import hashlib
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from lxml import html

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers, normalize_alias
from perfume_studio.services.note_suggestions import suggestion

SOURCE = 'The Good Scents Company'


def text(element):
    return ' '.join(element.text_content().split())


def parse_page(body):
    root = html.fromstring(body)
    for element in root.xpath('//script|//style'):
        element.drop_tree()
    title = ' '.join(root.xpath('//title/text()')).strip()
    cases = set()
    profile = {}
    for row in root.xpath('//tr'):
        cells = row.xpath('./td')
        if not cells:
            continue
        label = text(cells[0])
        value = ' '.join(text(cell) for cell in cells[1:])
        if re.match(r'^CAS\s+(?:Number|No\.?)\s*:',label,re.I):
            cases.update(cas_numbers(label + ' ' + value))
    for table in root.xpath('//table'):
        # Process the primary property rows; the following supplier prose is a
        # separate attribution block and must not replace the primary properties.
        for row in table.xpath('./tbody/tr|./tr'):
            cells = row.xpath('./td')
            if not cells:
                continue
            label = text(cells[0])
            if re.match(r'Odor and/or flavor descriptions from others',label,re.I):
                break
            match = re.match(r'^(Odou?r Description|Odou?r Strength|Odou?r Type|Substantivity)\s*:\s*(.*)',label,re.I)
            if not match:
                continue
            key = match[1].lower().replace('odour','odor')
            if key in profile:
                continue
            if len(cells) > 1:
                value = ' '.join(text(cell) for cell in cells[1:]).strip()
                conditions = match[2].strip()
            else:
                spans = cells[0].xpath('./span')
                if key == 'odor description' and len(spans) >= 2:
                    conditions = text(spans[0]) if text(spans[0]).lower().startswith('at ') else ''
                    value = ' '.join(text(span) for span in spans[1:]) if conditions else ' '.join(text(span) for span in spans)
                else:
                    value, conditions = match[2].strip(), ''
            if value:
                profile[key] = dict(value=value,conditions=conditions)
    flat = text(root)
    # Only a statement explicitly denominated in fragrance concentrate qualifies.
    # Flavor ppm/food tables and unrelated smelling concentrations are excluded.
    usage = []
    for match in re.finditer(r'Recommendation for\s+(.{1,500}?)\s+usage levels up to:\s*(.{1,250}?)(?=Recommendation for|Safety References:|Maximised|Modified Theoretical|Threshold of Concern|Structure Class:|Use levels for FEMA|Home EU/US|$)',flat,re.I):
        name, tail = match.groups()
        if re.search(r'\bflavou?r\b',name,re.I):
            continue
        numeric = re.match(r'([\d.]+)\s*%\s*in\s+(?:the\s+)?fragrance concentrate\b',tail,re.I)
        if numeric and 0 <= float(numeric[1]) <= 100:
            usage.append(dict(basis='fragrance concentrate',kind='supplier recommended upper use level',
                maximum_pct=float(numeric[1]),raw=match[0][:650]))
        elif re.match(r'PROHIBITED:\s*Should not be used as a fragrance ingredient',tail,re.I):
            usage.append(dict(basis='fragrance concentrate',kind='source-reported fragrance prohibition',
                maximum_pct=0.0,raw=match[0][:650],
                limitation='Historical TGSC statement; verify current IFRA source separately.'))
    return dict(name=title,cas=cases,profile=profile,usage=usage)


def persistence_estimate(value):
    match = re.match(r'^\s*(\d+(?:\.\d+)?)\s*hour',value,re.I)
    if not match or float(match[1]) <= 0:
        return None
    hours = float(match[1])
    position = 'Top' if hours <= 2 else 'Top-Mid' if hours <= 8 else 'Mid' if hours <= 24 else 'Mid-Base' if hours <= 72 else 'Base'
    return dict(position=position,method='Estimated',confidence='Low',
        reason=f'Heuristic from sourced substantivity ({hours:g} hours); duration bands are an app estimate, not a vendor note classification.')


def main():
    cache = ROOT/'tmp/catalogue/tgsc'
    mapping = json.loads((cache/'cas_page_mapping.json').read_bytes())
    grouped = collections.defaultdict(set)
    for cas, urls in mapping.items():
        for url in urls:
            grouped[url].add(cas)
    counts = collections.Counter()
    statuses = []
    stamp = datetime.now(timezone.utc).isoformat()
    path = ROOT/'data/ingredient_catalogue.sqlite'
    with sqlite3.connect(path) as db:
        with sqlite3.connect(ROOT/'tmp/catalogue_before_tgsc_profiles.sqlite') as backup:
            db.backup(backup)
        db.execute('INSERT OR REPLACE INTO catalogue_sources VALUES(?,?,?,?,?)',
            (SOURCE,'https://www.thegoodscentscompany.com','Local downloaded pages ingested',stamp,
             'CAS-verified organoleptic properties and explicitly labelled fragrance-use statements.'))
        eligible = {r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
        for url, expected in grouped.items():
            file = cache/(hashlib.sha256(url.encode()).hexdigest()+'.json')
            if not file.exists():
                counts['missing pages'] += 1
                continue
            page = json.loads(file.read_bytes())
            if page.get('status') != 200 or not page.get('html'):
                counts['failed pages'] += 1
                continue
            result = parse_page(page['html'])
            cases = result['cas'] & expected & eligible
            if not cases:
                counts['identity mismatch; not imported'] += 1
                continue
            counts['verified pages'] += 1
            pid = 'tgsc:'+hashlib.sha256(url.encode()).hexdigest()
            name = result['name'] or next(iter(cases))
            dilution = re.search(r'\b(\d+(?:\.\d+)?)\s*%',name)
            kind = 'dilution' if dilution else 'blend' if re.search(r'\bmixture\b',name,re.I) else 'natural' if re.search(r'\b(oil|absolute|resinoid|extract)\b',name,re.I) else 'chemical'
            previous = db.execute('SELECT metadata_json FROM catalogue_products WHERE id=?',(pid,)).fetchone()
            meta = json.loads(previous[0]) if previous else {}
            profile = result['profile']
            meta['tgsc_organoleptic_properties'] = profile
            evidence = []
            for key,label in [('odor description','Odor description'),('odor strength','TGSC odor strength'),('odor type','TGSC odor type')]:
                if key in profile:
                    evidence.append(dict(field=label,**profile[key],source=url,provider=SOURCE))
                    counts[key+' records'] += 1
            meta['odor_profile_evidence'] = evidence
            if 'substantivity' in profile:
                meta['Tenacity on blotter'] = profile['substantivity']['value']
                meta['tgsc_substantivity_evidence'] = dict(**profile['substantivity'],source=url)
                counts['substantivity records'] += 1
            note = suggestion(name,meta,url)
            if 'substantivity' in profile and not (previous and meta.get('note_suggestion',{}).get('method')=='Vendor sourced'):
                estimated = persistence_estimate(profile['substantivity']['value'])
                if estimated and 'odorless' not in profile.get('odor description',{}).get('value','').lower():
                    note = dict(estimated,source=url)
                    counts['persistence-informed estimated notes'] += 1
            meta['note_suggestion'] = note
            meta['tgsc_cas_mapping_evidence'] = dict(cas=sorted(cases),source=url,method='CAS explicitly labelled on downloaded TGSC page')
            claims = [dict(claim,source=url,provider=SOURCE,product=name) for claim in result['usage']]
            if kind == 'dilution':
                for claim in claims:
                    claim['applies_to'] = 'named supplied dilution; not assigned to neat CAS'
            meta['use_level_evidence'] = claims
            meta['use_level_status'] = 'sourced' if claims else 'No numeric fragrance-use statement collected on cached TGSC page'
            db.execute('INSERT OR REPLACE INTO catalogue_products VALUES(?,?,?,?,?,?,?,?,?,?)',
                (pid,SOURCE,url,name,'',kind,float(dilution[1]) if dilution else None,
                 json.dumps(meta,ensure_ascii=False),hashlib.sha256(page['html'].encode()).hexdigest(),stamp))
            for cas in sorted(cases):
                db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,'listed')",(pid,cas))
                statuses.append(dict(cas=cas,name=name,description='odor description' in profile,
                    substantivity='substantivity' in profile,usage='; '.join(x['kind'] for x in claims) or 'no numeric fragrance-use statement',url=url))
                # Preserve product-specific evidence for dilutions and mixtures.
                if kind in ('chemical','natural') and claims:
                    db.execute('INSERT OR REPLACE INTO catalogue_external_usage VALUES(?,?,?)',
                        (cas,url,json.dumps(claims[0],ensure_ascii=False)))
            alias = normalize_alias(name)
            if alias:
                db.execute('INSERT OR IGNORE INTO catalogue_aliases VALUES(?,?,?,?)',(pid,name,alias,'source product name'))
            counts['usage records'] += bool(claims)
        db.execute("UPDATE catalogue_meta SET value=value||'-tgsc-profiles-v1' WHERE key='version' AND value NOT LIKE '%-tgsc-profiles-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    with (ROOT/'output/tgsc_profile_coverage.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=tuple(statuses[0]));writer.writeheader();writer.writerows(statuses)
    (ROOT/'output/tgsc_profile_ingest_report.json').write_text(json.dumps(counts,indent=2),encoding='utf8')
    print(json.dumps(counts,indent=2),flush=True)


if __name__ == '__main__':
    main()
