"""通过 Qt 队列把任务结果传给主线程，复用框架截图查看器。"""
from PySide6.QtCore import QObject, Signal, Slot, Qt
from PySide6.QtGui import QImage
from src.daily import Observation
from src.vision import private_screenshot
from src.overview import Overview, PendingWatch, attach_pending_entry
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QPlainTextEdit
from ok.ui.qt.debug.diagnosis_page import ScreenshotView


class Preview(QObject):
    ready = Signal(object, object)

    def __init__(self, exit_event):
        super().__init__()
        self.dialog = None
        self.ready.connect(self.show_result, Qt.ConnectionType.QueuedConnection)

    def on_show_main_window(self, window):
        QApplication.setWindowIcon(window.windowIcon())
        self.window = window
        self.dialog = None
        from ok import og
        from src.windows import install_auto_connect, install_game_start
        install_game_start(og.app)
        try:
            install_auto_connect()
        except Exception:
            pass
        self.pending_watch = PendingWatch(window)  # #68：有待核验记录时提示并给出只读入口

    @Slot(object, object)
    def show_result(self, frame, text):
        if self.dialog is not None:
            self.dialog.close()
        dialog = QDialog(self.window)
        self.dialog = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda _: setattr(self, 'dialog', None))
        layout = QVBoxLayout(dialog)
        if frame is not None:
            frame = private_screenshot(frame)
            h, w = frame.shape[:2]
            view = ScreenshotView()
            fmt = QImage.Format.Format_BGR888 if frame.shape[2] == 3 else QImage.Format.Format_RGB32
            view.set_image(None, QImage(frame.data, w, h, frame.strides[0], fmt).copy())
            layout.addWidget(view, 3)
            dialog.setWindowTitle(f'截图预览 · {w} × {h}')
            screen = self.window.screen().availableGeometry()
            dialog.resize(min(960, int(screen.width() * .8)), min(660, int(screen.height() * .8)))
        else:
            dialog.setWindowTitle('OCR 识别结果')
            dialog.resize(560, 360)
        if isinstance(text, Observation):
            dialog.setWindowTitle('日常总览 · ' + text.page)
            if frame is None:
                screen = self.window.screen().availableGeometry()
                dialog.resize(min(900, int(screen.width()*.82)), min(580, int(screen.height()*.75)))
            result = Overview()
            result.show_observation(text)
            layout.addWidget(result, 3)
        elif text:
            if frame is None and text.startswith('城市地产 · 独立窗口'):
                dialog.setWindowTitle('自动地产 · 独立窗口验收')
            elif frame is None and text.startswith('城市地产 · 游戏窗口'):
                dialog.setWindowTitle('自动地产收益领取 · 执行结果')
            result = QPlainTextEdit()
            result.setReadOnly(True)
            result.setPlainText(text)
            layout.addWidget(result, 1)
        attach_pending_entry(layout)
        dialog.show()
