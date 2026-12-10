"""Manual CAS entry is identifier assignment, never another name-search workflow."""
import re
from perfume_studio.services.ingredient_catalogue import cas_numbers,search_catalogue


def manual_cas_assignment(db,value,material_name=''):
    raw=str(value or '').strip()
    numbers=cas_numbers(raw)
    if not re.fullmatch(r'\d{2,10}-\d{2}-\d',raw) or len(numbers)!=1:
        raise ValueError('Enter one valid CAS number, including its check digit.')
    cas=numbers[0]
    matches=search_catalogue(db,cas=cas,limit=1)
    if not matches:
        # The app can also use a user-imported IFRA dataset.
        for row in db.query('SELECT name,cas_numbers FROM ifra_standards'):
            if cas in cas_numbers(row['cas_numbers']):
                matches=[{'principal_name':row['name'],'source':'IFRA'}];break
    known=bool(matches)
    return {'cas':cas,'known':known,'display_name':material_name or cas,
            'principal_name':material_name or cas,'reference_name':matches[0]['principal_name'] if known else '',
            'source':'Manual CAS — local reference match' if known else 'Unknown CAS',
            'notes':'CAS matched directly; the Inventory name is retained.' if known else 'Not in the local reference; retained as entered.',
            'confidence':1.0,'score':1.0,'match_type':'manual CAS'}


def unique_cas_candidates(rows):
    """Different names/sources for the same identifier need only one choice."""
    grouped={}
    for row in sorted(rows,key=lambda r:-r.get('score',0)):
        key=tuple(sorted(cas_numbers(row.get('cas',''))))
        if not key:continue
        if key not in grouped:
            grouped[key]=dict(row);grouped[key]['aliases']=[row.get('display_name','')]
        elif row.get('display_name') not in grouped[key]['aliases']:
            grouped[key]['aliases'].append(row['display_name'])
    return list(grouped.values())
