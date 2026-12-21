from tools.enrich_iff_verified_pages import parse


def test_iff_impact_vector_and_trace_recommendation_are_not_invented_statistics():
    value=parse(dict(url='https://www.iff.com/scent/ingredients-compendium/example/',text='''# Example

Olfactive Description:

Woody and floral.

Note Impact:

Top High
Heart High
Base High

## More Information

Substantivity:

>48 hours

Typical Use Level:

Traces to 2%

CAS Number:

33704-61-9

Chemical Formula:

C14H22O

Product | Performance | Stability
'''))
    assert value['description']=='Woody and floral.'
    assert value['impact']=={'Top':'High','Heart':'High','Base':'High'}
    assert value['cas']==['33704-61-9']
    assert value['usage']['minimum_raw']=='trace' and value['usage']['maximum_pct']==2
    assert value['usage']['basis']=='unspecified'
    assert 'average_pct' not in value['usage'] and 'median_pct' not in value['usage']
