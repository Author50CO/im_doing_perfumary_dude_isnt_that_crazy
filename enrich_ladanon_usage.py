"""Import source-labelled usage statistics from rendered local Ladanon captures."""
import argparse,collections,csv,hashlib,json,math,re,sqlite3,unicodedata,sys
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import unquote,urlsplit
from capture_readiness import Content,inspect_capture
from scrape_paths import DATABASE,LADANON_ARCHIVE

DATASET='ladanon_rendered_material_page'
NUM=r'(\d+(?:[.,]\d+)?)'

def cases(value):
    result=set()
    for first,mid,last in re.findall(r'(?<!\d)(\d{2,7})-(\d{2})-(\d)(?!\d)',value):
        if sum(int(c)*i for i,c in enumerate(reversed(first+mid),1))%10==int(last):result.add(f'{int(first)}-{mid}-{last}')
    return result

def label(value):
    value=re.sub(r'[,;\s]+(?:CAS\s*[:#]?\s*)?\d{2,7}-\d{2}-\d\s*$','',value,flags=re.I)
    value=re.sub(r'\((?:IFF|Givaudan|Firmenich|dsm-firmenich|Symrise|Fraterworks|Takasago)\)','',value,flags=re.I)
    value=re.sub(r'\s+\d+(?:\.\d+)?\s*%.*$','',value)
    value=value.translate(str.maketrans({'™':'','®':'','℠':'','α':'alpha','β':'beta','γ':'gamma','δ':'delta'}))
    value=unicodedata.normalize('NFKD',value).casefold()
    return ' '.join(re.sub('[^a-z0-9]+',' ',''.join(c for c in value if not unicodedata.combining(c))).split())

def dosage_state(claims):
    partial=False
    for c in claims:
        if c.get('basis')!='fragrance concentrate':continue
        flags=[isinstance(c.get('minimum_pct'),(int,float)) or c.get('minimum_raw')=='trace',isinstance(c.get('maximum_pct'),(int,float)),isinstance(c.get('average_pct'),(int,float)) or isinstance(c.get('median_pct'),(int,float))]
        if all(flags):return 'complete'
        partial |= any(flags)
    return 'partial' if partial else 'none'

def coverage(db):
    summaries={c:json.loads(e) for c,e in db.execute('SELECT cas,evidence_json FROM cas_usage_summary')}
    wanted={r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
    return dict(collections.Counter(dosage_state(summaries.get(c,[])) for c in wanted))

def parse_capture(item,path):
    if not inspect_capture(item)['ready']:return None,'incomplete capture'
    text=item.get('content_text') or item['text']
    if re.search(r'FUNCTIONAL MATERIAL|no dose statistics',text,re.I):return None,'functional material; usage not applicable'
    parser=Content();parser.feed(item['html'])
    name=next((h for h in parser.headings if h.strip()),item.get('title',''))
    header=re.split(r'Explore\s+in\s+Formulas',text,1,flags=re.I)[0]
    printed=cases(' '.join(re.findall(r'(?im)^CAS\s+([^\n]+)',header)))
    def single(pattern):
        m=re.search(pattern,text,re.I)
        return float(m[1].replace(',','.')) if m else None
    median=single(r'TYPICAL\s*\(MEDIAN\)\s*'+NUM+r'\s*%')
    mean=single(r'AVERAGE\s*\(MEAN\)\s*'+NUM+r'\s*%')
    span=re.search(r'FULL SPAN\s*\(MIN\s*[-–—]\s*MAX\)\s*'+NUM+r'\s*%\s*[-–—]\s*'+NUM+r'\s*%',text,re.I)
    iqr=re.search(r'CORE RANGE\s*\(IQR\)\s*'+NUM+r'\s*%\s*[-–—]\s*'+NUM+r'\s*%',text,re.I)
    if mean is None or median is None or not span:return None,'missing source statistics'
    minimum,maximum=(float(v.replace(',','.')) for v in span.groups())
    if not all(math.isfinite(x) and 0<=x<=100 for x in (minimum,maximum,mean,median)) or not minimum<=mean<=maximum or not minimum<=median<=maximum:return None,'inconsistent displayed statistics'
    distribution=re.search(r'DOSAGE DISTRIBUTION[^\n]*\(based on\s+([\d,]+)\s+(perfumes?|formulas?)\)',text,re.I)
    if not distribution:return None,'usage population missing'
    count=int(distribution[1].replace(',',''));perfumes=distribution[2].lower().startswith('perfume')
    tables=item.get('tables') or parser.tables
    categories=set()
    for table in tables:
        if not table or len(table[0])<2 or 'NEAT DOSE' not in str(table[0][-1]).upper():continue
        h=str(table[0][0]).upper()
        if h.startswith('PERFUMES'):categories.add('perfumes')
        elif h.startswith('BASES'):categories.add('bases')
        elif h.startswith('PRODUCT FRAGRANCES'):categories.add('product fragrances')
    scope='perfumes' if perfumes else 'bases' if categories=={'bases'} else 'product fragrances' if categories=={'product fragrances'} else 'all formula types combined'
    basis='fragrance concentrate' if scope=='perfumes' else 'bases' if scope=='bases' else 'product fragrance formulas' if scope=='product fragrances' else 'unspecified'
    values=dict(minimum_pct=minimum,maximum_pct=maximum,median_pct=median,average_pct=mean)
    raw=dict(minimum_pct=span[1]+'%',maximum_pct=span[2]+'%',median_pct=str(median)+'%',average_pct=str(mean)+'%')
    if iqr:values.update(q1_pct=float(iqr[1].replace(',','.')),q3_pct=float(iqr[2].replace(',','.')))
    refined=False
    for table in tables:
        if not table or len(table[0])<2 or 'NEAT DOSE' not in str(table[0][-1]).upper():continue
        if perfumes and not str(table[0][0]).upper().startswith('PERFUMES'):continue
        if not perfumes and len(categories)>1:continue
        doses=[]
        for row in table[1:]:
            if len(row)<2 or not re.match(r'^F\s*-\s*\d',str(row[0])):continue
            m=re.fullmatch(NUM+r'\s*%',str(row[-1]).strip())
            if m:doses.append(float(m[1].replace(',','.')))
        if len(doses)==count and doses:
            lo,hi=min(doses),max(doses)
            if abs(lo-minimum)<=0.0051 and abs(hi-maximum)<=0.0051 and lo<=min(mean,median)<=max(mean,median)<=hi:
                values.update(minimum_pct=lo,maximum_pct=hi);refined=(lo,hi)!=(minimum,maximum)
                break
    url=item['url'];mid=unquote(urlsplit(url).path.rsplit('/',1)[-1])
    evidence=dict(values,provider='Ladanon',source=url,product=name,basis=basis,application_scope=scope,
        kind='observed usage statistics from rendered material page',formula_count=count,
        perfume_count=count if perfumes else 0,capture_dataset=DATASET,material_id=mid,
        displayed_summary=raw,precision_note='Transcribed source display values; a rounded zero does not prove a true zero dose.',
        extrema_refined_from_complete_source_table=refined,archive_file='database/ladanon/'+str(path.parent.name)+'/snapshot.json',
        captured_at=item.get('captured_at'),evidence_sha256=hashlib.sha256(json.dumps(item,sort_keys=True,ensure_ascii=False).encode()).hexdigest())
    return dict(url=url,material_id=mid,name=name,source_cas=sorted(printed),scope=scope,evidence=evidence),None

def identities(db):
    products={p:dict(id=p,name=n,source=s,url=u,kind=k,dilution=d,meta=json.loads(m)) for p,n,s,u,k,d,m in db.execute('SELECT id,name,source,url,kind,dilution_pct,metadata_json FROM catalogue_products')}
    ids=collections.defaultdict(set);aliases=collections.defaultdict(set)
    for p,c in db.execute("SELECT product_id,identifier FROM catalogue_identifiers WHERE scheme='CAS' AND role NOT IN ('solvent','component','manufacturer alternate')"):ids[p].add(c)
    for p,a in db.execute('SELECT product_id,alias FROM catalogue_aliases'):aliases[label(a)].add(p)
    for p,row in products.items():aliases[label(row['name'])].add(p)
    reviews={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_ladanon_materials'").fetchone():
        reviews={mid:dict(name=n,status=s,cases=json.loads(c),products=json.loads(p),evidence=json.loads(e)) for mid,n,s,c,p,e in db.execute('SELECT material_id,name,identity_status,cas_json,product_ids_json,identity_evidence_json FROM catalogue_ladanon_materials')}
    wanted={r[0] for r in db.execute("SELECT DISTINCT identifier FROM catalogue_identifiers WHERE scheme='CAS'")}
    return products,ids,aliases,reviews,wanted

def match_record(record,context,priority=None):
    products,ids,aliases,reviews,wanted=context;printed=set(record['source_cas']);named=aliases.get(label(record['name']),set())
    if priority and record['url'] in priority:
        links=priority[record['url']];matched={x['cas'] for x in links}&wanted
        pids={pid for pid in products if ids[pid]&matched}
        return dict(cas=sorted(matched),product_ids=sorted(pids),method='Saved priority CAS-to-Ladanon-page mapping',source_cas=sorted(printed),
                    direct_cas=sorted(matched&printed),reference_cas=sorted(matched-printed),
                    priority_links=[{k:x.get(k,'') for k in ('cas','material','match_status','matched_synonyms','notes')} for x in links])
    # The historical priority queue is an override, not a whitelist: newer captures
    # can still use their printed CAS or an independently verified exact identity.
    matched=set();reason='unresolved identity; named-page statistics retained'
    if len(printed)==1:
        matched=printed&wanted;reason='CAS explicitly printed on material page' if matched else 'printed CAS is outside current DB'
    elif len(printed)>1:
        for pid in named:
            if products[pid]['kind']=='natural' and products[pid]['source'] in ('Fraterworks','PerfumersWorld',"Perfumer's Apprentice",'The Good Scents Company','Givaudan','IFF','Symrise','dsm-firmenich') and printed<=ids[pid]:
                matched=printed&wanted;reason='Natural-material CAS set corroborated by an exact supplier synonym';break
        if not matched:reason='Multiple printed CAS; dosage retained at named-material level'
    else:
        review=reviews.get(record['material_id'],{})
        trusted=review.get('status','').startswith(('supplier-linked CAS','PubChem exact-name CAS','web-verified CAS','verified cached chemical-name CAS','archive CAS'))
        if trusted and len(review.get('cases',[]))==1 and label(review.get('name',''))==label(record['name']):
            matched=set(review['cases'])&wanted;reason='Existing source-verified Ladanon identity; detail page omits CAS'
        if not matched:
            unique={c for pid in named if products[pid]['kind'] in ('chemical','natural') and len(ids[pid])==1 for c in ids[pid]}
            if len(unique)==1:matched=unique;reason='Exact catalogue synonym with one unambiguous active CAS; page omits CAS'
    pids={pid for pid in named if (matched and ids[pid]&matched) or (not printed and products[pid]['kind']=='blend')}
    return dict(cas=sorted(matched),product_ids=sorted(pids),method=reason,source_cas=sorted(printed),direct_cas=sorted(matched),reference_cas=[])

def same_capture(claim,record):return claim.get('capture_dataset')==DATASET and claim.get('source')==record['url'] and claim.get('application_scope')==record['scope']

def import_usage(database,archive,apply=False,priority_file=None,progress=None):
    parsed=[];counts=collections.Counter();skipped=[]
    priority=collections.defaultdict(list) if priority_file else None
    if priority_file:
        with Path(priority_file).open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                for url in row['ladanon_material_urls'].splitlines():priority[url].append(row)
    paths=sorted(Path(archive).glob('formulas__material__*/snapshot.json'))
    for index,path in enumerate(paths,1):
        if progress and (index==1 or index%25==0 or index==len(paths)):progress(f'Reading material captures: {index}/{len(paths)}')
        item={}
        try:
            item=json.loads(path.read_text(encoding='utf8'))
            if not isinstance(item,dict):raise ValueError('Capture is not an object')
            record,error=parse_capture(item,path)
        except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
            error='unreadable or invalid capture';record=None
            skipped.append(dict(path=str(path),reason=error,detail=str(exc)))
            counts[error]+=1;continue
        if error:counts[error]+=1;skipped.append(dict(url=item.get('url'),path=str(path),reason=error));continue
        parsed.append(record)
    counts['captures scanned']=len(paths)
    counts['pages with source quartiles']=sum('q1_pct' in r['evidence'] and 'q3_pct' in r['evidence'] for r in parsed)
    if progress:progress(f'Matching {len(parsed)} usable material pages against the database...')
    backup=None
    with closing(sqlite3.connect(database)) as db:
        context=identities(db);before=coverage(db);plans=[]
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue_ladanon_capture_usage'").fetchone()
        # A refreshed missing-data queue must not erase mappings already used
        # successfully: enriched CAS naturally disappear from that queue.
        if exists and priority is not None:
            for url,raw in db.execute('SELECT url,match_json FROM catalogue_ladanon_capture_usage'):
                for link in json.loads(raw).get('priority_links',[]):
                    if not any(row['cas']==link['cas'] for row in priority[url]):priority[url].append(link)
        for record in parsed:
            match=match_record(record,context,priority);record['match']=match
            record['evidence'].update(cas_numbers=match['cas'],identity_status=match['method'],source_cas_numbers=record['source_cas'])
            counts['parsed material pages']+=1;counts['population: '+record['scope']]+=1
            counts['pages mapped to CAS' if match['cas'] else 'pages retained without CAS-level transfer']+=1
            old=db.execute('SELECT evidence_json,match_json FROM catalogue_ladanon_capture_usage WHERE url=? AND scope=?',(record['url'],record['scope'])).fetchone() if exists else None
            record['changed']=not old or json.loads(old[0])!=record['evidence'] or json.loads(old[1])!=match
            if record['changed']:plans.append(record)
        counts['new or updated page populations']=len(plans)
        if progress:progress(f'{len(plans)} new or changed page populations; '+('applying updates...' if apply else 'preview only.'))
        if apply and plans:
            backup_dir=Path(database).parent/('database/_backups' if (Path(database).parent/'perfumery_scrape_bundle.json').exists() else '_backups');backup_dir.mkdir(exist_ok=True,parents=True)
            backup=backup_dir/(Path(database).stem+'_before_ladanon_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.sqlite')
            with closing(sqlite3.connect(backup)) as out:db.backup(out)
            db.execute('''CREATE TABLE IF NOT EXISTS catalogue_ladanon_capture_usage(
                url TEXT,scope TEXT,material_id TEXT,name TEXT,cas_json TEXT,evidence_json TEXT,match_json TEXT,PRIMARY KEY(url,scope))''')
            summaries={c:json.loads(e) for c,e in db.execute('SELECT cas,evidence_json FROM cas_usage_summary')}
            guidance={c:json.loads(e) for c,e in db.execute('SELECT cas,evidence_json FROM cas_use_guidance')}
            for record in plans:
                evidence=record['evidence'];match=record['match'];key=record['url']+'#captured-'+record['scope'].replace(' ','-')
                oldrow=db.execute('SELECT match_json FROM catalogue_ladanon_capture_usage WHERE url=? AND scope=?',(record['url'],record['scope'])).fetchone()
                prior=json.loads(oldrow[0]) if oldrow else dict(cas=[],product_ids=[])
                impacted=set(prior['cas'])|set(match['cas'])
                db.execute('DELETE FROM catalogue_external_usage WHERE source=?',(key,))
                for cas in impacted:
                    claims=[c for c in summaries.get(cas,[]) if not same_capture(c,record)]
                    guide=[c for c in guidance.get(cas,[]) if not same_capture(c,record)]
                    if cas in match['cas']:
                        claim=cas_evidence(evidence,match,cas)
                        claims.append(claim);guide.append(dict(claim,priority=2))
                        db.execute('INSERT OR REPLACE INTO catalogue_external_usage VALUES(?,?,?)',(cas,key,json.dumps(claim,ensure_ascii=False)))
                    summaries[cas]=claims;guidance[cas]=guide
                    db.execute('INSERT OR REPLACE INTO cas_usage_summary VALUES(?,?)',(cas,json.dumps(claims,ensure_ascii=False)))
                    db.execute('INSERT OR REPLACE INTO cas_use_guidance VALUES(?,?,?)',(cas,'source collected' if guide else 'no published use level collected',json.dumps(guide,ensure_ascii=False)))
                for pid in set(prior['product_ids'])|set(match['product_ids']):
                    if pid not in context[0]:continue
                    meta=context[0][pid]['meta'];claims=[c for c in meta.get('use_level_evidence',[]) if not same_capture(c,record)]
                    product_cases=context[1][pid]&set(match['cas'])
                    product_claim=cas_evidence(evidence,match,next(iter(product_cases))) if len(product_cases)==1 else evidence
                    if pid in match['product_ids']:claims.append(product_claim)
                    meta['use_level_evidence']=claims
                    summary=[c for c in meta.get('usage_summary',[]) if not same_capture(c,record)]
                    if pid in match['product_ids']:summary.append(dict(product_claim,product_id=pid,supplied_dilution_pct=context[0][pid]['dilution']))
                    meta['usage_summary']=summary
                    db.execute('UPDATE catalogue_products SET metadata_json=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),pid))
                db.execute('INSERT OR REPLACE INTO catalogue_ladanon_capture_usage VALUES(?,?,?,?,?,?,?)',(record['url'],record['scope'],record['material_id'],record['name'],json.dumps(match['cas']),json.dumps(evidence,ensure_ascii=False),json.dumps(match,ensure_ascii=False)))
            digest=hashlib.sha256(json.dumps([r['evidence'] for r in plans],sort_keys=True).encode()).hexdigest()[:12]
            db.execute("UPDATE catalogue_meta SET value=value||? WHERE key='version'",('-ladanon-captures-'+digest,));db.commit()
            assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        after=coverage(db)
        return dict(applied=apply,database=str(database),backup=str(backup) if backup else None,counts=dict(counts),before=before,after=after,records=parsed,skipped=skipped)

def cas_evidence(evidence,match,cas):
    reference=cas in match.get('reference_cas',[])
    return dict(evidence,cas_numbers=[cas],identity_specificity='priority-linked material reference' if reference else 'direct CAS',
                target_cas=cas,priority_mapping_evidence=[x for x in match.get('priority_links',[]) if x['cas']==cas],
                identity_note='The range belongs to the priority-linked source material. Source CAS/grade differs or is absent; this does not merge chemical identities.' if reference else 'Source CAS matches the target CAS.')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=DATABASE);p.add_argument('--archive',type=Path,default=LADANON_ARCHIVE);p.add_argument('--apply',action='store_true');p.add_argument('--output',type=Path);p.add_argument('--priority-list',type=Path);p.add_argument('--progress',action='store_true');p.add_argument('--summary',action='store_true');args=p.parse_args()
    if not args.database.is_file():p.error('Database does not exist: '+str(args.database))
    if not args.archive.is_dir():p.error('Archive folder does not exist: '+str(args.archive))
    if args.progress:
        print('Database: '+str(args.database),flush=True);print('Archive: '+str(args.archive),flush=True)
    priority_file=args.priority_list or (args.archive/'_queue_inputs/missing_complete_usage.csv')
    if not priority_file.exists():priority_file=Path(__file__).resolve().parent/'output/ladanon_usage_review/missing_complete_usage.csv'
    if not priority_file.exists():raise SystemExit('Priority CAS-to-page list is missing. Supply --priority-list with the saved mapping CSV.')
    report=import_usage(args.database,args.archive,args.apply,priority_file,progress=(lambda message:print(message,flush=True)) if args.progress else None)
    output=args.output or args.archive/'_enrichment';output.mkdir(exist_ok=True,parents=True)
    (output/'usage_import_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    rows=[]
    for r in report['records']:
        e=r['evidence'];m=r['match'];rows.append(dict(name=r['name'],cas='; '.join(m['cas']),source_cas='; '.join(r['source_cas']),scope=r['scope'],minimum=e['minimum_pct'],maximum=e['maximum_pct'],median=e['median_pct'],average=e['average_pct'],q1=e.get('q1_pct'),q3=e.get('q3_pct'),identity=m['method'],url=r['url']))
    if rows:
        with (output/'material_usage.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    priority_rows=[]
    for record in report['records']:
        for cas in record['match']['cas']:
            evidence=cas_evidence(record['evidence'],record['match'],cas)
            priority_rows.append(dict(cas=cas,source_material=record['name'],source_cas='; '.join(record['source_cas']),
                scope=record['scope'],minimum=evidence['minimum_pct'],maximum=evidence['maximum_pct'],median=evidence['median_pct'],average=evidence['average_pct'],
                q1=evidence.get('q1_pct'),q3=evidence.get('q3_pct'),identity=evidence['identity_specificity'],source=record['url']))
    if priority_rows:
        with (output/'priority_cas_usage.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(priority_rows[0]));w.writeheader();w.writerows(priority_rows)
    if args.summary:
        counts=report['counts'];before=report['before'];after=report['after']
        print('\n'+('ENRICHMENT COMPLETE' if args.apply else 'PREVIEW - DATABASE UNCHANGED'))
        print(f"Captures scanned: {counts.get('captures scanned',0):,}")
        print(f"Usable pages: {counts.get('parsed material pages',0):,}; with source quartiles: {counts.get('pages with source quartiles',0):,}")
        print(f"New/changed populations: {counts.get('new or updated page populations',0):,}; skipped captures: {len(report['skipped']):,}")
        print(f"Complete usage CAS: {before.get('complete',0):,} -> {after.get('complete',0):,}")
        print(f"Partial: {after.get('partial',0):,}; no usage: {after.get('none',0):,}")
        if report.get('backup'):print('Backup: '+report['backup'])
        print('Reports (including Q1/Q3 and skipped-page reasons): '+str(output))
        print('Scraped sources remain separate. Manual usage overrides are not modified.')
    else:print(json.dumps({k:v for k,v in report.items() if k not in ('records','skipped')},indent=2))

if __name__=='__main__':main()
