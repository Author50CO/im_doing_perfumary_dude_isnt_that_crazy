"""Accords are recipes with a premixed stock identity and transparent constituents."""
from dataclasses import dataclass
from collections import defaultdict


@dataclass
class Constituent:
    material: object | None
    name: str
    fraction: float
    source: str


def _snapshot(db,root_id=None):
    recipes={row['id']:row for row in db.query('SELECT id,name,kind FROM formulas')}
    materials={row['id']:row for row in db.list_materials()}
    items=defaultdict(list)
    for row in db.query("SELECT fi.* FROM formula_items fi JOIN formulas f ON f.id=fi.formula_id WHERE (f.kind='accord' OR f.id=?) AND COALESCE(fi.disabled,0)=0 AND fi.parts>0 ORDER BY fi.sort_order,fi.id",(root_id,)):
        items[row['formula_id']].append(row)
    return recipes,materials,items


def flatten_recipe(db,formula_id,fraction=1.0,path=(),seen=(),_cache=None):
    cache=_cache if _cache is not None else _snapshot(db,formula_id)
    recipes,materials,items=cache
    if formula_id in seen:raise ValueError('An accord cannot contain itself, directly or through another accord.')
    recipe=recipes.get(formula_id)
    if not recipe:raise ValueError('The accord recipe no longer exists.')
    path=(*path,recipe['name']);seen=(*seen,formula_id)
    rows=items.get(formula_id,[])
    total=sum(float(row['parts']) for row in rows)
    if total<=0:return [Constituent(None,recipe['name'],fraction,' → '.join(path))] if recipe['kind']=='accord' else []
    result=[]
    for row in rows:
        weight=fraction*float(row['parts'])/total
        material=materials.get(row['material_id'])
        name=(material['name'] if material else row['material_name'] or row['original_material_name']) or 'Unmatched ingredient'
        if material and material['accord_formula_id'] is not None:
            result.extend(flatten_recipe(db,int(material['accord_formula_id']),weight,path,seen,cache))
        else:result.append(Constituent(material,name,weight,' → '.join((*path,name))))
    return result


def dependencies(db,formula_id,seen=None,_cache=None):
    cache=_cache if _cache is not None else _snapshot(db,formula_id)
    seen=set() if seen is None else seen
    if formula_id in seen:return seen
    seen.add(formula_id)
    for row in cache[2].get(formula_id,[]):
        material=cache[1].get(row['material_id'])
        if material and material['accord_formula_id'] is not None:dependencies(db,int(material['accord_formula_id']),seen,cache)
    return seen


def validate_accord_links(db,formula_id,material_ids):
    cache=_snapshot(db,formula_id)
    for mid in material_ids:
        material=cache[1].get(mid)
        if material and material['accord_formula_id'] is not None and formula_id in dependencies(db,int(material['accord_formula_id']),_cache=cache):
            raise ValueError('An accord cannot contain itself, directly or through another accord.')


def sync_accord_materials(db):
    status={}
    recipes=db.query("SELECT id,name FROM formulas WHERE kind='accord'")
    if not recipes:return status
    stocks={row['accord_formula_id']:int(row['id']) for row in db.query('SELECT id,accord_formula_id FROM materials WHERE accord_formula_id IS NOT NULL')}
    for recipe in recipes:
        if recipe['id'] not in stocks:stocks[recipe['id']]=db.execute("INSERT INTO materials(name,material_type,accord_formula_id,concentration_pct,predilutions) VALUES(?,'accord',?,100,'100')",(recipe['name'],recipe['id']))
    cache=_snapshot(db)
    for recipe in recipes:
        mid=stocks[recipe['id']]
        error=''
        try:
            leaves=flatten_recipe(db,recipe['id'],_cache=cache)
            valid=all(leaf.material is not None for leaf in leaves)
            rate=sum(leaf.fraction*max(0.0,float(leaf.material['unit_cost_per_g'] or 0)) for leaf in leaves if leaf.material is not None)
            if not valid:error='Accord contains empty or unmatched ingredients.'
        except ValueError as exc:valid=False;rate=0.0;error=str(exc)
        current=cache[1][mid]
        if current['name']!=recipe['name'] or abs(float(current['unit_cost_per_g'] or 0)-rate)>1e-10:
            db.execute('UPDATE materials SET name=?,unit_cost_per_g=? WHERE id=?',(recipe['name'],rate,mid))
        status[mid]={'accord_available':valid,'accord_error':error,'accord_dependencies':tuple(sorted(dependencies(db,recipe['id'],_cache=cache)))}
    return status


def editor_materials(db):
    status=sync_accord_materials(db)
    return [{**dict(row),**status.get(int(row['id']),{})} for row in db.list_materials()]


def convert_to_accord(db,formula_id):
    db.execute("UPDATE formulas SET kind='accord',fragrance_load_pct=100 WHERE id=?",(formula_id,))
    sync_accord_materials(db)


def unresolved_constituents(db,formula_id):
    return [leaf for leaf in flatten_recipe(db,formula_id) if leaf.material is None or not str(leaf.material['cas'] or '').strip()]
