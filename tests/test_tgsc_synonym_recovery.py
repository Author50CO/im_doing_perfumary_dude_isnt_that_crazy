import json
from tools import audit_description_synonyms as audit

def test_split_synonym_and_attributed_supplier_description(tmp_path,monkeypatch):
    monkeypatch.setattr(audit,'ROOT',tmp_path)
    page=tmp_path/'page.json'
    page.write_text(json.dumps(dict(status=200,url='https://www.thegoodscentscompany.com/data/example.html',html='''
    <title>(E,E)-farnesol</title><h1>(E,E)-farnesol</h1>
    <table><tr><td>CAS Number:</td><td>106-28-5</td></tr>
    <tr><td>Odor and/or flavor descriptions from others (if found).</td></tr>
    <tr><td class="radw6">Bedoukian Research</td></tr>
    <tr><td class="radw5">Odor Description:<span>subtle, green, floral</span></td></tr>
    <tr><td class="radw5">Taste Description:<span>green</span></td></tr></table>
    <table><tr><td itemprop="alternateName">all-trans-</td><td>farnesol</td></tr></table>''')))
    result=audit.read_tgsc(page)
    assert 'all-trans-farnesol' in result['names']
    assert result['cas']==['106-28-5']
    assert not result['description']
    assert result['supplier_descriptions']==[dict(provider='Bedoukian Research',value='subtle, green, floral')]
