"""Import verified public IFF page extracts with their original field meanings."""
import collections
import hashlib
import json
import re
import sqlite3
import sys
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers,normalize_alias
from perfume_studio.services.note_suggestions import suggestion


def field(text,label):
    start=re.search(r'^'+re.escape(label)+r':\s*\n',text,re.M|re.I)
    if not start:return ''
    tail=text[start.end():]
    stop=re.search(r'\n(?:[A-Z][A-Za-z /&()_-]+:\s*\n|## |Product\s*\|)',tail)
    return tail[:stop.start()].strip() if stop else tail.strip()


def parse(document):
    text=document['text']
    heading=re.search(r'^#\s+(.+)',text,re.M)
    if not heading:return None
    name=re.sub('[\u00ae\u2122\x99]','',heading[1]).strip()
    cas_raw=field(text,'CAS Number')
    if not cas_raw:return None
    impact={part:rating.title() for part,rating in re.findall(r'\b(Top|Heart|Base)\s+(High|Medium|Low)\b',field(text,'Note Impact'),re.I)}
    use=field(text,'Typical Use Level')
    claim=None
    if use:
        claim=dict(basis='unspecified',kind='manufacturer typical-use recommendation',raw=use,
                   source=document['url'],provider='IFF',product=name,
                   limitation='Compendium labels Typical Use Level but does not explicitly establish a concentrate or finished-product denominator.')
        trace=re.search(r'traces?\s+to\s*(\d+(?:\.\d+)?)\s*%',use,re.I)
        upper=re.search(r'up to\s*(\d+(?:\.\d+)?)\s*%',use,re.I)
        bounds=re.search(r'(\d+(?:\.\d+)?)\s*%?\s*(?:-|\u2013|to)\s*(\d+(?:\.\d+)?)\s*%',use,re.I)
        if trace:claim.update(minimum_raw='trace',maximum_pct=float(trace[1]))
        elif upper:claim['maximum_pct']=float(upper[1])
        elif bounds:claim.update(minimum_pct=float(bounds[1]),maximum_pct=float(bounds[2]))
        elif re.fullmatch(r'\d+(?:\.\d+)?\s*%',use):claim['typical_pct']=float(use.rstrip('% '))
        if any(not 0<=v<=100 for k,v in claim.items() if k.endswith('_pct')):return None
    return dict(name=name,cas=cas_numbers(cas_raw),mixture='mixture' in cas_raw.lower(),
        cas_raw=cas_raw,description=field(text,'Olfactive Description'),impact=impact,
        substantivity=field(text,'Substantivity'),usage=claim,
        physical={label:field(text,label) for label in ('Molecular Weight','Vapor Pressure','Log P','Chemical Formula') if field(text,label)})


def main():
    documents=json.loads((ROOT/'tmp/iff_verified_web_pages.json').read_text(encoding='utf8'))
    counts=collections.Counter();stamp=datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT/'tmp/catalogue_before_iff_verified.sqlite') as backup:db.backup(backup)
        db.execute('INSERT OR REPLACE INTO catalogue_sources VALUES(?,?,?,?,?)',('IFF','https://www.iff.com/scent/ingredients-compendium/','Verified public manufacturer pages',stamp,'Original note-impact vectors retained; typical-use denominator not assumed.'))
        for document in documents:
            result=parse(document)
            if not result:counts['pages needing review']+=1;continue
            url=document['url'];pid='iff:'+hashlib.sha256(url.encode()).hexdigest()
            meta=dict(manufacturer_cas_numbers=result['cas'],listed_cas_raw=result['cas_raw'],
                preferred_identity_source=url,
                cas_mapping_evidence=dict(method='original manufacturer page',cas=result['cas'],source=url),
                manufacturer_note_impact=dict(ratings=result['impact'],source=url),
                manufacturer_physical_properties=dict(values=result['physical'],source=url),
                manufacturer_typical_use=result['usage'])
            if result['description']:
                meta['odor_profile_evidence']=[dict(field='Manufacturer olfactive description',value=result['description'],source=url,provider='IFF')]
                counts['manufacturer descriptions']+=1
            if result['substantivity']:
                meta['Tenacity on blotter']=result['substantivity']
                meta['manufacturer_tenacity_evidence']=dict(value=result['substantivity'],source=url)
                counts['manufacturer substantivity records']+=1
            if result['usage']:
                meta['use_level_evidence']=[result['usage']]
                counts['manufacturer use recommendations']+=1
            # A multi-stage impact vector is not an exclusive top/mid/base label.
            meta['note_suggestion']=suggestion(result['name'],meta,url)
            if result['impact']:counts['manufacturer note-impact profiles']+=1
            kind='blend' if result['mixture'] else 'chemical'
            db.execute('INSERT OR REPLACE INTO catalogue_products VALUES(?,?,?,?,?,?,?,?,?,?)',
                (pid,'IFF',url,result['name'],'IFF',kind,None,json.dumps(meta,ensure_ascii=False),hashlib.sha256(document['text'].encode()).hexdigest(),stamp))
            db.execute('DELETE FROM catalogue_identifiers WHERE product_id=?',(pid,))
            for cas in result['cas']:db.execute("INSERT INTO catalogue_identifiers VALUES(?,'CAS',?,'manufacturer listed')",(pid,cas))
            db.execute('INSERT OR REPLACE INTO catalogue_aliases VALUES(?,?,?,?)',(pid,result['name'],normalize_alias(result['name']),'manufacturer product name'))
            counts['manufacturer products imported']+=1
        db.execute("UPDATE catalogue_meta SET value=value||'-iff-verified-v1' WHERE key='version' AND value NOT LIKE '%-iff-verified-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    (ROOT/'output/iff_verified_import_report.json').write_text(json.dumps(counts,indent=2),encoding='utf8')
    print(json.dumps(counts,indent=2))


if __name__=='__main__':main()
