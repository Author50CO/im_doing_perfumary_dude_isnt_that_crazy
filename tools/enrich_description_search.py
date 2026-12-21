"""Recover explicit, CAS-bound odour descriptions from collected public extracts."""
import collections
import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers,normalize_alias
from perfume_studio.services.note_suggestions import suggestion

PRIMARY=('fraterworks.com','perfumersworld.com','perfumersapprentice.com','iff.com',
    'givaudan.com','symrise.com','firmenich.com','synarome.com','robertet.com',
    'ventos.com','jcbuck.co.uk','madarcorporation.com','aac-europe.com',
    'tcichemicals.com','sigmaaldrich.com','merckmillipore.com','fishersci.com',
    'lobachemie.com','parchem.com','silverfernchemical.com','carlroth.com')
REJECT_DOMAINS=('scribd.com','thegoodscents.company','olfactal.com','perfumate.app')
EMPTY=re.compile(r'^(?:n/?a|none(?: reported)?|not (?:available|applicable|determined|specified)|no (?:data|information).*|unknown|characteristic(?: odou?r)?|mild|strong|weak|pleasant)[. ]*$',re.I)


def domain_score(url):
    domain=urlsplit(url).netloc.lower().removeprefix('www.')
    if any(domain==d or domain.endswith('.'+d) for d in REJECT_DOMAINS):return -1
    if any(domain==d or domain.endswith('.'+d) for d in PRIMARY):return 100
    if domain.endswith('.gov') or domain.endswith('.gov.uk') or domain.endswith('.europa.eu'):return 90
    if domain in ('thegoodscentscompany.com','perflavory.com'):return 85
    return 30


def candidate(document,cas):
    body=document['text'];url=document['url'];score=domain_score(url)
    if score<0:return None
    # Public PDF extracts may contain HTML tables instead of plain text.
    body=re.sub(r'</t[dh]>',' | ',body,flags=re.I)
    body=re.sub(r'</tr>','\n',body,flags=re.I)
    body=re.sub(r'<[^>]+>','',body)
    # A search extract may concatenate the next result. Never borrow its CAS.
    body=re.split(r'\n[^\n]+\(https?://[^\s)]+\)\n[^\n]*[\ue200-\uf8ff]',body,1)[0]
    header_cas=cas in document.get('title','') or cas in url
    labels=re.finditer(r'\bCAS(?:[ -]*(?:No\.?|N[°º]|Number|RN))?(?:\s*[:#|]\s*|\s*\n\s*)([^\n]{1,220})',body,re.I)
    primary_cas=any(cas in cas_numbers(match[1]) for match in list(labels)[:3])
    if not (header_cas or primary_cas):return None
    if len(cas_numbers(body))>5 and not header_cas:return None
    # Extract labelled properties, not a word such as "odor" from a food table,
    # an unrelated ingredient, or the dose used to smell a sample.
    patterns=[r'(?:^|\n|\|)\s*(?:\*\s*)?(?:Supplier[’\x27]s\s+)?(?:Odou?r(?:\s+(?:Description|Profile))?|Olfactive Description)\s*[:|]\s*',
              r'(?:^|\n)\s*Physical form/odou?r\s*[:|]?\s+',
              r'(?:^|\n)\s*Odou?r\s*\n\s*']
    for pattern in patterns:
        for match in re.finditer(pattern,body,re.I):
            tail=body[match.end():match.end()+700]
            value=re.split(r'\n|\s+\|\s*|\*\*|\b(?:Flavor|Taste|CAS(?: Number)?|Density|Boiling Point|Melting Point|Flash Point|Solubility|Appearance)\s*:',tail,1,flags=re.I)[0]
            value=re.sub('<[^>]+>',' ',value).strip(' |:;\t')
            value=value.split('...')[0].strip(' |:;\t')
            if not re.search(r'[A-Za-z]',value):continue
            if not 3<=len(value)<=500 or EMPTY.fullmatch(value):continue
            if re.search(r'(?:fragrance agents|FEMA|GRAS|threshold|regulation|safety|not for|MSDS|None reported)',value,re.I):continue
            return dict(value=value,source=url,provider=urlsplit(url).netloc,
                        field='Odor description',cas=cas,
                        evidence_method='CAS in source title/URL' if header_cas else 'CAS explicitly labelled in primary source text',
                        source_tier='manufacturer/supplier' if score==100 else 'reference',
                        confidence='High' if score>=85 else 'Medium',score=score+(10 if header_cas else 0),
                        source_title=document.get('title',''),
                        evidence_sha256=hashlib.sha256(body.encode()).hexdigest())
    return None


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--documents',default='tmp/description_gap_web_documents.json')
    parser.add_argument('--report-prefix',default='cas_description_search')
    args=parser.parse_args()
    documents=json.loads((ROOT/args.documents).read_text(encoding='utf8'))
    by_cas=collections.defaultdict(list);seen=set()
    for document in documents:
        for cas in document['cas_queries']:
            item=candidate(document,cas)
            if item and (cas,item['source'],item['value']) not in seen:
                by_cas[cas].append(item);seen.add((cas,item['source'],item['value']))
    exported=[];stamp=datetime.now(timezone.utc).isoformat();counts=collections.Counter()
    with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
        with sqlite3.connect(ROOT/'tmp'/('catalogue_before_'+args.report_prefix+'.sqlite')) as backup:db.backup(backup)
        for cas,items in by_cas.items():
            items.sort(key=lambda item:(-item['score'],-len(item['value'])))
            item=items[0];provider='Reference: '+urlsplit(item['source']).netloc.removeprefix('www.')
            prior=db.execute("SELECT p.name,p.kind FROM catalogue_products p JOIN catalogue_identifiers i ON p.id=i.product_id WHERE i.scheme='CAS' AND i.identifier=? AND p.kind IN ('chemical','natural') LIMIT 1",(cas,)).fetchone()
            if not prior:counts['identity needs review']+=1;continue
            name,kind=prior;pid='description:'+hashlib.sha256((cas+'|'+item['source']).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO catalogue_sources VALUES(?,?,?,?,?)',(provider,item['source'],'CAS-bound public source excerpt',stamp,'Original source URL and extraction provenance retained.'))
            evidence={key:value for key,value in item.items() if key!='score'}
            meta=dict(odor_profile_evidence=[evidence],description_search_alternatives=items[1:4],
                      cas_mapping_evidence=dict(method=item['evidence_method'],cas=cas,source=item['source']))
            meta['note_suggestion']=suggestion(name,dict(meta,**{'Odor Description':item['value']}),item['source'])
            db.execute('INSERT OR REPLACE INTO catalogue_products VALUES(?,?,?,?,?,?,?,?,?,?)',
                (pid,provider,item['source'],name,'',kind,None,json.dumps(meta,ensure_ascii=False),item['evidence_sha256'],stamp))
            db.execute("INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,'CAS',?,'reference linked')",(pid,cas))
            db.execute('INSERT OR REPLACE INTO catalogue_aliases VALUES(?,?,?,?)',(pid,name,normalize_alias(name),'reference product name'))
            db.execute("INSERT OR REPLACE INTO catalogue_identity_review VALUES(?,'linked',?)",(pid,'CAS-bound description from '+item['source']))
            counts['CAS descriptions imported']+=1
            counts['primary supplier descriptions' if item['source_tier']=='manufacturer/supplier' else 'reference descriptions']+=1
            exported.append({k:v for k,v in item.items() if k!='score'})
        db.execute("UPDATE catalogue_meta SET value=value||'-cas-description-search-v1' WHERE key='version' AND value NOT LIKE '%-cas-description-search-v1'")
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    if exported:
        with (ROOT/'output'/(args.report_prefix+'_evidence.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=tuple(exported[0]));writer.writeheader();writer.writerows(exported)
    (ROOT/'output'/(args.report_prefix+'_report.json')).write_text(json.dumps(counts,indent=2),encoding='utf8')
    print(json.dumps(counts,indent=2))


if __name__=='__main__':main()
