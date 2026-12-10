import requests,concurrent.futures,json
from pathlib import Path
urls={
'givaudan_library':'https://www.givaudan.com/fragrance-beauty/fragrance-ingredients-business/library-molecules',
'synarome_compendium':'https://synarome.com/compendium/',
'firmenich_synthetics':'https://www.dsm-firmenich.com/en/businesses/perfumery-beauty/ingredients/synthetics.html',
'pw_ingredients':'https://www.perfumersworld.com/aroma-ingredients.php',
'fraterworks2':'https://fraterworks.com/products.json?limit=250&page=2',
'fraterworks3':'https://fraterworks.com/products.json?limit=250&page=3',
'fraterworks4':'https://fraterworks.com/products.json?limit=250&page=4',
'pa_all':'https://shop.perfumersapprentice.com/c-244-all-fragrance-ingredients.aspx?pagesize=1000',
}
def fetch(item):
 k,u=item
 try:
  r=requests.get(u,timeout=30);Path('tmp/catalogue/'+k+'.html').write_bytes(r.content)
  return k,r.status_code,len(r.content),r.url
 except Exception as e:return k,str(e)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
 for result in ex.map(fetch,urls.items()):print(result,flush=True)
p=Path('tmp/catalogue/seeds.json');v=json.loads(p.read_text());v.update(urls);p.write_text(json.dumps(v))
