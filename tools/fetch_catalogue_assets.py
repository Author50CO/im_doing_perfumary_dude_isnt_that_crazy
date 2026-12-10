import requests,concurrent.futures,json
from pathlib import Path
urls={
'giv_info':'https://www.givaudan.com/coveo-info?search=eindex',
'firm_global':'https://studio.dsm-firmenich.com/modules/custom/wide_angular_plp/js/global.js',
'firm_main':'https://studio.dsm-firmenich.com/modules/custom/wide_angular_plp/js/app/main.js',
'fraterworks5':'https://fraterworks.com/products.json?limit=250&page=5',
'fraterworks6':'https://fraterworks.com/products.json?limit=250&page=6',
'fraterworks7':'https://fraterworks.com/products.json?limit=250&page=7',
}
def fetch(item):
 k,u=item
 try:
  r=requests.get(u,timeout=25);Path('tmp/catalogue/'+k+'.html').write_bytes(r.content)
  return k,r.status_code,len(r.content)
 except Exception as e:return k,str(e)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
 for result in ex.map(fetch,urls.items()):print(result,flush=True)
