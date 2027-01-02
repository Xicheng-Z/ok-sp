"""实时位置图上筛选和载入本地采集点，不改变自动采集设置。"""
from math import dist


def build_point_bar(owner, grid, tip):
    """仅在打开实时位置地图时加载 Qt 和点位层。"""
    from PySide6.QtCore import QSignalBlocker
    from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QToolTip, QWidget

    from src.daily_flow.modules import live_material_points as layer

    class PointBar(QWidget):
        def __init__(self, owner, grid, tip):
            super().__init__(owner)
            self.owner, self.grid, self.tip = owner, grid, tip
            row = QHBoxLayout(self)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(QLabel('采集物'))
            self.box = QComboBox()
            self.box.setStyleSheet('QComboBox, QComboBox QAbstractItemView {background:#213746; color:#edf6fa; padding:5px}')
            self.box.currentIndexChanged.connect(self.filter_points)
            row.addWidget(self.box, 1)
            button = QPushButton('导入点位')
            button.clicked.connect(self.import_points)
            row.addWidget(button)
            try:
                groups = layer.load(grid)
            except layer.ERRORS:
                self.set_points({})
                tip.setText('本机点位无法读取，请检查资料或重新导入点位文件。人物定位仍可使用。')
            else:
                self.set_points(groups)

        def set_points(self, groups):
            self.groups = groups
            with QSignalBlocker(self.box):
                self.box.clear()
                self.box.addItem(f'全部材料 · {sum(map(len, groups.values()))} 个点位')
                for name, points in groups.items():
                    self.box.addItem(f'{name} · {len(points)}', name)
                self.box.addItem('隐藏采集点', '')
                self.box.setEnabled(bool(groups))
            self.tip.setText('点位为静态参考，平面距离不区分楼层，也不代表已刷新。请保持大世界小地图可见。'
                             if groups else '暂无采集点。可导入有权使用的点位 JSON，也可直接使用本机已安装的采集资料。')
            self.filter_points()

        def filter_points(self):
            selected = self.box.currentData()
            self.names = {uv: name for name, points in self.groups.items()
                          if selected is None or selected == name for uv in points}
            self.owner.points = tuple(self.names)
            self.owner.canvas.update()

        def import_points(self):
            path, _ = QFileDialog.getOpenFileName(self, '选择有权使用的采集点位文件', '', '采集点位 (*.json)')
            if not path:
                return
            if layer.STORE.exists() and QMessageBox.question(
                    self, '替换点位', '替换上次导入的点位？原始采集资料不会改变。') != QMessageBox.Yes:
                return
            try:
                groups = layer.read(path, self.grid, install=True)
            except layer.ERRORS:
                QMessageBox.warning(self, '未导入点位', '请检查点位文件格式、地图版本和写入权限。原有点位已保留。')
                return
            self.set_points(groups)

        def label(self, uv):
            text = self.names[uv]
            if self.owner.pose:
                text += f' · 约 {dist(self.owner.pose[:2], uv) * self.owner.unit:.0f} 米'
            return text

        def hover(self, event):
            m = self.owner
            point = (m.center[0] + (event.position().x() - m.canvas.width()/2) / m.zoom,
                     m.center[1] + (event.position().y() - m.canvas.height()/2) / m.zoom)
            nearest = min(m.points, key=lambda uv: dist(point, uv), default=None)
            if nearest is not None and dist(point, nearest) * m.zoom <= 9:
                QToolTip.showText(event.globalPosition().toPoint(), self.label(nearest), m.canvas)
            else:
                QToolTip.hideText()

    return PointBar(owner, grid, tip)
