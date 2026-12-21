"""Source-preserving concentrate-dose comparisons, independent of IFRA limits."""
import html
import json
import math
import re
from collections import defaultdict
from perfume_studio.services.ladanon_data import personal_claims,merge_claims,local_claims
from perfume_studio.services.usage_overrides import usage_key,read_override,apply_override
from perfume_studio.services.accords import flatten_recipe
from perfume_studio.services.ingredient_catalogue import cas_numbers,normalize_alias


def number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:return None
    return float(value)


def active_name(name):
    name=str(name or '')
    name=re.sub(r'\s+\d+(?:\.\d+)?\s*%.*$','',name)
    name=re.sub(r'\((?:IFF|Firmenich|dsm-firmenich|Givaudan|Symrise|Fraterworks)\)','',name,flags=re.I)
    return ''.join(normalize_alias(name).split())


def choose_usage(claims,names):
    candidates=[];keys={active_name(n) for n in names}
    for claim in claims:
        if claim.get('basis')!='fragrance concentrate':continue
        if re.search('prohibition|regulatory|IFRA limit',str(claim.get('kind','')),re.I):continue
        maximum=number(claim.get('maximum_pct'));minimum=number(claim.get('minimum_pct'))
        mean=number(claim.get('average_pct'));median=number(claim.get('median_pct'))
        if maximum is None or maximum<=0 or maximum>100:continue
        if minimum is not None and minimum>maximum:continue
        if mean is not None and mean>maximum+0.0051:continue
        if median is not None and median>maximum+0.0051:continue
        complete=(minimum is not None or claim.get('minimum_raw')=='trace') and (mean is not None or median is not None)
        reference=claim.get('identity_specificity') in ('priority-linked material reference','manual material reference')
        exact=active_name(claim.get('product','')) in keys
        provider=str(claim.get('provider',''))
        supplier=provider in ('Fraterworks','Givaudan','dsm-firmenich','IFF','Symrise','Synarome',"Perfumer's Apprentice",'PerfumersWorld')
        scope=claim.get('application_scope','')
        has_iqr=source_iqr(dict(claim,minimum_pct=minimum,maximum_pct=maximum)) is not None
        captured=claim.get('capture_dataset')=='ladanon_rendered_material_page'
        rank=(claim.get('formula_count')==1 or minimum==maximum,not complete,reference,not exact,not has_iqr,scope=='all formula types combined',not captured,not supplier,mean is None,str(claim.get('source','')))
        candidates.append((rank,dict(claim,minimum_pct=minimum,maximum_pct=maximum,average_pct=mean,median_pct=median,exact_material_name=exact)))
    return min(candidates,key=lambda pair:pair[0])[1] if candidates else None


def axis_maximum(maximum, dose):
    """A linear percentage domain covering both the source range and actual dose."""
    peak=max(maximum,dose,1e-12)
    power=10**math.floor(math.log10(peak))
    return min(100,next(step*power for step in (1,2,2.5,5,10,20) if step*power>=peak*1.08))


def source_iqr(usage):
    low=number(usage.get('q1_pct'));high=number(usage.get('q3_pct'))
    if low is None or high is None or low>high:return None
    if high>usage['maximum_pct'] or (usage['minimum_pct'] is not None and low<usage['minimum_pct']):return None
    return low,high


def usage_rows(db,formula_id):
    if not formula_id:return []
    groups={};total=0.0
    for leaf in flatten_recipe(db,formula_id):
        material=leaf.material
        if material is not None and str(material['material_type'] or '').casefold() in ('solvent','functional'):continue
        if leaf.fraction<=0:continue
        total+=leaf.fraction
        identity=material
        if material is not None and material['parent_material_id']:
            identity=db.material_by_id(material['parent_material_id']) or material
        cases=cas_numbers(identity['cas']) if identity is not None else []
        key=('cas',cases[0]) if len(cases)==1 else ('material',int(material['id'])) if material is not None else ('unmatched',leaf.name)
        row=groups.setdefault(key,dict(key=key,names=[],cases=cases,fraction=0.0,contributions=[],identity_id=int(identity['id']) if identity is not None else 0))
        row['fraction']+=leaf.fraction
        if leaf.name not in row['names']:row['names'].append(leaf.name)
        row['contributions'].append(leaf.source)
    all_cases={c for row in groups.values() for c in row['cases']};claims=defaultdict(list)
    if all_cases and db.query("SELECT 1 FROM sqlite_master WHERE name='cas_usage_summary'"):
        marks=','.join('?' for _ in all_cases)
        for record in db.query(f'SELECT cas,evidence_json FROM cas_usage_summary WHERE cas IN ({marks})',tuple(sorted(all_cases))):
            try:claims[record['cas']]=json.loads(record['evidence_json'])
            except (ValueError,TypeError):pass
    for cas,personal in personal_claims(db,all_cases).items():claims[cas]=merge_claims(claims.get(cas,[]),personal)
    local=local_claims(db,{r['identity_id'] for r in groups.values() if not r['cases']})
    rows=[]
    for row in groups.values():
        row['name']=row['names'][0]+(f" + {len(row['names'])-1} stock" if len(row['names'])>1 else '')
        row['dose']=100*row['fraction']/total if total else 0
        row['usage']=choose_usage([c for cas in row['cases'] for c in claims[cas]]+(local.get(row['identity_id'],[]) if not row['cases'] else []),row['names'])
        row['usage']=apply_override(row['usage'],read_override(db,usage_key(row['cases'],row['identity_id'])))
        usage=row['usage'];row['ratio']=row['dose']/usage['maximum_pct'] if usage else None
        if not usage:status='No comparable range'
        elif insufficient(usage):status='Insufficient data'
        elif row['dose']>usage['maximum_pct']+1e-9:status='Overdosed'
        elif usage['minimum_pct'] is not None and row['dose']<usage['minimum_pct']-1e-9:status='Underdosed'
        elif usage['minimum_pct'] is None:status='Below recorded max'
        else:status='Within observed range'
        row['status']=status;rows.append(row)
    return sorted(rows,key=overdose_key)


def insufficient(usage):
    return usage is not None and (usage.get('formula_count') == 1 or
        (usage.get('minimum_pct') is not None and usage['minimum_pct']==usage['maximum_pct']))


def deviation(row):
    """Signed parts per thousand beyond the nearest observed boundary."""
    u=row['usage']
    if not u or insufficient(u):return None
    if row['status']=='Overdosed':return (row['dose']-u['maximum_pct'])*10
    if row['status']=='Underdosed':return (row['dose']-u['minimum_pct'])*10
    return 0


def warning(row):
    value=deviation(row)
    return f'{value:+.3g} ppt' if value else ''


def overdose_key(row):
    value=deviation(row)
    return (0 if value is not None and value>0 else 1 if value==0 else 2 if value is not None else 3,
            -(value or 0),row['name'].casefold())


def percentage(value):return 'Unavailable' if value is None else 'trace' if value==0 else f'{value:.6g}%'


def tooltip(row):
    u=row['usage']
    if not u:return 'No comparable usage data.'
    def parts(value):return 'unavailable' if value is None else 'trace' if value==0 else f'{value*10:.4g} parts'
    minimum='trace' if u.get('minimum_raw')=='trace' and u.get('minimum_pct') is None else parts(u.get('minimum_pct'))
    suffix=f" ({(row['dose']/u['maximum_pct']-1)*100:.3g}% overdose)" if row['status']=='Overdosed' else ''
    lines=[f"Min = {minimum}",f"Max = {parts(u['maximum_pct'])}{suffix}",
           f"Average (mean) = {parts(u.get('average_pct'))}",f"Dose = {parts(row['dose'])}"]
    if insufficient(u):lines.append('(insufficient data)')
    else:lines.append('Box = middle 50% (Q1-Q3)' if source_iqr(u) else 'Quartiles unavailable')
    if u.get('identity_specificity')=='manual material reference':lines.append('Manually linked reference; source identity may differ.')
    if u.get('manual_override'):lines.append('User override; source below is the database reference.')
    line='<br>'.join(lines)
    url=str(u.get('source',''));safe=html.escape(url,quote=True)
    source=f'<a href="{safe}">{safe}</a>' if url.startswith(('https://','http://')) else html.escape(url)
    return line+f'<br>(source: {source})'
