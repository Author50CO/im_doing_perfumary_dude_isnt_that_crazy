"""Reconcile all archived material identities without assigning fictional mixture CAS."""
import collections
import csv
import hashlib
import html
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers


def norm(value):
    value = unicodedata.normalize('NFKD', value).casefold()
    value = ''.join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r'[\u00ae\u2122]', '', value)
    return ' '.join(re.sub('[^a-z0-9]+', ' ', value).split())


def records():
    archive = ROOT / 'tmp/ladanon_archive/ladanon_archive'
    result = {}
    for path in sorted(next(archive.glob('formulas__ingredients*')).glob('json/*.json')):
        payload = json.loads(path.read_bytes())
        if '/api/formulas/materials/search' in payload.get('source', ''):
            for item in payload.get('data', {}).get('results', []):
                result[item['data_id']] = (item, path)
    return result


def main():
    archive = ROOT / 'tmp/ladanon_archive/ladanon_archive'
    items = records()
    counts = collections.Counter()
    formula_links = collections.defaultdict(set)
    for path in archive.glob('formulas__formula__*/json/*.json'):
        payload = json.loads(path.read_bytes())
        data = payload.get('data', {})
        if not isinstance(data, dict) or '/api/formulas/formulas/' not in payload.get('source', ''):
            continue
        for item in data.get('ingredients', []):
            if item.get('data_id') and item.get('url'):
                formula_links[item['data_id']].add(item['url'].rstrip('/'))
    db_path = ROOT / 'data/ingredient_catalogue.sqlite'
    with sqlite3.connect(db_path) as db:
        with sqlite3.connect(ROOT / 'tmp/catalogue_before_ladanon_identity_review.sqlite') as backup:
            db.backup(backup)
        products = {}
        aliases = collections.defaultdict(set)
        frater_labels = collections.defaultdict(set)
        by_url = collections.defaultdict(set)
        chemical_lookup = collections.defaultdict(dict)
        for pid, name, kind, raw, url in db.execute('SELECT id,name,kind,metadata_json,url FROM catalogue_products'):
            cases = {row[0] for row in db.execute("SELECT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')", (pid,))}
            products[pid] = dict(name=name, kind=kind, metadata=json.loads(raw), url=url, cas=cases)
            aliases[norm(name)].add(pid)
            by_url[url.rstrip('/')].add(pid)
            if 'fraterworks.com/' in url:
                frater_labels[norm(name)].add(pid)
        for pid, alias in db.execute('SELECT product_id,alias FROM catalogue_aliases'):
            aliases[norm(alias)].add(pid)
        # Read the explicit CAS/name pairs in the downloaded TGSC indexes.
        # Never scan incidental CAS mentions from unrelated literature paragraphs.
        for path in (ROOT / 'tmp/catalogue/tgsc').glob('index-*.json'):
            page = json.loads(path.read_bytes())
            if page.get('status') != 200:
                continue
            body = page.get('html', '')
            for match in re.finditer(r'<tr><td>(\d{2,7}-\d{2}-\d)</td>\s*<td>(.*?)</td></tr>', body, re.S):
                cas, cell = match.groups()
                if not cas_numbers(cas):
                    continue
                for label in re.findall(r'<a\b[^>]*>(.*?)</a>',cell,re.S):
                    name = html.unescape(re.sub('<[^>]+>',' ',label)).strip()
                    chemical_lookup[norm(name)][cas] = page['url']
        verified_path = ROOT / 'data/ladanon_verified_identities.json'
        verified = json.loads(verified_path.read_text(encoding='utf8')) if verified_path.exists() else {}
        previous = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_ladanon_materials'").fetchone():
            previous = {mid:(status,json.loads(cases),json.loads(evidence)) for mid,status,cases,evidence in db.execute('SELECT material_id,identity_status,cas_json,identity_evidence_json FROM catalogue_ladanon_materials')}
        db.execute('''CREATE TABLE IF NOT EXISTS catalogue_ladanon_materials (
            material_id TEXT PRIMARY KEY, name TEXT NOT NULL, identity_status TEXT NOT NULL,
            cas_json TEXT NOT NULL, product_ids_json TEXT NOT NULL,
            identity_evidence_json TEXT NOT NULL, statistics_json TEXT NOT NULL)''')
        exported = []
        for mid, (item, path) in items.items():
            matched = set(aliases.get(norm(item['name']), set()))
            # Frater's six-digit formula/catalogue suffix is a product code, not a chemical name.
            short = re.sub(r'\s+\d{6}$','',item['name'])
            if short != item['name']:
                matched.update(frater_labels.get(norm(short),set()))
            for url in formula_links[mid]:
                matched.update(by_url.get(url, set()))
            original = {cas for value in item.get('cas', []) for cas in cas_numbers(value)}
            cases = set(original)
            evidence = dict(archive_file=str(path.relative_to(ROOT)), original_cas=item.get('cas', []),
                            matched_supplier_urls=sorted({products[p]['url'] for p in matched}))
            supplier_cases = set()
            linked_blends = set()
            for pid in matched:
                p = products[pid]
                if p['kind'] == 'blend':
                    linked_blends.add(pid)
                else:
                    supplier_cases.update(p['cas'])
            if mid in verified:
                finding = verified[mid]
                cases = set(finding.get('cas', []))
                assert all(cas_numbers(c) for c in cases)
                status = finding['status']
                evidence['web_verification'] = finding
            elif mid in previous and previous[mid][0].startswith(('PubChem exact','structure identified')):
                status, old_cases, old_evidence = previous[mid]
                cases = set(old_cases)
                evidence.update(old_evidence)
            elif len(supplier_cases) == 1 and not linked_blends:
                cases = supplier_cases
                status = 'supplier-linked CAS'
            elif linked_blends and not supplier_cases:
                cases = set()
                status = 'supplier-linked mixture'
            elif len(original) == 1:
                status = 'archive CAS'
            elif len(chemical_lookup.get(norm(item['name']), {})) == 1:
                cases = set(chemical_lookup[norm(item['name'])])
                status = 'verified cached chemical-name CAS'
                evidence['chemical_name_sources'] = chemical_lookup[norm(item['name'])]
            elif len(original) > 1:
                status = 'multiple CAS retained; product-level dosage'
            elif 'mix' in item.get('cas', []):
                status = 'archive-declared mixture'
            elif re.search(r'\b(base|accord|replacer|reconstitution|reconst|composition|blended|substitute)\b|\b(?:givco|oliffac|artessence)\b', item['name'], re.I):
                status = 'named blend or reconstitution'
            elif re.search(r'\b(oil|absolute|resinoid|extract|oleoresin|tincture|attar|terpenes)\b', item['name'], re.I):
                status = 'natural or prepared material; identity needs specificity'
            else:
                status = 'identity needs evidence'
            if item.get('stats_scope') == 'functional':
                status = 'functional material; fragrance dosage not applicable'
            statistics = {k:v for k,v in item.items() if k not in ('co_occurrences',)}
            db.execute('INSERT OR REPLACE INTO catalogue_ladanon_materials VALUES(?,?,?,?,?,?,?)',
                (mid,item['name'],status,json.dumps(sorted(cases)),json.dumps(sorted(matched)),
                 json.dumps(evidence,ensure_ascii=False),json.dumps(statistics,ensure_ascii=False)))
            counts[status] += 1
            exported.append(dict(material_id=mid,name=item['name'],status=status,
                cas='; '.join(sorted(cases)),supplier_urls='; '.join(evidence['matched_supplier_urls']),
                minimum=item.get('min_percentage'),maximum=item.get('max_percentage'),
                average=item.get('avg_percentage'),median=item.get('median_percentage'),
                q1=item.get('p25_percentage'),q3=item.get('p75_percentage')))
        db.execute("UPDATE catalogue_meta SET value=value||'-ladanon-identity-v1' WHERE key='version' AND value NOT LIKE '%-ladanon-identity-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    with (ROOT / 'output/ladanon_identity_review.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(exported[0]))
        writer.writeheader()
        writer.writerows(exported)
    print(json.dumps(counts, indent=2), flush=True)
    (ROOT / 'output/ladanon_identity_review_report.json').write_text(json.dumps(counts, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
