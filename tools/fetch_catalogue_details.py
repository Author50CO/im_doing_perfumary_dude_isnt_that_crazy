import requests,concurrent.futures,json
from pathlib import Path
urls={
'giv_js':'https://www.givaudan.com/modules/custom/givaudan_coveo/modules/givaudan_coveo_searches/js/coveo.js',
'frater_sample':'https://fraterworks.com/products/hedione',
'pw_sample':'https://www.perfumersworld.com/view.php?pro_id=4EW07503',
'syn_sample':'https://synarome.com/compendium/tetrahydro-ionol/',
'firm_studio':'https://studio.dsm-firmenich.com/ingredients/Ingredient-Catalog',
'ifra_csv':'https://ifrafragrance.org/transparency-list?data=1',
}
def fetch(item):
 k,u=item
 try:
  r=requests.get(u,timeout=25);Path('tmp/catalogue/'+k+'.html').write_bytes(r.content)
  return k,r.status_code,len(r.content),r.url
 except Exception as e:return k,str(e)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
 for result in ex.map(fetch,urls.items()):print(result,flush=True)
p=Path('tmp/catalogue/seeds.json');v=json.loads(p.read_text());v.update(urls);p.write_text(json.dumps(v))
