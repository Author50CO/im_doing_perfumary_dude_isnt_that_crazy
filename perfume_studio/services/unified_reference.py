"""One offline reference: CAS -> IFRA -> names -> source evidence."""
from __future__ import annotations

REGULATORY_TABLES = ('ifra_standards', 'ifra_limits', 'ncs_contributions')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS ifra_standards (
 id INTEGER PRIMARY KEY AUTOINCREMENT, std_key TEXT UNIQUE, amendment INTEGER,
 name TEXT NOT NULL, cas_numbers TEXT, synonyms TEXT, standard_type TEXT,
 risk_property TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS ifra_limits (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 standard_id INTEGER NOT NULL REFERENCES ifra_standards(id) ON DELETE CASCADE,
 category TEXT NOT NULL, max_pct REAL, raw_value TEXT, UNIQUE(standard_id,category)
);
CREATE INDEX IF NOT EXISTS idx_ifra_limits_category ON ifra_limits(category);
CREATE TABLE IF NOT EXISTS ncs_contributions (
 id INTEGER PRIMARY KEY AUTOINCREMENT, amendment INTEGER, ncs_name TEXT,
 botanical_name TEXT, principal_cas TEXT, other_cas TEXT, constituent_name TEXT,
 constituent_cas TEXT, concentration_pct REAL NOT NULL,
 UNIQUE(ncs_name,principal_cas,constituent_cas,concentration_pct)
);
CREATE TABLE IF NOT EXISTS ifra_standard_cas (
 cas TEXT NOT NULL, standard_id INTEGER NOT NULL REFERENCES ifra_standards(id) ON DELETE CASCADE,
 PRIMARY KEY(cas,standard_id)
);
CREATE TABLE IF NOT EXISTS ncs_cas_links (
 cas TEXT NOT NULL, contribution_id INTEGER NOT NULL REFERENCES ncs_contributions(id) ON DELETE CASCADE,
 PRIMARY KEY(cas,contribution_id)
);
CREATE TABLE IF NOT EXISTS identity_aliases (
 id INTEGER PRIMARY KEY,alias TEXT,normalized_alias TEXT,principal_name TEXT,
 cas TEXT,source TEXT,confidence REAL,notes TEXT
);
'''

VIEWS = '''
DROP VIEW IF EXISTS ingredients;
DROP VIEW IF EXISTS ifra_by_cas;
DROP VIEW IF EXISTS unresolved_products;
CREATE VIEW ifra_by_cas AS
 SELECT c.cas,s.id AS standard_id,s.std_key,s.name AS standard_name,
        l.category,l.max_pct,l.raw_value,s.standard_type,s.notes,s.risk_property,s.amendment
 FROM ifra_standard_cas c JOIN ifra_standards s ON s.id=c.standard_id
 LEFT JOIN ifra_limits l ON l.standard_id=s.id;

CREATE VIEW ingredients AS
 WITH cases AS (
   SELECT identifier AS cas FROM catalogue_identifiers WHERE scheme='CAS'
   UNION SELECT cas FROM ifra_standard_cas UNION SELECT cas FROM ncs_cas_links
 ), names AS (
   SELECT DISTINCT i.identifier AS cas,a.alias AS name
   FROM catalogue_identifiers i JOIN catalogue_aliases a ON a.product_id=i.product_id
   WHERE i.scheme='CAS'
   UNION SELECT c.cas,s.name FROM ifra_standard_cas c JOIN ifra_standards s ON s.id=c.standard_id
 ), source_evidence AS (
   SELECT DISTINCT i.identifier AS cas,p.source||CASE WHEN p.url<>'' THEN ': '||p.url ELSE '' END
      ||CASE WHEN i.role<>'identity' THEN ' [listed product CAS; review product profile]' ELSE '' END AS evidence
   FROM catalogue_identifiers i JOIN catalogue_products p ON p.id=i.product_id WHERE i.scheme='CAS'
   UNION SELECT cas,'IFRA Standards: dataset amendment '||COALESCE(CAST((SELECT max(amendment) FROM ifra_standards) AS TEXT),'unknown')||'; key '||std_key FROM ifra_by_cas
   UNION SELECT cas,'IFRA natural contributions annex: dataset amendment '||COALESCE(CAST((SELECT max(amendment) FROM ncs_contributions) AS TEXT),'unknown') FROM ncs_cas_links
 ), rules AS (
   SELECT cas,standard_name||' | '||COALESCE(standard_type,'REVIEW')||' | Category 4: '
      ||CASE WHEN max_pct IS NOT NULL THEN printf('%g',max_pct)||'% of finished product'
              WHEN trim(COALESCE(raw_value,''))<>'' THEN raw_value||' (review)'
              ELSE 'no numeric limit recorded; review standard' END
      ||' | standard amendment '||COALESCE(CAST(amendment AS TEXT),'unknown')
      ||' (dataset '||COALESCE(CAST((SELECT max(amendment) FROM ifra_standards) AS TEXT),'unknown')||')'
      ||CASE WHEN trim(COALESCE(notes,''))<>'' THEN ' | Notes: '||notes ELSE '' END AS rule
   FROM ifra_by_cas WHERE category='4'
 )
 SELECT c.cas AS CAS,
   COALESCE((SELECT group_concat(rule,char(10)) FROM (SELECT DISTINCT rule FROM rules r WHERE r.cas=c.cas ORDER BY rule)),
      CASE WHEN EXISTS(SELECT 1 FROM ncs_cas_links n WHERE n.cas=c.cas)
      THEN 'Natural constituent assessment required; no direct Category 4 limit found in this IFRA dataset'
      ELSE 'No matching Category 4 standard in this IFRA dataset; not an unrestricted-use determination' END) AS IFRA,
   COALESCE((SELECT group_concat(name,'; ') FROM (SELECT DISTINCT name FROM names n WHERE n.cas=c.cas ORDER BY name COLLATE NOCASE)),'') AS NAMES,
   COALESCE((SELECT group_concat(evidence,char(10)) FROM (SELECT DISTINCT evidence FROM source_evidence s WHERE s.cas=c.cas ORDER BY evidence)),'') AS Source
 FROM cases c;

CREATE VIEW unresolved_products AS
 SELECT p.id,p.name,p.source,p.url,p.kind FROM catalogue_products p
 WHERE NOT EXISTS(SELECT 1 FROM catalogue_identifiers i WHERE i.product_id=p.id AND i.scheme='CAS');
'''


def ensure_regulatory_schema(conn):
    conn.executescript(SCHEMA)


def rebuild_cas_links(conn):
    from perfume_studio.services.ingredient_catalogue import cas_numbers
    conn.execute('DELETE FROM ifra_standard_cas')
    conn.execute('DELETE FROM ncs_cas_links')
    rows=conn.execute('SELECT id,cas_numbers FROM ifra_standards').fetchall()
    conn.executemany('INSERT OR IGNORE INTO ifra_standard_cas VALUES(?,?)',
        [(cas,row[0]) for row in rows for cas in cas_numbers(row[1])])
    rows=conn.execute('SELECT id,principal_cas,other_cas FROM ncs_contributions').fetchall()
    conn.executemany('INSERT OR IGNORE INTO ncs_cas_links VALUES(?,?)',
        [(cas,row[0]) for row in rows for cas in cas_numbers((row[1] or '')+';'+(row[2] or ''))])


def create_browse_views(conn):
    # execute individually: executescript would commit an in-progress install.
    for statement in VIEWS.split(';\n'):
        if statement.strip():conn.execute(statement)


def copy_regulatory_reference(destination, source, preserve_existing=False):
    """Copy original IFRA rows/IDs, never a lossy display-string representation."""
    keep_standards=preserve_existing and destination.execute('SELECT count(*) FROM ifra_standards').fetchone()[0]>0
    for table in REGULATORY_TABLES:
        if keep_standards and table in {'ifra_standards','ifra_limits'}:continue
        if preserve_existing and destination.execute(f'SELECT count(*) FROM {table}').fetchone()[0]:continue
        rows=source.execute(f'SELECT * FROM {table}').fetchall()
        if rows:
            destination.executemany(f"INSERT INTO {table} VALUES({','.join('?' for _ in rows[0])})",rows)
    destination.execute('DELETE FROM identity_aliases')
    rows=source.execute('SELECT * FROM identity_aliases').fetchall()
    if rows:destination.executemany('INSERT INTO identity_aliases VALUES(?,?,?,?,?,?,?,?)',rows)
    rebuild_cas_links(destination)
