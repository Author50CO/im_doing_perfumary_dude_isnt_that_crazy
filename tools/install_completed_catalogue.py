"""Install the enriched reference and export its outstanding identity queue."""
import csv
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from perfume_studio.database import Database
from perfume_studio.services.ingredient_catalogue import cas_numbers, install_catalogue

reference = ROOT / 'data/ingredient_catalogue.sqlite'
user_path = ROOT / 'latest/PerfumeStudio/user_data/perfume_studio.db'
with sqlite3.connect(user_path) as conn:
    # Compare all personal tables, including their contents, after installation.
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
              if not r[0].startswith(('catalogue_', 'ifra_', 'ncs_', 'sqlite_'))
              and r[0] not in ('cas_use_guidance', 'cas_usage_summary', 'identity_aliases')]
    personal = {t: conn.execute(f'SELECT * FROM "{t}"').fetchall() for t in tables}

user = Database(user_path)
print(install_catalogue(user, reference))
with sqlite3.connect(reference) as source, user.connect() as dest:
    for table in ('catalogue_identity_review', 'cas_use_guidance', 'cas_usage_summary', 'catalogue_external_usage', 'catalogue_ladanon_materials', 'catalogue_product_usage','catalogue_ladanon_capture_usage'):
        if not source.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone():
            continue
        schema = source.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
        dest.execute(schema.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1))
        dest.execute(f'DELETE FROM {table}')
        rows = source.execute(f'SELECT * FROM {table}').fetchall()
        if rows:
            dest.executemany(f"INSERT INTO {table} VALUES({','.join('?' for _ in rows[0])})", rows)
    for table, rows in personal.items():
        assert [tuple(row) for row in dest.execute(f'SELECT * FROM "{table}"')] == rows, table
    assert dest.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert source.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    invalid = [r[0] for r in source.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'") if not cas_numbers(r[0])]
    assert not invalid, invalid
    outstanding = source.execute("SELECT p.name,p.source,p.kind,p.url,r.reason FROM catalogue_products p JOIN catalogue_identity_review r ON r.product_id=p.id WHERE r.status='needs evidence' ORDER BY p.source,p.name").fetchall()
    with (ROOT / 'output/records_needing_evidence.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.writer(stream)
        writer.writerow(('name','source','kind','url','reason'))
        writer.writerows(outstanding)
    print(json.dumps({'products':source.execute('SELECT count(*) FROM catalogue_products').fetchone()[0],
        'unique_cas':source.execute("SELECT count(DISTINCT identifier) FROM catalogue_identifiers WHERE scheme='CAS'").fetchone()[0],
        'remaining_identity_queue':len(outstanding), 'personal_tables_unchanged':len(personal)}, indent=2))
shutil.copy2(reference, ROOT / 'latest/PerfumeStudio/_internal/data/ingredient_catalogue.sqlite')
