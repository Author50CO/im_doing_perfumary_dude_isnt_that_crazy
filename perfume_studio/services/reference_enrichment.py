"""Seed all shared enrichment tables, never personal inventory or formulas."""
import hashlib,json

TABLES=('catalogue_identity_review','cas_use_guidance','cas_usage_summary','catalogue_external_usage',
        'catalogue_ladanon_materials','catalogue_product_usage','catalogue_ladanon_capture_usage')
MARKER='catalogue_enrichment_bundle'


def sync_reference_enrichment(conn,reference,version):
    available=[];counts={};schemas={}
    for table in TABLES:
        row=reference.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
        if row:
            available.append(table);schemas[table]=row[0]
            counts[table]=reference.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
    marker=hashlib.sha256(json.dumps(dict(version=version,tables=counts),sort_keys=True).encode()).hexdigest()
    conn.execute('CREATE TABLE IF NOT EXISTS catalogue_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
    prior=conn.execute('SELECT value FROM catalogue_meta WHERE key=?',(MARKER,)).fetchone()
    healthy=bool(prior and prior[0]==marker)
    if healthy:
        for table in available:
            exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
            if not exists or conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]<counts[table]:healthy=False;break
    if healthy:return dict(copied=False,tables=counts)
    for table in available:
        exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
        source_columns=[r[1] for r in reference.execute(f'PRAGMA table_info("{table}")')]
        if exists:
            columns=[r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
            if columns!=source_columns:
                conn.execute(f'DROP TABLE "{table}"');exists=False
        if not exists:conn.execute(schemas[table])
        conn.execute(f'DELETE FROM "{table}"')
        cursor=reference.execute(f'SELECT * FROM "{table}"')
        placeholders=','.join('?' for _ in source_columns)
        while True:
            rows=cursor.fetchmany(500)
            if not rows:break
            conn.executemany(f'INSERT INTO "{table}" VALUES({placeholders})',rows)
    conn.execute('INSERT INTO catalogue_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(MARKER,marker))
    return dict(copied=True,tables=counts)
