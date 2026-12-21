import json
import pytest
from capture_readiness import inspect_capture
from watch_ladanon_tabs import Archive
from repair_ladanon_captures import repair

def complete():
    text='Farnesol\nTYPICAL (MEDIAN)\n0.4%\nAVERAGE (MEAN)\n0.5%\nFULL SPAN (MIN – MAX)\n0.01% – 5.0%\nAppears in Formulas'
    return dict(url='https://ladanon.com/formulas/material/farnesol',title='Farnesol',html='<h1>Farnesol</h1>'+text,text=text,tables=[])

def loading():
    return dict(url=complete()['url'],title='Ladanon',html='<main>Loading…</main>',text='Header\nLoading…\nABOUT\n'+('Website footer. '*12),tables=[])

def test_loading_shell_never_overwrites_completed_capture(tmp_path):
    archive=Archive(tmp_path);archive.save(complete())
    saved=next(tmp_path.glob('*/snapshot.json')).read_bytes()
    with pytest.raises(ValueError,match='Loading placeholder'):archive.save(loading())
    assert next(tmp_path.glob('*/snapshot.json')).read_bytes()==saved
    assert len(archive.index)==1

def test_material_needs_actual_statistics_not_just_document_complete():
    item=complete();item['text']='Farnesol\nTYPICAL (MEDIAN)\n—\nAVERAGE (MEAN)\n—\nFULL SPAN (MIN – MAX)\n—'
    assert not inspect_capture(item)['ready']
    assert inspect_capture(complete())['ready']

def test_functional_material_without_statistics_is_valid():
    item=complete();item['text']='Fractionated Coconut Oil\nFUNCTIONAL MATERIAL\nA solvent with no dose statistics.\nUSED IN\n2 formulas'
    assert inspect_capture(item)['ready']
    assert inspect_capture(item)['statistics']=='not applicable'

def test_formula_requires_real_quantities():
    item=dict(url='https://ladanon.com/formulas/formula/example',html='<h1>Example formula</h1>',text='Example formula',tables=[[['Material','Parts'],['Linalool','—']]])
    assert not inspect_capture(item)['ready']
    item['tables'][0][1][1]='10'
    assert inspect_capture(item)['ready']
    item['tables']=[[['Material','CAS','Used in','Dilution','Parts','PPT (neat)','Actions'],['Linalool','78-70-6','1','100%','10','10',''],['Formula totals','10','10','']]]
    assert inspect_capture(item)['ready']

def test_repair_restores_good_first_and_requeues_unrecoverable_shell(tmp_path):
    archive=Archive(tmp_path);archive.save(complete());folder=next(tmp_path.glob('*/snapshot.json')).parent
    bad=loading();bad.update(folder=folder.name,capture_revision=2)
    (folder/'snapshot.json').write_text(json.dumps(bad),encoding='utf8')
    report=repair(tmp_path,apply=True)
    assert report['counts']['latest_restored_from_first']==1
    assert inspect_capture(json.loads((folder/'snapshot.json').read_text(encoding='utf8')))['ready']
    assert list((folder/'_incomplete').rglob('snapshot.json'))
    for name,data in [('snapshot.json',json.dumps(bad)),('page_0001.html',bad['html']),('page_0001.txt',bad['text'])]:(folder/name).write_text(data,encoding='utf8')
    report=repair(tmp_path,apply=True)
    assert report['counts']['needs_recapture']==1
    assert len(Archive(tmp_path).index)==0
    assert not (folder/'snapshot.json').exists()
    assert (tmp_path/'recapture_needed_urls.txt').read_text().strip()==bad['url']
    assert repair(tmp_path,apply=False)['counts']['needs_recapture']==1
