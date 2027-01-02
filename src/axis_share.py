"""打轴页的投稿窗口。先核对公开内容，再填说明提交审核。也可以导出 JSON 到网页投稿。"""
from hashlib import sha256
from pathlib import Path
from time import monotonic

from src import workshop_axis, workshop_installed, workshop_publish
from src.daily_flow.axis import check
from src.workshop_cloud import Client, Expired, workshop_origin

READY = '提交即表示你有权公开这些内容。审核通过后，其他玩家才能看到。'
POLL_MS, PAIR_SECONDS = 3500, 300


def preview(dialog, axis):
    from PySide6.QtCore import Qt
    dialog.message_label.setTextFormat(Qt.PlainText)
    dialog.message_label.setText(workshop_axis.public_text(axis))
    dialog.message_label.show()


def tags_of(text):
    """和网页一致，用空格分隔，最多 8 个，每个不超过 16 字。"""
    tags = list(dict.fromkeys(tag for word in text.split() if (tag := word.lstrip('#'))))
    if len(tags) > 8 or any(len(t) > 16 or not t.isprintable() or set('<>') & set(t) for t in tags):
        raise workshop_publish.Unavailable('标签最多 8 个，每个不超过 16 字，用空格分隔。')
    return ' '.join(tags)


def publish(client, axis, description, *, title, tags='', code='', notes=''):
    """title 是工坊里的作品名，不改轴本身的名称。code 留空为新作品。"""
    return workshop_publish.submit(
        client, workshop_publish.AXIS, workshop_axis.export(axis), description, title=axis.name,
        category='战斗轴', tags=tags_of(tags), code=code, notes=notes, name=title)


def mine(client):
    """当前账号的战斗轴和登录名。会话过期时登录名为空。"""
    items, user = client.listing('mine')
    return [x for x in items if x.kind == workshop_axis.KIND], user


def share_dialog(parent, client, axis, content):
    from concurrent.futures import ThreadPoolExecutor
    from PySide6.QtCore import Qt, QTimer, QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget
    from ok.ui.qt.kit import Button, ComboBox, Dialog, Label

    def message(text=''):
        label = Label('', 'secondary', word_wrap=True)
        label.setTextFormat(Qt.PlainText)
        label.setText(text)
        return label

    class Share(Dialog):
        """核对、填写、完成三步在同一个窗口里。"""

        def __init__(self):
            super().__init__(parent, '分享到工坊', '', ok_text='下一步', cancel_text='取消',
                             width=580, scroll_message=True)
            self.step = 'check'
            self.works, self.user, self.code = [], '', ''
            self.filled = ''        # 自动填入的说明，和输入框一致表示玩家没改过
            self.job = self.after = self.secret = None
            self.locked = False     # 结果不明后不能再次提交
            self.offline = False    # 有会话，但读不到自己的投稿
            self.pool = ThreadPoolExecutor(max_workers=1)
            self.timer = QTimer(self)
            self.timer.setInterval(100)
            self.timer.timeout.connect(self.collect)
            self.pairing = QTimer(self)
            self.pairing.setInterval(POLL_MS)
            self.pairing.timeout.connect(self.poll)
            self.back = self.add_button('back', '上一步')
            self.export = self.add_button('export', '导出 JSON')
            self.export.setToolTip('保存文件后到工坊网页投稿')
            self.form = QWidget()
            fields = QVBoxLayout(self.form)
            fields.setContentsMargins(0, 0, 0, 0)
            fields.setSpacing(10)
            self.target = ComboBox()
            self.target.addItem('新作品')
            self.target.currentIndexChanged.connect(self.choose)
            self.name = self.text(QLineEdit(), '工坊里显示的名称')
            self.name.setMaxLength(48)
            self.name.setText(axis.name)
            self.tags = self.text(QLineEdit(), '用空格分隔，最多 8 个')
            self.tags.setMaxLength(120)
            self.tags.setText(' '.join(dict.fromkeys(axis.team)))
            self.about = self.text(QPlainTextEdit(), '适合什么场景、需要什么练度、怎么打。最多 1600 字，请勿填写个人信息。')
            self.about.setFixedHeight(96)
            self.about.textChanged.connect(self.changed)
            self.notes = self.text(QPlainTextEdit(), '这一版改了什么，最多 500 字')
            self.notes.setFixedHeight(58)
            self.notes.textChanged.connect(self.changed)
            for caption, widget in (('发布为', self.target), ('作品名称', self.name), ('标签', self.tags),
                                    ('作品说明', self.about), ('更新说明（可选）', self.notes)):
                widget.setAccessibleName(caption)
                field = QWidget()
                field.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
                column = QVBoxLayout(field)
                column.setContentsMargins(0, 0, 0, 0)
                column.setSpacing(4)
                column.addWidget(Label(caption, 'secondary'))
                column.addWidget(widget)
                fields.addWidget(field)
            self.update_field = field
            self.update_field.hide()
            self.receipt = Label('', 'display')
            self.receipt.setAlignment(Qt.AlignCenter)
            self.receipt.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.status = message(READY)
            self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.login = Button('使用 GitHub 登录', 'github', 'secondary', 'small')
            self.login.clicked.connect(lambda: self.load() if self.offline else self.pair())
            self.body.addWidget(self.form)
            self.body.addWidget(self.receipt)
            self.body.addWidget(self.status)
            self.body.addWidget(self.login, 0, Qt.AlignLeft)
            for widget in (self.form, self.receipt, self.status, self.login, self.back):
                widget.hide()

        def text(self, widget, hint):
            widget.setPlaceholderText(hint)
            if isinstance(widget, QPlainTextEdit):
                widget.setTabChangesFocus(True)
            return widget

        def open(self):
            super().open()
            if client.token:
                self.load()

        # 后台请求 --------------------------------------------------

        def run(self, operation, done, failed):
            self.after = done, failed
            self.job = self.pool.submit(operation)
            self.timer.start()
            self.changed()

        def collect(self):
            if not self.job.done():
                return
            self.timer.stop()
            job, self.job = self.job, None
            done, failed = self.after
            try:
                result = job.result()
            except Exception as error:
                failed(error)
            else:
                done(result)
            self.changed()

        def load(self):
            def done(found):
                before = self.chosen()
                self.works, self.user = found
                self.target.blockSignals(True)
                while self.target.count() > 1:
                    self.target.removeItem(1)
                for work in self.works:
                    self.target.addItem(f'更新 {work.code}「{work.name}」')
                # 重新登录后仍停在原来选的作品，换了账号就回到新作品。
                codes = [work.code for work in self.works]
                self.target.setCurrentIndex(codes.index(before.code)+1 if before and before.code in codes else 0)
                self.target.blockSignals(False)
                self.choose()
                if not self.user:
                    self.say('登录已失效，请重新登录。')
                digest = sha256(content).hexdigest()
                same = next((w for w in self.works if w.sha256 == digest), None)
                if same:
                    self.say(f'同样的内容已经投过，分享码 {same.code}，请先查看我的投稿。')

            def failed(error):
                if isinstance(error, Expired):
                    return self.say(str(error))
                self.offline = True
                self.say('连不上工坊，请检查网络后重试，也可以导出 JSON。')

            self.offline = False
            self.run(lambda: mine(client), done, failed)

        # 登录 ------------------------------------------------------

        def pair(self):
            self.secret, code, link = client.pairing()
            if not QDesktopServices.openUrl(QUrl(link)):
                self.secret = None
                return self.say('浏览器没有打开，请重试，也可以导出 JSON。')
            self.deadline = monotonic()+PAIR_SECONDS
            self.say(f'配对码 {code}。请在浏览器登录 GitHub，核对相同的配对码后确认，5 分钟内有效。')
            self.pairing.start()
            self.changed()

        def poll(self):
            if monotonic() > self.deadline:
                self.pairing.stop()
                self.secret = None
                self.say('登录已超时，请重新登录。')
                return self.changed()
            if not self.job:
                self.run(lambda: client.poll(self.secret), self.paired, lambda _: None)

        def paired(self, ok):
            if ok:
                self.pairing.stop()
                self.secret = None
                self.say('登录成功，正在读取你的投稿…')
                self.load()

        # 填写和提交 --------------------------------------------------

        def say(self, text):
            self.status.setText(text or READY)
            self.fit()

        def fit(self):
            if self.isVisible():
                self._fit()

        def turn(self, step):
            self.step = step
            checking, filling = step == 'check', step == 'fill'
            self.message_label.setVisible(checking)
            self.export.setVisible(step != 'done')
            self.back.setVisible(filling)
            self.receipt.setVisible(step == 'done')
            self.form.setVisible(filling)
            self.status.setVisible(not checking)
            self.ok_button.setText({'check': '下一步', 'fill': '提交审核', 'done': '复制分享码'}[step])
            self.cancel_button.setText('关闭' if step == 'done' else '取消')
            self.changed()
            self.fit()
            if filling:
                self.about.setFocus()

        def chosen(self):
            index = self.target.currentIndex()
            return self.works[index-1] if 0 < index <= len(self.works) else None

        def choose(self, _=0):
            """没改过的内容跟着所选作品换，玩家改过的保留。"""
            work = self.chosen()
            self.update_field.setVisible(bool(work))
            if not self.name.isModified():
                self.name.setText(work.name if work else axis.name)
            if not self.tags.isModified():
                self.tags.setText(' '.join(work and work.tags or dict.fromkeys(axis.team)))
            if self.about.toPlainText().strip() in ('', self.filled.strip()):
                self.filled = work.description if work else ''
                self.about.setPlainText(self.filled)
            self.say(f'将更新 {work.code}「{work.name}」，分享码不变，版本号自动加一。' if work else '')

        def changed(self):
            sending = self.step == 'sending'
            written = (self.about.toPlainText().strip() and len(self.about.toPlainText().strip()) <= 1600
                       and len(self.notes.toPlainText().strip()) <= 500)
            self.form.setEnabled(not sending)
            self.cancel_button.setEnabled(not sending)
            self.export.setEnabled(not sending)
            self.back.setEnabled(not sending)
            self.login.setVisible(self.step == 'fill' and not self.user and not self.job)
            self.login.setText('重试' if self.offline else '使用 GitHub 登录')
            self.login.setEnabled(not self.secret)
            self.target.setEnabled(bool(self.works))
            self.ok_button.setEnabled(self.step in ('check', 'done') or bool(
                self.step == 'fill' and self.user and written and not self.job and not self.locked))

        def validate(self):
            """按钮只推进一步，窗口由「取消」或「关闭」收起。"""
            if self.step == 'check':
                self.turn('fill')
            elif self.step == 'fill':
                self.send()
            elif self.step == 'done':
                QApplication.clipboard().setText(self.code)
                self.ok_button.setText('已复制')
            return False

        def send(self):
            work = self.chosen()
            options = dict(title=self.name.text(), tags=self.tags.text(), code=work.code if work else '',
                           notes=self.notes.toPlainText() if work else '')
            about = self.about.toPlainText()
            self.say('正在提交审核，请稍候…')
            self.step = 'sending'
            self.run(lambda: publish(client, axis, about, **options), self.sent, self.unsent)

        def sent(self, code):
            self.code = code
            self.title_label.setText('已提交审核')
            self.receipt.setText(code)
            self.turn('done')
            self.say('审核通过后，其他玩家可以用这个分享码找到它。进度在工坊「我的投稿」查看。')

        def unsent(self, error):
            self.step = 'fill'
            self.locked = isinstance(error, workshop_publish.Uncertain)
            if isinstance(error, Expired):
                self.user = ''
            known = isinstance(error, ValueError)
            self.say(str(error) if known else '连不上工坊，没有提交。请检查网络后再试，也可以导出 JSON。')

        # 窗口 ------------------------------------------------------

        def keyPressEvent(self, event):
            # 在输入框里按回车不提交，要点按钮或让按钮得到焦点。
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.step != 'check' and not self.ok_button.hasFocus():
                return
            super().keyPressEvent(event)

        def mousePressEvent(self, event):
            if self.step == 'check':  # 填写后误点窗口外面不丢内容
                super().mousePressEvent(event)

        def _finish(self, result, choice=None):
            if choice == 'back':
                self.turn('check')
            elif self.step != 'sending':
                super()._finish(result, choice)

        def close_down(self):
            self.timer.stop()
            self.pairing.stop()
            self.pool.shutdown(wait=False, cancel_futures=True)

    dialog = Share()
    preview(dialog, axis)
    try:
        dialog.exec()
        return dialog.choice
    finally:
        dialog.close_down()
        dialog.deleteLater()


def share(parent, axis):
    from ok.ui.qt.kit import show_toast

    if not axis or check(axis):
        return show_toast(parent, '请先把轴编完整。', tone='warning')
    try:
        content = workshop_axis.export(axis)
        client = Client()
    except ValueError as error:
        return show_toast(parent, str(error), title='暂时不能分享', tone='warning')
    if share_dialog(parent, client, axis, content) == 'export':
        export(parent, axis, content)


def export(parent, axis, content):
    """保存文件并打开网页投稿页，由作者自己上传。"""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QFileDialog
    from ok.ui.qt.kit import show_toast

    filename, _ = QFileDialog.getSaveFileName(parent, '保存战斗轴', axis.name+'.json', '战斗轴 (*.json)')
    if not filename:
        return
    path = Path(filename)
    try:
        workshop_installed.write(path, content)
    except OSError:
        return show_toast(parent, '没能保存，请检查磁盘空间或换个文件夹。', tone='danger')
    opened = QDesktopServices.openUrl(QUrl(workshop_origin() + '/?share=axis'))
    note = ('在网页用 GitHub 登录后，选择此文件并提交审核。' if opened else
            '浏览器未打开。请在创意工坊点「分享作品」，选择「战斗轴」后上传此文件并提交审核。')
    show_toast(parent, f'已保存「{path.name}」。{note}', duration=10000)
