"""Consolidate the existing catalogue and bundled IFRA into one offline SQLite file."""
import json
import sqlite3
from pathlib import Path
from build_ingredient_catalogue import Builder,ROOT,CACHE
from perfume_studio.database import Database
from perfume_studio.services.ifra_importer import import_ifra_overview,import_ncs_annex


def main():
    target=ROOT/'data/ingredient_catalogue.sqlite'
    staging=CACHE/'unified_reference_staging.sqlite'
    staging.parent.mkdir(parents=True,exist_ok=True)
    source=sqlite3.connect(target.resolve().as_uri()+'?mode=ro',uri=True)
    destination=sqlite3.connect(staging)
    try:source.backup(destination)
    finally:source.close();destination.close()
    b=Builder(staging,preserve=True)
    db=Database(CACHE/'unified_ifra_build.sqlite')
    import_ifra_overview(db,ROOT/'data/ifra-51st-amendment-ifra-standards-overview.xlsx')
    import_ncs_annex(db,ROOT/'data/ifra-51st-amendment-annex-on-contributions-from-other-sources.xlsx')
    for table in ['ifra_standard_cas','ncs_cas_links','ifra_limits','ifra_standards','ncs_contributions','identity_aliases']:
        b.conn.execute(f'DELETE FROM {table}')
    for table in ['ifra_standards','ifra_limits','ncs_contributions']:
        rows=db.query(f'SELECT * FROM {table}')
        b.conn.executemany(f"INSERT INTO {table} VALUES({','.join('?' for _ in rows[0])})",[tuple(r) for r in rows])
    identity=sqlite3.connect(ROOT/'data/fragrance_identity_reference.sqlite')
    try:b.conn.executemany('INSERT INTO identity_aliases VALUES(?,?,?,?,?,?,?,?)',identity.execute('SELECT * FROM identity_aliases').fetchall())
    finally:identity.close()
    report=b.finish()
    old=json.loads((ROOT/'data/ingredient_catalogue_report.json').read_text(encoding='utf-8'))
    for key in ['detail_page_coverage','pubchem_collection']:
        if key in old:report[key]=old[key]
    staging.replace(target)
    (ROOT/'data/ingredient_catalogue_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report['unified_view'],indent=2))


if __name__=='__main__':main()
