import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from download_tgsc import CASIndex

ROOT=Path(__file__).resolve().parents[1]


def test_tgsc_index_keeps_first_cell_cas_and_link_without_external_packages():
    parser=CASIndex()
    parser.feed('''<table><tr><td><b>106-28-5</b></td><td>
    <a onclick="openMainWindow('/data/rw1290201.html')">Farnesol</a></td></tr>
    <tr><td>111-15-9</td><td><a onclick="openMainWindow('/data/example.html')">Other</a></td></tr></table>''')
    assert parser.records==[('106-28-5',['https://www.thegoodscentscompany.com/data/rw1290201.html']),('111-15-9',['https://www.thegoodscentscompany.com/data/example.html'])]


def test_bundle_uses_its_own_sqlite_after_copy_to_another_directory(tmp_path):
    first=tmp_path/'first machine'/'Perfumery Data Scrape';scripts=first/'scrapers';scripts.mkdir(parents=True)
    (first/'perfumery_scrape_bundle.json').write_text('{"format_version":1}')
    for name in ['watch_ladanon_tabs.py','ladanon_archive_queue.py','scrape_paths.py','capture_readiness.py']:
        shutil.copy2(ROOT/name,scripts/name)
    helper=scripts/'chrome_extension';helper.mkdir()
    with sqlite3.connect(first/'ingredient_catalogue.sqlite') as db:
        db.execute('CREATE TABLE catalogue_identifiers(identifier,scheme)')
        db.execute("INSERT INTO catalogue_identifiers VALUES('106-28-5','CAS')")
        db.execute('CREATE TABLE cas_usage_summary(cas,evidence_json)')
        db.execute('INSERT INTO cas_usage_summary VALUES(?,?)',('106-28-5',json.dumps([dict(basis='fragrance concentrate',maximum_pct=5)])))
    second=tmp_path/'home pc'/'different folder name';shutil.copytree(first,second)
    result=subprocess.run([sys.executable,str(second/'scrapers/watch_ladanon_tabs.py'),'--report'],cwd=tmp_path,capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stderr
    report=json.loads(result.stdout)
    assert report['database_usage']==dict(complete=0,partial=1,none=0)
    assert (second/'database/ladanon/watcher_progress.json').is_file()
    assert (second/'scrapers/chrome_extension/config.js').is_file()
    assert not (first/'database').exists()


def test_rezip_preserves_data_and_uses_sqlite_snapshot(tmp_path):
    import zipfile
    from zip_scrape_folder import write_files
    root=tmp_path/'Portable';root.mkdir()
    (root/'ingredient_catalogue.sqlite').write_bytes(b'live db')
    (root/'description.txt').write_text('香料 — floral',encoding='utf8')
    snapshot=tmp_path/'snapshot.sqlite';snapshot.write_bytes(b'consistent db snapshot')
    target=tmp_path/'bundle.zip'
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=1) as z:
        write_files(z,root,list(root.iterdir()),snapshot)
    with zipfile.ZipFile(target) as z:
        assert z.testzip() is None
        assert z.read('Portable/ingredient_catalogue.sqlite')==b'consistent db snapshot'
        assert z.read('Portable/description.txt').decode('utf8')=='香料 — floral'


def test_rezip_main_closes_sqlite_before_temporary_directory_cleanup(tmp_path,monkeypatch):
    import zipfile
    import zip_scrape_folder as zipper
    root=tmp_path/'Portable';root.mkdir()
    db=sqlite3.connect(root/'ingredient_catalogue.sqlite');db.execute('CREATE TABLE example(value)');db.commit();db.close()
    (root/'README.txt').write_text('Portable scraper database',encoding='utf8')
    monkeypatch.setattr(zipper,'PORTABLE',True);monkeypatch.setattr(zipper,'ROOT',root)
    zipper.main()
    with zipfile.ZipFile(tmp_path/'Portable.zip') as z:
        assert z.testzip() is None
        assert 'Portable/ingredient_catalogue.sqlite' in z.namelist()
