from tools.export_missing_usage_scrape_list import normalized
from tools.export_ladanon_category_matches import active_label, research_label
from perfume_studio.services.ingredient_catalogue import normalize_alias


def test_trademark_and_supplier_do_not_hide_aquaflora():
    assert normalized('Aquaflora\u2122') == normalized('Aquaflora')
    assert active_label('Aquaflora\u2122 (IFF)') == active_label('Aquaflora')
    assert normalize_alias('Aquaflora\u2122') == normalize_alias('Aquaflora')
    assert normalize_alias('\u03b1-Ionone') == normalize_alias('Alpha-Ionone')
    assert normalize_alias('\u03b1-Ionone') != normalize_alias('\u03b2-Ionone')


def test_active_label_removes_working_dilution_but_keeps_isomer_words():
    assert active_label('Aquaflora\u2122 (IFF) 10% in DPG') == active_label('Aquaflora')
    assert active_label('Alpha-Ionone') != active_label('Beta-Ionone')
    assert normalized('\u03b1-Ionone') == normalized('Alpha-Ionone')


def test_appended_cas_is_not_part_of_the_material_name():
    assert active_label('Ethyl Linalool, 10339-55-6') == active_label('Ethyl Linalool')
    assert active_label('Ethyl Linalool CAS: 10339-55-6') == active_label('Ethyl Linalool')


def test_research_parent_preserves_structural_position_and_alpha_beta():
    assert research_label('(1R,5R)-Carvyl acetate, 1205-42-1') == research_label('Carvyl acetate')
    assert research_label('Alpha-Ionone') != research_label('Beta-Ionone')
    assert research_label('2-Hexenol') != research_label('3-Hexenol')
