"""Read local TGSC recommendations and repair explicit numeric supplier claims.

Fragrance recommendations are kept separate from observed formula statistics.
No food/flavor tables, IFRA limits, or guessed averages are imported.
"""
import collections
import hashlib
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers


def plain(body):
    body = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', ' ', body, flags=re.I | re.S)
    return re.sub(r'\s+', ' ', html.unescape(re.sub('<[^>]+>', ' ', body))).strip()


def main():
    counts = collections.Counter()
    cache = ROOT / 'tmp/catalogue/tgsc'
    mapping = json.loads((cache / 'cas_page_mapping.json').read_bytes())
    with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT / 'tmp/catalogue_before_remaining_usage.sqlite') as backup:
            db.backup(backup)
        db.execute('''CREATE TABLE IF NOT EXISTS catalogue_external_usage (
            cas TEXT NOT NULL, source TEXT NOT NULL, evidence_json TEXT NOT NULL,
            PRIMARY KEY(cas,source))''')
        wanted = {row[0] for row in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
        for cas, urls in mapping.items():
            if cas not in wanted:
                continue
            for url in urls:
                path = cache / (hashlib.sha256(url.encode()).hexdigest() + '.json')
                if not path.exists():
                    counts['TGSC missing pages'] += 1
                    continue
                page = json.loads(path.read_bytes())
                if page.get('status') != 200 or not page.get('html'):
                    counts['TGSC unsuccessful pages'] += 1
                    continue
                body = page['html']
                text = plain(body)
                counts['TGSC pages checked'] += 1
                title = re.search(r'<title[^>]*>(.*?)</title>', body, re.I | re.S)
                name = plain(title[1]) if title else ''
                claims = set()
                for match in re.finditer(r'\bCAS\s+(?:Number|No\.?)\s*:\s*([^:]{1,100})', text, re.I):
                    claims.update(cas_numbers(match[1]))
                if cas not in claims:
                    counts['TGSC identity not verified'] += 1
                    continue
                # Some indexed pages describe a commercial dilution or a blend.
                # Do not use those recommendations as neat-material CAS guidance.
                if re.search(r'\d\s*%|\bdilution\b|\bmixture\b', name, re.I):
                    counts['TGSC dilution or mixture held for review'] += 1
                    continue
                match = re.search(r'Recommendation for\s+(.{1,220}?)\s+usage levels up to:\s*([\d.]+)\s*%\s*in the fragrance concentrate\.', text, re.I)
                if not match or 'flavor' in match[1].lower() or 'flavour' in match[1].lower():
                    counts['TGSC no numeric fragrance recommendation'] += 1
                    continue
                value = float(match[2])
                if not 0 <= value <= 100:
                    counts['TGSC invalid value'] += 1
                    continue
                item = dict(provider='The Good Scents Company', source=url,
                            product=name, basis='fragrance concentrate',
                            kind='supplier recommended upper use level',
                            maximum_pct=value, raw=match[0],
                            evidence_sha256=hashlib.sha256(body.encode()).hexdigest())
                db.execute('INSERT OR REPLACE INTO catalogue_external_usage VALUES(?,?,?)',
                           (cas, url, json.dumps(item, ensure_ascii=False)))
                counts['TGSC sourced upper-use recommendations'] += 1
        # The PW parser stored its explicitly labelled Average as typical_pct.
        # Retain the original field, and expose the average only when its label proves it.
        for pid, raw in db.execute('SELECT id,metadata_json FROM catalogue_products').fetchall():
            meta = json.loads(raw)
            changed = False
            for claim in meta.get('use_level_evidence', []):
                raw_claim = claim.get('raw', '')
                if 'typical_pct' in claim and 'average_pct' not in claim and re.search(r'Average', raw_claim, re.I):
                    claim['average_pct'] = claim['typical_pct']
                    changed = True
                    counts['explicit supplier averages repaired'] += 1
                if any(k in claim for k in ('minimum_pct', 'maximum_pct')):
                    continue
                match = re.search(r'(?<![\d.])([\d.]+)\s*(?:[-\u2013\u2014]|to)\s*([\d.]+)\s*%', raw_claim, re.I)
                if match and 0 <= float(match[1]) <= float(match[2]) <= 100:
                    claim.update(minimum_pct=float(match[1]), maximum_pct=float(match[2]))
                    changed = True
                    counts['explicit numeric recommendation ranges parsed'] += 1
                else:
                    match = re.search(r'\bup to\s*([\d.]+)\s*%', raw_claim, re.I)
                    if match and 0 <= float(match[1]) <= 100:
                        claim['maximum_pct'] = float(match[1])
                        changed = True
                        counts['explicit upper recommendations parsed'] += 1
            if changed:
                db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',
                           (json.dumps(meta, ensure_ascii=False), pid))
        db.execute("UPDATE catalogue_meta SET value=value||'-tgscusage-v1' WHERE key='version' AND value NOT LIKE '%-tgscusage-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    (ROOT / 'output/remaining_usage_ingest_report.json').write_text(json.dumps(counts, indent=2), encoding='utf8')
    print(json.dumps(counts, indent=2), flush=True)


if __name__ == '__main__':
    main()
