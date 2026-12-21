"""Search outstanding archived identities at PubChem with caching and modest pacing."""
import collections
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from perfume_studio.services.ingredient_catalogue import cas_numbers
from tools.resolve_ladanon_identities import norm


def main():
    cache = ROOT / 'tmp/catalogue/pubchem_identity_search'
    cache.mkdir(parents=True, exist_ok=True)
    counts = collections.Counter()
    with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
        rows = db.execute("SELECT material_id,name,identity_evidence_json FROM catalogue_ladanon_materials WHERE identity_status='identity needs evidence' ORDER BY name").fetchall()
    for index, (mid, name, raw) in enumerate(rows, 1):
        url = 'https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/' + quote(name, safe='') + '/synonyms/JSON'
        target = cache / (hashlib.sha256(url.encode()).hexdigest() + '.json')
        if target.exists():
            response = json.loads(target.read_bytes())
        else:
            response = {'status':0}
        if response['status'] == 0:
            time.sleep(0.5)
            try:
                # curl uses the Windows trust store on this workstation.
                result = subprocess.run(['curl.exe','-L','--silent','--show-error','--max-time','20',
                    '--write-out','\n%{http_code}',url],capture_output=True,timeout=25)
                content, code = result.stdout.rsplit(b'\n',1)
                response = dict(url=url,status=int(code))
                if response['status'] == 200:
                    response['data'] = json.loads(content)
            except HTTPError as error:
                response = dict(url=url,status=error.code)
            except (URLError, TimeoutError, OSError, ValueError) as error:
                response = dict(url=url,status=0,error=type(error).__name__)
            target.write_text(json.dumps(response, ensure_ascii=False), encoding='utf8')
        evidence = json.loads(raw)
        evidence['pubchem_name_search'] = dict(source=url, status=response['status'],cache=str(target.relative_to(ROOT)))
        status = 'identity needs evidence'
        cases = []
        if response['status'] == 200:
            entries = response.get('data', {}).get('InformationList', {}).get('Information', [])
            exact = [x for x in entries if any(norm(s) == norm(name) for s in x.get('Synonym', []))]
            if len(exact) == 1:
                entry = exact[0]
                cases = sorted({cas for label in entry.get('Synonym', [])
                                if label.strip() in cas_numbers(label) for cas in cas_numbers(label)})
                evidence['pubchem_name_search']['cid'] = entry['CID']
                evidence['pubchem_name_search']['cas_claims'] = cases
                if len(cases) == 1:
                    status = 'PubChem exact-name CAS'
                elif cases:
                    status = 'PubChem exact structure; multiple CAS claims retained'
                else:
                    status = 'structure identified; CAS absent from checked source'
            else:
                evidence['pubchem_name_search']['result'] = 'No unique exact synonym match; not assigned'
        counts[status] += 1
        with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
            db.execute('UPDATE catalogue_ladanon_materials SET identity_status=?,cas_json=?,identity_evidence_json=? WHERE material_id=?',
                       (status,json.dumps(cases),json.dumps(evidence,ensure_ascii=False),mid))
        if index % 10 == 0:
            print(f'Checked {index}/{len(rows)}: {dict(counts)}', flush=True)
        if response['status'] in (403,429,503):
            print('Service access/rate limit encountered; stopped without bypassing it.', flush=True)
            break
    print(json.dumps(counts, indent=2), flush=True)


if __name__ == '__main__':
    main()
