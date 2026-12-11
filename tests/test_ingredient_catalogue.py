import sqlite3
from perfume_studio.database import Database
from perfume_studio.services.ingredient_catalogue import (
    normalize_alias,cas_numbers,search_catalogue,resolve_catalogue_identity,install_catalogue,
)
from tools.build_ingredient_catalogue import Builder,detail_record,add_pa,perfumersworld_synonyms,soup


def make_catalogue(tmp_path):
    path=tmp_path/'reference.sqlite'
    return Builder(path),path


def test_cas_validation_and_manufacturer_padding():
    assert cas_numbers('0024851-98-7 / 24851-98-7; 98-86-2')==['24851-98-7','98-86-2']
    assert cas_numbers('24851-98-8; 123-45-6')==[]
    assert normalize_alias('HÉDIONE® HC™')=='hedione hc'


def test_alias_install_and_cas_search_are_indexed_and_idempotent(tmp_path):
    b,path=make_catalogue(tmp_path)
    b.add('dsm-firmenich','https://example.org/hedione','HEDIONE®','0024851-98-7',
          aliases=['Methyl dihydrojasmonate'],manufacturer='dsm-firmenich',kind='chemical')
    b.finish()
    db=Database(tmp_path/'user.sqlite')
    assert install_catalogue(db,path)['installed']==1
    assert install_catalogue(db,path)['installed']==0
    result=resolve_catalogue_identity(db,'methyl dihydrojasmonate')
    assert result['cas']=='24851-98-7' and result['source']=='dsm-firmenich'
    assert search_catalogue(db,cas='24851-98-7')[0]['url']=='https://example.org/hedione'
    with db.connect() as conn:
        plan=' '.join(str(tuple(r)) for r in conn.execute('EXPLAIN QUERY PLAN SELECT * FROM catalogue_aliases WHERE normalized_alias=?',('hedione',)))
    assert 'idx_catalogue_alias' in plan


def test_conflicting_claims_and_blends_are_not_auto_assigned(tmp_path):
    b,path=make_catalogue(tmp_path)
    b.add('Symrise','https://example.org/a','Ambiguous','98-86-2',kind='chemical')
    b.add('Givaudan','https://example.org/b','Ambiguous','24851-98-7',kind='chemical')
    b.add('Synarome','https://example.org/blend','Example Base','24851-98-7',kind='blend')
    b.add('Fraterworks','https://example.org/dilution','Hedione 10%','24851-98-7',kind='dilution')
    b.finish();db=Database(tmp_path/'user.sqlite');install_catalogue(db,path)
    assert len(search_catalogue(db,'Ambiguous'))==2
    assert resolve_catalogue_identity(db,'Ambiguous') is None
    assert resolve_catalogue_identity(db,'Example Base') is None
    assert resolve_catalogue_identity(db,'Hedione 10%') is None


def test_fraterworks_does_not_import_cas_from_comparison_prose(tmp_path):
    b,path=make_catalogue(tmp_path)
    detail_record(b,{'status':200,'url':'https://fraterworks.com/products/test',
        'html':'<h1>Test</h1><span class="infobox">CAS: 24851-98-7</span><p>Unlike acetophenone, CAS 98-86-2.</p>'},
        {'test':{'title':'Test','vendor':'Firmenich','product_type':'Aromachem'}})
    b.finish();c=sqlite3.connect(path)
    assert c.execute('SELECT identifier FROM catalogue_identifiers').fetchall()==[('24851-98-7',)]


def test_reference_resolution_ignores_preserved_user_aliases(tmp_path):
    from perfume_studio.services.transparency_lookup import save_material_alias,resolve_local_identity
    b,path=make_catalogue(tmp_path)
    b.add('Symrise','https://example.org/a','Example','98-86-2',kind='chemical')
    b.finish();db=Database(tmp_path/'user.sqlite')
    db.execute("INSERT INTO materials(name,cas) VALUES('Private stock','24851-98-7')")
    save_material_alias(db,'Example','24851-98-7',source='User inventory')
    install_catalogue(db,path)
    assert resolve_local_identity(db,'Example')['cas']=='98-86-2'
    assert db.query("SELECT cas FROM material_aliases WHERE alias='Example'")[0]['cas']=='24851-98-7'
    assert db.list_materials()[0]['name']=='Private stock'


def test_catalogue_can_be_absent_on_old_database(tmp_path):
    db=Database(tmp_path/'old.sqlite')
    assert search_catalogue(db,'Hedione')==[]
    assert resolve_catalogue_identity(db,'Hedione') is None


def test_repeated_source_product_preserves_conflicting_claims(tmp_path):
    b,path=make_catalogue(tmp_path)
    b.add('Symrise','https://example.org/product','Test','98-86-2',aliases=['First alias'],kind='chemical')
    b.add('Symrise','https://example.org/product','Test','24851-98-7',aliases=['Second alias'],kind='chemical')
    b.finish();db=Database(tmp_path/'user.sqlite');install_catalogue(db,path)
    assert set(search_catalogue(db,'Test')[0]['cas'].split('; '))=={'98-86-2','24851-98-7'}
    assert search_catalogue(db,'First alias') and search_catalogue(db,'Second alias')
    assert resolve_catalogue_identity(db,'Test') is None


def test_challenge_pages_and_noningredient_products_are_excluded(tmp_path):
    b,path=make_catalogue(tmp_path)
    detail_record(b,{'status':200,'url':'https://fraterworks.com/products/test',
        'html':'<div class="captchaPage"><h1>Challenge</h1></div>'},{})
    detail_record(b,{'status':200,'url':'https://fraterworks.com/products/formula',
        'html':'<h1>Recipe Formula</h1><span class="infobox">CAS: 24851-98-7</span>'},
        {'formula':{'title':'Recipe Formula','product_type':'Formula'}})
    assert b.finish()['products']==0


def test_pw_nested_supplier_and_use_fields_are_not_synonyms(tmp_path):
    html='''<h1>Neofolione</h1>
        <div><span class="pw-spec-label">CAS No.</span><span>111-79-5</span></div>
        <div><h3 class="pw-card-title">Synonyms &amp; Uses</h3><p>
        <synonyms>beauvertate : melon nonenoate : methyl 2-nonenoate : neofolione :
        <suppliers>Apple : Bedoukian Research : METHYL 2-NONENOATE 95.0pc, Kosher
        <contains>Another ingredient</contains></suppliers></synonyms></p></div>'''
    assert perfumersworld_synonyms(soup(html))==['beauvertate','melon nonenoate','methyl 2-nonenoate','neofolione']
    b,path=make_catalogue(tmp_path)
    detail_record(b,{'status':200,'url':'https://www.perfumersworld.com/view.php?pro_id=test','html':html},{})
    b.finish();db=Database(tmp_path/'user.sqlite');install_catalogue(db,path)
    assert resolve_catalogue_identity(db,'methyl 2-nonenoate')['cas']=='111-79-5'
    for bad in ['Apple','Bedoukian Research','METHYL 2-NONENOATE 95.0pc, Kosher','Another ingredient']:
        assert search_catalogue(db,bad)==[]


def test_pw_legacy_names_keep_hyphens_and_stop_at_metadata():
    html='''<div><h3 class="pw-card-title">Synonyms &amp; Uses</h3>
        <p>$EW : 2,3-dimethylpyrazine : 2,3-dimethyl-1,4-diazine : Suppliers: Example Chemicals : Apple</p></div>'''
    assert perfumersworld_synonyms(soup(html))==['2,3-dimethylpyrazine','2,3-dimethyl-1,4-diazine']


def test_pw_line_break_aliases_and_related_ingredients_are_separate():
    for boundary in ['references','similar','supplier','contains']:
        html=f'''<div><h3 class="pw-card-title">Synonyms &amp; Uses</h3><p>
            <synonyms>nonan-1-ol<br>nonyl alcohol<br>pelargonic alcohol
            <{boundary}>Not a synonym : Other Chemical</{boundary}></synonyms></p></div>'''
        assert perfumersworld_synonyms(soup(html))==['nonan-1-ol','nonyl alcohol','pelargonic alcohol']


def test_catalogue_upgrade_removes_bad_reference_alias_but_keeps_user_data(tmp_path):
    from perfume_studio.services.transparency_lookup import save_material_alias,lookup_saved_alias
    b,path=make_catalogue(tmp_path)
    b.add('PerfumersWorld','https://example.org/neofolione','Neofolione','111-79-5',
          aliases=['Apple','methyl 2-nonenoate'],kind='chemical')
    b.finish();db=Database(tmp_path/'user.sqlite');install_catalogue(db,path)
    save_material_alias(db,'My stock name','111-79-5')
    assert search_catalogue(db,'Apple')
    b=Builder(path)
    b.add('PerfumersWorld','https://example.org/neofolione','Neofolione','111-79-5',
          aliases=['methyl 2-nonenoate'],kind='chemical')
    b.finish();assert install_catalogue(db,path)['installed']==1
    assert search_catalogue(db,'Apple')==[]
    assert lookup_saved_alias(db,'My stock name')['cas']=='111-79-5'
