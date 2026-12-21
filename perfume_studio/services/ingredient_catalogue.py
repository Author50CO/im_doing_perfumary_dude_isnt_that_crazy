"""Source-preserving, indexed fragrance product and identifier reference.

Products are never merged merely because they share a CAS number. A manufacturer's
base, a natural extract, and a working dilution retain their own records.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from pathlib import Path

SCHEMA = '''
CREATE TABLE IF NOT EXISTS catalogue_sources (
    source TEXT PRIMARY KEY, url TEXT NOT NULL, status TEXT NOT NULL,
    retrieved_at TEXT, notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS catalogue_products (
    id TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES catalogue_sources(source),
    url TEXT NOT NULL, name TEXT NOT NULL, manufacturer TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'unknown', dilution_pct REAL,
    metadata_json TEXT NOT NULL DEFAULT '{}', evidence_sha256 TEXT NOT NULL DEFAULT '',
    retrieved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalogue_aliases (
    product_id TEXT NOT NULL REFERENCES catalogue_products(id) ON DELETE CASCADE,
    alias TEXT NOT NULL, normalized_alias TEXT NOT NULL, alias_type TEXT NOT NULL,
    PRIMARY KEY(product_id,normalized_alias)
);
CREATE INDEX IF NOT EXISTS idx_catalogue_alias ON catalogue_aliases(normalized_alias);
CREATE TABLE IF NOT EXISTS catalogue_identifiers (
    product_id TEXT NOT NULL REFERENCES catalogue_products(id) ON DELETE CASCADE,
    scheme TEXT NOT NULL, identifier TEXT NOT NULL, role TEXT NOT NULL,
    PRIMARY KEY(product_id,scheme,identifier,role)
);
CREATE INDEX IF NOT EXISTS idx_catalogue_identifier ON catalogue_identifiers(scheme,identifier);
CREATE TABLE IF NOT EXISTS catalogue_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
'''


def normalize_alias(value: str) -> str:
    # Compatibility normalization expands trademark symbols into letters (TM/SM).
    # Remove those symbols first, and retain meaningful Greek isomer names.
    value=(value or '').translate(str.maketrans({'\u2122':'','\u00ae':'','\u2120':'',
        '\u03b1':'alpha','\u03b2':'beta','\u03b3':'gamma','\u03b4':'delta'}))
    value=unicodedata.normalize('NFKD',re.sub('[™®©]','',value or '')).casefold()
    value=''.join(c for c in value if not unicodedata.combining(c))
    return ' '.join(re.sub(r'[^a-z0-9]+',' ',value).split())


def cas_numbers(value: str) -> list[str]:
    """Canonicalize padded manufacturer CAS numbers and reject bad checksums."""
    value=unicodedata.normalize('NFKC',str(value or '')).translate(str.maketrans({c:'-' for c in '\u2010\u2011\u2012\u2013\u2014\u2212\ufe63\uff0d'}))
    value=re.sub(r'\s*-\s*','-',value)
    out=[]
    for first,middle,check in re.findall(r'(?<!\d)(\d{2,10})-(\d{2})-(\d)(?!\d)',str(value or '')):
        first=str(int(first))
        digits=first+middle
        if 2<=len(first)<=7 and sum(int(d)*i for i,d in enumerate(reversed(digits),1))%10==int(check):
            cas=f'{first}-{middle}-{check}'
            if cas not in out:out.append(cas)
    return out


def ensure_schema(conn):
    conn.executescript(SCHEMA)
    from perfume_studio.services.unified_reference import ensure_regulatory_schema, create_browse_views
    ensure_regulatory_schema(conn)
    create_browse_views(conn)


def search_catalogue(db, name: str = '', cas: str = '', limit: int = 50, include_prefix: bool = False) -> list[dict]:
    """Indexed exact alias/CAS lookup, followed by bounded prefix suggestions."""
    try:
        if cas:
            ids=cas_numbers(cas)
            if not ids:return []
            placeholders=','.join('?' for _ in ids)
            rows=db.query(f'''SELECT DISTINCT p.*,p.name AS matched_alias,1.0 AS score
                FROM catalogue_products p JOIN catalogue_identifiers i ON i.product_id=p.id
                WHERE i.scheme='CAS' AND i.identifier IN ({placeholders}) LIMIT ?''',(*ids,limit))
        else:
            key=normalize_alias(name)
            if not key:return []
            rows=db.query('''SELECT p.*,a.alias AS matched_alias,1.0 AS score
                FROM catalogue_aliases a JOIN catalogue_products p ON p.id=a.product_id
                WHERE a.normalized_alias=? ORDER BY p.source,p.name LIMIT ?''',(key,limit))
            if not rows or include_prefix:
                rows=list(rows)+list(db.query('''SELECT p.*,a.alias AS matched_alias,0.85 AS score
                    FROM catalogue_aliases a JOIN catalogue_products p ON p.id=a.product_id
                    WHERE a.normalized_alias>=? AND a.normalized_alias<?
                    ORDER BY a.normalized_alias LIMIT ?''',(key,key+'\uffff',limit)))
        out=[];seen=set()
        for row in rows:
            if row['id'] in seen:continue
            seen.add(row['id'])
            identifiers=db.query("SELECT identifier,role FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS' ORDER BY identifier",(row['id'],))
            cases=sorted({x['identifier'] for x in identifiers})
            out.append({'product_id':row['id'],'display_name':row['matched_alias'],
                'principal_name':row['name'],'cas':'; '.join(cases),'source':row['source'],
                'url':row['url'],'kind':row['kind'],'dilution_pct':row['dilution_pct'],
                'score':row['score'],'confidence':1.0,'match_type':'catalogue alias' if row['score']==1 else 'catalogue prefix',
                'notes':f"{row['kind']} | {row['url']}",
                'auto_eligible':row['score']==1 and len(cases)==1 and row['kind'] not in {'blend','dilution','unknown'}
                    and all(x['role']=='identity' for x in identifiers)})
        return out
    except sqlite3.OperationalError as exc:
        if 'no such table: catalogue_' in str(exc):return []
        raise


def resolve_catalogue_identity(db, name: str) -> dict | None:
    rows=search_catalogue(db,name,limit=500)
    exact=[r for r in rows if r['score']==1]
    # Do not choose through conflicts, even when another source seems more authoritative.
    cases={r['cas'] for r in exact if r['cas']}
    eligible=[r for r in exact if r['auto_eligible']]
    if not eligible or len(cases)!=1:return None
    # An exact blend/dilution product name must not inherit a pure substance identity.
    if any(r['kind'] in {'blend','dilution'} and normalize_alias(r['principal_name'])==normalize_alias(name) for r in exact):return None
    result=dict(eligible[0]);result['canonical']=result['principal_name']
    return result


def catalogue_identity_conflict(db,name):
    exact=[row for row in search_catalogue(db,name,limit=500) if row['score']==1]
    return (len({row['cas'] for row in exact if row['cas']})>1 or
            any(row['kind'] in {'blend','dilution'} and normalize_alias(row['principal_name'])==normalize_alias(name) for row in exact))


def install_catalogue(db, path: str | Path) -> dict:
    path=Path(path)
    if not path.exists():return {'installed':0,'error':'catalogue not available'}
    reference=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    try:
        version=reference.execute("SELECT value FROM catalogue_meta WHERE key='version'").fetchone()[0]
        with db.connect() as conn:
            ensure_schema(conn)
            old=conn.execute("SELECT value FROM catalogue_meta WHERE key='version'").fetchone()
            from perfume_studio.services.reference_enrichment import sync_reference_enrichment
            if old and old[0]==version:
                enrichment=sync_reference_enrichment(conn,reference,version)
                return {'installed':0,'version':version,'enrichment':enrichment}
            # Only catalogue tables are replaced. Inventory and user aliases are untouched.
            for table in ['catalogue_identifiers','catalogue_aliases','catalogue_products','catalogue_sources','catalogue_meta']:
                conn.execute(f'DELETE FROM {table}')
            for table in ['catalogue_sources','catalogue_products','catalogue_aliases','catalogue_identifiers','catalogue_meta']:
                rows=reference.execute(f'SELECT * FROM {table}').fetchall()
                if rows:
                    conn.executemany(f"INSERT INTO {table} VALUES({','.join('?' for _ in rows[0])})",rows)
            if reference.execute("SELECT 1 FROM sqlite_master WHERE name='ifra_standards'").fetchone():
                from perfume_studio.services.unified_reference import copy_regulatory_reference
                copy_regulatory_reference(conn,reference,preserve_existing=True)
            enrichment=sync_reference_enrichment(conn,reference,version)
            count=conn.execute('SELECT count(*) FROM catalogue_products').fetchone()[0]
        return {'installed':count,'version':version,'enrichment':enrichment}
    finally:reference.close()
