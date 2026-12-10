import requests, concurrent.futures, hashlib,json
from pathlib import Path
Path('tmp/catalogue').mkdir(parents=True,exist_ok=True)
urls={
'ifra':'https://ifrafragrance.org/transparency-list',
'givaudan':'https://www.givaudan.com/fragrance-beauty/ingredients',
'iff':'https://www.iff.com/scent/ingredients-compendium/',
'symrise':'https://www.symrise.com/scent-and-care/aroma-molecules/perfumery-ingredients/',
'synarome':'https://synarome.com/ingredients/',
'firmenich':'https://www.firmenich.com/ingredients',
'fraterworks':'https://fraterworks.com/products.json?limit=250&page=1',
'pa':'https://shop.perfumersapprentice.com/c-88-aroma-and-flavor-molecules.aspx',
'pw':'https://www.perfumersworld.com/sitemap.php',
'tgsc':'https://www.thegoodscentscompany.com/allprod.html',
}
def fetch(item):
 k,u=item
 try:
  r=requests.get(u,timeout=25);Path('tmp/catalogue/'+k+'.html').write_bytes(r.content)
  return k,r.status_code,len(r.content),r.url
 except Exception as e:return k,str(e)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
 for result in ex.map(fetch,urls.items()):print(result,flush=True)
Path('tmp/catalogue/seeds.json').write_text(json.dumps(urls))
