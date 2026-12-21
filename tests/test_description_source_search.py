from tools.enrich_description_search import candidate


def test_cas_bound_supplier_odor_field_is_accepted_without_adjacent_properties():
    value=candidate(dict(title='Example CAS 110-80-5',url='https://www.lobachemie.com/example/110-80-5',
        text='CAS Number: 110-80-5\nOdour | Mild sweet ether-like odor | Melting point | -90 C',cas_queries=['110-80-5']),'110-80-5')
    assert value['value']=='Mild sweet ether-like odor'
    assert value['source_tier']=='manufacturer/supplier'


def test_unknown_odor_and_food_descriptions_are_not_used_as_material_profiles():
    base=dict(title='Example 103-79-7',url='https://example.org/103-79-7')
    assert candidate(dict(base,text='Odor | N/A\nFlavor | almond'),'103-79-7') is None
    assert candidate(dict(base,text='Odor: None reported.\nFlavor: almond'),'103-79-7') is None


def test_unrelated_cas_and_multichemical_tables_are_not_imported():
    assert candidate(dict(title='Example',url='https://example.org/example',text='CAS: 110-80-5\nOdor: sweet ether'), '103-79-7') is None


def test_html_table_and_european_cas_label_are_read():
    item=candidate(dict(title='Technical Data Sheet',url='https://aac-europe.com/example.pdf',text='''
    <table><tr><td>CAS N° :</td><td>578020-40-3 / 27606-09-3</td></tr>
    <tr><td>Odor :</td><td>Floral, magnolia, geranium</td></tr></table>'''),'578020-40-3')
    assert item['value']=='Floral, magnolia, geranium'


def test_markdown_separator_is_not_a_description():
    assert candidate(dict(title='Example CAS 111-15-9',url='https://example.org/111-15-9',text='Odor | ---|---|---'),'111-15-9') is None
