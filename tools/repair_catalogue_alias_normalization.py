"""Reindex reference aliases with the current brand/isomer normalization rules."""
import json
import sqlite3
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import normalize_alias


def main():
    with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT/'tmp/catalogue_before_alias_normalization.sqlite') as backup:db.backup(backup)
        rows=db.execute('SELECT product_id,alias,normalized_alias,alias_type FROM catalogue_aliases').fetchall()
        changed=sum(old!=normalize_alias(alias) for pid,alias,old,kind in rows)
        db.execute('DELETE FROM catalogue_aliases')
        for pid,alias,old,kind in rows:
            normalized=normalize_alias(alias)
            if normalized:db.execute('INSERT OR IGNORE INTO catalogue_aliases VALUES(?,?,?,?)',(pid,alias,normalized,kind))
        after=db.execute('SELECT count(*) FROM catalogue_aliases').fetchone()[0]
        db.execute("UPDATE catalogue_meta SET value=value||'-alias-symbols-v1' WHERE key='version' AND value NOT LIKE '%-alias-symbols-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        result=dict(aliases_before=len(rows),aliases_after=after,normalization_keys_repaired=changed,
                    equivalent_duplicate_keys_collapsed=len(rows)-after)
    (ROOT/'output/alias_normalization_repair_report.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
