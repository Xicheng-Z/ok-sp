"""助手内的只读材料地图。浏览与定位均不发送游戏输入。"""
from math import dist
from threading import Event, Thread
from time import sleep, monotonic
from src import harvest_overlay
from PySide6.QtCore import Qt, QPointF, QRectF, QTimer
from PySide6.QtGui import QImage, QPainter, QPen, QColor, QPolygonF
from PySide6.QtWidgets import (QDialog, QApplication, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QListWidget, QListWidgetItem, QWidget, QMessageBox)
from src.daily_flow.modules import harvest_run as h


def _markers(material):
    if material == harvest_overlay.GENERIC:
        return []
    pool = h.harvest_materials.breakthrough_materials().get(material, ())
    return [h.uv(t) for t in h.visible_materials(material, pool)]


class Canvas(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.drag = None
        self.setMinimumSize(310,240)
        self.setCursor(Qt.OpenHandCursor)

    def xy(self, point):
        return QPointF(self.width()/2+(point[0]-self.owner.center[0])*self.owner.zoom,
                       self.height()/2+(point[1]-self.owner.center[1])*self.owner.zoom)

    def paintEvent(self, _):
        m = self.owner
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w,hgt = self.width(),self.height()
        x,y = m.center
        p.fillRect(self.rect(),QColor('#15252e'))
        p.drawImage(QRectF(self.rect()),m.image,QRectF(x-w/2/m.zoom,y-hgt/2/m.zoom,w/m.zoom,hgt/m.zoom))
        p.fillRect(self.rect(),QColor(10,32,45,108))
        center = self.xy(m.focus)
        radius = m.reach/m.unit*m.zoom
        p.setPen(QPen(QColor('#6ddbcc'),1.4,Qt.DashLine))
        p.setBrush(QColor(43,215,186,22))
        p.drawEllipse(center,radius,radius)
        harvest_overlay.paint_trail(p,self.xy,m.track)
        for key,point in m.ports:
            at = self.xy(point)
            size = 9 if key==m.selected else 6
            p.setBrush(QColor('#67b9ff'))
            p.setPen(QPen(QColor('#10243e'),2))
            p.drawPolygon(QPolygonF([at+QPointF(a*size,b*size) for a,b in [(0,-1),(1,0),(0,1),(-1,0)]]))
        for point in m.points:
            at = self.xy(point)
            near = dist(point,m.focus)*m.unit <= m.reach
            p.setPen(QPen(QColor('#4d3514'),1.6))
            p.setBrush(QColor('#ffce60' if near else '#bda575'))
            r = 5 if near else 3
            p.drawEllipse(at,r,r)
        if m.pose:
            p.save()
            p.translate(self.xy(m.pose))
            p.rotate(m.pose[2])
            p.setBrush(QColor('#59ffe2'))
            p.setPen(QPen(QColor('#092a31'),2))
            p.drawPolygon(QPolygonF([QPointF(0,-14),QPointF(10,10),QPointF(0,5),QPointF(-10,10)]))
            p.restore()
        p.setPen(QColor('#efffff'))
        p.setBrush(Qt.NoBrush)
        p.drawText(14,24,'↑ 北')
        text = m.caption or '滚轮缩放  ·  拖动浏览  ·  点选传送点'
        text = p.fontMetrics().elidedText(text,Qt.ElideRight,w-45)
        p.fillRect(12,hgt-36,p.fontMetrics().horizontalAdvance(text)+18,26,QColor(10,24,34,225))
        p.drawText(21,hgt-18,text)
        p.end()

    def wheelEvent(self,event):
        m=self.owner
        old=m.zoom
        m.follow=False
        m.zoom=max(.12,min(6.,old*1.25**(event.angleDelta().y()/120)))
        delta=event.position()-QPointF(self.width()/2,self.height()/2)
        m.center=tuple(c+d*(1/old-1/m.zoom) for c,d in zip(m.center,(delta.x(),delta.y())))
        self.update()

    def mousePressEvent(self,e):
        self.drag=self.press=e.position()

    def mouseMoveEvent(self,e):
        if self.drag is not None:
            delta=e.position()-self.drag
            m=self.owner
            m.follow=False
            m.center=tuple(c-d/m.zoom for c,d in zip(m.center,(delta.x(),delta.y())))
            self.drag=e.position()
            self.update()

    def mouseReleaseEvent(self,e):
        self.drag=None
        if (e.position()-self.press).manhattanLength()<5:
            for i,(_,pos) in enumerate(self.owner.ports):
                if (self.xy(pos)-e.position()).manhattanLength()<16:
                    self.owner.list.setCurrentRow(i)
                    self.owner.select(i)
                    break


class MaterialMap(QDialog):
    def __init__(self, task, material, reach, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus |
                            Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose,False)
        self.task,self.reach = task,reach
        self.material=material
        self.track=()
        self.caption=''
        self.follow=False
        self.active=False
        self.from_recording=False
        self.compact=False
        self.setWindowTitle('OK-SP · 采集地图')
        self.resize(960,640)
        self.setStyleSheet("""
        QDialog,QWidget#rail{background:#101c26}
        QLabel,QPushButton,QListWidget{font:14px 'Microsoft YaHei';color:#dfedf3;background:transparent}
        QPushButton{background:#234052;border:1px solid #385765;padding:8px 14px;border-radius:6px}
        QPushButton:hover{background:#2d596e} QPushButton:disabled{color:#8faab8}
        QListWidget{border:0;outline:none} QListWidget::item{padding:10px 7px;border-radius:5px}
        QListWidget::item:selected{background:#1d494d;color:#85f4de}
        QListWidget::item:hover{background:#223a49}
        """)
        data=h.pack.load_pack(h.atlas_points.ROOT)
        self.unit=data.grid.units_per_px/100
        g=self.ground=h.pack.load_ground(data)
        self.image=QImage(g.data,g.shape[1],g.shape[0],g.strides[0],QImage.Format_Grayscale8)
        self.points=_markers(material)
        self.ports=[(key,data.grid.world_to_map(t['x'],t['y'])) for key,t in h.atlas_points.selectable().items()]
        self.pose=None
        self.job=None
        outer=QVBoxLayout(self)
        outer.setContentsMargins(20,16,20,16)
        outer.setSpacing(12)
        row=QHBoxLayout()
        title=QLabel('采集地图   /   '+material)
        self.title=title
        title.setStyleSheet('font-size:20px;font-weight:bold')
        row.addWidget(title)
        row.addStretch()
        self.status=QLabel('未定位 · 可按传送点浏览')
        self.status.setStyleSheet('color:#9fb8c6')
        self.status.setMinimumWidth(156)
        row.addWidget(self.status)
        self.locate=QPushButton('定位到我')
        self.locate.clicked.connect(self.refresh)
        row.addWidget(self.locate)
        self.toggle=QPushButton('小窗')
        self.toggle.clicked.connect(self.switch_size)
        row.addWidget(self.toggle)
        outer.addLayout(row)
        split=QHBoxLayout()
        outer.addLayout(split,1)
        self.canvas=Canvas(self)
        split.addWidget(self.canvas,1)
        self.sidebar=QWidget()
        rail=QVBoxLayout(self.sidebar)
        rail.setContentsMargins(0,0,0,0)
        split.addWidget(self.sidebar)
        self.summary=QLabel()
        self.summary.setFixedWidth(253)
        self.summary.setStyleSheet('font-size:16px;font-weight:bold;color:#ffda80;padding:5px')
        rail.addWidget(self.summary)
        self.place=QLabel()
        self.place.setFixedWidth(253)
        self.place.setWordWrap(True)
        self.place.setStyleSheet('padding:5px;color:#abc2d1')
        rail.addWidget(self.place)
        self.port_heading=QLabel()
        rail.addWidget(self.port_heading)
        self.list=QListWidget()
        self.list.setFixedWidth(253)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.fill_ports()
        rail.addWidget(self.list,1)
        self.list.currentRowChanged.connect(self.select)
        self.list.setCurrentRow(0)
        legend=QLabel('<font color="#ffce60">●  所选材料</font>　　 <font color="#67b9ff">◆  传送点</font>　　 <font color="#59ffe2">▲  人物　━  已走轨迹</font>　　 虚线圈为查看范围，距离按平面估算')
        outer.addWidget(legend)
        tip=QLabel('录制必须从传送点开始。点击开始后，请亲手打开游戏地图并点击快速移动。落地站定，看到「录制中」再走。走完站定后按住 F7 约半秒保存，F10 停止。')
        tip.setWordWrap(True)
        tip.setStyleSheet('background:#1a3541;color:#bfe7ec;border-radius:6px;padding:10px;font-size:13px')
        self.details=(self.sidebar,legend,tip,self.title)
        outer.addWidget(tip)
        self.live_timer=QTimer(self)
        self.live_timer.timeout.connect(self.live)
        self.live_timer.start(120)
        self.follow=True
        self.stop=Event()
        self.latest=None
        self.job=Thread(target=self.observe,daemon=True)
        self.job.start()
        self.locate.setText('跟随人物')

    def fill_ports(self):
        self.list.clear()
        generic = self.material == harvest_overlay.GENERIC
        self.port_heading.setText('  传送点' if generic else '  传送点  ·  按距材料远近排序')
        self.ports.sort(key=lambda item:min((dist(item[1],p) for p in self.points),default=0))
        reach=self.reach
        for key,pos in self.ports:
            label=' · '.join(key.split(' · ')[1:-1])
            count=sum(dist(pos,p)*self.unit<=reach for p in self.points)
            item=QListWidgetItem(label[:15] if generic else f'{label[:15]}   {count} 点')
            item.setToolTip(key)
            self.list.addItem(item)

    def switch_size(self):
        if not self.compact:
            self.large_size=self.size()
        self.compact=not self.compact
        for widget in self.details:
            widget.setVisible(not self.compact)
        self.toggle.setText('展开' if self.compact else '小窗')
        self.layout().setContentsMargins(*([8]*4 if self.compact else [20,16,20,16]))
        self.layout().activate()
        if self.compact:
            self.resize(406,380)
        else:
            self.resize(self.large_size)
        self.zoom=min(3,(122 if self.compact else 180)*self.unit/self.reach)
        self.canvas.update()

    def live(self):
        if not self.isVisible():
            return
        material=harvest_overlay.recording_material
        if not material:
            if self.active:
                self.active=False
                self.from_recording=False
                self.follow=True
            self.show_location()
            return
        if not self.active or material!=self.material:
            self.active=True
            self.follow=True
            self.from_recording=False
            self.pose=None
            self.locate.setText('跟随人物')
            if self.material!=material:
                self.points=_markers(material)
                self.material=material
                self.title.setText('采集地图   /   '+material)
                self.fill_ports()
            self.list.setCurrentRow(-1)
        data=harvest_overlay.recording_snapshot()
        if not data or data[2][0]['name']!=material:
            if self.from_recording:
                self.from_recording=False
                self.follow=True
                self.list.setCurrentRow(-1)
            self.show_location(waiting=True)
            return
        stamp,pose,goal,_,track=data
        item=goal[0]
        self.from_recording=True
        self.track=track
        if item.get('lost') or monotonic()-stamp>1.:
            self.pose=None
            self.locate.setEnabled(False)
            self.status.setText('等待重新定位')
            self.caption='请站定，等待小地图定位恢复'
        else:
            self.pose=pose
            self.locate.setEnabled(True)
            if self.follow:
                self.focus_on(None,pose,reset=False)
            nearby=sum(dist(p,pose[:2])*self.unit <= self.reach for p in self.points)
            self.status.setText("录制中  ·  F7 保存" if material == harvest_overlay.GENERIC
                                else f"录制中  ·  {nearby} 点  ·  F7 保存")
            port=item.get('departure','').split(' · ')
            label=' · '.join(port[1:-1]) or port[0]
            self.caption=f"{material} · 第{item['recording']}号线    起点  {label}"
        self.canvas.update()

    def reject(self):
        # Escape 与标题栏关闭都要解除对独立窗口的引用。
        if harvest_overlay.external_map is self:
            harvest_overlay.external_map=None
        self.stop.set()
        super().reject()

    def closeEvent(self,event):
        self.live_timer.stop()
        self.stop.set()
        if harvest_overlay.external_map is self:
            harvest_overlay.external_map=None
        super().closeEvent(event)

    def select(self,index):
        if index>=0:
            self.follow=False
            key,pos=self.ports[index]
            self.focus_on(key,pos)

    def focus_on(self,key,pos,reset=True):
        self.center=self.focus=pos[:2]
        if reset:
            self.zoom=min(3,(122 if self.compact else 180)*self.unit/self.reach)
        self.selected=key
        nearby=sorted(dist(pos[:2],p)*self.unit for p in self.points if dist(pos[:2],p)*self.unit<=self.reach)
        if self.material == harvest_overlay.GENERIC:
            self.summary.setText(self.material)
            self.place.setText(key or '我的位置')
        else:
            self.summary.setText(f'{self.reach} 米内  ·  {len(nearby)} 个材料点')
            self.place.setText((key or '我的位置')+('\n最近材料  %.1f 米'%nearby[0] if nearby else '\n范围内没有该材料'))
        self.canvas.update()

    def refresh(self):
        self.follow=True
        self.list.setCurrentRow(-1)
        self.live()

    def observe(self):
        """录制任务运行时使用它的帧，不另抢截图。"""
        from src.resolution import normalize_frame
        previous=source=locator=None
        trail=harvest_overlay.LiveTrail()
        while not self.stop.wait(.14):
            session=harvest_overlay.recording_session
            if session is not source:
                source=session
                previous=locator=None
                trail.clear()
                self.latest=None
            if session is not None and harvest_overlay.recording_snapshot():
                # 录制使用自己的轨迹；不把录制前后两次预览串在一起。
                locator=None
                trail.clear()
                self.latest=None
                continue
            try:
                if session is not None:
                    pair=session.map_frame
                    if not pair or pair[0]==previous or monotonic()-pair[0]>1:
                        continue
                    previous,frame=pair
                else:
                    executor=self.task.executor
                    if not executor.can_capture():
                        continue
                    frame=executor.method.get_frame(busy_wait=.055)
                    if frame is None:
                        continue
                    frame=normalize_frame(frame)
                if locator is None:
                    locator=h.harvest_locate.Locator(self.ground)
                pose=locator.sample(frame)
                stamp=monotonic()
                self.latest=(stamp,pose,locator.reason,trail.sample(stamp,pose),session)
                if not pose and locator.reason!='等待第二帧确认':
                    # 跨区传送后旧定位器只在上次位置附近寻找，须重新做全图匹配。
                    locator=None
                    self.stop.wait(.35)
            except (AttributeError,RuntimeError,TypeError,ValueError,OSError):
                stamp=monotonic()
                self.latest=(stamp,None,'等待游戏画面',trail.sample(stamp,None),session)
                self.stop.wait(.55)

    def show_location(self,waiting=False):
        last=self.latest
        if last and last[4] is not harvest_overlay.recording_session:
            last=None
        self.track=last[3] if last else ()
        self.pose=last[1] if last and monotonic()-last[0]<1.2 else None
        self.locate.setEnabled(True)
        if self.pose and self.follow:
            self.list.setCurrentRow(-1)
            self.focus_on(None,self.pose,reset=False)
        if self.pose:
            text='实时跟随' if self.follow else '浏览地图'
        else:
            text='定位中' if last and monotonic()-last[0]<1.2 else '等待游戏画面'
        self.status.setText(text+'  ·  '+str(sum(dist(p,self.pose[:2])*self.unit<=self.reach for p in self.points))+' 点' if self.pose else text)
        if waiting:
            self.caption=getattr(harvest_overlay.recording_session,'map_status','等待手动传送')
        else:
            self.caption=self.material+' · '+('实时定位' if self.pose else '请保持大世界小地图可见')
        self.canvas.update()


def open_map(task, material, reach, automatic=False):
    parent=QApplication.activeWindow()
    if not material or material=='请选择材料':
        QMessageBox.information(parent,'采集地图','请先选择一种采集材料。')
        return
    try:
        old=harvest_overlay.external_map
        if old is not None and old.material==material and old.reach==reach:
            old.showNormal()
            old.raise_()
            return old
        dialog=MaterialMap(task,material,reach)
        if old is not None:
            old.close()
    except (OSError,RuntimeError,KeyError,ValueError,IndexError,StopIteration) as exc:
        if automatic:
            raise
        QMessageBox.warning(parent,'地图资料不可用',str(exc))
        return
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    harvest_overlay.external_map=dialog
    if automatic:
        dialog.switch_size()
        area=QApplication.primaryScreen().availableGeometry()
        dialog.move(area.right()-dialog.width()-20,area.top()+60)
    dialog.show()
    return dialog
