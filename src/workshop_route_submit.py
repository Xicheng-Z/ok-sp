"""作者确认投稿后才上传纯数据路线。"""


def submit_dialog(parent, client, route, size):
    from concurrent.futures import ThreadPoolExecutor
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout
    from ok.ui.qt.kit import Button, Label, theme
    from src import workshop_routes

    class Submission(QDialog):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle('分享采集路线')
            self.resize(510, 440)
            self.code = None
            self.pending = None
            self.poll = QTimer(self)
            self.poll.timeout.connect(self.finish)
            body = QVBoxLayout(self)
            body.setContentsMargins(22, 20, 22, 18)
            body.setSpacing(12)
            body.addWidget(Label('分享采集路线', 'title'))
            preview = QPlainTextEdit()
            preview.setReadOnly(True)
            preview.setPlainText(workshop_routes.preview_shared(workshop_routes.shared.portable(route)))
            body.addWidget(preview)
            self.notes = QPlainTextEdit()
            self.notes.setAccessibleName('路线说明')
            self.notes.setPlaceholderText('说明采集目标、路上需要注意的障碍或角色要求。请勿填写个人信息。')
            self.notes.setMaximumHeight(86)
            body.addWidget(self.notes)
            self.status = Label('', 'secondary', word_wrap=True)
            self.status.setTextFormat(Qt.PlainText)
            self.status.setText(f'分享文件 {size/1024:.1f} KiB。只提交路线说明、起点、路点与跳跃、冲刺动作。'
                                '审核通过后公开，不上传地图、截图或原始键鼠记录。')
            body.addWidget(self.status)
            buttons = QHBoxLayout()
            buttons.addStretch()
            self.cancel = Button('取消')
            self.send = Button('提交审核', 'share', 'primary')
            self.cancel.clicked.connect(self.reject)
            self.send.clicked.connect(self.submit)
            self.send.setEnabled(False)
            self.notes.textChanged.connect(self.changed)
            buttons.addWidget(self.cancel)
            buttons.addWidget(self.send)
            body.addLayout(buttons)
            theme.install(self)

        def changed(self):
            self.send.setEnabled(not self.pending and 1 <= len(self.notes.toPlainText().strip()) <= 1600)

        def submit(self):
            if self.pending:
                return
            self.send.setEnabled(False)
            self.cancel.setEnabled(False)
            self.notes.setReadOnly(True)
            self.status.setText('正在提交审核，请稍候…')
            self.pending = pool.submit(workshop_routes.publish, client, route, self.notes.toPlainText())
            self.poll.start(100)

        def finish(self):
            if not self.pending.done():
                return
            self.poll.stop()
            future, self.pending = self.pending, None
            self.cancel.setEnabled(True)
            try:
                self.code = future.result()
            except ValueError as exc:
                self.status.setText(str(exc))
            except Exception:
                self.status.setText('没有收到工坊确认，请先在「我的投稿」中核对结果，不要重复提交。')
            else:
                self.accept()
                return
            self.notes.setReadOnly(False)

        def reject(self):
            if not self.pending:
                super().reject()

        def closeEvent(self, event):
            if self.pending:
                event.ignore()
            else:
                super().closeEvent(event)

    pool = ThreadPoolExecutor(max_workers=1)
    dialog = Submission()
    try:
        dialog.exec()
        return dialog.code
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        dialog.deleteLater()
