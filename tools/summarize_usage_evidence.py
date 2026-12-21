"""Create source-preserving dosage summaries from already collected evidence."""
import collections
import csv
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ('minimum_pct', 'minimum_raw', 'maximum_pct', 'average_pct', 'median_pct', 'typical_pct', 'q1_pct', 'q3_pct')


def summarize():
    counts = collections.Counter()
    export = []
    with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
        db.execute('''CREATE TABLE IF NOT EXISTS cas_usage_summary (
            cas TEXT PRIMARY KEY, evidence_json TEXT NOT NULL)''')
        db.execute('DELETE FROM cas_usage_summary')
        by_cas = collections.defaultdict(dict)
        rows = db.execute('SELECT id,name,source,url,kind,dilution_pct,metadata_json FROM catalogue_products').fetchall()
        for pid, name, provider, url, kind, dilution, raw in rows:
            meta = json.loads(raw)
            summaries = []
            for claim in meta.get('use_level_evidence', []):
                values = {key: claim[key] for key in FIELDS if key in claim}
                if not values:
                    continue
                item = dict(values, basis=claim.get('basis', 'unspecified'),
                            kind=claim.get('kind'), provider=claim.get('provider') or provider,
                            source=claim.get('source') or url, product=name,
                            product_id=pid, supplied_dilution_pct=dilution)
                for key in ('application_scope','formula_count','perfume_count','capture_dataset','identity_specificity','target_cas','source_cas_numbers','cas_numbers','identity_note','material_id'):
                    if key in claim:
                        item[key] = claim[key]
                summaries.append(item)
                counts['product usage entries'] += 1
                export.append(item)
                # A source's stock-solution dosage must not silently become a neat-CAS dosage.
                if kind not in ('chemical', 'natural') or (dilution is not None and dilution != 100):
                    counts['product-only entries'] += 1
                    continue
                cases = db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')", (pid,)).fetchall()
                # Do not distribute a product's usage to ambiguous or multicomponent identities.
                if len(cases) != 1:
                    continue
                if claim.get('provider') == 'Ladanon' and cases[0][0] not in claim.get('cas_numbers', []):
                    continue
                by_cas[cases[0][0]][json.dumps(item, sort_keys=True)] = item
            if summaries:
                meta['usage_summary'] = summaries
                db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',
                           (json.dumps(meta, ensure_ascii=False), pid))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_external_usage'").fetchone():
            for cas, raw in db.execute('SELECT cas,evidence_json FROM catalogue_external_usage'):
                item = json.loads(raw)
                by_cas[cas][json.dumps(item, sort_keys=True)] = item
                export.append({key: value for key, value in item.items() if key in ('product','provider','basis','kind',*FIELDS,'source','application_scope','formula_count','perfume_count')})
        for cas, items in by_cas.items():
            evidence = list(items.values())
            db.execute('INSERT INTO cas_usage_summary VALUES(?,?)',
                       (cas, json.dumps(evidence, ensure_ascii=False)))
            perfume = [x for x in evidence if x['basis'] == 'fragrance concentrate']
            counts['CAS with concentrate usage'] += bool(perfume)
            counts['CAS with sourced min/max/average together'] += any(
                ('minimum_pct' in x or 'minimum_raw' in x)
                and 'maximum_pct' in x and 'average_pct' in x for x in perfume)
            counts['CAS with numeric min/max/average together'] += any(
                all(key in x for key in ('minimum_pct', 'maximum_pct', 'average_pct')) for x in perfume)
        counts['CAS summaries'] = len(by_cas)
        all_cas = {row[0] for row in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
        gap_rows = []
        for cas in sorted(all_cas):
            evidence = list(by_cas.get(cas, {}).values())
            perfume = [x for x in evidence if x['basis'] == 'fragrance concentrate']
            fields = {k: any(k in x for x in perfume) for k in ('minimum_pct','maximum_pct','average_pct')}
            trace = any(x.get('minimum_raw') == 'trace' for x in perfume)
            gap_rows.append(dict(cas=cas, minimum_available=fields['minimum_pct'] or trace,
                maximum_available=fields['maximum_pct'], average_available=fields['average_pct'],
                status='sourced' if perfume else 'no usable concentrate usage in checked local evidence',
                sources='; '.join(sorted({x['source'] for x in perfume}))))
        counts['CAS with any numeric or trace minimum'] = sum(x['minimum_available'] for x in gap_rows)
        counts['CAS with any sourced maximum'] = sum(x['maximum_available'] for x in gap_rows)
        counts['CAS with any sourced average'] = sum(x['average_available'] for x in gap_rows)
        counts['CAS without usable concentrate usage'] = sum(not x['sources'] for x in gap_rows)
        counts['CAS with sourced Q1-Q3 typical range'] = sum(any('q1_pct' in x and 'q3_pct' in x for x in items.values()) for items in by_cas.values())
        with (ROOT / 'output/usage_coverage_by_cas.csv').open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(gap_rows[0]))
            writer.writeheader()
            writer.writerows(gap_rows)
        db.execute("UPDATE catalogue_meta SET value=value||'-usage-summary-v1' WHERE key='version' AND value NOT LIKE '%-usage-summary-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    columns = ('product','provider','basis','kind',*FIELDS,'supplied_dilution_pct','source','product_id','application_scope','formula_count','perfume_count','identity_specificity','target_cas','source_cas_numbers')
    with (ROOT / 'output/sourced_usage_ranges.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns,extrasaction='ignore')
        writer.writeheader()
        writer.writerows(export)
    (ROOT / 'output/usage_summary_report.json').write_text(json.dumps(counts, indent=2), encoding='utf8')
    print(json.dumps(counts, indent=2))


if __name__ == '__main__':
    summarize()
