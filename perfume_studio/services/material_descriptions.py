"""Read vendor descriptions dynamically from CAS-linked catalogue evidence."""
import json
import re
from html import escape

def material_descriptions(db,cas):
    if not db.query("SELECT 1 FROM sqlite_master WHERE name='catalogue_identifiers'"):return '<p>No vendor descriptions collected.</p>'
    tokens=set(re.findall(r'\d{2,7}-\d{2}-\d',cas))
    evidence=[];seen=set()
    for token in tokens:
        for row in db.query("""SELECT p.name,p.source,p.url,p.metadata_json FROM catalogue_products p
            JOIN catalogue_identifiers i ON i.product_id=p.id WHERE i.scheme='CAS' AND i.identifier=?""",(token,)):
            for item in json.loads(row['metadata_json']).get('odor_profile_evidence',[]):
                value=item.get('value','').strip();url=item.get('source') or row['url']
                key=(value,url)
                if not value or key in seen:continue
                seen.add(key)
                evidence.append(f"<p><b>{escape(row['name'])} — {escape(row['source'])}</b><br>{escape(value)}<br><a href='{escape(url,quote=True)}'>{escape(url)}</a></p>")
    return ''.join(evidence) or '<p>No vendor descriptions collected for this CAS yet.</p>'
