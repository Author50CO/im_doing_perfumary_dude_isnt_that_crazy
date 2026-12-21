"""Re-zip the portable root, placing the ZIP beside it rather than inside it."""
import os
import shutil
from pathlib import Path
import sqlite3
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from scrape_paths import PORTABLE,ROOT


def write_files(z,root,files,snapshot):
    """Bounded read-ahead avoids thousands of serial protected file opens."""
    def source(file):return snapshot if file==root/'ingredient_catalogue.sqlite' else file
    completed=0
    with ThreadPoolExecutor(max_workers=8) as pool:
        offset=0
        while offset<len(files):
            batch=[];size=0
            while offset<len(files) and len(batch)<16:
                file=files[offset];length=source(file).stat().st_size
                if batch and size+length>64*1024*1024:break
                batch.append(file);size+=length;offset+=1
                if size>64*1024*1024:break
            if len(batch)==1 and size>64*1024*1024:
                file=batch[0]
                with source(file).open('rb') as incoming,z.open(str(Path(root.name)/file.relative_to(root)),'w',force_zip64=True) as outgoing:
                    shutil.copyfileobj(incoming,outgoing,length=1024*1024)
                completed+=1
            else:
                for file,data in zip(batch,pool.map(lambda file:source(file).read_bytes(),batch)):
                    z.writestr(str(Path(root.name)/file.relative_to(root)),data)
                    completed+=1
                    if completed%500==0:print(f'{completed}/{len(files)} files archived',flush=True)


def main():
    if not PORTABLE:raise SystemExit('Run this script from scrapers inside the portable Perfumery Data Scrape folder.')
    print('Close the downloaders before archiving to keep their latest files together.',flush=True)
    target=ROOT.parent/(ROOT.name+'.zip');temporary=target.with_suffix('.zip.writing')
    files=sorted(p for p in ROOT.rglob('*') if p.is_file() and '__pycache__' not in p.parts and not p.name.endswith(('.writing','.part','-wal','-shm','-journal')))
    with tempfile.TemporaryDirectory(prefix='perfumery_db_snapshot_') as temp:
        snapshot=Path(temp)/'ingredient_catalogue.sqlite'
        with closing(sqlite3.connect((ROOT/'ingredient_catalogue.sqlite').as_uri()+'?mode=ro',uri=True)) as source,closing(sqlite3.connect(snapshot)) as dest:source.backup(dest)
        with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED,compresslevel=1,allowZip64=True) as z:
            write_files(z,ROOT,files,snapshot)
        print('Verifying ZIP...',flush=True)
        with zipfile.ZipFile(temporary) as z:
            if z.testzip() is not None:raise RuntimeError('ZIP validation failed; original ZIP retained.')
        os.replace(temporary,target)
    print('Ready:',target,flush=True)


if __name__=='__main__':main()
