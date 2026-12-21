"""Read-only coverage audit with explicit product, CAS and archive denominators."""
import collections
import csv
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTIVE_FIELDS = {'Supplier product description','Odour profile','Odor description',
    'Odor Description','Manufacturer olfactive description','Manufacturer odor description',
    'Organoleptic Description'}


def dosage_state(claims):
    partial = False
    for claim in claims:
        if claim.get('basis') != 'fragrance concentrate':
            continue
        fields = [isinstance(claim.get('minimum_pct'), (int,float)) or claim.get('minimum_raw') == 'trace',
                  isinstance(claim.get('maximum_pct'), (int,float)),
                  isinstance(claim.get('median_pct'), (int,float)) or isinstance(claim.get('average_pct'), (int,float))]
        if all(fields):
            return 'complete'
        partial = partial or any(fields)
    return 'partial' if partial else 'none'


def main():
    with sqlite3.connect(ROOT / 'data/ingredient_catalogue.sqlite') as db:
        ids = collections.defaultdict(set)
        for pid,cas in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')"):
            ids[pid].add(cas)
        cas_claims = {cas:json.loads(raw) for cas,raw in db.execute('SELECT cas,evidence_json FROM cas_usage_summary')}
        products = []
        no_cas = []
        stats = collections.Counter()
        descriptions_by_cas = collections.defaultdict(set)
        strong_notes_by_cas = collections.defaultdict(set)
        full_text_count = 0
        for pid,name,source,kind,url,raw in db.execute('SELECT id,name,source,kind,url,metadata_json FROM catalogue_products'):
            meta = json.loads(raw)
            cases = ids.get(pid,set())
            stats['total_products'] += 1
            stats['has_identity_cas' if cases else 'no_identity_cas'] += 1
            if not cases:
                stats['casless_'+kind] += 1
                no_cas.append(dict(name=name,source=source,kind=kind,url=url))
            evidence = meta.get('odor_profile_evidence', [])
            described = any(item.get('field') in DESCRIPTIVE_FIELDS and str(item.get('value','')).strip()
                            and item.get('source') for item in evidence)
            full_text = any(item.get('field') == 'Supplier product description' and str(item.get('value','')).strip()
                            and item.get('source') for item in evidence)
            full_text_count += bool(full_text)
            stats['has_vendor_description' if described else 'no_vendor_description'] += 1
            if described:
                for cas in cases:
                    descriptions_by_cas[cas].add(pid)
            suggestion = meta.get('note_suggestion', {})
            strong = bool(suggestion.get('method') == 'Vendor sourced' and suggestion.get('confidence') == 'High'
                          and suggestion.get('source') and suggestion.get('position'))
            if strong:
                stats['strong_vendor_note'] += 1
                for cas in cases:
                    strong_notes_by_cas[cas].add(suggestion['position'])
            elif suggestion.get('method') == 'Estimated':
                stats['estimated_note'] += 1
                stats['generic_midpoint_fallback'] += suggestion.get('reason','').startswith('Provisional midpoint')
            else:
                stats['no_note_suggestion'] += 1
            direct = meta.get('use_level_evidence', [])
            direct_state = dosage_state(direct)
            stats['direct_usage_'+direct_state] += 1
            # CAS sharing is only applied to undiluted chemical/natural product identities.
            effective = list(direct)
            if kind in ('chemical','natural') and len(cases) == 1:
                effective += cas_claims.get(next(iter(cases)), [])
            state = dosage_state(effective)
            stats['usage_'+state] += 1
            products.append(dict(name=name,source=source,kind=kind,cas='; '.join(sorted(cases)),
                usage=state,direct_usage=direct_state,vendor_description=described,
                note_evidence='vendor sourced' if strong else suggestion.get('method','none'),url=url))
        all_cas = {r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
        cas_stats = collections.Counter(total_unique_cas=len(all_cas))
        for cas in all_cas:
            cas_stats['usage_'+dosage_state(cas_claims.get(cas,[]))] += 1
            direct=dosage_state([x for x in cas_claims.get(cas,[]) if x.get('identity_specificity')!='priority-linked material reference'])
            cas_stats['usage_complete_direct_cas']+=direct=='complete'
            cas_stats['usage_complete_priority_reference_only']+=direct!='complete' and dosage_state(cas_claims.get(cas,[]))=='complete'
            cas_stats['has_vendor_description' if descriptions_by_cas.get(cas) else 'no_vendor_description'] += 1
            if len(strong_notes_by_cas.get(cas,set())) == 1:
                cas_stats['vendor_note_consensus'] += 1
            elif strong_notes_by_cas.get(cas):
                cas_stats['conflicting_vendor_note_positions'] += 1
            else:
                cas_stats['no_strong_vendor_note'] += 1
        archive_statuses = dict(db.execute('SELECT identity_status,count(*) FROM catalogue_ladanon_materials GROUP BY identity_status'))
        archive_cas = sum(bool(json.loads(raw)) for raw, in db.execute('SELECT cas_json FROM catalogue_ladanon_materials'))
        archive_no_cas_statuses = collections.Counter()
        for status,raw in db.execute('SELECT identity_status,cas_json FROM catalogue_ladanon_materials'):
            if not json.loads(raw):
                archive_no_cas_statuses[status] += 1
        report = dict(product_records=dict(stats),unique_cas=dict(cas_stats),
            full_supplier_product_descriptions=full_text_count,
            archive=dict(total=2072,with_cas=archive_cas,without_cas=2072-archive_cas,
                         statuses=archive_statuses,casless_statuses=dict(archive_no_cas_statuses),
                         usage_records=db.execute('SELECT count(*) FROM catalogue_product_usage').fetchone()[0]))
        (ROOT/'output/catalogue_coverage_report.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        def pct(value,total):return f'{value:,} ({value/total:.1%})'
        n=stats['total_products']; nc=len(all_cas)
        lines=['# Current catalogue coverage', '',
            f'Main catalogue: **{n:,} source/product records**, representing **{nc:,} unique CAS**. Supplier records overlap; the Ladanon archive is an additional overlapping collection, not extra distinct chemicals.', '',
            '## CAS', '',
            f"With ingredient/active CAS: {pct(stats['has_identity_cas'],n)}. Without: {pct(stats['no_identity_cas'],n)}.",
            f"CAS-less bases/blends: {stats['casless_blend']:,} of {stats['no_identity_cas']:,} CAS-less records.", '',
            '## Usage', '',
            'Complete = a minimum (including explicitly reported trace), maximum, and median or average within one sourced evidence set. Fragrance-concentrate basis only; source-reported prohibitions are partial upper-bound information, not recommended statistical dosage ranges.', '',
            '| Coverage | Product records, including eligible shared CAS evidence | Unique CAS |',
            '|---|---:|---:|']
        for state in ('complete','partial','none'):
            lines.append(f"| {state.title()} | {pct(stats['usage_'+state],n)} | {pct(cas_stats['usage_'+state],nc)} |")
        lines += ['', '## Descriptions', '',
            f"Sourced description/odour profile: {pct(stats['has_vendor_description'],n)} product records; {pct(cas_stats['has_vendor_description'],nc)} unique CAS.",
            f"Without sourced descriptions: {pct(stats['no_vendor_description'],n)} product records; {pct(cas_stats['no_vendor_description'],nc)} unique CAS.", '',
            '## Note suggestions', '',
            f"Explicit vendor/manufacturer classifications: {pct(stats['strong_vendor_note'],n)} records. Estimated labels: {pct(stats['estimated_note'],n)} records.",
            f"Generic provisional Mid fallback: {stats['generic_midpoint_fallback']:,} records. Substantivity-derived positions are estimates and are not counted as vendor note classifications.",
            f"Unique CAS with agreeing vendor positions: {pct(cas_stats['vendor_note_consensus'],nc)}. Conflicting positions: {pct(cas_stats['conflicting_vendor_note_positions'],nc)}. No strong vendor position: {pct(cas_stats['no_strong_vendor_note'],nc)}.", '',
            '## Ladanon archive', '',
            f"{report['archive']['usage_records']:,} named non-functional material dosage records retained from {report['archive']['total']:,} archive entries. CAS-less product data is retained by material name; no fictional CAS or missing dosage values are generated.", '',
            'See catalogue_coverage_report.json and catalogue_coverage_by_product.csv for exact counts and record-level evidence. Personal inventory is excluded.']
        (ROOT/'output/catalogue_coverage_report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
        for filename,rows in [('catalogue_coverage_by_product.csv',products),('catalogue_without_cas.csv',no_cas)]:
            with (ROOT/'output'/filename).open('w',newline='',encoding='utf-8-sig') as stream:
                writer=csv.DictWriter(stream,fieldnames=tuple(rows[0]));writer.writeheader();writer.writerows(rows)
        print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
