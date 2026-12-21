import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
import pytest
from watch_ladanon_tabs import Archive, make_server, material_url


def page(text='Farnesol\nCAS 106-28-5\nTYPICAL (MEDIAN)\n0.40%\nAVERAGE (MEAN)\n0.40%\nFULL SPAN (MIN – MAX)\n0.01% – 5.00%\nAppears in Formulas\n'):
    return dict(url='https://ladanon.com/formulas/material/farnesol?test=1#usage', title='Farnesol — 香料',
                text=text,html='<html><body><h1>Farnesol</h1>'+text+'</body></html>',tables=[[['Min','Max','Average'],['0.01','5','0.4']]])


def test_saves_unicode_and_resumes_without_duplicate_then_updates(tmp_path):
    archive=Archive(tmp_path);receipt=archive.save(page());assert receipt['saved'] and receipt['complete']
    assert len(receipt['content_sha256'])==64
    assert len(list(tmp_path.rglob('capture.html')))==1
    saved=json.loads(next(tmp_path.rglob('snapshot.json')).read_text(encoding='utf8'))
    assert saved['title']=='Farnesol — 香料'
    assert saved['url']=='https://ladanon.com/formulas/material/farnesol'
    resumed=Archive(tmp_path);repeat=resumed.save(page());assert not repeat['saved'] and repeat['complete']
    assert resumed.save(page(page()['text']+' Updated maximum 6%.'))['saved']
    assert len(list(tmp_path.rglob('capture.html')))==1
    assert len((tmp_path/'capture_log.jsonl').read_text(encoding='utf8').splitlines())==2


def test_missing_saved_files_are_rewritten_before_complete_ack(tmp_path):
    archive=Archive(tmp_path);archive.save(page());path=next(tmp_path.glob('*/capture.html'))
    path.unlink()
    receipt=archive.save(page())
    assert receipt['saved'] and receipt['complete'] and path.is_file()


def test_rejects_other_sites_and_challenge_pages(tmp_path):
    with pytest.raises(ValueError):material_url('https://ladanon.com.evil.test/formulas/material/farnesol')
    with pytest.raises(ValueError):material_url('https://ladanon.com/account')
    with pytest.raises(ValueError):Archive(tmp_path).save(page('Verify you are human. '+'Please wait. '*20))
    assert not list(tmp_path.glob('*.html'))


def test_legacy_formula_snapshots_and_manifest_fields_are_preserved(tmp_path):
    url='https://ladanon.com/formulas/formula/example'
    folder=tmp_path/'original_formula';folder.mkdir()
    original='<html><h1>Original formula</h1><table><tr><th>Material</th><th>Parts</th></tr><tr><td>Linalool</td><td>10</td></tr></table>'+('Original formula contents. '*10)+'</html>'
    (folder/'page_0001.html').write_text(original,encoding='utf8')
    (folder/'done.json').write_text('{"original":true}',encoding='utf8')
    manifest=dict(original_setting=True,pages=[dict(url=url,folder='original_formula',page_title='Old title',snapshots=3,links=['https://ladanon.com/formulas/material/original'])])
    (tmp_path/'manifest.json').write_text(json.dumps(manifest),encoding='utf8')
    archive=Archive(tmp_path);assert url in archive.index
    item=page();item.update(url=url,html=original,text='Original formula contents. '*10,tables=[[['Material','Parts'],['Linalool','10']]]);archive.save(item)
    assert (folder/'page_0001.html').read_text(encoding='utf8')==original
    assert json.loads((folder/'done.json').read_text())=={'original':True}
    updated=json.loads((tmp_path/'manifest.json').read_text(encoding='utf8'))
    assert updated['original_setting'] is True
    assert updated['pages'][0]['snapshots']==3
    assert 'https://ladanon.com/formulas/material/original' in updated['pages'][0]['links']


def test_queue_priorities_progress_and_manual_link_resume(tmp_path):
    import csv
    from ladanon_archive_queue import CaptureQueue
    folder=tmp_path/'archive';archive=Archive(folder)
    category=folder/'formulas__ingredients_test';category.mkdir()
    base='https://ladanon.com/formulas/material/'
    (category/'page_0001.html').write_text(''.join(f'<a href="{base+x}">{x}</a>' for x in ['a','b','c']),encoding='utf8')
    out=tmp_path/'output/ladanon_usage_review';out.mkdir(parents=True)
    fields=['material','cas','current_usage','ladanon_material_urls','match_status']
    with (out/'missing_complete_usage.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for name,cas,state,url in [('a','106-28-5','none',base+'a'),('b','111-15-9','partial',base+'b'),('c','110-80-5','none','')]:
            w.writerow(dict(material=name,cas=cas,current_usage=state,ladanon_material_urls=url,match_status='name/product candidate; verify CAS'))
    model=CaptureQueue(tmp_path,archive,material_url)
    assert [r['url'] for r in model.ordered()][:2]==[base+'a',base+'b']
    assert model.progress()['priority']['total']==2
    assert model.unmatched_cas==1
    item=page();item['url']=base+'a';archive.save(item)
    assert model.progress()['priority']['saved']==1
    assert model.ordered()[0]['url']==base+'b'
    assert model.progress()['all']['total']==3  # search links never inflate page coverage
    model.assign('110-80-5',base+'c')
    resumed=CaptureQueue(tmp_path,Archive(folder),material_url)
    assert resumed.unmatched_cas==0
    assert resumed.progress()['priority']['total']==3
    assert resumed.progress()['priority']['saved']==1
    assert all(row['url'].startswith('https://ladanon.com/formulas/material/') for row in resumed.ordered(mode='All'))


def test_receiver_rejects_unauthenticated_uploads_and_accepts_capture(tmp_path):
    server=make_server(Archive(tmp_path),'test-secret',port=0)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    endpoint=f'http://127.0.0.1:{server.server_port}/capture'
    urlopen=build_opener(ProxyHandler({})).open
    try:
        data=json.dumps(page()).encode()
        with pytest.raises(HTTPError) as error:urlopen(Request(endpoint,data=data),timeout=3)
        assert error.value.code==403
        request=Request(endpoint,data=data,headers={'Authorization':'Bearer test-secret','Content-Type':'application/json'})
        # A lost acknowledgement is retried by the Chrome helper. The capture
        # must remain idempotent even if the first response was reset locally.
        for attempt in range(3):
            try:
                with urlopen(request,timeout=15) as response:result=json.loads(response.read())
                break
            except ConnectionResetError:
                if attempt==2:raise
        assert result['total']==1
        assert list(tmp_path.rglob('snapshot.json'))
    finally:server.shutdown();server.server_close();thread.join(timeout=3)


def test_material_queue_sorts_by_downloaded_formula_frequency(tmp_path):
    from ladanon_archive_queue import CaptureQueue
    archive=Archive(tmp_path/'archive');category=archive.folder/'formulas__ingredients_test';data=category/'json';data.mkdir(parents=True)
    base='https://ladanon.com/formulas/material/'
    (category/'page_0001.html').write_text(''.join(f'<a href="{base+x}">{x}</a>' for x in ['rare','popular','unknown','zero']),encoding='utf8')
    (data/'graph.json').write_text(json.dumps({'source':'https://ladanon.com/api/formulas/graph','data':{'materials':{'popular':{'u':900},'rare':{'u':2},'zero':{'u':0},'not_a_known_page':{'u':9999}}}}))
    (data/'search.json').write_text(json.dumps({'source':'https://ladanon.com/api/formulas/materials/search','data':{'results':[{'data_id':'popular','formula_count':800}]}}))
    model=CaptureQueue(tmp_path,archive,material_url)
    # Search counts override graph counts; aliases are not pooled and unknown URLs are not added.
    rows=model.ordered(mode='Materials')
    assert [(r['name'],r['formula_count']) for r in rows]==[('popular',800),('rare',2),('zero',0),('unknown',None)]
    model.pages[base+'rare']['priority']=0
    assert model.ordered()[0]['name']=='popular'
    archive.index[base+'popular']={}
    assert model.ordered(mode='Materials')[0]['name']=='popular'
    assert model.ordered(mode='Pending')[0]['name']=='rare'
    assert base+'not_a_known_page' not in model.pages


def test_open_links_use_incognito_and_never_fall_back_to_regular_browser(monkeypatch):
    import watch_ladanon_tabs as module
    calls=[]
    monkeypatch.setattr(module.Path,'is_file',lambda self:True)
    monkeypatch.setattr(module.subprocess,'Popen',lambda args:calls.append(args))
    module.open_chrome('https://ladanon.com/formulas/material/hedione')
    assert calls[0][-2:]==['--incognito','https://ladanon.com/formulas/material/hedione']
    monkeypatch.setattr(module.Path,'is_file',lambda self:False)
    monkeypatch.setattr(module.shutil,'which',lambda name:None)
    monkeypatch.setattr(module.webbrowser,'open_new_tab',lambda url:pytest.fail('Must not open a regular browser'))
    with pytest.raises(RuntimeError,match='Chrome was not found'):module.open_chrome('https://ladanon.com/formulas/material/hedione')


def test_auto_batch_advances_only_after_all_verified_and_stops_when_paused():
    from ladanon_archive_queue import BatchCycle
    cycle=BatchCycle();cycle.begin(['a','b'],'Materials',remaining=['c','d'])
    assert not cycle.ready({'a'})
    assert cycle.ready({'a','b'}) and cycle.remaining==['c','d']
    cycle.begin(['c'],'Materials',remaining=['d'])
    assert not cycle.ready({'a','b'})
    cycle.pause();assert not cycle.ready({'a','b','c'})
    cycle.begin([],'Materials');assert not cycle.ready(set())


def test_denied_capture_emits_pause_event_without_saving(tmp_path):
    import queue
    archive=Archive(tmp_path)
    item=page('Access denied. '+('Verify you are human. '*10))
    with pytest.raises(ValueError):archive.save(item)
    assert archive.messages.get_nowait()[0]=='blocked'
    assert not archive.index
