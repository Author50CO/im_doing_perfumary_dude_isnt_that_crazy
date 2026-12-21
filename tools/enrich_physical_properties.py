"""Refresh physical property evidence for catalogue records linked to PubChem."""
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'data'/'ingredient_catalogue.sqlite'

def fetch(entry):
    product,cid=entry
    url=f'https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/data/compound/{int(cid)}/JSON?heading=Experimental+Properties'
    try:
        with urlopen(url,timeout=15) as response:
            record=json.load(response)['Record']
    except HTTPError as error:
        return product,{},str(error.code)
    except OSError as error:
        return product,{},str(error)
    wanted={'Density','Vapor Pressure','Evaporation Rate'}
    stack=list(record.get('Section',[]))
    evidence={}
    while stack:
        section=stack.pop()
        stack.extend(section.get('Section',[]))
        key=section.get('TOCHeading')
        if key in wanted:
            for item in section.get('Information',[]):
                for value in item.get('Value',{}).get('StringWithMarkup',[]):
                    raw=value.get('String','')
                    if any(c.isdigit() for c in raw):
                        evidence.setdefault(key,[]).append(dict(value=raw,reference=item.get('Reference',[]),url=url))
    return product,evidence,''

def main():
    with sqlite3.connect(DB) as db:
        records=db.execute("select product_id,identifier from catalogue_identifiers where scheme='PubChem CID'").fetchall()
        def spaced():
            for row in records:
                yield row
                time.sleep(0.32)
        totals={}
        failures=0
        with ThreadPoolExecutor(max_workers=3) as pool:
            for product,evidence,error in pool.map(fetch,spaced()):
                if error:failures+=1
                if not evidence:continue
                for key in evidence:totals[key]=totals.get(key,0)+1
                meta=json.loads(db.execute('select metadata_json from catalogue_products where id=?',(product,)).fetchone()[0])
                meta['pubchem_properties']=evidence
                db.execute('update catalogue_products set metadata_json=? where id=?',(json.dumps(meta,ensure_ascii=False),product))
        if totals:db.execute("update catalogue_meta set value=value||'-physical' where key='version' and value not like '%-physical'")
        print(len(records),'linked records;',totals,'failed requests:',failures)

if __name__=='__main__':main()
