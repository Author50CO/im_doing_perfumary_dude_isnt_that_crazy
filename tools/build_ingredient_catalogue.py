"""Build the offline reference from cached, source-specific public catalogue fields.

Run from the repository root: .venv/Scripts/python tools/build_ingredient_catalogue.py
Raw downloads stay in ignored tmp/catalogue; the output contains facts and provenance.
"""
from __future__ import annotations
import hashlib
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import ensure_schema, normalize_alias, cas_numbers
from perfume_studio.database import Database
from perfume_studio.services.ifra_importer import import_ifra_overview, import_ncs_annex

CACHE=ROOT/'tmp/catalogue'
SOURCES={
    'IFRA Standards 51':('https://ifrafragrance.org/safe-use/library','bundled','Bundled amendment 51 workbook; not a claim of current regulatory coverage.'),
    'IFRA NCS 51':('https://ifrafragrance.org/safe-use/library','bundled','Natural material names and their own CAS fields; constituent CAS numbers are not product aliases.'),
    'IFRA Transparency':('https://ifrafragrance.org/transparency-list','blocked','Direct catalogue download returned HTTP 403. Not substituted with the restricted-substance list.'),
    'Bundled identity snapshot':('','bundled','Existing reviewed application seed; original source attribution retained in metadata.'),
    'Symrise':('https://www.symrise.com/scent-and-care/aroma-molecules/perfumery-ingredients/','collected','Public perfumery ingredient table, not the flavour-only catalogue.'),
    "Perfumer's Apprentice":('https://shop.perfumersapprentice.com/c-244-all-fragrance-ingredients.aspx','collected','Structured product-summary CAS and chemical-name fields.'),
    'dsm-firmenich':('https://studio.dsm-firmenich.com/ingredients/Ingredient-Catalog','collected','Public perfumery catalogue search, filter type:ingredient_perfume.'),
    'Givaudan':('https://www.givaudan.com/fragrance-beauty/fragrance-ingredients-business/library-molecules','collected','Public molecule library and individual CAS fields.'),
    'Fraterworks':('https://fraterworks.com/products','collected','Product feed plus explicit product-page CAS fields; descriptive comparisons excluded.'),
    'PerfumersWorld':('https://www.perfumersworld.com/aroma-ingredients.php','collected','Aroma ingredient product pages, explicit CAS and synonyms fields.'),
    'Synarome':('https://synarome.com/compendium/','collected','Public compendium, explicit CAS fields; bases without CAS retained.'),
    'IFF':('https://www.iff.com/scent/ingredients-compendium/','blocked','Direct download returned HTTP 403; supplier listings retain manufacturer attribution separately.'),
    'The Good Scents Company':('https://www.thegoodscentscompany.com/','blocked','Direct download returned HTTP 403; no data imported from the unrelated thegoodscents.company site.'),
    'PubChem':('https://pubchem.ncbi.nlm.nih.gov/docs/pug-rest','targeted','Targeted CAS-to-synonym enrichment; no whole-PubChem import.'),
}


def soup(html):
    html=re.sub(r'<(?:script|style)\b[^>]*>.*?</(?:script|style)>','',html,flags=re.I|re.S)
    return BeautifulSoup(html,'lxml')
def text(node):return node.get_text(' ',strip=True) if node else ''
def read(key):return (CACHE/(key+'.html')).read_text(encoding='utf-8',errors='replace')


def infer_kind(name, hint=''):
    value=(name+' '+hint).lower()
    if re.search(r'\b(base|blend|mixture|composition|accord|replacer|reconstitution)\b|\bfragrance oil\b',value):return 'blend'
    if re.search(r'\d\s*%|\bdilution\b|\S+\s+(?:dpg|ipm|tec)\b',value):return 'dilution'
    if re.search(r'\b(natural|essential|absolute|resinoid|extract|oil|eo|ncs)\b',value):return 'natural'
    return 'chemical' if re.search(r'chemical|molecule|aromachem|synthetic|isolate',hint,re.I) else 'unknown'


def challenge_page(html):
    return bool(re.search(r'captchaPage|cf-chl-|<title>\s*Just a moment',html,re.I))


def perfumersworld_synonyms(doc):
    """Read only the name section, before nested supplier/use/constituent fields.

    PW's nonstandard markup often leaves <suppliers> and <contains> nested inside
    <synonyms>. Flattening the paragraph imports odor labels, companies and grades.
    Legacy pages without <synonyms> still use a colon-delimited paragraph.
    """
    for heading in doc.select('.pw-card-title'):
        if text(heading).casefold()!='synonyms & uses':continue
        paragraph=heading.parent.find('p')
        if paragraph is None:return []
        section=paragraph.find('synonyms') or paragraph
        pieces=[]
        boundaries={'suppliers','supplier','contains','uses','applications','manufacturer','odor','odour','references','similar'}
        for node in section.descendants:
            if isinstance(node,Tag) and node.name.casefold() in boundaries:break
            if isinstance(node,Tag) and node.name.casefold()=='br':pieces.append(':')
            if isinstance(node,NavigableString):pieces.append(str(node))
        names=' '.join(pieces)
        names=re.split(r'\b(?:suppliers?|contains|uses|applications|manufacturer|references|similar)\s*:',names,maxsplit=1,flags=re.I)[0]
        aliases=[];seen=set()
        for value in names.split(':'):
            alias=' '.join(value.split()).strip()
            normalized=normalize_alias(alias)
            if not re.search(r'[A-Za-z]{2}',alias) or '$' in alias or normalized in seen:continue
            seen.add(normalized);aliases.append(alias)
        return aliases
    return []


class Builder:
    def __init__(self, path, preserve=False):
        self.conn=sqlite3.connect(path)
        self.conn.execute('PRAGMA foreign_keys=ON')
        ensure_schema(self.conn)
        self.now=datetime.now(timezone.utc).isoformat(timespec='seconds')
        self.conn.execute('BEGIN')
        if preserve:return
        for table in ['ifra_standard_cas','ncs_cas_links','ifra_limits','ifra_standards','ncs_contributions','identity_aliases']:
            self.conn.execute(f'DELETE FROM {table}')
        for table in ['catalogue_aliases','catalogue_identifiers','catalogue_products','catalogue_sources','catalogue_meta']:
            self.conn.execute(f'DELETE FROM {table}')
        for source,(url,status,notes) in SOURCES.items():
            self.conn.execute('INSERT INTO catalogue_sources VALUES(?,?,?,?,?)',(source,url,status,self.now,notes))

    def add(self,source,url,name,cas='',aliases=(),manufacturer='',kind='unknown',metadata=None,evidence=''):
        name=str(name or '').strip()
        if not name:return
        pid=hashlib.sha256((source+'\0'+url+'\0'+name).encode()).hexdigest()[:32]
        previous=self.conn.execute('SELECT kind,metadata_json,evidence_sha256 FROM catalogue_products WHERE id=?',(pid,)).fetchone()
        pct=re.search(r'(\d+(?:\.\d+)?)\s*%',name)
        dilution=float(pct.group(1)) if pct and 0<float(pct.group(1))<=100 else None
        if dilution and kind!='blend':kind='dilution'
        if previous and kind=='unknown':kind=previous[0]
        old_metadata=json.loads(previous[1]) if previous else {}
        metadata={**old_metadata,**dict(metadata or {})}
        claims=list(old_metadata.get('cas_claims',[]))
        if cas and str(cas) not in claims:claims.append(str(cas))
        metadata['cas_claims']=claims
        metadata['listed_cas_raw']=str(cas or '')
        evidence_hash=hashlib.sha256(((previous[2] if previous else '')+evidence).encode()).hexdigest()
        self.conn.execute('''INSERT INTO catalogue_products VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET manufacturer=excluded.manufacturer,kind=excluded.kind,
            dilution_pct=excluded.dilution_pct,metadata_json=excluded.metadata_json,
            evidence_sha256=excluded.evidence_sha256,retrieved_at=excluded.retrieved_at''',
            (pid,source,url,name,manufacturer,kind,dilution,json.dumps(metadata,ensure_ascii=False),evidence_hash,self.now))
        for alias in [name,*aliases]:
            alias=str(alias or '').strip();norm=normalize_alias(alias)
            if not norm or len(alias)>300:continue
            self.conn.execute('INSERT OR IGNORE INTO catalogue_aliases VALUES(?,?,?,?)',(pid,alias,norm,'product' if alias==name else 'source synonym'))
        cases=cas_numbers(';'.join(claims))
        claimed_count=len(set(re.findall(r'\d{2,10}-\d{2}-\d',';'.join(claims))))
        self.conn.execute("DELETE FROM catalogue_identifiers WHERE product_id=? AND scheme='CAS'",(pid,))
        for number in cases:
            role='identity' if len(cases)==1 and claimed_count==1 and kind not in {'blend','dilution','unknown'} else 'listed'
            self.conn.execute('INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,?,?,?)',(pid,'CAS',number,role))
        cid=(metadata or {}).get('pubchem_cid')
        if cid:self.conn.execute('INSERT OR IGNORE INTO catalogue_identifiers VALUES(?,?,?,?)',(pid,'PubChem CID',str(cid),'identity'))

    def finish(self):
        from perfume_studio.services.unified_reference import rebuild_cas_links,VIEWS
        rebuild_cas_links(self.conn)
        digest=hashlib.sha256(b'unified-ingredient-reference-v2')
        digest.update(VIEWS.encode())
        for table in ['catalogue_products','catalogue_aliases','catalogue_identifiers','ifra_standards','ifra_limits','ncs_contributions','identity_aliases']:
            cols=[r[1] for r in self.conn.execute(f'PRAGMA table_info({table})') if r[1]!='retrieved_at']
            for row in self.conn.execute(f"SELECT {','.join(cols)} FROM {table} ORDER BY {','.join(cols)}"):
                digest.update(repr(row).encode())
        self.conn.execute('INSERT OR REPLACE INTO catalogue_meta VALUES(?,?)',('version',digest.hexdigest()))
        self.conn.execute('INSERT OR REPLACE INTO catalogue_meta VALUES(?,?)',('built_at',self.now))
        self.conn.commit()
        assert self.conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert self.conn.execute('PRAGMA foreign_key_check').fetchall()==[]
        counts={r[0]:r[1] for r in self.conn.execute('SELECT source,count(*) FROM catalogue_products GROUP BY source')}
        with_cas={r[0]:r[1] for r in self.conn.execute("SELECT source,count(*) FROM catalogue_products p WHERE EXISTS(SELECT 1 FROM catalogue_identifiers i WHERE i.product_id=p.id AND i.scheme='CAS') GROUP BY source")}
        report={'built_at':self.now,'products':self.conn.execute('SELECT count(*) FROM catalogue_products').fetchone()[0],
            'aliases':self.conn.execute('SELECT count(*) FROM catalogue_aliases').fetchone()[0],
            'distinct_cas':self.conn.execute("SELECT count(DISTINCT identifier) FROM catalogue_identifiers WHERE scheme='CAS'").fetchone()[0],
            'products_with_cas':self.conn.execute("SELECT count(DISTINCT product_id) FROM catalogue_identifiers WHERE scheme='CAS'").fetchone()[0],
            'by_source':counts,'with_cas_by_source':with_cas,
            'sources':{r[0]:{'url':r[1],'status':r[2],'retrieved_at':r[3],'notes':r[4]}
                       for r in self.conn.execute('SELECT * FROM catalogue_sources ORDER BY source')}}
        report['unified_view']={'name':'ingredients','columns':['CAS','IFRA','NAMES','Source'],
            'rows':self.conn.execute('SELECT count(*) FROM ingredients').fetchone()[0],
            'ifra_standards':self.conn.execute('SELECT count(*) FROM ifra_standards').fetchone()[0],
            'ifra_limits':self.conn.execute('SELECT count(*) FROM ifra_limits').fetchone()[0],
            'ncs_contributions':self.conn.execute('SELECT count(*) FROM ncs_contributions').fetchone()[0],
            'dataset_amendment':51}
        self.conn.close()
        return report


def add_ifra(b):
    db=Database(CACHE/'ifra_build.sqlite')
    if not db.query('SELECT count(*) n FROM ifra_standards')[0]['n']:
        import_ifra_overview(db,ROOT/'data/ifra-51st-amendment-ifra-standards-overview.xlsx')
        import_ncs_annex(db,ROOT/'data/ifra-51st-amendment-annex-on-contributions-from-other-sources.xlsx')
    for table in ['ifra_standards','ifra_limits','ncs_contributions']:
        rows=db.query(f'SELECT * FROM {table}')
        if rows:b.conn.executemany(f"INSERT INTO {table} VALUES({','.join('?' for _ in rows[0])})",[tuple(r) for r in rows])
    for row in db.query('SELECT name,cas_numbers,synonyms,standard_type FROM ifra_standards'):
        aliases=[s.strip() for s in re.split(r'[;|\n]+',row['synonyms'] or '') if s.strip()]
        b.add('IFRA Standards 51',SOURCES['IFRA Standards 51'][0],row['name'],row['cas_numbers'],aliases,kind='chemical',metadata={'standard_type':row['standard_type'],'amendment':51},evidence=str(tuple(row)))
    for row in db.query('SELECT DISTINCT ncs_name,botanical_name,principal_cas,other_cas FROM ncs_contributions'):
        # Botanical names are stored as metadata, not aliases: extraction/plant part can differ.
        b.add('IFRA NCS 51',SOURCES['IFRA NCS 51'][0],row['ncs_name'],(row['principal_cas'] or '')+';'+(row['other_cas'] or ''),kind='natural',metadata={'botanical_name':row['botanical_name'],'amendment':51},evidence=str(tuple(row)))
    ref=sqlite3.connect(ROOT/'data/fragrance_identity_reference.sqlite');ref.row_factory=sqlite3.Row
    for r in ref.execute('SELECT * FROM identity_aliases'):
        b.conn.execute('INSERT INTO identity_aliases VALUES(?,?,?,?,?,?,?,?)',tuple(r))
        b.add('Bundled identity snapshot','',r['alias'],r['cas'],[r['principal_name']],kind=infer_kind(r['alias'],'chemical'),metadata={'original_source':r['source'],'notes':r['notes']},evidence=str(tuple(r)))
    ref.close()


def add_symrise(b):
    doc=soup(read('symrise'))
    for row in doc.select('tr.ingredient-header[data-ingredient]'):
        name=text(row.select_one('.entry-name'));cas=text(row.select_one('.entry-cas'));link=row.select_one('a.entry-name')
        b.add('Symrise',urljoin(SOURCES['Symrise'][0],link['href']),name,cas,manufacturer='Symrise',kind=infer_kind(name,'chemical'),metadata={'product_number':text(row.select_one('.entry-number'))},evidence=str(row))


def add_pa(b):
    for key in ['pa','pa_all']:
        if not (CACHE/(key+'.html')).exists():continue
        doc=soup(read(key))
        for summary in doc.select('.product-summary'):
            parent=summary.find_parent('li');heading=parent.find('h2') if parent else None
            if not heading:continue
            a=heading.find_parent('a');fields={text(n):text(n.find_next_sibling()) for n in summary.select('.s-type')}
            name=text(heading);cas=fields.get('CAS #','')
            if not cas:
                label=re.search(r'\bCAS\s*(?:#|No\.?|Number)?\s*(?:\(Mixture\))?\s*:?\s*((?:\d{2,10}-\d{2}-\d)(?:\s*(?:[,/;]|or|and)\s*\d{2,10}-\d{2}-\d)*)',text(summary),re.I)
                if label:cas=label.group(1)
            if 'CAS #(Mixture)' in fields:cas=fields['CAS #(Mixture)']

            aliases=[fields.get('Chemical Name',''),fields.get('Alternate product name','')]
            aka=re.search(r'\ba\.?k\.?a\.?\s+(.+)',name,re.I)
            if aka:aliases.extend([name[:aka.start()].strip(),aka.group(1).strip()])

            manufacturer=fields.get('Manufacturer','')
            for maker in ['Givaudan','Firmenich','IFF','Symrise','Synarome','Takasago','BASF','Bedoukian','MANE']:
                if re.search(r'\('+re.escape(maker)+r'\)',name,re.I):
                    manufacturer=maker;aliases.append(re.sub(r'\s*\('+re.escape(maker)+r'\)','',name,flags=re.I).strip())
            b.add("Perfumer's Apprentice",urljoin(SOURCES["Perfumer's Apprentice"][0],a['href']),name,cas,aliases,manufacturer,infer_kind(name,'mixture' if 'CAS #(Mixture)' in fields else ('chemical' if cas else '')),metadata=fields,evidence=str(summary))


def add_firmenich(b):
    for path in CACHE.glob('firm_results*.json'):
        for item in json.loads(path.read_text(encoding='utf-8')).get('hits',[]):
            a=item.get('attributes',{});hint=a.get('ingredient_type',{}).get('name','')
            aliases=[a.get(k,'') for k in ['chemical_name','us_commercial_name','default_commercial_name','product_name_firmenich']]
            meta={k:a[k] for k in ['firmenich_material_number','ingredient_type','density_range','main_olfactive_family'] if k in a}
            b.add('dsm-firmenich',urljoin('https://studio.dsm-firmenich.com',item['url']),item['display_name'],a.get('cas',''),aliases,'dsm-firmenich',infer_kind(item['display_name'],hint),meta,json.dumps(item,sort_keys=True))


def detail_record(b,item,feed):
    url=item['url'];host=urlparse(url).hostname or ''
    if item['status']!=200 or challenge_page(item['html']):return
    if host=='fraterworks.com' and '/products/' in url:
        product=feed.get(url.rsplit('/',1)[-1],{})
        if product.get('product_type','').lower() in {'formula','kit','service','miscellaneous'}:return
        fragments=re.findall(r'<span\b[^>]*class=["\'][^"\']*\binfobox\b[^"\']*["\'][^>]*>.*?</span>',item['html'],re.I|re.S)
        headings=re.findall(r'<h1\b[^>]*>.*?</h1>',item['html'],re.I|re.S)
        name=product.get('title') or text(soup(''.join(headings)))
        boxes=' '.join(text(soup(fragment)) for fragment in fragments)
        m=re.search(r'CAS\s*(?:No\.?|Number)?\s*:\s*([^\n]*?)(?:Classification:|$)',boxes,re.I)
        cas=m.group(1) if m else ''
        hint=product.get('product_type','')
        b.add('Fraterworks',url,name,cas,manufacturer=product.get('vendor',''),kind=infer_kind(name,hint),metadata={'product_type':hint},evidence=boxes)
    elif 'perfumersworld.com' in host and '/view.php' in url:
        doc=soup(item['html'])
        fields={text(n):text(n.find_next_sibling()) for n in doc.select('.pw-spec-label')}
        heading=doc.select_one('h1');name=text(heading)
        aliases=perfumersworld_synonyms(doc)
        cas=fields.get('CAS No.','')
        b.add('PerfumersWorld',url,name,cas,aliases,kind=infer_kind(name,'chemical' if cas_numbers(cas) else ''),metadata=fields,evidence=str(fields)+str(aliases))
    elif host=='synarome.com' and re.search(r'/compendium/[^/]+/$',url):
        doc=soup(item['html'])
        name=text(doc.select_one('h1'));fields={}
        for strong in doc.select('strong'):
            label=text(strong).strip(': ')
            if label in ['CAS Number','Ref Synarome','Olfactive Family']:
                fields[label]=text(strong.parent).replace(text(strong),'',1).strip()
        cas=fields.get('CAS Number','')
        b.add('Synarome',url,name,cas,manufacturer='Synarome',kind=infer_kind(name,'chemical' if cas_numbers(cas) else ''),metadata=fields,evidence=str(fields))
    elif host=='www.givaudan.com' and '/fragrance-molecules/' in url:
        doc=soup(item['html'])
        name=text(doc.select_one('h1'));cas=text(doc.select_one('.property-value.field-casno'))
        fields={}
        for label in doc.select('.property'):
            if 'property-value' not in label.get('class',[]):fields[text(label)]=text(label.find_next_sibling())
        b.add('Givaudan',url,name,cas,manufacturer='Givaudan',kind=infer_kind(name,'mixture' if 'CAS #(Mixture)' in fields else ('chemical' if cas else '')),metadata=fields,evidence=str(fields))


def add_details(b):
    feed={}
    for path in CACHE.glob('fraterworks*.html'):
        for product in json.loads(path.read_text(encoding='utf-8')).get('products',[]):
            feed[product['handle']]=product
            if product.get('product_type','').lower() in {'formula','kit','service','miscellaneous'}:continue
            b.add('Fraterworks','https://fraterworks.com/products/'+product['handle'],product['title'],manufacturer=product.get('vendor',''),kind=infer_kind(product['title'],product.get('product_type','')),evidence=product['title'])
    # Catalogue search titles are valid product evidence even if individual detail
    # pages challenge the downloader. Missing CAS stays explicitly missing.
    for product in json.loads((CACHE/'giv_results.json').read_text(encoding='utf-8')).get('results',[]):
        b.add('Givaudan',product['clickUri'],product['title'],manufacturer='Givaudan',kind='chemical',
              metadata={'olfactive_family':product.get('raw',{}).get('olfactivefamily','')},evidence=product['title'])
    for i,path in enumerate(sorted((CACHE/'details').glob('*.json')),1):
        detail_record(b,json.loads(path.read_text(encoding='utf-8')),feed)
        if i%250==0:print('Processed detail pages:',i,flush=True)


def collection_status():
    """Report detail-page coverage independently from product-feed coverage."""
    status={}
    for path in (CACHE/'details').glob('*.json'):
        item=json.loads(path.read_text(encoding='utf-8'));url=item['url']
        if 'fraterworks.com/products/' in url:source='Fraterworks'
        elif 'givaudan.com/' in url and '/fragrance-molecules/' in url:source='Givaudan'
        elif 'perfumersworld.com/view.php' in url:source='PerfumersWorld'
        elif re.search(r'synarome.com/compendium/(?!page/)[^/]+/$',url):source='Synarome'
        else:continue
        row=status.setdefault(source,{'downloaded':0,'failed':0,'http_errors':{}})
        challenged=challenge_page(item['html'])
        if item['status']==200 and not challenged:row['downloaded']+=1
        else:
            row['failed']+=1
            code='200 challenge page' if challenged else str(item['status']);row['http_errors'][code]=row['http_errors'].get(code,0)+1
    return status


def add_pubchem(b):
    for path in (CACHE/'pubchem').glob('*.json'):
        item=json.loads(path.read_text(encoding='utf-8'))
        if not item.get('synonyms'):continue
        b.add('PubChem',item['url'],item['name'],item['cas'],item['synonyms'],kind='chemical',metadata={'pubchem_cid':item['cid']},evidence=json.dumps(item,sort_keys=True))


def main():
    # Publish only a complete, integrity-checked build, never an interrupted transaction.
    target=ROOT/'data/ingredient_catalogue.sqlite'
    staging=CACHE/'ingredient_catalogue_staging.sqlite'
    b=Builder(staging)
    for action in [add_ifra,add_symrise,add_pa,add_firmenich,add_details,add_pubchem]:
        print('Building',action.__name__,flush=True);action(b)
    coverage=collection_status()
    for source,row in coverage.items():
        if row['failed'] or source=='Fraterworks':
            b.conn.execute("UPDATE catalogue_sources SET status='partial',notes=notes||? WHERE source=?",(f" Detail pages downloaded: {row['downloaded']}; failed: {row['failed']}. Product-feed records without detail evidence may have no CAS.",source))
    report=b.finish()
    report['detail_page_coverage']=coverage
    if (CACHE/'pubchem_status.json').exists():report['pubchem_collection']=json.loads((CACHE/'pubchem_status.json').read_text())
    if target.exists():
        # Recover a journal left by an interrupted older build before replacing it.
        previous=sqlite3.connect(target)
        try:
            previous.execute('PRAGMA integrity_check').fetchone()
        finally:previous.close()
    staging.replace(target)
    (ROOT/'data/ingredient_catalogue_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='sources'},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
