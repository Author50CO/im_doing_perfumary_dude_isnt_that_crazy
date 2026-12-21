import json
import re
from functools import lru_cache

from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QPixmap, QPainter, QIcon, QColor, QPolygonF
from PySide6.QtWidgets import QWidget,QVBoxLayout,QLabel,QTableWidget,QTableWidgetItem,QHeaderView,QProgressBar,QHBoxLayout,QComboBox

from perfume_studio.services.note_suggestions import POSITIONS, suggestion, describe

def same_grade(left,right):
    def key(value):
        return re.sub(r'[^a-z0-9]+',' ',value.lower()).strip()
    return key(left)==key(right)

def suggested_positions(db):
    catalogue=bool(db.query("SELECT 1 FROM sqlite_master WHERE name='catalogue_identifiers'"))
    results={}
    for material in db.list_materials():
        candidates=[]
        if catalogue:
            for record in db.query("""SELECT p.name,p.metadata_json,p.url FROM catalogue_products p
                JOIN catalogue_identifiers i ON p.id=i.product_id
                WHERE i.scheme='CAS' AND i.identifier=?""",(material['cas'],)):
                metadata=json.loads(record['metadata_json'])
                value=metadata.get('note_suggestion') or suggestion(record['name'],metadata,record['url'])
                candidates.append((same_grade(material['name'],record['name']),value))
        exact=[v for same,v in candidates if same]
        values=exact or [v for _,v in candidates if v['method']=='Vendor sourced']
        vendor=[v for v in values if v['method']=='Vendor sourced']
        if vendor and len({v['position'] for v in vendor})==1:value=vendor[0]
        elif exact:value=exact[0] if not vendor else suggestion(material['name'],{})
        else:value=suggestion(material['name'],{})
        results[material['id']]=(value['position'],describe(value))
    return results


def effective_positions(db):
    positions={k:v[0] for k,v in suggested_positions(db).items()}
    positions.update({r['material_id']:r['note_position'] for r in db.query("SELECT material_id,note_position FROM material_details WHERE coalesce(note_position,'')<>''")})
    return positions

@lru_cache(maxsize=16)
def pyramid(position):
    pix=QPixmap(24,24)
    pix.fill(Qt.transparent)
    painter=QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    for level,label in enumerate(POSITIONS):
        y=2+4*level
        painter.setBrush(QColor('#d49c36' if label==position else '#858b89'))
        painter.drawPolygon(QPolygonF([QPointF(12-level*2,y),QPointF(12+level*2,y),
                                     QPointF(14+level*2,y+3),QPointF(10-level*2,y+3)]))
    painter.end()
    return QIcon(pix)

from perfume_studio.ui.usage_analysis_tab import UsageAnalysisTab as AnalysisTab
