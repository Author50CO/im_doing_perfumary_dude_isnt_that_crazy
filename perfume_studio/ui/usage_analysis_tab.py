from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QScrollArea,QTableWidget,QTableWidgetItem,QHeaderView
from perfume_studio.services.usage_analysis import usage_rows,overdose_key,tooltip,percentage,warning,insufficient,deviation
from perfume_studio.ui.usage_chart import UsageChart


class UsageAnalysisTab(QWidget):
    def __init__(self,db,editor):
        super().__init__();self.db=db;self.editor=editor;self.rows=[]
        layout=QVBoxLayout(self)
        self.summary=QLabel();self.summary.setTextFormat(Qt.PlainText);self.summary.setWordWrap(True);layout.addWidget(self.summary)
        self.most_overdosed=QLabel();self.most_overdosed.setTextFormat(Qt.PlainText);self.most_overdosed.setWordWrap(True);layout.addWidget(self.most_overdosed)
        controls=QHBoxLayout();controls.addWidget(QLabel('Order:'))
        self.order=QComboBox();self.order.addItems(['Most overdosed','Most underdosed','Material name']);self.order.currentIndexChanged.connect(self.render);controls.addWidget(self.order);controls.addStretch()
        layout.addLayout(controls)
        self.usage_chart=UsageChart();self.usage_scroll=QScrollArea();self.usage_scroll.setWidgetResizable(True);self.usage_scroll.setWidget(self.usage_chart);self.usage_scroll.setMinimumHeight(220)
        layout.addWidget(self.usage_scroll,3)
        description=QLabel('1,000 active parts; ppt = parts per thousand. Observed usage ranges; regulatory limits are in IFRA.')
        description.setWordWrap(True);layout.addWidget(description)
        self.table=QTableWidget(0,9);self.table.setHorizontalHeaderLabels(['Material','Your dose %','Min %','Average %','Median %','Max %','Dose / max','Position','Source'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive);self.table.horizontalHeader().setStretchLastSection(False)
        for i,width in enumerate((230,100,85,90,90,85,95,165,260)):self.table.setColumnWidth(i,width)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers);self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.itemSelectionChanged.connect(self._select_chart);layout.addWidget(self.table,2);self.usage_chart.rowSelected.connect(self._select_table)

    def refresh(self):
        fid=self.editor.formula.currentData();self.rows=usage_rows(self.db,fid) if fid else []
        self.render()

    def render(self,*_):
        rows=list(self.rows)
        if self.order.currentIndex()==1:
            rows.sort(key=lambda r:(r['status']!='Underdosed',deviation(r) if deviation(r) is not None else float('inf'),r['name'].casefold()))
        elif self.order.currentIndex()==2:rows.sort(key=lambda r:r['name'].casefold())
        else:rows.sort(key=overdose_key)
        self.usage_chart.order_label=self.order.currentText().lower();self.usage_chart.set_rows(rows)
        blocker=QSignalBlocker(self.table);self.table.setRowCount(len(rows))
        for index,row in enumerate(rows):
            u=row['usage'] or {};tip=tooltip(row)
            fmt=lambda value:'—' if value is None else f'{value:.6g}'
            provider=str(u.get('provider',''))
            if u.get('identity_specificity')=='priority-linked material reference':provider+=' · mapped reference'
            elif u and not u.get('exact_material_name'):provider+=' · CAS reference'
            minimum='trace' if u.get('minimum_pct')==0 or (u.get('minimum_raw')=='trace' and u.get('minimum_pct') is None) else fmt(u.get('minimum_pct'))
            values=[row['name'],fmt(row['dose']),minimum,fmt(u.get('average_pct')),fmt(u.get('median_pct')),fmt(u.get('maximum_pct')),f"{row['ratio']:.3g}×" if row['ratio'] is not None else '—',row['status'],provider or 'No comparable source']
            for column,text in enumerate(values):
                item=QTableWidgetItem(text);item.setToolTip(tip);item.setData(Qt.UserRole,row['key'])
                if column==7 and row['status'] in ('Overdosed','Underdosed'):item.setForeground(QColor('#df5656' if row['status']=='Overdosed' else '#bf8c24'))
                self.table.setItem(index,column,item)
        del blocker
        known=sum(r['usage'] is not None and not insufficient(r['usage']) for r in rows);over=[r for r in self.rows if r['status']=='Overdosed'];under=sum(r['status']=='Underdosed' for r in rows)
        self.summary.setText(f'{self.editor.formula.currentText()} · {known}/{len(rows)} ingredients with comparable ranges · {len(over)} overdosed · {under} underdosed')
        if over:
            first=max(over,key=deviation);self.most_overdosed.setText(f"Most overdosed: {first['name']} {warning(first)}")
        else:self.most_overdosed.setText('No ingredients above their available recorded maxima.' if known else 'Comparable concentrate usage data is not available for this formula yet.')

    def _select_chart(self):
        items=self.table.selectedItems();self.usage_chart.selected_key=tuple(items[0].data(Qt.UserRole)) if items else None;self.usage_chart.update()

    def _select_table(self,key):
        for index in range(self.table.rowCount()):
            if tuple(self.table.item(index,0).data(Qt.UserRole))==tuple(key):
                self.table.selectRow(index);self.table.scrollToItem(self.table.item(index,0));break
