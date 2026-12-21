"""Ladanon presence, links and durable user captures, separate from catalogue refreshes."""
import json,math,re,sqlite3,hashlib
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit,quote,unquote
from perfume_studio.services.ingredient_catalogue import cas_numbers,normalize_alias

DATASET='ladanon_rendered_material_page'
TABLE='''CREATE TABLE IF NOT EXISTS material_ladanon_usage (
    cas TEXT NOT NULL,url TEXT NOT NULL,scope TEXT NOT NULL,evidence_json TEXT NOT NULL,
    PRIMARY KEY(cas,url,scope))'''


def material_url(value):
    p=urlsplit(str(value).strip())
    if p.scheme!='https' or p.netloc not in ('ladanon.com','www.ladanon.com') or not re.fullmatch(r'/formulas/material/[^/]+/?',p.path):
        raise ValueError('Paste an HTTPS Ladanon material link, for example https://ladanon.com/formulas/material/hedione')
    slug=unquote(p.path.rstrip('/').rsplit('/',1)[-1])
    if any(c in slug for c in ('\x00','\\','/')):raise ValueError('Invalid Ladanon material link.')
    return urlunsplit(('https','ladanon.com','/formulas/material/'+quote(slug,safe='-._~'),'',''))


def personal_claims(db,cases):
    if not cases or not db.query("SELECT 1 FROM sqlite_master WHERE name='material_ladanon_usage'"):return {}
    marks=','.join('?' for _ in cases);result={}
    for row in db.query(f'SELECT cas,evidence_json FROM material_ladanon_usage WHERE cas IN ({marks})',tuple(cases)):
        try:result.setdefault(row['cas'],[]).append(json.loads(row['evidence_json']))
        except (ValueError,TypeError):pass
    return result


def merge_claims(base,personal):
    def captured_at(c):
        try:
            value=datetime.fromisoformat(str(c.get('captured_at','')).replace('Z','+00:00'))
            return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError,TypeError):return 0
    result=list(base)
    for claim in personal:
        key=(claim.get('source'),claim.get('application_scope'))
        same=lambda c:c.get('capture_dataset')==DATASET and (c.get('source'),c.get('application_scope'))==key
        if any(same(c) and captured_at(c)>captured_at(claim) for c in result):continue
        result=[c for c in result if not same(c)]+[claim]
    return result


def detailed(c):
    values=[c.get(k) for k in ('minimum_pct','maximum_pct','average_pct')]
    return c.get('capture_dataset')==DATASET and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and 0<=v<=100 for v in values) and values[0]<=values[2]<=values[1]


class LadanonIndex:
    def __init__(self,db):
        self.claims={};self.links={}
        if db.query("SELECT 1 FROM sqlite_master WHERE name='cas_usage_summary'"):
            for row in db.query('SELECT cas,evidence_json FROM cas_usage_summary'):
                try:self.claims[row['cas']]=json.loads(row['evidence_json'])
                except (ValueError,TypeError):continue
        if db.query("SELECT 1 FROM sqlite_master WHERE name='material_ladanon_usage'"):
            personal={}
            for row in db.query('SELECT cas,evidence_json FROM material_ladanon_usage'):
                try:personal.setdefault(row['cas'],[]).append(json.loads(row['evidence_json']))
                except (TypeError,ValueError):continue
            for cas,claims in personal.items():self.claims[cas]=merge_claims(self.claims.get(cas,[]),claims)
        self.local=local_claims(db)
        for cas,claims in self.claims.items():
            for c in claims:self.add_link(cas,c.get('source',''),c.get('product',''))
        if db.query("SELECT 1 FROM sqlite_master WHERE name='catalogue_ladanon_materials'"):
            for row in db.query('SELECT material_id,name,cas_json FROM catalogue_ladanon_materials'):
                try:cases=json.loads(row['cas_json'])
                except (TypeError,ValueError):continue
                for cas in cases:self.add_link(cas,'https://ladanon.com/formulas/material/'+quote(row['material_id'],safe=''),row['name'])

    def add_link(self,cas,url,name):
        try:url=material_url(url)
        except ValueError:return
        self.links.setdefault(cas,{})[url]=name or unquote(url.rsplit('/',1)[-1]).replace('_',' ')

    def status(self,value,name='',material_id=None):
        cases=cas_numbers(value);claims=[c for cas in cases for c in self.claims.get(cas,[])]
        if not cases:claims+=self.local.get(material_id,[])
        done=[c for c in claims if detailed(c)]
        links={url:label for cas in cases for url,label in self.links.get(cas,{}).items()}
        for c in claims:
            if detailed(c):links[c['source']]=c.get('product','')
        key=''.join(normalize_alias(name).split())
        options=sorted(links.items(),key=lambda item:(''.join(normalize_alias(item[1]).split())!=key,item[1].casefold(),item[0]))
        return dict(state='complete' if done else 'known' if options else 'unknown',claims=done,links=options)


def local_claims(db,ids=None):
    if not db.query("SELECT 1 FROM sqlite_master WHERE name='material_ladanon_usage_local'"):return {}
    result={}
    for row in db.query('SELECT material_id,evidence_json FROM material_ladanon_usage_local'):
        if ids is not None and row['material_id'] not in ids:continue
        try:result.setdefault(row['material_id'],[]).append(json.loads(row['evidence_json']))
        except (TypeError,ValueError):pass
    return result


def install_record(path,record,cases,reference=False,material_id=None):
    """Append one source population; never touch stock, identifiers, or usage overrides."""
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        conn.execute('PRAGMA busy_timeout=5000');conn.execute('PRAGMA foreign_keys=ON')
        with conn:
            conn.execute(TABLE)
            conn.execute('CREATE TABLE IF NOT EXISTS cas_usage_summary(cas TEXT PRIMARY KEY,evidence_json TEXT NOT NULL)')
            if not cases:
                if material_id is None:raise ValueError('A stock material is required when CAS is blank.')
                conn.execute('''CREATE TABLE IF NOT EXISTS material_ladanon_usage_local(
                    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
                    url TEXT NOT NULL,scope TEXT NOT NULL,evidence_json TEXT NOT NULL,PRIMARY KEY(material_id,url,scope))''')
                e=dict(record['evidence'],cas_numbers=[],source_cas_numbers=record['source_cas'],identity_specificity='manual material reference',ingest_mode='app temporary capture')
                e.pop('archive_file',None)
                conn.execute('INSERT OR REPLACE INTO material_ladanon_usage_local VALUES(?,?,?,?)',(material_id,record['url'],record['scope'],json.dumps(e,ensure_ascii=False)))
            for cas in cases:
                e=dict(record['evidence'],cas_numbers=[cas],target_cas=cas,source_cas_numbers=record['source_cas'],
                       identity_specificity='manual material reference' if reference else 'direct CAS',ingest_mode='app temporary capture')
                e.pop('archive_file',None)
                raw=json.dumps(e,ensure_ascii=False)
                conn.execute('INSERT OR REPLACE INTO material_ladanon_usage VALUES(?,?,?,?)',(cas,record['url'],record['scope'],raw))
                old=conn.execute('SELECT evidence_json FROM cas_usage_summary WHERE cas=?',(cas,)).fetchone()
                claims=json.loads(old[0]) if old else []
                claims=merge_claims(claims,[e])
                conn.execute('INSERT OR REPLACE INTO cas_usage_summary VALUES(?,?)',(cas,json.dumps(claims,ensure_ascii=False)))
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='cas_use_guidance'").fetchone():
                    old=conn.execute('SELECT evidence_json FROM cas_use_guidance WHERE cas=?',(cas,)).fetchone()
                    guide=merge_claims(json.loads(old[0]) if old else [],[dict(e,priority=2)])
                    conn.execute('INSERT OR REPLACE INTO cas_use_guidance VALUES(?,?,?)',(cas,'source collected',json.dumps(guide,ensure_ascii=False)))
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_meta'").fetchone():
                digest=hashlib.sha256(json.dumps(record['evidence'],sort_keys=True).encode()).hexdigest()[:12]
                conn.execute("UPDATE catalogue_meta SET value=value||? WHERE key='version'",('-app-ladanon-'+digest,))
