"""Collect missing public use-level pages with per-host pacing and bounded retries."""
import concurrent.futures,hashlib,json,re,sqlite3,threading,time,subprocess
from pathlib import Path
from urllib.parse import urlparse
import requests
from collections import defaultdict
from itertools import zip_longest
ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/'tmp/catalogue/details'
locks={};last={};paused=set();guard=threading.Lock()

def collect(url):
 path=CACHE/(hashlib.sha256(url.encode()).hexdigest()+'.json')
 if path.exists():
  old=json.loads(path.read_bytes())
  if old.get('status')==200 and old.get('html'):return 'cached'
 host=urlparse(url).netloc
 with guard:lock=locks.setdefault(host,threading.Lock())
 with lock:
  if host in paused:return 'paused'
  for attempt in range(3):
   time.sleep(max(0,2-(time.monotonic()-last.get(host,0))))
   last[host]=time.monotonic()
   try:
    result=subprocess.run(['curl.exe','-L','--max-time','20','-s','-w','\n%{http_code}',url],capture_output=True)
    if result.returncode:
     paused.add(host)
     return 'network unavailable'
    output=result.stdout.decode('utf8',errors='replace')
    body,code=output.rsplit('\n',1)
    status=int(code)
    if status==429:
     delay=min(60,max(10,int('20') if '20'.isdigit() else 20))
     time.sleep(delay)
     continue
    body=body if status==200 else ''
    if status==403 or re.search(r'cf-chl-|captchaPage',body):paused.add(host)
    path.write_text(json.dumps(dict(url=url,status=status,html=body,error='' if status==200 else str(status))),encoding='utf8')
    return str(status)
   except requests.RequestException:
    if attempt==2:return 'network failure'
  paused.add(host)
  return 'rate limited'

def main():
 with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as db:
  jobs=[r[0] for r in db.execute("select distinct url from catalogue_products where source in ('Fraterworks','PerfumersWorld',\"Perfumer's Apprentice\",'Givaudan','Symrise','Synarome','dsm-firmenich') and url like 'https://%'")]
 groups=defaultdict(list)
 for url in jobs:groups[urlparse(url).netloc].append(url)
 jobs=[url for batch in zip_longest(*groups.values()) for url in batch if url]
 counts={}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
  for index,status in enumerate(pool.map(collect,jobs),1):
   counts[status]=counts.get(status,0)+1
   if index%100==0:print(index,len(jobs),counts,flush=True)
 print('Finished',counts,flush=True)
if __name__=='__main__':main()
