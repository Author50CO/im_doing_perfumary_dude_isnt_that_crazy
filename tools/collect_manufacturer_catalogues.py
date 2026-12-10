import requests,json
from pathlib import Path
config=json.loads(Path('tmp/catalogue/firm_config.json').read_text(encoding='utf-8'))['appOptions']['algolia']['productsIndex']
host=config['applicationID'].lower()+'-dsn.algolia.net'
headers={'X-Algolia-Application-Id':config['applicationID'],'X-Algolia-API-Key':config['apiKey']}
for page in range(10):
 r=requests.post(f'https://{host}/1/indexes/{config["index"]}/query',headers=headers,json={'query':'','filters':'type:ingredient_perfume','hitsPerPage':1000,'page':page},timeout=30)
 Path(f'tmp/catalogue/firm_results{page}.json').write_text(r.text,encoding='utf-8');print('Firmenich',page,r.status_code,flush=True)
 if r.status_code!=200 or page+1>=r.json().get('nbPages',1):break
from collect_catalogue_pages import fetch
import concurrent.futures
products=json.loads(Path('tmp/catalogue/giv_results.json').read_text(encoding='utf-8')).get('results',[])
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
 for i,item in enumerate(ex.map(fetch,[p['clickUri'] for p in products]),1):
  if i%50==0:print('Givaudan product pages',i,flush=True)
print('Givaudan finished',len(products),flush=True)
