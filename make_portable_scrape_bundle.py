"""Create a relocatable scraper/archive/SQLite bundle, preserving project originals."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent
SCRIPTS=['watch_ladanon_tabs.py','ladanon_archive_queue.py','scrape_paths.py','capture_readiness.py','repair_ladanon_captures.py','enrich_ladanon_usage.py','download_fraterworks.py','download_tgsc.py','zip_scrape_folder.py']


def copy_file(source,target):
    target.parent.mkdir(parents=True,exist_ok=True)
    if not target.exists() or source.stat().st_size!=target.stat().st_size or source.stat().st_mtime_ns!=target.stat().st_mtime_ns:
        shutil.copy2(source,target)
    return target


def copy_tree(source,target):
    files=[p for p in source.rglob('*') if p.is_file() and not p.name.endswith(('.writing','.part','-wal','-shm','-journal')) and '__pycache__' not in p.parts]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda p:copy_file(p,target/p.relative_to(source)),files))
    return len(files)


def starter(script,arguments=''):
    return f'''@echo off
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 "{script}" {arguments}
) else (
  python "{script}" {arguments}
)
if errorlevel 1 pause
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination',type=Path,default=ROOT.parent/'Perfumery Data Scrape')
    parser.add_argument('--zip',action='store_true')
    args=parser.parse_args();target=args.destination.resolve()
    if target.exists():raise SystemExit('Destination already exists. Refusing to overwrite a persistent bundle: '+str(target))
    target.mkdir(parents=True)
    marker=dict(format_version=1,created_at=datetime.now(timezone.utc).isoformat(),layout='relative portable paths')
    (target/'perfumery_scrape_bundle.json').write_text(json.dumps(marker,indent=2),encoding='utf8')
    scripts=target/'scrapers';scripts.mkdir()
    for name in SCRIPTS:copy_file(ROOT/name,scripts/name)
    for cmd,script in [('Watch Ladanon Tabs.cmd','watch_ladanon_tabs.py'),('Download TGSC.cmd','download_tgsc.py'),('Download Fraterworks.cmd','download_fraterworks.py'),('Zip Portable Folder.cmd','zip_scrape_folder.py'),('Enrich Ladanon Database.cmd','enrich_ladanon_usage.py')]:
        (scripts/cmd).write_text(starter(script,'--apply' if script=='enrich_ladanon_usage.py' else ''),encoding='ascii')
    helper=scripts/'chrome_extension';helper.mkdir()
    for name in ['manifest.json','background.js','tab_completion.js']:copy_file(ROOT/'ladanon_chrome_helper'/name,helper/name)
    (helper/'CHROME SETUP.txt').write_text('''One-time setup on each PC:
1. Start scrapers/Watch Ladanon Tabs.cmd.
2. Open chrome://extensions in Chrome and enable Developer mode.
3. Choose Load unpacked and select THIS chrome_extension folder.
4. Leave the Python watcher running. Click links in its Materials/Formulas tabs.
5. Already using an older helper? Use this portable folder instead. Only one
   watcher can listen on the local receiver port at a time.

When moving to another PC or extracting elsewhere, load this folder from its
new location. Chrome extension installation itself does not travel in the ZIP.
No browser debugging flags, browser profile or login cookies are bundled.
''',encoding='utf8')
    with sqlite3.connect(ROOT/'data/ingredient_catalogue.sqlite') as source,sqlite3.connect(target/'ingredient_catalogue.sqlite') as dest:
        source.backup(dest);assert dest.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    print('SQLite snapshot and portable scripts ready.',flush=True)
    data=target/'database';data.mkdir();counts=Counter()
    def copy_detail(file):
        try:page=json.loads(file.read_bytes());domain=urlsplit(page.get('url','')).hostname or ''
        except (OSError,ValueError):domain=''
        section='fraterworks' if domain=='fraterworks.com' or domain.endswith('.fraterworks.com') else 'other_vendors'
        copy_file(file,data/section/file.name);return section
    details=list((ROOT/'tmp/catalogue/details').glob('*.json'))
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i,section in enumerate(pool.map(copy_detail,details),1):
            counts[section]+=1
            if i%500==0:print(f'Vendor caches copied: {i}/{len(details)}',flush=True)
    counts['tgsc']=copy_tree(ROOT/'tmp/catalogue/tgsc',data/'tgsc')
    print('TGSC cache copied.',flush=True)
    archive=ROOT/'tmp/ladanon_archive/ladanon_archive'
    counts['ladanon']=copy_tree(archive,data/'ladanon')
    # Freeze a manifest only after ensuring every referenced folder was copied.
    raw=(archive/'manifest.json').read_bytes();manifest=json.loads(raw)
    for page in manifest.get('pages',[]):
        folder=(archive/page['folder']).resolve()
        if not folder.is_relative_to(archive.resolve()):raise ValueError('Archive manifest folder escapes its root')
        if folder.exists():copy_tree(folder,data/'ladanon'/page['folder'])
    (data/'ladanon/manifest.json').write_bytes(raw)
    inputs=data/'ladanon/_queue_inputs';inputs.mkdir(exist_ok=True)
    for name in ['missing_complete_usage.csv','not_found_in_saved_category.csv','ladanon_matched_pages.csv']:
        copy_file(ROOT/'output/ladanon_usage_review'/name,inputs/name)
    print('Ladanon archive and priority inputs copied.',flush=True)
    (target/'README.txt').write_text('''PERFUMERY DATA SCRAPE — PORTABLE FOLDER

scrapers/
  Watch Ladanon Tabs.cmd + Python watcher and queue modules
  Download Fraterworks.cmd + Python collector
  Download TGSC.cmd + Python collector
  chrome_extension/ (with CHROME SETUP.txt)
database/
  tgsc/           Saved TGSC pages and CAS lookup index
  fraterworks/    Saved Fraterworks pages
  ladanon/       Consolidated material/formula archive and persistent progress
  other_vendors/ Other existing supplier pages retained from the original cache
ingredient_catalogue.sqlite — Reference ingredient DB (no personal inventory)

Install Python 3.11 or newer with Tcl/Tk on the home PC. No pip packages are
needed. Double-click the starter CMD in scrapers. Configure the Chrome helper
once per PC using its instructions. It captures both material and formula tabs.

Ladanon has separate Materials and Formulas tabs. Shift-click selects a range;
Ctrl-click adds individual rows. Open selected batch opens up to Tabs per click
(default 10); repeat to open the next selected batch. Open next batch respects
the current tab and prioritizes missing/partial usage materials.

Progress is saved under database/ladanon. Page capture progress is separate
from verified usage statistics in SQLite. Capturing does not auto-import data.
Existing formula snapshots and source responses are kept. Latest DOM captures
are capture.html, capture.txt, capture_tables.json and snapshot.json in each
page folder. New links can increase the known-page total. Assigned material
links and archive progress persist across restarts and copied folders.

Close all scrapers before zipping/copying THIS ENTIRE ROOT FOLDER. Extract it
anywhere on the other PC. All storage paths are relative to this folder; no
original project folder, virtual environment or original drive letter is needed.
Load the Chrome helper from its newly extracted location on that PC.
Bring back the whole folder to retain both downloaded evidence and SQLite.
Do not run independent copies concurrently and expect automatic synchronization.
''',encoding='utf8')
    subprocess.run([sys.executable,str(scripts/'watch_ladanon_tabs.py'),'--report'],check=True,stdout=subprocess.DEVNULL)
    marker['copied_cache_files']=dict(counts)
    marker['files']=sum(1 for p in target.rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    (target/'perfumery_scrape_bundle.json').write_text(json.dumps(marker,indent=2),encoding='utf8')
    if args.zip:
        subprocess.run([sys.executable,str(scripts/'zip_scrape_folder.py')],check=True)
        archive_path=target.parent/(target.name+'.zip')
        print('ZIP ready:',archive_path,'bytes:',archive_path.stat().st_size,flush=True)
    print('Portable folder ready:',target,flush=True)


if __name__=='__main__':main()
