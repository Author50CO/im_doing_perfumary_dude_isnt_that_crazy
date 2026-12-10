"""Collect public catalogue product pages, resumably, with per-host throttling."""
import concurrent.futures, hashlib,json,re,time,threading
from pathlib import Path
from urllib.parse import urljoin,urlparse
import requests
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/'tmp/catalogue'; DETAILS=CACHE/'details';DETAILS.mkdir(parents=True,exist_ok=True)
locks={};last={};guard=threading.Lock();blocked_hosts=set()
def fetch(url):
    dest=DETAILS/(hashlib.sha256(url.encode()).hexdigest()+'.json')
    if dest.exists():return json.loads(dest.read_text(encoding='utf-8'))
    host=urlparse(url).hostname
    if host in blocked_hosts:return {'url':url,'status':0,'html':'','error':'Host paused after refusing a request'}
    with guard:lock=locks.setdefault(host,threading.Lock())
    with lock:
        time.sleep(max(0,0.4-(time.monotonic()-last.get(host,0))))
        last[host]=time.monotonic()
    try:
        r=requests.get(url,timeout=20)
        if r.status_code in {403,429}:blocked_hosts.add(host)
        item={'url':url,'status':r.status_code,'html':r.text if r.status_code==200 else '', 'error':'' if r.status_code==200 else f'HTTP {r.status_code}'}
        if re.search(r'captchaPage|cf-chl-|<title>\s*Just a moment',item['html'],re.I):
            blocked_hosts.add(host)
            item['error']='Challenge page, not product data'
    except requests.RequestException as e:item={'url':url,'status':0,'html':'','error':str(e)}
    dest.write_text(json.dumps(item,ensure_ascii=False),encoding='utf-8')
    return item

def main():
    jobs=[]
    for p in sorted(CACHE.glob('fraterworks*.html')):
        for product in json.loads(p.read_bytes())['products']:
            jobs.append(('Fraterworks','https://fraterworks.com/products/'+product['handle']))
    soup=BeautifulSoup((CACHE/'pw_ingredients.html').read_bytes(),'html.parser')
    jobs.extend(('PerfumersWorld',urljoin('https://www.perfumersworld.com/',a['href'])) for a in soup.select('a[href]') if 'view.php?pro_id=' in a['href'])
    syn_urls=set()
    for page in range(1,30):
        url='https://synarome.com/compendium/'+(f'page/{page}/' if page>1 else '')
        item=fetch(url)
        if item['status']!=200:break
        soup=BeautifulSoup(item['html'],'html.parser')
        found={a['href'] for a in soup.select('a[href]') if re.search(r'/compendium/[^/]+/$',a['href']) and '/page/' not in a['href']}
        if not found-syn_urls:break
        syn_urls.update(found)
        if not any(a.get_text(strip=True)=='Next' for a in soup.select('a[href]')):break
    jobs.extend(('Synarome',u) for u in syn_urls)
    jobs=list(dict.fromkeys(jobs))
    if '--skip-fraterworks' in __import__('sys').argv:jobs=[j for j in jobs if j[0]!='Fraterworks']
    print('Product pages scheduled:',len(jobs),flush=True)
    (CACHE/'detail_jobs.json').write_text(json.dumps(jobs),encoding='utf-8')
    counts={};fail=0
    def run(job):return job[0],fetch(job[1])
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for i,(source,item) in enumerate(pool.map(run,jobs),1):
            counts[source]=counts.get(source,0)+1
            if item['status']!=200:fail+=1
            if i%100==0:print(i,counts,'failed',fail,flush=True)
    print('Finished',counts,'failed',fail,flush=True)
if __name__=='__main__':main()
