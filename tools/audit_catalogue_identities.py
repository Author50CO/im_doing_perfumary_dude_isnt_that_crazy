"""Audit catalogue identities and component roles, using existing local evidence."""
import collections,hashlib,html,json,re,sqlite3,sys,unicodedata
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers

def valid(value):
    return cas_numbers(re.sub(r'\s*-\s*','-',str(value)))

def key(name):
    name=unicodedata.normalize('NFKD',name).casefold()
    name=re.sub(r'\((?:natural|synthetic|iff|firmenich|givaudan|symrise|bedoukian|takasago|redistilled)\)','',name)
    name=re.sub(r'\b(?:fcc|nat)\b','',name)
    return ' '.join(re.sub('[^a-z0-9]+',' ',name).split())

verified=[('methyl nonyl ketone','112-12-9','https://shop.perfumersapprentice.com/msds/9662.pdf'),('jasmopyrane forte','18871-14-2','https://shop.perfumersapprentice.com/p-9350-jasmopyrane-forte-givaudan.aspx'),('labienoxime','81783-01-9','https://www.givaudan.com/fragrance-beauty/fragrance-ingredients-business/fragrance-molecules/labienoxime-10ipm-tec')]
path=ROOT/'data/ingredient_catalogue.sqlite'
with sqlite3.connect(path) as db:
    with sqlite3.connect(ROOT/'tmp/catalogue_before_identity_audit.sqlite') as backup:db.backup(backup)
    counts=collections.Counter()
    rows=db.execute('SELECT id,name,source,url,kind,metadata_json FROM catalogue_products').fetchall()
    # Drop only checksum-invalid identifiers, retaining their claims for review.
    for product,cas,role in db.execute("SELECT product_id,identifier,role FROM catalogue_identifiers WHERE scheme='CAS'").fetchall():
        if valid(cas)!=[cas]:
            db.execute("DELETE FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS' AND identifier=? AND role=?",(product,cas,role));counts['invalid identifiers removed']+=1
    for product,name,source,url,kind,raw in rows:
        meta=json.loads(raw)
        links={r[0] for r in db.execute("SELECT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS'",(product,))}
        claim=str(meta.get('listed_cas_raw',''))
        if source.startswith('IFRA') and re.search('not applicable',claim,re.I):
            kind='regulatory_group'
        percent=re.search(r'(\d+(?:\.\d+)?)\s*%',name)
        if percent and 0<float(percent[1])<=100 and (kind=='dilution' or re.search(r'%\s*(?:in|/|DPG|TEC|IPM|BB|alc)|\b(?:solution|tincture)\b',name,re.I)):
            kind='dilution';meta['supplied_dilution_pct']=float(percent[1])
        elif re.search(r'\bmixture\b',claim,re.I) and kind not in ('natural','dilution'):
            kind='blend'
        # Source-documented exceptions, not guessed corrections to CAS check digits.
        for label,cas,evidence in verified:
            if not key(name).startswith(label):continue
            if not links or cas in links:
                role='active ingredient' if kind=='dilution' else 'identity'
                if cas not in links:
                    db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,?)",(product,cas,role));counts['verified links added']+=1;links.add(cas)
                meta['cas_mapping_evidence']=dict(method='verified supplier/manufacturer document',cas=cas,sources=[evidence])
                if kind=='dilution':meta['active_ingredient_identity']=dict(name=label,cas=cas,source=evidence)
        if source=="Perfumer's Apprentice" and key(name)=='grapefruit mercaptan':
            kind='dilution';meta['concentration_range_pct']=[1,2];meta['supplied_solvent_label']='d-Limonene';meta['composition_source']='https://shop.perfumersapprentice.com/p-9660-grapefruit-mercaptan.aspx'
        if not links and kind not in ('blend','regulatory_group'):
            candidates=valid(claim)
            # The CAS field itself may be line-wrapped or labelled with #.
            cache=ROOT/'tmp/catalogue/details'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
            if cache.exists():
                page=json.loads(cache.read_bytes())
                if page.get('status')==200:
                    body=re.sub(r'<(script|style)\b[^>]*>.*?</\1>',' ',page.get('html',''),flags=re.I|re.S)
                    text=re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',body)))
                    match=re.search(r'\bCAS\s*(?:Number|No\.?|#)?\s*:?\s*((?:\d[\d\s-]*\d)(?:\s*[,;/]\s*\d[\d\s-]*\d)*)',text,re.I)
                    if match:candidates=valid(match[1]) or candidates
            if len(candidates)==1:
                cas=candidates[0];db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,'listed')",(product,cas));links.add(cas)
                meta['cas_mapping_evidence']=dict(method='labelled supplier CAS field',source=url,cas=cas);counts['supplier field links added']+=1
        if kind!=db.execute('SELECT kind FROM catalogue_products WHERE id=?',(product,)).fetchone()[0]:counts['record types corrected']+=1
        db.execute('UPDATE catalogue_products SET kind=?,metadata_json=? WHERE id=?',(kind,json.dumps(meta,ensure_ascii=False),product))
    # Match cleaned names and explicit dilution active names only when evidence agrees.
    lookup=collections.defaultdict(set);origins=collections.defaultdict(set)
    for product,name,url,kind in db.execute('SELECT id,name,url,kind FROM catalogue_products'):
        if kind not in ('chemical','natural'):continue
        cases={r[0] for r in db.execute("SELECT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS'",(product,))}
        if len(cases)!=1:continue
        labels=[name]+[r[0] for r in db.execute('SELECT alias FROM catalogue_aliases WHERE product_id=?',(product,))]
        for label in labels:lookup[key(label)].update(cases);origins[key(label)].add(url)
    for product,name,kind,raw in db.execute('SELECT id,name,kind,metadata_json FROM catalogue_products').fetchall():
        if kind in ('blend','regulatory_group'):continue
        if db.execute("SELECT 1 FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS'",(product,)).fetchone():continue
        label=name
        if kind=='dilution':label=re.split(r'\s*@?\s*\(?\d+(?:\.\d+)?\s*%',label,1)[0]
        cases=lookup.get(key(label),set())
        if len(cases)!=1:continue
        cas=next(iter(cases));meta=json.loads(raw);role='active ingredient' if kind=='dilution' else 'identity'
        db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,?)",(product,cas,role))
        meta['cas_mapping_evidence']=dict(method='unique cleaned-name identity',cas=cas,sources=sorted(origins[key(label)]))
        if kind=='dilution':meta['active_ingredient_identity']=dict(name=label,cas=cas,sources=sorted(origins[key(label)]))
        db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),product));counts['unique identity links added']+=1
    db.execute('''CREATE TABLE IF NOT EXISTS catalogue_identity_review(product_id TEXT PRIMARY KEY,status TEXT NOT NULL,reason TEXT NOT NULL)''')
    statuses=collections.Counter()
    for product,kind,raw in db.execute('SELECT id,kind,metadata_json FROM catalogue_products').fetchall():
        meta=json.loads(raw);links={r[0] for r in db.execute("SELECT identifier FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS'",(product,))}
        active=meta.get('active_ingredient_identity',{}).get('cas')
        for component in meta.get('declared_components',[]):
            cas=component.get('cas');role='active ingredient' if cas==active else 'solvent'
            if not cas or cas not in links:continue
            db.execute("DELETE FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS' AND identifier=?",(product,cas))
            db.execute("INSERT INTO catalogue_identifiers VALUES(?,'CAS',?,?)",(product,cas,role));counts['component roles audited']+=1
        if kind=='regulatory_group':status,reason='not applicable','Regulatory group without a single CAS identity'
        elif not links and kind=='blend':status,reason='mixture','Composition or product CAS not disclosed in collected evidence'
        elif not links:
            claim=str(meta.get('listed_cas_raw',''))
            if claim and re.search(r'\d',claim):status,reason='needs evidence','Invalid CAS claim or supplier product code; source verification required'
            else:status,reason='needs evidence','No unambiguous identity found in collected supplier fields or reference aliases'
        elif meta.get('cas_mapping_evidence',{}).get('method','').startswith(('unique','unambiguous')):status,reason='inferred identity','Unique name/alias match; evidence retained for verification'
        elif kind=='dilution' and len(links)>1 and not active:status,reason='component review','Multiple CAS entries; active versus solvent roles need verification'
        else:status,reason='linked','CAS identifiers checksum-valid; original source evidence retained'
        db.execute('INSERT OR REPLACE INTO catalogue_identity_review VALUES(?,?,?)',(product,status,reason));statuses[status]+=1
    db.execute("UPDATE catalogue_meta SET value=value||'-identityaudit1' WHERE key='version' AND value NOT LIKE '%-identityaudit1'")
    assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    report=dict(changes=dict(counts),status=dict(statuses),products=len(rows),unique_cas=db.execute("SELECT count(distinct identifier) FROM catalogue_identifiers WHERE scheme='CAS'").fetchone()[0])
    (ROOT/'tmp/identity_audit_report.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    print(report,flush=True)
