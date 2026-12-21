from tools.enrich_tgsc_profiles import parse_page, persistence_estimate


def test_primary_profile_preserves_conditions_and_ignores_other_suppliers():
    result = parse_page('''<title>Example</title><table><tbody>
      <tr><td>CAS Number:</td><td>78-70-6</td></tr>
      <tr><td>Odor Description:<br>at 10.00 % in DPG.</td><td>floral citrus</td></tr>
      <tr><td>Substantivity:</td><td>12 Hour(s)</td></tr>
      <tr><td>Odor and/or flavor descriptions from others (if found).</td></tr>
      <tr><td>Odor Description:</td><td>different supplier profile</td></tr>
    </tbody></table><p>PubChem related CAS: 98-86-2</p>''')
    assert result['cas'] == {'78-70-6'}
    assert result['profile']['odor description'] == dict(value='floral citrus',conditions='at 10.00 % in DPG.')
    assert result['profile']['substantivity']['value'] == '12 Hour(s)'


def test_single_cell_profile_does_not_turn_smelling_dilution_into_usage():
    result = parse_page('''<table><tr><td class="radw5">Odor Description:
      <span>at 0.01 % in propylene glycol.</span><span>powerful green</span>
      </td></tr></table>
      <p>Recommendation for example flavor usage levels up to: 5.00 % in the fragrance concentrate.</p>
      <p>Food category average usage 20 ppm maximum 100 ppm.</p>''')
    assert result['profile']['odor description']['value'] == 'powerful green'
    assert result['usage'] == []


def test_fragrance_upper_bound_is_not_a_complete_statistical_range():
    result = parse_page('''<p>Recommendation for example usage levels up to:
      12.0000 % in the fragrance concentrate. Safety References:</p>''')
    assert len(result['usage']) == 1
    assert result['usage'][0]['maximum_pct'] == 12
    assert 'minimum_pct' not in result['usage'][0]
    assert 'average_pct' not in result['usage'][0]


def test_prohibition_is_explicit_historical_source_advice():
    result = parse_page('''<p>Recommendation for phenyl acetone usage levels up to:
      PROHIBITED: Should not be used as a fragrance ingredient. Safety References:</p>''')
    claim = result['usage'][0]
    assert claim['maximum_pct'] == 0
    assert claim['kind'] == 'source-reported fragrance prohibition'
    assert 'current IFRA' in claim['limitation']


def test_duration_band_is_an_estimate_not_vendor_note_evidence():
    value = persistence_estimate('72 Hour(s) at 100 %')
    assert value['position'] == 'Mid-Base'
    assert value['method'] == 'Estimated'
    assert value['confidence'] == 'Low'
    assert persistence_estimate('unknown') is None
    assert persistence_estimate('0 hours') is None


def test_manufacturer_intro_and_row_fields_exclude_generic_site_explanations():
    from tools.enrich_cached_vendor_details import extract
    descriptions,fields=extract('''<p class="ingredient-intro">A floral woody material.</p>
      <div class="ingredient-description">Generic sustainability definition.</div>
      <table><tr><td>Use level</td><td>1% - 5%</td></tr>
      <tr><td>Tenacity on blotter</td><td>2 days</td></tr></table>''','Givaudan')
    assert descriptions == ['A floral woody material.']
    assert fields == {'Use level':'1% - 5%','Tenacity on blotter':'2 days'}


def test_vendor_description_ignores_captcha_and_shopping_navigation():
    from tools.enrich_cached_vendor_details import extract
    assert extract('<p>Please verify you are human</p>',"Perfumer's Apprentice") == ([],{})
    descriptions,fields=extract('''<header>Shopping Cart</header>
        <div id="ex1-tabs-1">A rich floral material. View wishlist Other products.</div>''',"Perfumer's Apprentice")
    assert descriptions == ['A rich floral material.']
