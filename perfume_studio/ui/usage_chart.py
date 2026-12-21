"""Compact, selectable source usage tracks."""
from PySide6.QtCore import Qt,QPointF,QRectF,QEvent,Signal,QTimer,QUrl
from PySide6.QtGui import QColor,QPainter,QPen,QPolygonF,QDesktopServices,QCursor
from PySide6.QtWidgets import QWidget,QFrame,QLabel,QVBoxLayout,QApplication
from perfume_studio.services.usage_analysis import axis_maximum,source_iqr,tooltip,warning,insufficient


class UsageChart(QWidget):
    rowSelected=Signal(object)
    ROW=60
    HEADER=28
    def __init__(self,parent=None):
        super().__init__(parent);self.rows=[];self.hits=[];self.selected_key=None;self.popup_origin=None
        self.setMinimumWidth(760);self.setMouseTracking(True);self.setMinimumHeight(150)
        self.popup=QFrame(self,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint);self.popup.setAttribute(Qt.WA_ShowWithoutActivating);self.popup.setFrameShape(QFrame.StyledPanel);self.popup.setMouseTracking(True)
        layout=QVBoxLayout(self.popup);self.popup_label=QLabel();self.popup_label.setTextFormat(Qt.RichText)
        self.popup_label.setTextInteractionFlags(Qt.TextBrowserInteraction);self.popup_label.setOpenExternalLinks(False);self.popup_label.linkActivated.connect(self._open_source)
        self.popup_label.setMouseTracking(True)
        self.popup_label.setWordWrap(True);self.popup_label.setMaximumWidth(520);layout.addWidget(self.popup_label)
        self.dismiss_timer=QTimer(self);self.dismiss_timer.setSingleShot(True);self.dismiss_timer.timeout.connect(self._dismiss_after_motion)
        QApplication.instance().installEventFilter(self)

    def _open_source(self,url):
        self.dismiss_timer.stop();self.popup.hide()
        if QUrl(url).scheme() in ('http','https'):QDesktopServices.openUrl(QUrl(url))

    def _inside_popup(self,point=None):
        return self.popup.isVisible() and self.popup.frameGeometry().contains(QCursor.pos() if point is None else point)

    def eventFilter(self,obj,event):
        if event.type() in (QEvent.ApplicationDeactivate,QEvent.Wheel):self.dismiss_timer.stop();self.popup.hide()
        if self.popup.isVisible():
            point=event.globalPosition().toPoint() if hasattr(event,'globalPosition') else QCursor.pos()
            widget_inside=isinstance(obj,QWidget) and (obj is self.popup or self.popup.isAncestorOf(obj))
            inside=widget_inside or self._inside_popup(point)
            if inside and event.type() in (QEvent.Enter,QEvent.MouseMove):self.dismiss_timer.stop()
            if widget_inside and event.type()==QEvent.Leave:self.dismiss_timer.start(150)
            if event.type()==QEvent.MouseButtonPress and not inside:self.dismiss_timer.stop();self.popup.hide()
            elif event.type()==QEvent.KeyPress and event.key()==Qt.Key_Escape:self.dismiss_timer.stop();self.popup.hide()
            elif event.type()==QEvent.MouseMove and not inside and self.popup_origin is not None:
                if (point-self.popup_origin).manhattanLength()>8:self.dismiss_timer.start(150)
        return super().eventFilter(obj,event)

    def set_rows(self,rows):
        self.dismiss_timer.stop();self.popup.hide();self.rows=list(rows);self.setMinimumHeight(max(150,self.HEADER+len(rows)*self.ROW+12));self.update()

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton:
            for rect,row in self.hits:
                if rect.contains(event.position()):
                    self.selected_key=row['key'];self.rowSelected.emit(row['key']);self.update();break
        super().mousePressEvent(event)

    def leaveEvent(self,event):
        self.dismiss_timer.start(350);super().leaveEvent(event)

    def _dismiss_after_motion(self):
        if self._inside_popup():return
        if self.popup_origin is not None and (QCursor.pos()-self.popup_origin).manhattanLength()<=8:return
        self.popup.hide()


    def event(self,event):
        if event.type()==QEvent.ToolTip:
            self.dismiss_timer.stop()
            for rect,row in self.hits:
                if rect.contains(event.pos()):
                    self.popup_label.setText(tooltip(row));self.popup.adjustSize()
                    self.popup_origin=event.globalPos();position=event.globalPos()+QPointF(12,12).toPoint()
                    screen=QApplication.screenAt(event.globalPos()) or self.screen()
                    if screen:
                        area=screen.availableGeometry()
                        position.setX(max(area.left(),min(position.x(),area.right()-self.popup.width()+1)))
                        position.setY(max(area.top(),min(position.y(),area.bottom()-self.popup.height()+1)))
                    self.popup.move(position)
                    self.popup.show();return True
            self.popup.hide();return True
        if event.type()==QEvent.Hide and hasattr(self,'popup'):self.popup.hide()
        return super().event(event)

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        dark=self.palette().base().color().lightness()<128
        fg=QColor('#eef4ef' if dark else '#202b25');muted=QColor('#b9c8be' if dark else '#536458')
        burgundy=QColor('#ffaac3' if dark else '#8b1d3f');olive=QColor('#d1dfaf' if dark else '#637345');amber=QColor('#9dcaff' if dark else '#2467a3')
        left,right=235.,max(480.,self.width()-145.);width=right-left
        p.fillRect(self.rect(),self.palette().base());p.setPen(fg)
        p.drawText(QRectF(12,2,self.width()-24,22),Qt.AlignLeft,'Active concentrate % - '+getattr(self,'order_label','most overdosed'))
        self.hits=[];font=p.font();small=p.font();small.setPointSizeF(max(7,font.pointSizeF()-1))
        if not self.rows:
            p.drawText(QRectF(15,40,self.width()-30,60),Qt.AlignCenter,'Choose a formula to compare usage.');return
        for i,row in enumerate(self.rows):
            y=self.HEADER+i*self.ROW;cy=y+24;u=row['usage'];selected=row['key']==self.selected_key
            p.setPen(QPen(QColor('#91b79e' if dark else '#6d8d76'),1) if selected else QPen(Qt.NoPen))
            p.setBrush(QColor('#33483b' if dark else '#e2ede5') if selected else QColor('#202b25' if dark else '#f3f6f3'))
            p.drawRoundedRect(QRectF(5,y+2,self.width()-10,self.ROW-4),5,5)
            p.setFont(font);p.setPen(fg);label=p.fontMetrics().elidedText(row['name'],Qt.ElideRight,int(left-25))
            p.drawText(QRectF(13,y+8,left-25,28),Qt.AlignVCenter,label)
            self.hits.append((QRectF(5,y+2,self.width()-10,self.ROW-4),row));p.setFont(small)
            if not u:
                p.setPen(muted);p.drawText(QRectF(left,y+8,width+130,28),Qt.AlignVCenter,'No usage data');continue
            domain=axis_maximum(u['maximum_pct'],row['dose']);x=lambda value:left+width*value/domain
            p.setPen(QPen(muted,1));p.drawLine(QPointF(left,cy+16),QPointF(right,cy+16))
            for tick in range(5):
                value=domain*tick/4;tx=x(value);p.drawLine(QPointF(tx,cy+16),QPointF(tx,cy+20))
                p.drawText(QRectF(tx-27,cy+20,54,14),Qt.AlignCenter,'trace' if tick==0 else f'{value:.3g}%')
            minimum=u['minimum_pct'];maximum=u['maximum_pct'];mean=u['average_pct'];median=u['median_pct']
            # Trace/unknown lower bounds close visually at the trace end, without changing stored data.
            low=minimum or 0
            p.setPen(QPen(olive,2,Qt.DashLine));p.drawLine(QPointF(x(low),cy),QPointF(x(maximum),cy))
            p.setPen(QPen(olive,2.5))
            for v in (low,maximum):p.drawLine(QPointF(x(v),cy-7),QPointF(x(v),cy+7))
            iqr=source_iqr(u)
            if iqr and not insufficient(u):
                fill=QColor(burgundy);fill.setAlpha(60);p.setBrush(fill);p.setPen(QPen(burgundy,1.8))
                p.drawRect(QRectF(x(iqr[0]),cy-7,x(iqr[1])-x(iqr[0]),14))
            if median is not None:
                p.setPen(QPen(burgundy,3));p.drawLine(QPointF(x(median),cy-8),QPointF(x(median),cy+8))
            if mean is not None:
                mx=x(mean);p.setBrush(amber);p.setPen(QPen(self.palette().base().color(),1))
                p.drawPolygon(QPolygonF([QPointF(mx,cy-5),QPointF(mx+5,cy),QPointF(mx,cy+5),QPointF(mx-5,cy)]))
            color=QColor(('#ff8181' if dark else '#ba2929') if row['status']=='Overdosed' else ('#ffd078' if dark else '#885b00') if row['status']=='Underdosed' else '#76dfb4' if dark else '#167653')
            dx=x(row['dose']);p.setPen(QPen(color,1));p.drawLine(QPointF(dx,cy-10),QPointF(dx,cy))
            p.setBrush(color);p.setPen(QPen(self.palette().base().color(),1.5));p.drawEllipse(QPointF(dx,cy-10),4.5,4.5)
            p.setPen(color);p.setFont(font);text=warning(row)
            if insufficient(u):
                p.drawText(QRectF(right+10,y+4,130,19),Qt.AlignLeft,f"{(row['dose']-maximum)*10:+.3g} ppt")
                p.setFont(small);p.drawText(QRectF(right+10,y+23,130,19),Qt.AlignLeft,'(insufficient data)')
            elif text:p.drawText(QRectF(right+10,y+8,130,28),Qt.AlignVCenter,text)
            if selected:
                p.setFont(small);p.setPen(fg)
                # Keep the current dose above the graph and the source mean below.
                def label(value,text,top):
                    if value is None:return
                    tx=x(value);rect=QRectF(max(left-15,min(tx-50,right-100)),top,115,14)
                    p.drawText(rect,Qt.AlignCenter,text)
                label(row['dose'],'dose',y+1)
                if mean is not None:
                    p.setPen(amber);label(mean,'mean',cy+3)
