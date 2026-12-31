"""离线模式不启动 OK 的窗口设备管理器，复用已安装的本地识别引擎。"""
from pathlib import Path

import cv2
import numpy as np
from ok import Box
from ok.feature.FeatureSet import crop_filename
from PySide6.QtCore import QRect, QThread, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QRubberBand,
                               QSpinBox, QTabWidget, QVBoxLayout)

from src.overview import Overview
from src.read_daily import FOLDER, LABELS, REGIONS, analyze, offline_features
from src.estate_reader import CROPS, client, inspect


def read_image(path):
    data = np.fromfile(path, np.uint8)
    frame = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if frame is None:
        raise ValueError('无法解码图片')
    return frame


def save_crop(frame, key, rect, folder=FOLDER, estate=False):
    h, w = frame.shape[:2]
    x, y, width, height = rect
    if estate:
        x0, y0, x1, y1 = CROPS[key][1]
        left, top, right, bottom = x0/1920, y0/1080, x1/1920, y1/1080
    else:
        left, top, right, bottom = REGIONS[key]
    if not (width >= 8 and height >= 8 and left*w <= x and top*h <= y
            and x + width <= right*w and y + height <= bottom*h):
        raise ValueError('选区太小或超出该类别的搜索范围。请只框选对应的局部标志。')
    crop = frame[y:y+height, x:x+width]
    if max(s[0] for s in cv2.meanStdDev(crop)[1]) < 5:
        raise ValueError('选区缺乏纹理，请包含文字或完整图案。')
    folder.mkdir(exist_ok=True, parents=True)
    if any(folder.glob(key + '_*x*_*_*.png')):
        raise ValueError('该类别已有模板。请先将旧图移出 assets/templates 后再保存。')
    target = folder / crop_filename(key, w, h, x, y)
    ok, encoded = cv2.imencode('.png', crop)
    if not ok:
        raise ValueError('裁图编码失败')
    with target.open('xb') as f:
        f.write(encoded.tobytes())
    return target


class Reader(QThread):
    engine = None
    estate = False

    def read(self, image):
        if self.engine is None:
            from onnxocr.onnx_paddleocr import ONNXPaddleOcr
            from src.ocr_threads import install
            install()
            self.engine = ONNXPaddleOcr(use_angle_cls=False, use_npu=True, use_openvino=True)
        for pts, (text, score) in self.engine.ocr(image)[0] or ():
            if score >= self.threshold:
                x, y = pts[0]
                yield Box(x, y, pts[2][0]-x, pts[2][1]-y, score, text)

    def run(self):
        self.error = ''
        self.result = None
        try:
            self.frame = read_image(self.path)
            if self.estate:
                self.frame = client(self.frame)
                if self.frame is None:
                    self.error = '地产专查需要完整 16:9 客户区或本次 1924×1134 录屏帧。'
                    return
                view, boxes, logs = inspect(self.frame, offline_features(), self.read,
                                            lambda line: self.engine.ocr(line, det=False)[0])
                self.result = view.report(), boxes, logs
            else:
                self.result = analyze(self.frame, offline_features(), self.read)
        except Exception as exc:
            self.error = f'识别失败（{type(exc).__name__}）。请检查图片、模板目录和运行环境。'


class Canvas(QLabel):
    def __init__(self):
        super().__init__('导入简中原始截图，在图上拖动可框选本地模板')
        self.setMinimumSize(360, 160)
        from PySide6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet('background: #202734; color: white; border-radius: 5px')
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self.image = None
        self.start = None
        self.rect_px = None

    def set_frame(self, frame):
        h, w = frame.shape[:2]
        self.image = QPixmap.fromImage(QImage(frame.data, w, h, frame.strides[0], QImage.Format.Format_BGR888))
        self.fit()

    def fit(self):
        self.band.hide()
        self.rect_px = self.start = None
        if self.image:
            pix = self.image.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
            self.setPixmap(pix)
            self.area = QRect((self.width()-pix.width())//2, (self.height()-pix.height())//2,
                              pix.width(), pix.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def mousePressEvent(self, event):
        self.band.hide()
        self.rect_px = None
        if self.image and self.area.contains(event.pos()):
            self.start = event.pos()

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.band.setGeometry(QRect(self.start, event.pos()).normalized().intersected(self.area))
            self.band.show()

    def mouseReleaseEvent(self, event):
        if self.start is None:
            return
        self.mouseMoveEvent(event)
        box = self.band.geometry().translated(-self.area.topLeft())
        sx, sy = self.image.width()/self.area.width(), self.image.height()/self.area.height()
        self.rect_px = round(box.x()*sx), round(box.y()*sy), round(box.width()*sx), round(box.height()*sy)
        self.start = None


class OfflineDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('ok-sp · 离线截图检查')
        screen = self.screen().availableGeometry()
        self.resize(min(1120, int(screen.width()*.9)), min(800, int(screen.height()*.86)))
        self.worker = Reader(self)
        self.worker.finished.connect(self.show_result)
        self.path = None
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(['日常总览', '城市地产专查'])
        head.addWidget(self.mode)
        self.open_button = QPushButton('导入截图…')
        self.open_button.clicked.connect(self.pick)
        head.addWidget(self.open_button)
        self.retry = QPushButton('重新识别')
        self.retry.setEnabled(False)
        self.retry.clicked.connect(lambda: self.load(self.path))
        head.addWidget(self.retry)
        self.threshold = QSpinBox()
        self.threshold.setRange(1, 100)
        self.threshold.setValue(70)
        self.threshold.setPrefix('OCR ')
        self.threshold.setSuffix('%')
        head.addWidget(self.threshold)
        self.status = QLabel('仅本地处理，不绑定窗口')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        head.addWidget(self.status, 1)
        layout.addLayout(head)
        self.canvas = Canvas()
        layout.addWidget(self.canvas, 3)
        row = QHBoxLayout()
        row.addWidget(QLabel('拖动框选已获授权的局部标志'))
        self.kind = QComboBox()
        self.mode.currentIndexChanged.connect(self.change_mode)
        for key, name in LABELS.items():
            self.kind.addItem(name, key)
        row.addWidget(self.kind)
        self.save = QPushButton('保存本地模板')
        self.save.setEnabled(False)
        self.save.clicked.connect(self.save_selected)
        row.addWidget(self.save)
        row.addStretch()
        layout.addLayout(row)
        self.tabs = QTabWidget()
        self.fields = []
        for title in ['日常总览', '文字与坐标', '模板命中']:
            field = Overview() if not self.fields else QPlainTextEdit()
            field.setReadOnly(True)
            self.tabs.addTab(field, title)
            self.fields.append(field)
        layout.addWidget(self.tabs, 2)

    def change_mode(self, index):
        self.kind.clear()
        for key, item in (CROPS if index else LABELS).items():
            self.kind.addItem(item[0] if index else item, key)
        if self.path:
            self.load(self.path)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择本地截图', '', '图片 (*.png *.jpg *.jpeg *.bmp *.webp)')
        if path:
            self.load(path)

    def load(self, path):
        if not path or self.worker.isRunning():
            return
        self.path = path
        self.worker.path = path
        self.worker.estate = self.mode.currentIndex() == 1
        self.worker.threshold = self.threshold.value() / 100
        self.status.setText('正在本地识别，首次加载模型需要一点时间…')
        for w in (self.retry, self.open_button, self.save, self.threshold, self.mode):
            w.setEnabled(False)
        self.canvas.image = None
        self.canvas.clear()
        self.canvas.fit()
        for field in self.fields:
            field.clear()
        self.worker.start()

    def show_result(self):
        for w in (self.retry, self.open_button, self.threshold, self.mode):
            w.setEnabled(True)
        self.tabs.setCurrentIndex(0)
        if self.worker.error:
            self.status.setText('未能识别')
            self.fields[0].setPlainText(self.worker.error)
            return
        frame = self.worker.frame
        self.canvas.set_frame(frame)
        self.save.setEnabled(True)
        result, boxes, diagnostics = self.worker.result
        h, w = frame.shape[:2]
        self.status.setText(f'{w} × {h}  ·  {len(boxes)} 块文字  ·  {Path(self.path).name[:28]}')
        self.fields[0].show_observation(result)
        self.fields[1].setPlainText('\n'.join(f'{b.confidence:.2f}   ({b.x}, {b.y})   {b.name}' for b in boxes))
        self.fields[2].setPlainText('\n'.join(diagnostics) or '未加载本地模板。当前使用 OCR。')

    def save_selected(self):
        if self.canvas.rect_px is None:
            self.status.setText('请在图中按住鼠标左键拖动框选。')
            return
        try:
            target = save_crop(self.worker.frame, self.kind.currentData(), self.canvas.rect_px, estate=self.worker.estate)
            self.status.setText(f'已保存 {target.name}，可重新识别')
        except (ValueError, OSError, cv2.error) as exc:
            QMessageBox.warning(self, '未保存模板', str(exc))

    def reject(self):
        if not self.worker.isRunning():
            super().reject()
        else:
            self.status.setText('请等待本次识别完成后关闭。')
