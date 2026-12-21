"""Audit/repair early loading captures without deleting original evidence."""
import argparse
import json
import shutil
from datetime import datetime,timezone
from pathlib import Path
from capture_readiness import Content,inspect_capture
from scrape_paths import LADANON_ARCHIVE
from watch_ladanon_tabs import Archive,atomic_write


def repair(folder,apply=False):
    archive=Archive(folder);folder=archive.folder
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    counts=dict(captures_examined=0,latest_complete=0,latest_incomplete=0,latest_restored_from_first=0,primary_snapshots_corrected=0)
    pending=[x['url'] for x in archive.manifest.get('pages',[]) if x.get('capture_status')=='needs_recapture' and x.get('url') not in archive.index];details=[]
    for file in list(folder.glob('*/snapshot.json')):
        item=json.loads(file.read_text(encoding='utf8'));directory=file.parent
        latest=inspect_capture(item);counts['captures_examined']+=1
        first_html=directory/'page_0001.html';first_txt=directory/'page_0001.txt'
        first=dict(url=item['url'],title=item.get('title',''),html=first_html.read_text(encoding='utf8',errors='replace') if first_html.exists() else '',text=first_txt.read_text(encoding='utf8',errors='replace') if first_txt.exists() else '')
        original=inspect_capture(first)
        rejected=directory/'_incomplete'/stamp
        def preserve(names,move=False):
            rejected.mkdir(parents=True,exist_ok=True)
            for name in names:
                source=directory/name
                if source.is_file():
                    if move:source.replace(rejected/name)
                    else:shutil.copy2(source,rejected/name)
        if latest['ready']:
            counts['latest_complete']+=1
            if not original['ready']:
                counts['primary_snapshots_corrected']+=1
                if apply:
                    preserve(['page_0001.html','page_0001.txt','tables.json'])
                    atomic_write(first_html,item['html']);atomic_write(first_txt,item['text'])
                    atomic_write(directory/'tables.json',json.dumps(item.get('tables',[]),ensure_ascii=False,indent=2))
            if apply:
                item['capture_readiness']=latest;atomic_write(file,json.dumps(item,ensure_ascii=False,indent=2))
        else:
            counts['latest_incomplete']+=1
            if original['ready']:
                counts['latest_restored_from_first']+=1
                if apply:
                    preserve(['snapshot.json','capture.html','capture.txt','capture_tables.json'])
                    parsed=Content();parsed.feed(first['html']);first['tables']=parsed.tables
                    archive.save(first)
            else:
                pending.append(item['url'])
                if apply:
                    preserve(['snapshot.json','capture.html','capture.txt','capture_tables.json','page_0001.html','page_0001.txt','tables.json','done.json'],move=True)
                    for record in archive.manifest['pages']:
                        if record.get('folder')==directory.name:record.update(capture_status='needs_recapture',capture_issue=latest['reason'])
        details.append(dict(url=item['url'],latest_ready=latest['ready'],first_ready=original['ready'],reason=latest['reason']))
    pending=sorted(set(pending));counts['needs_recapture']=len(pending)
    result=dict(applied=apply,counts=counts,recapture_urls=pending,details=details)
    if apply:
        atomic_write(archive.manifest_path,json.dumps(archive.manifest,ensure_ascii=False,indent=2))
        atomic_write(folder/'capture_repair_report.json',json.dumps(result,ensure_ascii=False,indent=2))
        atomic_write(folder/'recapture_needed_urls.txt','\n'.join(pending)+'\n')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--repair',action='store_true');args=parser.parse_args()
    print(json.dumps(repair(LADANON_ARCHIVE,args.repair)['counts'],indent=2))
