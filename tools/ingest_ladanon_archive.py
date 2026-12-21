"""Import already-downloaded Ladanon statistics; makes no network requests."""
import collections
import csv
import hashlib
import json
import math
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers

FIELDS = {'min_percentage':'minimum_pct', 'max_percentage':'maximum_pct',
          'avg_percentage':'average_pct', 'median_percentage':'median_pct',
          'p25_percentage':'q1_pct', 'p75_percentage':'q3_pct'}


def main():
    archive = ROOT / 'tmp/ladanon_archive/ladanon_archive'
    folder = next(archive.glob('formulas__ingredients*'))
    records = {}
    for path in sorted(folder.glob('json/*.json')):
        payload = json.loads(path.read_bytes())
        if '/api/formulas/materials/search' not in payload.get('source', ''):
            continue
        for item in payload.get('data', {}).get('results', []):
            records[item['data_id']] = (item, path)
    counts = collections.Counter(material_records=len(records))
    with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT / 'tmp/catalogue_before_ladanon_usage.sqlite') as backup:
            db.backup(backup)
        db.execute('''CREATE TABLE IF NOT EXISTS catalogue_external_usage (
            cas TEXT NOT NULL, source TEXT NOT NULL, evidence_json TEXT NOT NULL,
            PRIMARY KEY(cas,source))''')
        wanted = {r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
        reviews = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_ladanon_materials'").fetchone():
            reviews = {mid:dict(status=status,cas=json.loads(cases),products=json.loads(products),evidence=json.loads(evidence))
                for mid,status,cases,products,evidence in db.execute('SELECT material_id,identity_status,cas_json,product_ids_json,identity_evidence_json FROM catalogue_ladanon_materials')}
        db.execute('''CREATE TABLE IF NOT EXISTS catalogue_product_usage (
            material_id TEXT PRIMARY KEY, name TEXT NOT NULL, identity_status TEXT NOT NULL,
            evidence_json TEXT NOT NULL)''')
        db.execute('DELETE FROM catalogue_product_usage')
        product_export = []
        # Reimport is deterministic and does not touch other providers.
        db.execute("DELETE FROM catalogue_external_usage WHERE source LIKE 'https://ladanon.com/%'")
        for identifier, (item, path) in records.items():
            if item.get('stats_scope') == 'functional':
                counts['functional materials excluded'] += 1
                continue
            review = reviews.get(identifier, {})
            cases = set(review.get('cas', [])) if review else {cas for value in item.get('cas', []) for cas in cas_numbers(value)}
            values = {new: item[old] for old, new in FIELDS.items()
                      if isinstance(item.get(old), (int, float))
                      and math.isfinite(item[old]) and 0 <= item[old] <= 100}
            if not all(key in values for key in ('minimum_pct','maximum_pct','average_pct')):
                counts['incomplete statistics excluded'] += 1
                continue
            if not values['minimum_pct'] <= values['average_pct'] <= values['maximum_pct']:
                counts['inconsistent statistics excluded'] += 1
                continue
            if all(key in values for key in ('q1_pct','median_pct','q3_pct')):
                if not values['minimum_pct'] <= values['q1_pct'] <= values['median_pct'] <= values['q3_pct'] <= values['maximum_pct']:
                    counts['inconsistent quantiles excluded'] += 1
                    continue
            url = 'https://ladanon.com/formulas/material/' + quote(identifier, safe='')
            evidence = dict(values, provider='Ladanon', source=url, product=item['name'],
                basis='fragrance concentrate', application_scope='all formula types combined',
                kind='observed formula statistics; mixed perfumes, bases and product fragrances',
                stats_scope=item.get('stats_scope'), formula_count=item.get('formula_count'),
                perfume_count=item.get('perfume_count'),
                archive_file=str(path.relative_to(ROOT)),
                evidence_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                material_id=identifier, identity_status=review.get('status','archive identity'),
                cas_numbers=sorted(cases), matched_product_ids=review.get('products', []),
                identity_evidence=review.get('evidence', {}),
                note='Separate source population; do not pool its mean or extrema with other providers.')
            db.execute('INSERT INTO catalogue_product_usage VALUES(?,?,?,?)',
                (identifier,item['name'],evidence['identity_status'],json.dumps(evidence,ensure_ascii=False)))
            counts['named material dosage records retained'] += 1
            product_export.append(dict(name=item['name'],material_id=identifier,
                identity_status=evidence['identity_status'],cas='; '.join(sorted(cases)),
                **values,source=url,formula_count=item.get('formula_count'),
                application_scope=evidence['application_scope']))
            # Attach only explicit product matches. This also supports CAS-less bases.
            for pid in review.get('products', []):
                row = db.execute('SELECT metadata_json FROM catalogue_products WHERE id=?',(pid,)).fetchone()
                if not row:
                    continue
                metadata = json.loads(row[0])
                claims = [x for x in metadata.get('use_level_evidence',[]) if x.get('source') != url]
                claims.append(evidence)
                metadata['use_level_evidence'] = claims
                db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',
                    (json.dumps(metadata,ensure_ascii=False),pid))
            if len(cases) != 1:
                counts['mixture or ambiguous dosage retained at material level'] += 1
                continue
            cas = next(iter(cases))
            if cas not in wanted:
                counts['CAS outside existing database; dosage retained at material level'] += 1
                continue
            db.execute('INSERT OR REPLACE INTO catalogue_external_usage VALUES(?,?,?)',
                       (cas, url, json.dumps(evidence, ensure_ascii=False)))
            counts['matched material statistics imported'] += 1
        counts['unique CAS enriched from Ladanon'] = db.execute("SELECT count(DISTINCT cas) FROM catalogue_external_usage WHERE source LIKE 'https://ladanon.com/%'").fetchone()[0]
        with (ROOT / 'output/ladanon_named_material_usage.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            writer = csv.DictWriter(stream,fieldnames=tuple(product_export[0]))
            writer.writeheader()
            writer.writerows(product_export)
        db.execute("UPDATE catalogue_meta SET value=value||'-ladanon-local-v1' WHERE key='version' AND value NOT LIKE '%-ladanon-local-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    (ROOT / 'output/ladanon_import_report.json').write_text(json.dumps(counts, indent=2), encoding='utf8')
    print(json.dumps(counts, indent=2))


if __name__ == '__main__':
    main()
