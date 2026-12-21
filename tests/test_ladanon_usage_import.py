import csv,json,sqlite3
from enrich_ladanon_usage import parse_capture,import_usage

def capture(population='2 perfumes',category='PERFUMES 2'):
    text='Farnesol\nCAS 4602-84-0\nExplore in Formulas\nIFRA\nMax 0.1% in finished perfume\nDOSAGE DISTRIBUTION & WORKING RANGE (based on '+population+')\nTYPICAL (MEDIAN)\n1.50%\nAVERAGE (MEAN)\n1.50%\nCORE RANGE (IQR)\n1.25% – 1.75%\nFULL SPAN (MIN – MAX)\n1.00% – 2.00%'
    return dict(url='https://ladanon.com/formulas/material/farnesol',html='<h1>Farnesol</h1>',text=text,tables=[[[category,'NEAT DOSE (%)'],['F-1','1%'],['F-2','2%']]])

def test_anchored_statistics_and_source_population(tmp_path):
    record,error=parse_capture(capture(),tmp_path/'snapshot.json')
    assert not error
    assert record['evidence']['maximum_pct']==2 # not IFRA's 0.1
    assert record['evidence']['median_pct']==1.5
    assert record['evidence']['average_pct']==1.5
    assert record['evidence']['q1_pct']==1.25 and record['evidence']['q3_pct']==1.75
    assert record['evidence']['basis']=='fragrance concentrate'
    base,_=parse_capture(capture('2 formulas','BASES 2'),tmp_path/'snapshot.json')
    assert base['evidence']['basis']=='bases'

def test_priority_mapping_imports_target_cas_without_merging_source_identity(tmp_path):
    database=tmp_path/'catalogue.sqlite';archive=tmp_path/'archive';folder=archive/'formulas__material__farnesol_test';folder.mkdir(parents=True)
    (folder/'snapshot.json').write_text(json.dumps(capture()),encoding='utf8')
    priority=tmp_path/'priority.csv'
    with priority.open('w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=['cas','material','ladanon_material_urls']);w.writeheader();w.writerow(dict(cas='106-28-5',material='(E,E)-Farnesol',ladanon_material_urls=capture()['url']))
    with sqlite3.connect(database) as d:
        d.executescript('''CREATE TABLE catalogue_products(id,name,source,url,kind,dilution_pct,metadata_json);
        CREATE TABLE catalogue_identifiers(product_id,scheme,identifier,role);
        CREATE TABLE catalogue_aliases(product_id,alias);
        CREATE TABLE catalogue_meta(key PRIMARY KEY,value);
        CREATE TABLE catalogue_external_usage(cas,source,evidence_json,PRIMARY KEY(cas,source));
        CREATE TABLE cas_usage_summary(cas PRIMARY KEY,evidence_json);
        CREATE TABLE cas_use_guidance(cas PRIMARY KEY,status,evidence_json);''')
        d.execute('INSERT INTO catalogue_products VALUES(?,?,?,?,?,?,?)',('stereo','(E,E)-Farnesol','Fraterworks','https://example.test','chemical',None,'{}'))
        d.execute("INSERT INTO catalogue_identifiers VALUES('stereo','CAS','106-28-5','listed')")
        d.execute("INSERT INTO catalogue_meta VALUES('version','test')")
        d.execute('INSERT INTO cas_usage_summary VALUES(?,?)',('106-28-5',json.dumps([dict(basis='fragrance concentrate',maximum_pct=3)])))
    invalid=archive/'formulas__material__broken_test';invalid.mkdir();(invalid/'snapshot.json').write_text('{broken',encoding='utf8')
    progress=[]
    report=import_usage(database,archive,True,priority,progress=progress.append)
    assert report['counts']['unreadable or invalid capture']==1 and progress
    assert report['counts']['pages with source quartiles']==1
    assert report['before']=={'partial':1} and report['after']=={'complete':1}
    with sqlite3.connect(database) as d:
        claims=json.loads(d.execute('SELECT evidence_json FROM cas_usage_summary').fetchone()[0]);claim=claims[-1]
        assert claim['target_cas']=='106-28-5'
        assert claim['source_cas_numbers']==['4602-84-0']
        assert claim['identity_specificity']=='priority-linked material reference'
        assert d.execute('SELECT count(*) FROM catalogue_identifiers').fetchone()[0]==1
        version=d.execute("SELECT value FROM catalogue_meta WHERE key='version'").fetchone()[0]
    again=import_usage(database,archive,True,priority)
    assert again['counts']['new or updated page populations']==0
    with sqlite3.connect(database) as d:assert d.execute("SELECT value FROM catalogue_meta WHERE key='version'").fetchone()[0]==version
    priority.write_text('cas,material,ladanon_material_urls\n',encoding='utf8')
    refreshed=import_usage(database,archive,True,priority)
    assert refreshed['after']=={'complete':1}
    assert refreshed['counts']['new or updated page populations']==0


def test_new_pages_outside_old_priority_queue_still_use_printed_cas():
    from enrich_ladanon_usage import match_record
    products={'p':dict(name='Farnesol',kind='chemical',source='Fraterworks')}
    context=(products,{'p':{'4602-84-0'}},{'farnesol':{'p'}},{},{'4602-84-0'})
    record=dict(url='https://ladanon.com/formulas/material/farnesol',source_cas=['4602-84-0'],name='Farnesol',material_id='farnesol')
    result=match_record(record,context,{'https://ladanon.com/formulas/material/other':[{'cas':'106-28-5'}]})
    assert result['cas']==['4602-84-0'] and result['reference_cas']==[]
    record.update(source_cas=[],name='Unknown material',material_id='unknown')
    assert match_record(record,context,{})['cas']==[]
