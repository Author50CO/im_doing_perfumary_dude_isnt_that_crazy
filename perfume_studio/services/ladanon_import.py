"""Isolated, temporary in-app captures and validated usage import."""
import json,sys,tempfile
from pathlib import Path
from datetime import datetime,timezone
from perfume_studio.services.ladanon_data import material_url,install_record
from perfume_studio.services.ingredient_catalogue import cas_numbers


def find_shared_database(user_data):
    starts=[Path(user_data).resolve(),Path(sys.executable).resolve().parent,Path(__file__).resolve().parents[2]]
    for start in starts:
        for base in [start,*list(start.parents)[:4]]:
            candidate=base/'Perfumery Data Scrape/ingredient_catalogue.sqlite'
            if candidate.is_file():return candidate
    return None


class TemporaryCapture:
    def __init__(self,db,url,material_id,name,cases,mirror=None):
        self.db=db;self.url=material_url(url);self.material_id=material_id;self.name=name;self.cases=list(cases);self.mirror=mirror
        self.root=db.path.parent/'_ladanon_imports';self.root.mkdir(exist_ok=True)
        self.folder=Path(tempfile.mkdtemp(prefix='page-',dir=self.root));self.path=self.folder/'capture.json';self.record=None

    def capture(self,item):
        from enrich_ladanon_usage import parse_capture
        if material_url(item.get('url',''))!=self.url:raise ValueError('This is not the material page selected for import.')
        raw=json.dumps(item,ensure_ascii=False)
        if len(raw.encode('utf8'))>32*1024*1024:raise ValueError('Page is too large to import.')
        self.path.write_text(raw,encoding='utf8')
        record,error=parse_capture(item,self.path)
        if error:raise ValueError(error)
        record['evidence']['captured_at']=item.get('captured_at') or datetime.now(timezone.utc).isoformat()
        self.record=record;return record

    def finish(self,reference=False):
        if not self.record:raise ValueError('No validated page is available.')
        material=self.db.material_by_id(self.material_id)
        if material is None or set(cas_numbers(material['cas']))!=set(self.cases):raise ValueError('Inventory identity changed while the page was loading. Start the import again.')
        printed=set(self.record['source_cas'])
        if self.cases and not set(self.cases)<=printed and not reference:raise ValueError('CAS mismatch or missing source CAS requires reference confirmation.')
        install_record(self.db.path,self.record,self.cases,reference,self.material_id)
        if self.mirror and self.cases and Path(self.mirror).resolve()!=self.db.path.resolve():
            install_record(self.mirror,self.record,self.cases,reference)
        self.cleanup()

    def cleanup(self):
        if not self.folder.resolve().is_relative_to(self.root.resolve()):raise ValueError('Invalid temporary capture path.')
        if self.path.exists():
            if not self.path.resolve().is_relative_to(self.folder.resolve()):raise ValueError('Invalid temporary capture file.')
            self.path.unlink()
        if self.folder.exists():self.folder.rmdir()
