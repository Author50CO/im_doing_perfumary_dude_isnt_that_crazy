import requests,json,re
from pathlib import Path
from bs4 import BeautifulSoup
r=requests.post('https://www.givaudan.com/coveo-info',data={'search':'eindex'},timeout=25)
Path('tmp/catalogue/giv_config.json').write_text(r.text,encoding='utf-8');print('Givaudan configuration',r.status_code)
if r.status_code==200:
 data=r.json();print('fields',list(data))
 payload={'q':'','aq':'@langcode="en"','numberOfResults':1000,'firstResult':0,'fieldsToInclude':['title','cas','casnumber','ingredientgivcode','olfactivefamily','chemistry','solventsused','olfactivenote']}
 for field in ['pipeline','searchHub']:
  if field in data:payload[field]=data[field]
 r=requests.post(data['uri'].rstrip('/')+'/v2?organizationId='+data['organization_id'],json=payload,headers={'Authorization':'Bearer '+data['token']},timeout=30)
 Path('tmp/catalogue/giv_results.json').write_text(r.text,encoding='utf-8');print('Givaudan results',r.status_code,len(r.content))
soup=BeautifulSoup(Path('tmp/catalogue/firm_studio.html').read_bytes(),'html.parser')
for script in soup.find_all('script'):
 if script.get('type')=='application/json' and 'drupal-settings' in str(script.attrs):
  data=json.loads(script.string);Path('tmp/catalogue/firm_config.json').write_text(json.dumps(data),encoding='utf-8');print('Firmenich settings sections',list(data))
