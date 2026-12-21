"""Apply source-verified archive links to existing catalogue products only."""
import collections
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    counts = collections.Counter()
    with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
        for mid,name,status,raw_cases,raw_ids,raw_evidence in db.execute('SELECT material_id,name,identity_status,cas_json,product_ids_json,identity_evidence_json FROM catalogue_ladanon_materials').fetchall():
            cases, ids, evidence = json.loads(raw_cases), json.loads(raw_ids), json.loads(raw_evidence)
            for pid in ids:
                kind,raw = db.execute('SELECT kind,metadata_json FROM catalogue_products WHERE id=?',(pid,)).fetchone()
                meta = json.loads(raw)
                current = {r[0] for r in db.execute("SELECT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')",(pid,))}
                if status == 'web-verified mixture':
                    kind = 'blend'
                    meta['composition_status'] = 'Source-verified mixture; no single product CAS'
                    meta['composition_source'] = evidence['web_verification']['source']
                    db.execute("UPDATE catalogue_identity_review SET status='mixture',reason=? WHERE product_id=?",
                               ('Supplier documentation confirms mixture: '+meta['composition_source'],pid))
                    counts['supplier-confirmed mixtures applied'] += 1
                elif len(cases) == 1 and not current and kind != 'blend' and status in ('web-verified CAS','PubChem exact-name CAS','verified cached chemical-name CAS'):
                    role = 'active ingredient' if kind == 'dilution' else 'identity'
                    db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,?)",(pid,cases[0],role))
                    meta['cas_mapping_evidence'] = dict(method=status, cas=cases[0], source_evidence=evidence)
                    db.execute("UPDATE catalogue_identity_review SET status='linked',reason=? WHERE product_id=?",
                               ('Identity verified from archived material and reference source',pid))
                    counts['new source-verified product CAS mappings'] += 1
                else:
                    continue
                db.execute('UPDATE catalogue_products SET kind=?,metadata_json=? WHERE id=?',
                           (kind,json.dumps(meta,ensure_ascii=False),pid))
        db.execute("UPDATE catalogue_meta SET value=value||'-ladanon-linked-v1' WHERE key='version' AND value NOT LIKE '%-ladanon-linked-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    print(json.dumps(counts,indent=2))


if __name__ == '__main__':
    main()
