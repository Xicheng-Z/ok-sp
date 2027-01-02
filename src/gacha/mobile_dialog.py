"""从抽卡总结手动带走一份正式记录。小程序码为随包静态资源，与账号无关。"""
import time
from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue

from PySide6.QtCore import QRectF, QSize, Qt, QThreadPool, QTimer
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QFileDialog, QFrame, QHBoxLayout, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from ok.ui.qt.kit import Button, Label
from ok.ui.qt.kit.dialogs import Dialog
from ok.ui.qt.kit.theme import rgba, theme
from src.gacha.mobile import MobileExport, prepare
from src.gacha.paint import paint, radius
from src.look.controls import Pill
from src.look.icons import icon

CODE = Path(__file__).resolve().parents[2] / 'assets' / 'gacha' / 'mpcode.png'
CODE_SHA256 = '40f27932f8004a757e95590a6fbdad57416411c23ad7fe4a1a5fe254775e5590'
SCAN = '微信扫一扫，打开破幕抽卡记录本'
SEARCH = '或在微信小程序搜索『破幕抽卡记录本』'
CENTER = Qt.AlignmentFlag.AlignCenter
ACROSS, DOWN = QBoxLayout.Direction.LeftToRight, QBoxLayout.Direction.TopToBottom


def start_export(page) -> SimpleQueue | None:
    """按下时提前整理长记录。每次请求单独交接，切换账号或关窗即可丢弃旧结果。"""
    if page.summary.total < 1500 and not any(pool.gap for pool in page.summary.pools):
        return None
    store, uid = page.store, page.uid
    result = SimpleQueue()

    def read():
        try:
            data = prepare(store, uid)
        except Exception:
            message = '整理失败，请关闭窗口后重试。'
            data = MobileExport(copy_error=message, file_error=message)
        result.put(data)

    QThreadPool.globalInstance().start(read)
    return result


def _line(text='', role='body', centered=False):
    label = Label(text, role, word_wrap=True)
    label.setMinimumWidth(1)
    if centered:
        label.setAlignment(CENTER)
    return label


class CodeZoom(Dialog):
    """点码查看原图。小窗口只缩小，不裁边。"""

    def __init__(self, parent, image):
        super().__init__(parent, '', width=504, cancel_text='收起')
        self.title_label.hide()
        self.ok_button.hide()
        self.ok_button.setEnabled(False)
        self.image = image
        self.code = Label()
        self.code.setAlignment(CENTER)
        self.code.setStyleSheet(f'background: white; border-radius: {radius("mobile_zoom", 16)}px')
        self.body.addWidget(self.code, 0, CENTER)
        self.body.addWidget(_line(SCAN, 'strong', True))
        self.body.addWidget(_line(SEARCH, 'secondary', True))
        self.cancel_button.setFixedWidth(92)
        self._buttons.setStretch(0, 1)
        self._buttons.addStretch(1)

    def _fit(self):
        window = self.parentWidget()
        side = max(96, min(self.image.width(), window.width()-130, window.height()-255))
        pixels = round(side*self.devicePixelRatioF())
        picture = self.image.scaledToWidth(pixels, Qt.TransformationMode.SmoothTransformation)
        picture.setDevicePixelRatio(self.devicePixelRatioF())
        self.code.setFixedSize(side+24, side+24)
        self.code.setPixmap(picture)
        super()._fit()


class MobileDialog(Dialog):
    def __init__(self, page):
        super().__init__(page, '在手机上查看抽卡记录', '在微信里查看五池分析、保底进度和每次出金',
                         cancel_text='关闭', width=900)
        self.page = page
        self.zoom_dialog = None
        self.image = QPixmap()
        try:
            data = CODE.read_bytes()
        except OSError:
            data = b''
        if sha256(data).hexdigest() == CODE_SHA256:
            self.image.loadFromData(data)
        self.ok_button.hide()
        self.ok_button.setEnabled(False)
        self.cancel_button.setFixedWidth(92)
        self.title_label.setStyleSheet(f'font-size: 22px; font-weight: 700; color: {paint("text").name()}')
        self.accent = paint('live').name()
        self.edge = rgba(paint('hair'), .2)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.scroll.setWidget(content)
        content.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        self.body.addWidget(self.scroll)
        self.stack = QVBoxLayout(content)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.setSpacing(12)
        box = QFrame()
        box.setObjectName('mobileExport')
        tint = rgba(paint('text' if theme.is_dark() else 'track_on'), .06)
        box.setStyleSheet(f'QFrame#mobileExport {{ background: {tint}; border-radius: {radius("mobile_card", 21)}px }}')
        self.split = QBoxLayout(ACROSS, box)
        self.split.setSpacing(20)
        self.split.addLayout(self._export(), 1)
        self.rule = QFrame()
        self.rule.setStyleSheet(f'background: {self.edge}')
        self.split.addWidget(self.rule)
        self.split.addLayout(self._scan(), 1)
        self.stack.addWidget(box)
        self._instructions()
        self.wait = QTimer(self, interval=20)
        self.wait.timeout.connect(self._receive)

    def _export(self):
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addStretch()
        self.account = Label('', 'strong')
        self.account.setStyleSheet('font-size: 15px')
        col.addWidget(self.account)
        amount = QHBoxLayout()
        self.number = Label('', 'display')
        self.number.setStyleSheet('font-size: 36px; font-weight: 700')
        amount.addWidget(self.number)
        unit = Label('抽可导出', 'strong')
        unit.setStyleSheet('font-size: 15px; padding-top: 8px')
        amount.addWidget(unit, 1)
        col.addLayout(amount)
        self.updated = Label('', 'secondary')
        col.addWidget(self.updated)
        self.warning = _line('', 'secondary')
        col.addWidget(self.warning)
        col.addSpacing(10)
        self.actions = QBoxLayout(ACROSS)
        self.copy_button = Pill('go', '复制抽卡记录', 'copy', least=164) if self.page.new else Button(
            '复制抽卡记录', QIcon(icon('copy', '#ffffff', 18, self.devicePixelRatioF())), 'primary')
        self.copy_button.clicked.connect(self._copy)
        self.save_button = Button('保存为文件', variant='subtle')
        self.save_button.setStyleSheet(f'QLabel:enabled {{color: {self.accent}}}')
        self.save_button.clicked.connect(self._save)
        self.actions.addWidget(self.copy_button)
        self.actions.addWidget(self.save_button)
        self.actions.addStretch()
        col.addLayout(self.actions)
        col.addSpacing(3)
        self.feedback = _line('', 'secondary')
        col.addWidget(self.feedback)
        privacy = QHBoxLayout()
        badge = Label()
        badge.setPixmap(icon('shield', paint('text_secondary').name(), 14, self.devicePixelRatioF()))
        privacy.addWidget(badge)
        privacy.addWidget(_line('仅在你点击复制或保存时导出 UID 和抽卡记录。OK-SP 不会上传，请只发给自己。', 'caption'), 1)
        col.addLayout(privacy)
        col.addStretch()
        return col

    def _scan(self):
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addStretch()
        if not self.image.isNull():
            self.code_button = QPushButton(QIcon(self.image), '')
            self.code_button.setAccessibleName('放大小程序码')
            self.code_button.setToolTip('点击放大')
            self.code_button.setFixedSize(178, 178)
            self.code_button.setIconSize(QSize(154, 154))
            self.code_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.code_button.setStyleSheet(
                f'QPushButton {{background: white; border: 2px solid white; border-radius: {radius("mobile_code", 18)}px}}'
                f'QPushButton:hover, QPushButton:focus {{border-color: {self.accent}}}')
            self.code_button.clicked.connect(self._zoom)
            row = QHBoxLayout()
            row.addStretch()
            row.addSpacing(28)
            row.addWidget(self.code_button)
            zoom = QPushButton(QIcon(icon('zoom_in', self.accent, 16, self.devicePixelRatioF())), '')
            zoom.setFixedSize(28, 28)
            zoom.setAccessibleName('放大小程序码')
            zoom.setStyleSheet(f'background: {paint("surface_alt").name()}; border-radius: 14px')
            zoom.setCursor(Qt.CursorShape.PointingHandCursor)
            zoom.clicked.connect(self._zoom)
            row.addWidget(zoom, 0, Qt.AlignmentFlag.AlignBottom)
            row.addStretch()
            col.addLayout(row)
            col.addSpacing(1)
            scan = _line(SCAN, 'strong', True)
            scan.setStyleSheet('font-size: 15px')
            col.addWidget(scan)
            col.addWidget(_line(SEARCH, 'caption', True))
        else:
            col.addWidget(_line(SEARCH[1:], 'strong', True))
        col.addStretch()
        return col

    def _instructions(self):
        how = '用微信扫码打开小程序' if not self.image.isNull() else '在微信里搜索并打开小程序'
        self.stack.addSpacing(4)
        for n, step in enumerate((
            '在 OK-SP 点「复制抽卡记录」。',
            f'用电脑微信发给自己的「文件传输助手」，在手机上复制消息，再{how}。',
            '点「导入记录」→「粘贴内容」→「粘贴」→「预览记录」，核对 UID 和新增抽数，点「确认导入并查看分析」。',
        ), 1):
            row = QHBoxLayout()
            row.setSpacing(10)
            number = Label(str(n), 'strong')
            number.setFixedSize(24, 24)
            number.setAlignment(CENTER)
            number.setStyleSheet(f'color: {self.accent}; background: {rgba(paint("live"), .09)}; border-radius: 12px')
            row.addWidget(number, 0, Qt.AlignmentFlag.AlignTop)
            text = _line(step)
            text.setStyleSheet('font-size: 14px')
            row.addWidget(text, 1)
            self.stack.addLayout(row)
        shortcut = _line('已在用电脑微信？直接在电脑微信里打开小程序粘贴，省去转发。', 'secondary')
        shortcut.setStyleSheet(f'color: {self.accent}; padding-left: 34px')
        self.stack.addWidget(shortcut)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f'background: {self.edge}')
        self.stack.addWidget(divider)
        self.stack.addWidget(_line('导入后先保存在本机。云功能可用时，回首页点 UID → 账号管理 → 同步到云端，会同步全部账号。', 'secondary'))

    def _fit(self):
        window = self.parentWidget()
        width = min(self._width, max(320, window.width()-48))
        wide = width >= 750
        margin = 34 if wide else 18
        self.panel.layout().setContentsMargins(margin, 24, margin, 20)
        self.split.setContentsMargins(28 if wide else 14, 18, 28 if wide else 14, 18)
        self.split.setDirection(ACROSS if wide else DOWN)
        self.actions.setDirection(ACROSS if width >= 390 else DOWN)
        self.rule.setMinimumSize(1, 1)
        self.rule.setMaximumSize(1 if wide else 16777215, 16777215 if wide else 1)
        room = width - 2*margin - 4
        high = self.stack.totalHeightForWidth(room)
        limit = max(100, window.height()-234)
        if high > limit:
            high = self.stack.totalHeightForWidth(room - self.scroll.verticalScrollBar().sizeHint().width())
        self.scroll.widget().setMinimumHeight(high)
        self.scroll.setFixedHeight(min(limit, high))
        super()._fit()

    def refresh(self, pending=None):
        self.wait.stop()
        self.uid = self.page.uid
        self.pending = pending if pending is not None else start_export(self.page)
        if self.pending is None:
            self._fill(prepare(self.page.store, self.uid))
        elif self.pending.empty():
            self._fill(MobileExport(saved=self.page.saved, copy_error='正在整理抽卡记录…', file_error='正在整理抽卡记录…'))
            self.number.setText('…')
            self.wait.start()
        else:
            self._receive()

    def _receive(self):
        # 动画中间重新排版会让弹窗直接跳到终点。等这次进场结束再换掉等待提示。
        if self.pending.empty() or getattr(getattr(self, 'twin', None), 'moving', False):
            return
        self.wait.stop()
        self._fill(self.pending.get_nowait())
        self.pending = None

    def _fill(self, data):
        self.data = data
        uid = self.uid
        masked = uid[:2] + '••••' + uid[-3:] if len(uid) >= 7 else '••••' + uid[2:][-2:]
        self.account.setText(f'UID  {masked}' if uid else '暂无抽卡记录')
        self.number.setText(f'{data.count:,}')
        stamp = time.strftime('%Y-%m-%d %H:%M', time.localtime(data.saved)) if data.saved else '—'
        self.updated.setText(f'最近更新　{stamp}')
        self.copy_button.setEnabled(not data.copy_error)
        self.save_button.setEnabled(not data.file_error)
        message = data.copy_error or data.file_error
        if not message and len(data.text) > 8000:
            message = '消息较长，微信转发建议用「保存为文件」。'
        self.warning.setText(' '.join(filter(None, (data.partial_note, message))))
        self.warning.setVisible(bool(self.warning.text()))
        self._tell('')

    def _tell(self, message, error=False):
        self.feedback.setStyleSheet(f'color: {paint("danger").name() if error else self.accent}')
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))
        if self.isVisible():
            self._fit()

    def _copy(self):
        if self.uid != self.page.uid:
            self.refresh()
            return
        if self.data.copy_to(QGuiApplication.clipboard()):
            self._tell(f'已复制 {self.data.count} 抽，可到小程序粘贴')
        else:
            self._tell('复制失败，请重试或保存为文件。' if not self.data.file_error else '复制失败，请重试。', True)

    def _save(self):
        data = self.data
        path, _ = QFileDialog.getSaveFileName(self, '保存抽卡记录', '破幕抽卡记录.json', '抽卡记录 (*.json)')
        if not path:
            return
        if self.uid != self.page.uid or self.data is not data:
            self.refresh()
            self._tell('账号或记录已变化，请重新保存。', True)
        elif data.save_to(path, self.page.store):
            self._tell('已保存。把文件发给自己的文件传输助手，在小程序点『导入记录 → 选择文件』，从聊天记录选取后预览并确认。')
        else:
            self._tell('保存失败，请换到存档目录以外的位置重试。', True)

    def _zoom(self):
        if self.zoom_dialog is None:
            dialog = self.zoom_dialog = CodeZoom(self, self.image)
            for closed in (dialog.accepted, dialog.rejected):
                closed.connect(self._zoom_closed)
            self.page._open(dialog)
            if getattr(dialog, 'twin', None):
                dialog.twin.button = self.code_button, QRectF(self.code_button.rect())

    def _zoom_closed(self):
        self.zoom_dialog = None
        self.code_button.setFocus()
