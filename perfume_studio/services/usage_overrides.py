"""User usage edits, kept separate from replaceable catalogue evidence."""
import json
import math
from perfume_studio.services.ingredient_catalogue import cas_numbers

FIELDS=('minimum_pct','maximum_pct','average_pct','median_pct','q1_pct','q3_pct')


def usage_key(cases,material_id):
    return 'cas:'+ ';'.join(sorted(set(cases))) if cases else f'material:{material_id}'


def database_usage(db,cases,names,material_id=None):
    from perfume_studio.services.usage_analysis import choose_usage
    from perfume_studio.services.ladanon_data import local_claims
    if not cases:return choose_usage(local_claims(db).get(material_id,[]),names)
    if not db.query("SELECT 1 FROM sqlite_master WHERE name='cas_usage_summary'"):return None
    marks=','.join('?' for _ in cases);claims=[]
    for row in db.query(f'SELECT evidence_json FROM cas_usage_summary WHERE cas IN ({marks})',tuple(cases)):
        try:claims.extend(json.loads(row['evidence_json']))
        except (ValueError,TypeError):pass
    from perfume_studio.services.ladanon_data import personal_claims,merge_claims
    for cas,personal in personal_claims(db,cases).items():claims=merge_claims(claims,personal)
    return choose_usage(claims,names)


def read_override(db,key):
    if not db.query("SELECT 1 FROM sqlite_master WHERE name='usage_overrides'"):return {}
    rows=db.query('SELECT values_json FROM usage_overrides WHERE usage_key=?',(key,))
    if not rows:return {}
    try:return {k:v for k,v in json.loads(rows[0]['values_json']).items() if k in FIELDS}
    except (ValueError,TypeError,AttributeError):return {}


def validate_usage(values):
    for key in FIELDS:
        v=values.get(key)
        if v is not None and (isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=100):
            raise ValueError('Usage must be between 0 and 1,000 parts, or blank for unavailable.')
    lo=values.get('minimum_pct');hi=values.get('maximum_pct')
    if hi is not None and hi<=0:raise ValueError('Maximum must be greater than zero.')
    if lo is not None and hi is not None and lo>hi:raise ValueError('Minimum cannot exceed maximum.')
    q1,q3=values.get('q1_pct'),values.get('q3_pct')
    if (q1 is None)!=(q3 is None):raise ValueError('Enter both middle-50% bounds, or leave both blank.')
    if q1 is not None and q1>q3:raise ValueError('Middle-50% lower bound cannot exceed its upper bound.')
    for key in ('average_pct','median_pct','q1_pct','q3_pct'):
        v=values.get(key)
        if v is not None and ((lo is not None and v<lo-1e-9) or (hi is not None and v>hi+1e-9)):
            raise ValueError('Mean, median and middle-50% bounds must lie within min-max.')
    median=values.get('median_pct')
    if median is not None and q1 is not None and not q1-1e-9<=median<=q3+1e-9:
        raise ValueError('Median must lie within the middle 50%.')


def write_override(db,key,values):
    if values:
        db.execute('INSERT OR REPLACE INTO usage_overrides(usage_key,values_json) VALUES(?,?)',(key,json.dumps(values)))
    else:db.execute('DELETE FROM usage_overrides WHERE usage_key=?',(key,))


def apply_override(base,values):
    if not values:return base
    result=dict(base or {});result.update(values)
    if result.get('maximum_pct') is None or result['maximum_pct']<=0:return None
    for key in FIELDS:result.setdefault(key,None)
    result.pop('formula_count',None)
    if 'minimum_pct' in values:result.pop('minimum_raw',None)
    result['manual_override']=True
    result['database_provider']=result.get('provider','')
    result['provider']='Manual usage override'
    return result
