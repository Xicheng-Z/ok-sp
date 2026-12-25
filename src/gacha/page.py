"""「抽卡总结」页：一键导入游戏里的破幕记录，看总览、保底和每个五星。导入由任务去做，页面在后台线程里等，不会卡。"""
import threading
import time

from PySide6.QtCore import QPoint, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ok.ui.qt.kit import Button, Card, ComboBox, Label, TabStrip, confirm, show_toast
from ok.ui.qt.kit.dialogs import Dialog
from ok.ui.qt.kit.icons import icon
from ok.ui.qt.kit.theme import theme
from src.gacha import PROBLEMS, TITLE, GachaError
from src.gacha.board import GAP, GOLD, LINE, Banner, Hero, Pools, Records, Steps
from src.gacha.importer import Result, run
from src.gacha.poster import Share
from src.gacha.records import Store
from src.gacha.stats import POOLS, short, summarize

SIDE = 288  # 左边卡池列表的宽度
CRYSTALS = 160  # 一抽的水晶


class GachaPage(QWidget):
    progress = Signal(object, int, int)  # 卡池、第几页、已读几条
    finished = Signal(object)

    def __init__(self, store=None, importer=run, parent=None):
        super().__init__(parent)
        self.setObjectName('ok_sp_gacha')
        self.store, self._import = store or Store(), importer
        self.uid, self._stop = '', None  # _stop 有值就是正在导入
        self._build()
        self.progress.connect(self._show_progress)
        self.finished.connect(self._done)
        theme.install(self)
        theme.changed.connect(self._refresh_icons)
        self._refresh_icons()
        self.reload()

    # 搭页面 --------------------------------------------------------------
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)
        self.content = QWidget()
        self.content.setObjectName('scrollContents')
        self.scroll.setWidget(self.content)
        page = QVBoxLayout(self.content)
        page.setContentsMargins(28, 20, 28, 28)
        page.setSpacing(GAP)
        page.addLayout(self._header())
        page.addWidget(self._notice_card())
        self.hero = Hero()
        self.hero.clicked.connect(self._explain)
        page.addWidget(self.hero)
        page.addWidget(self._body())
        page.addWidget(self._empty(), 1)
        page.addStretch(0)
        self.scroll.verticalScrollBar().valueChanged.connect(self._follow)

    def _header(self):
        self.when = Label('', 'secondary')
        self.when.setMinimumWidth(1)  # 日期写得长时不把整页撑宽
        self.account = ComboBox()
        self.account.setMinimumWidth(150)
        self.account.currentTextChanged.connect(self._switch_account)
        self.folder = Button('', 'folder', 'subtle')
        self.folder.setToolTip('打开存放记录的文件夹')
        self.folder.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder.resolve()))))
        self.remove = Button('', 'trash', 'subtle')
        self.remove.setToolTip('删除这个账号的记录')
        self.remove.clicked.connect(self._remove)
        self.share = Button('保存图片', 'image')
        self.share.setToolTip('把总览和限定池的五星存成一张图')
        self.share.clicked.connect(self._share)
        self.button = Button()
        self.button.clicked.connect(self._press)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(Label(TITLE, 'title'))
        words.addWidget(self.when)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addLayout(words, 1)
        for widget in (self.account, self.folder, self.remove, self.share, self.button):
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        self.steps = Steps()
        header = QVBoxLayout()
        header.setSpacing(8)
        header.addLayout(row)
        header.addWidget(self.steps)
        return header

    def _notice_card(self):
        self.notice = Card(look='inset')
        self.notice_icon, self.what, self.todo = Label(), Label('', 'strong'), Label('', 'secondary', word_wrap=True)
        row = QHBoxLayout(self.notice)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(10)
        row.addWidget(self.notice_icon)
        row.addWidget(self.what)
        row.addWidget(self.todo, 1)
        self.notice.hide()
        return self.notice

    def _empty(self):
        """还没有记录时的大卡，照小程序首页：正中是说明和导入按钮。"""
        self.empty = Banner()
        self.empty.setMinimumHeight(330)
        self.empty.setMaximumHeight(400)
        self.empty_title, self.empty_text = Label('', 'display'), Label()
        self.empty_steps = Steps(color=GOLD, track=LINE)
        self.empty_button = Button()
        self.empty_button.clicked.connect(self._press)
        small = Label('白银之城')
        for label, look in ((small, 'color: #d6def5; font-size: 13px'), (self.empty_text, 'color: #d6def5'),
                            (self.empty_title, 'color: #ffffff; font-size: 30px')):
            label.setStyleSheet(look)
        column = QVBoxLayout(self.empty)
        column.setContentsMargins(36, 32, 36, 36)
        column.setSpacing(0)
        column.addStretch(1)
        for widget, gap in ((small, 6), (self.empty_title, 10), (self.empty_text, 22), (self.empty_steps, 22),
                            (self.empty_button, 0)):
            column.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
            column.addSpacing(gap)
        column.addStretch(1)
        self.empty_steps.setFixedWidth(300)
        self.empty_text.setFixedSize(300, 42)  # 导入时只有一行字，位置也不变
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        return self.empty

    def _body(self):
        self.body = QWidget()
        self.pools, self.records = Pools(), Records()
        self.pools.picked.connect(self._pick)
        self.side = QWidget()  # 占住左边整列，里面的卡池列表跟着滚动
        self.pool_card = Card(self.side)
        inside = QVBoxLayout(self.pool_card)
        inside.setContentsMargins(8, 8, 8, 8)
        inside.addWidget(self.pools)
        self.order = TabStrip()
        self.order.add_tab('pool', '按卡池')
        self.order.add_tab('time', '按时间')
        self.order.set_current('pool')
        self.order.current_changed.connect(lambda key: self.records.fill(by_time=key == 'time'))
        self.look = TabStrip()
        self.look.add_tab('list', '列表')
        self.look.add_tab('cards', '卡片')
        self.look.set_current('list')
        self.look.current_changed.connect(lambda key: self.records.fill(cards=key == 'cards'))
        head = QHBoxLayout()
        head.addWidget(Label('出金记录', 'subtitle'), 1)
        head.addWidget(self.order)
        head.addWidget(self.look)
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addLayout(head)
        right.addWidget(self.records)
        right.addStretch(1)
        self.body_line = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.body)
        self.body_line.setContentsMargins(0, 0, 0, 0)
        self.body_line.setSpacing(18)
        self.body_line.addWidget(self.side)
        self.body_line.addLayout(right, 1)
        return self.body

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        """按宽度换排法：窄的时候卡池列表排到上面，总数排到称号下面。"""
        width = self.width()-56
        across, down = QBoxLayout.Direction.LeftToRight, QBoxLayout.Direction.TopToBottom
        self.hero.fit(width)
        self.share.setText('保存图片' if width >= 680 else '')  # 再窄就只留图标
        beside = width >= 760
        self.body_line.setDirection(across if beside else down)
        self.pools.set_columns(1 if beside else 3)
        high = self.pools.height()+16
        self.side.setFixedWidth(SIDE if beside else width)
        self.side.setMinimumHeight(high)
        self.side.setMaximumHeight(16777215 if beside else high)
        self.pool_card.resize(self.side.width(), high)
        self._follow()

    def _follow(self, *_):
        """往下看记录时，左边的卡池列表留在眼前。"""
        self.records.close_detail()
        room = self.side.height()-self.pool_card.height()
        passed = self.scroll.verticalScrollBar().value()-self.side.mapTo(self.content, QPoint()).y()+GAP
        fits = self.pool_card.height()+2*GAP < self.scroll.viewport().height()
        self.pool_card.move(0, max(0, min(room, passed)) if fits else 0)

    def _refresh_icons(self):
        self.notice_icon.setPixmap(icon('alert', theme.color('warning')).pixmap(18, 18))

    # 显示 ----------------------------------------------------------------
    def reload(self, uid=''):
        """从本机重新读。uid 是想看的账号，没有就留在当前账号，再没有就看最近导入的。"""
        accounts = self.store.accounts()
        self.uid = next((one for one in (uid, self.uid) if one in accounts), accounts[0] if accounts else '')
        self.account.blockSignals(True)
        self.account.clear()
        self.account.addItems(accounts)
        self.account.setCurrentText(self.uid)
        self.account.blockSignals(False)
        self._show()

    def _show(self):
        try:
            pulls, saved = self.store.load(self.uid) if self.uid else ([], 0)
        except GachaError as error:
            pulls, saved = [], 0
            self._tell(error.problem)
        self.saved = saved
        self.summary = summary = summarize(pulls)
        some = bool(self.uid)
        for widget in (self.account, self.folder, self.remove, self.share, self.button, self.hero, self.body):
            widget.setVisible(some)
        self.empty.setVisible(not some)
        self.hero.fill(summary)
        self.pools.fill(summary)
        self.records.fill(summary)
        self._idle()

    def _idle(self):
        """不在导入时的文字和按钮。"""
        self.when.setText(f'上次导入 {moment(self.saved)}' if self.saved else '')
        self.empty_title.setText('我的抽卡记录')
        self.empty_text.setText('打开游戏，点一下就能导入\n记录只存在这台电脑上')
        self._set_buttons('一键导入', 'download', 'primary')
        self.steps.set(-1)
        self.empty_steps.set(-1)

    def _set_buttons(self, text, sign, variant, usable=True):
        for button in (self.button, self.empty_button):
            button.setText(text)
            button.set_icon(sign)
            button.set_variant(variant)
            button.setEnabled(usable)
            button.setFixedWidth(116)  # 换字会清掉宽度，所以每次重设，旁边的东西才不挪位置

    def _tell(self, problem, extra=''):
        what, todo = problem
        self.what.setText(what)
        self.todo.setText(todo+extra)
        self.notice.show()

    def _pick(self, key):
        self.order.setVisible(not key)  # 只看一个卡池时本来就是按时间排的
        self.records.fill(only=key)
        bar = self.scroll.verticalScrollBar()
        bar.setValue(min(bar.value(), self.body.y()-GAP))

    def _explain(self):
        """点大卡：这些数怎么算的，每个卡池平均多少抽，一共折合多少水晶。"""
        summary = self.summary
        dialog = Dialog(self, summary.title, f'{summary.note}。限定池 UP 占比包含保底。平均每个 UP 的抽数计入歪掉的抽数，'
                        '不含当前未完成的保底。', cancel_text='关闭')
        table = QGridLayout()
        table.setHorizontalSpacing(28)
        table.setVerticalSpacing(10)
        table.setColumnStretch(0, 1)
        for line, stats in enumerate(summary.pools):
            each = f'每金 {short(stats.average)} 抽' if stats.golds else ''
            for column, label in enumerate((Label(stats.pool.name), Label(f'{stats.total} 抽', 'strong'),
                                            Label(each, 'secondary'))):
                table.addWidget(label, line, column, Qt.AlignmentFlag.AlignRight if column else Qt.AlignmentFlag.AlignLeft)
        dialog.body.addLayout(table)
        dialog.body.addWidget(Label(f'按每抽 {CRYSTALS} 折合 {summary.total*CRYSTALS:,} 水晶', 'secondary'))
        dialog.ok_button.hide()
        self._open(dialog)

    def _share(self):
        self._open(Share(self, self.summary, self.uid))

    def _open(self, dialog):
        """弹窗关掉就删，不留在窗口里。"""
        for closed in (dialog.accepted, dialog.rejected):
            closed.connect(dialog.deleteLater)
        dialog.open()
        dialog.cancel_button.setFocus()

    def _switch_account(self, uid):
        self.uid = uid
        self.notice.hide()
        self._show()

    def _remove(self):
        if confirm(self, '删除这个账号的抽卡记录？',
                   f'UID {self.uid} 的 {self.summary.total} 条记录会从这台电脑上删掉。游戏里只能查到最近半年，更早的找不回来。',
                   '删除', danger=True):
            self.notice.hide()
            try:
                self.store.delete(self.uid)
            except GachaError as error:
                self._tell(error.problem)
                return
            self.reload()

    # 导入 ----------------------------------------------------------------
    def _press(self):
        if self._stop:  # 正在导入，这一下是取消：等任务停下来
            self._stop.set()
            self._set_buttons('正在取消', 'x', 'secondary', usable=False)
            return
        self._stop = threading.Event()
        self.notice.hide()
        self.empty_title.setText('正在导入')
        self._set_buttons('取消', 'x', 'secondary')
        for widget in (self.account, self.remove):
            widget.setEnabled(False)
        self._show_progress(None, 0, 0)
        threading.Thread(target=self._work, args=(self._stop,), name='GachaImport', daemon=True).start()

    def _work(self, stop):
        result = Result(problem=PROBLEMS['start'])
        try:
            result = self._import(self.store, self.progress.emit, stop)
        finally:  # 出了没想到的错，按钮也要恢复
            self.finished.emit(result)

    def _show_progress(self, pool, number, count):
        text, steps = (self.when, self.steps) if self.uid else (self.empty_text, self.empty_steps)
        text.setText(f'正在读取{pool.name} · 第 {number} 页 · {count} 条' if pool else '正在打开游戏里的破幕记录')
        steps.set(POOLS.index(pool) if pool else 0, count)

    def _done(self, result):
        self._stop = None
        for widget in (self.account, self.remove):
            widget.setEnabled(True)
        self.reload(result.uid)
        added = sum(result.added.values())
        if result.problem == PROBLEMS['stopped']:
            show_toast(self, result.problem[0])
        elif result.problem:
            self._tell(result.problem, f'读完的 {added} 条已经存好。' if added else '')
        else:
            show_toast(self, f'导入完成，新增 {added} 条' if added else '已经是最新的，没有新记录', tone='success')

    def dispose(self):
        """关软件时让后台线程停下。"""
        if self._stop:
            self._stop.set()


def moment(stamp):
    """今天的只写几点，其余写日期。"""
    when, now = time.localtime(stamp), time.localtime()
    clock = time.strftime('%H:%M', when)
    if when[:3] == now[:3]:
        return f'今天 {clock}'
    year = f'{when.tm_year} 年 ' if when.tm_year != now.tm_year else ''
    return f'{year}{when.tm_mon} 月 {when.tm_mday} 日 {clock}'
