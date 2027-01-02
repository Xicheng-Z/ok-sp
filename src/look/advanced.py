"""低频偏好按用途放在同一页，直接编辑运行任务使用的配置。"""
from types import SimpleNamespace

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from ok import og
from ok.ui.qt.kit import Label, theme

from src import combat_preferences as prefs, task_settings
from src.daily_flow import reward_budget
from src.look import glass
from src.look.controls import Chips, Field, font, tone
from src.look.desk_meta import ADVANCED_NAMES as NAMES, TIME, short, shown
from src.task_registry import MAP_ACCESS

CATEGORIES = ('通用',)
DAILY_NAMES = {
    reward_budget.TRIP_ENABLED: '限制空闲行程',
    reward_budget.ENERGY_RESERVE: '精力至少留多少',
    reward_budget.TRIP_LIMIT: '空闲行程最多花多少',
    reward_budget.TRIP_RESERVE: '空闲行程至少留多少',
    TIME: '一键日常最长运行时间',
    '保存执行报告': '一键日常保存执行报告',
}
BUDGET_NOTE = '保留原来的行程限制。上限为 0 时不花行程，关闭后各玩法按自己的次数执行。'
ACTIONS = {
    prefs.ATTACK: '普攻', prefs.SKILL: '技能 E', prefs.ULTIMATE: '大招 Q',
    prefs.PARRY: '格挡', prefs.DODGE: '闪避', prefs.FINISH: '追击 F',
}
BUDGET_KEYS = frozenset((reward_budget.TRIP_ENABLED, *reward_budget.MAXIMUM))


def global_settings(name):
    store = getattr(og.executor, 'global_config', None)
    if not hasattr(store, 'config_options'):
        return None
    option = store.config_options.get(name)
    if option:
        return SimpleNamespace(config=store.get_config(name), default_config=option.default_config,
                               config_type=option.config_type or {}, config_description=option.config_description)


def sections(category, tasks):
    """Each entry is a live configuration and an ordered set of keys, never a copy of the settings."""
    if category == '通用':
        shared = global_settings(task_settings.COMBAT_SECTION)
        if not shared:
            owner = next((t for t in tasks.values() if hasattr(t, 'shared_preferences')), None)
            if owner:
                shared = SimpleNamespace(config=owner.shared_preferences, default_config=prefs.DEFAULTS,
                                         config_type={}, config_description=task_settings.COMBAT_HELP)
        daily = tasks.get('DailyUnifiedTask')
        yield '玩法与资源', shared, [prefs.ATTACK, prefs.LOCK_ONCE, prefs.SINGLE, prefs.RESTORE]
        if daily:
            keys = []
            if daily.config.get(reward_budget.ENERGY_RESERVE):
                keys.append(reward_budget.ENERGY_RESERVE)
            # 关掉后旧的上限或预留还在，开关要留着才能再打开。没用过的玩家不显示。
            if any(daily.config.get(k) for k in (reward_budget.TRIP_ENABLED, reward_budget.TRIP_LIMIT,
                                                 reward_budget.TRIP_RESERVE)):
                keys.append(reward_budget.TRIP_ENABLED)
            if daily.config.get(reward_budget.TRIP_ENABLED):
                keys.extend((reward_budget.TRIP_LIMIT, reward_budget.TRIP_RESERVE))
            if keys:
                yield '玩法与资源', daily, keys
        yield '运行与控制', daily, [TIME, '保存执行报告']
        yield '运行与控制', global_settings(task_settings.MAP_SECTION), [MAP_ACCESS]
    elif category == '系统':
        general = global_settings('高级')
        yield '启动和结束', general, ['启动助手后自动运行一键日常', '一键日常完成后关闭游戏和助手', '游戏关闭后关闭启动器']
        yield '显示和快捷键', general, ['日志小窗', '分辨率不对时自动改', 'F10 快捷开关常驻战斗']
        yield '窗口和输入', general, ['失焦自动抢回焦点', '后台点击时短暂保护鼠标', 'WindowPos 鼠标增量跟随', '前台点击使用 PostMessage（实验）']


class Actions(Field):
    """One selection strip for normal combat. Each action keeps its own saved preference."""

    def _make(self):
        return Chips(ACTIONS.values(), self.chosen(), height=32, mark=True)

    def chosen(self):
        return [label for key, label in ACTIONS.items() if self.task.config[key]]

    def __init__(self, task, parent):
        super().__init__(task, prefs.ATTACK, 'line', name='自动战斗动作（不影响打轴）', parent=parent)
        self.control.changed.connect(self.apply)
        self.below = True
        self.setToolTip('技能和大招就绪后释放，格挡和闪避看中央提示。旅馆不使用红圈追击。')

    def refresh(self):
        self.control.set_chosen(self.chosen())

    def apply(self, choices):
        for key, label in ACTIONS.items():
            if self.task.config[key] != (label in choices):
                self.task.config[key] = label in choices
        self.changed.emit(self.key)


class BudgetField(Field):
    """共享预算在日常运行或排队中禁止修改，写入前沿用首页锁复查。"""

    def __init__(self, task, key, locked, *, name=None, text=None, parent=None):
        self._locked = locked
        super().__init__(task, key, 'line', name=name, text=text, parent=parent)
        self.sync_lock()

    def sync_lock(self):
        locked = bool(self._locked())
        if self.isEnabled() == locked:
            self.setEnabled(not locked)

    def _write(self, value):
        if self._locked():
            self.refresh()
            self.sync_lock()
            return
        super()._write(value)


class Group(QWidget):
    """The same Field widgets used on task cards, sharing a single background."""

    def __init__(self, task, keys, edited, parent, locked=None):
        super().__init__(parent)
        self.fields = []
        self.note = None
        self.add_fields(task, keys, edited, locked=locked)

    def add_fields(self, task, keys, edited, locked=None):
        """同一块玻璃里可以放不同任务的设置，各自写回原配置。"""
        guard = locked or (lambda: False)
        for key in keys:
            if key == prefs.ATTACK:
                field = Actions(task, self)
            else:
                name = '最长运行时间' if key == TIME else NAMES.get(key, short(key))
                if type(task).__name__ == 'DailyUnifiedTask':
                    name = DAILY_NAMES.get(key, name)
                note = BUDGET_NOTE if key == reward_budget.TRIP_ENABLED else None
                if key in BUDGET_KEYS:
                    field = BudgetField(task, key, guard, name=name, text=note, parent=self)
                else:
                    field = Field(task, key, 'line', name=name, text=note, parent=self)
                if note:
                    field.control.setAccessibleDescription(note)
                    self.note = Label(note, 'secondary')
                    self.note.setParent(field)
                    self.note.setAttribute(Qt.WA_TransparentForMouseEvents)
                    self.note.setWordWrap(True)
                    self.note.setFont(font(12.5))
            field.changed.connect(edited)
            self.fields.append(field)
        self.fit()

    def resizeEvent(self, event):
        self.fit()

    def fit(self):
        y, width = 8, max(220, self.width() - 24)
        for field in self.fields:
            height = max(48, field.preferred_height(width))
            if field.key == reward_budget.TRIP_ENABLED:
                room = width - field.control.width() - 36
                extra = self.note.heightForWidth(room)
                self.note.setGeometry(12, 36, room, extra)
                height += extra
            field.setGeometry(12, y, width, height)
            y += height
        self.setFixedHeight(y + 8)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            pen = tone('text_secondary')
            pen.setAlphaF(.13)
            painter.setPen(pen)
            for field in self.fields[1:]:
                painter.drawLine(24, field.y(), self.width() - 24, field.y())


class Contents(QWidget):
    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            for group in self.findChildren(Group, options=Qt.FindDirectChildrenOnly):
                glass.plate(painter, QRectF(group.geometry()), 'card', self.devicePixelRatioF())


class Advanced(QWidget):
    def __init__(self, win, *, system=False):
        super().__init__()
        self.win = win
        self.system = system
        self.setObjectName('SystemSettings' if system else 'AdvancedSettings')
        theme.install(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        self.tabs = None
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet('''
            QScrollArea, QWidget#advancedContents {background: transparent; border: none}
            QScrollBar:vertical {background: transparent; width: 9px; margin: 6px 0}
            QScrollBar::handle:vertical {background: rgba(127,127,136,60); border-radius: 3px; min-height: 24px}
            QScrollBar::handle:vertical:hover {background: rgba(127,127,136,130)}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height: 0}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background: transparent}
        ''')
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setViewportMargins(0, 0, -9, 0)
        layout.addWidget(self.scroll)
        if not system:
            from ok.core.events import communicate
            self._lock_timer = QTimer(self, interval=500)
            self._lock_timer.timeout.connect(self.refresh_locks)
            signals = (communicate.task, communicate.task_done, communicate.executor_paused)

            def sync(*_):
                self.refresh_locks()

            for sig in signals:
                sig.connect(sync)

            def cleanup(*_):
                for sig in signals:
                    try:
                        sig.disconnect(sync)
                    except (RuntimeError, TypeError):
                        pass

            self.destroyed.connect(cleanup)
        else:
            self._lock_timer = None

    def showEvent(self, event):
        self.open()
        if self._lock_timer is not None and not self._lock_timer.isActive():
            self._lock_timer.start()

    def hideEvent(self, event):
        if self._lock_timer is not None:
            self._lock_timer.stop()
        super().hideEvent(event)

    def refresh_locks(self, *_):
        body = self.scroll.widget()
        if body is None:
            return
        for field in body.findChildren(BudgetField):
            field.sync_lock()

    def _budget_locked(self, task):
        dock = getattr(self.win, 'dock', None)
        get_desk = getattr(dock, 'desk', None)
        desk = get_desk() if callable(get_desk) else None
        if desk and desk.locked():
            return True
        if task is None or not hasattr(task, 'executor'):
            return False
        from src.daily_preset_dialog import busy
        return bool(busy(task) or getattr(task.executor, 'onetime_task_queue', None))

    def open(self, index=0, *, keep_scroll=False):
        previous = self.scroll.verticalScrollBar().value() if keep_scroll else 0
        category, tasks = '系统', {}
        if not self.system:
            category = CATEGORIES[index]
            tasks = {type(t).__name__: t for t in og.executor.get_all_tasks()}
        body = Contents()
        body.setObjectName('advancedContents')
        column = QVBoxLayout(body)
        column.setContentsMargins(28, 4, 28, 32)
        column.setSpacing(8)
        groups = {}
        for title, task, keys in sections(category, tasks):
            if task is None or not (visible := shown(task, keys)):
                continue

            def edited(key, t=task):
                self.edited(t, key)

            def locked(t=task):
                return self._budget_locked(t)

            if title in groups:
                groups[title].add_fields(task, visible, edited, locked=locked)
                continue
            heading = Label(title, 'section')
            heading.setFont(font(14, 600))
            heading.setContentsMargins(6, 8, 0, 0)
            column.addWidget(heading)
            groups[title] = Group(task, visible, edited, body, locked=locked)
            column.addWidget(groups[title])
        column.addStretch()
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(body)
        self.scroll.verticalScrollBar().setValue(previous)

    def edited(self, task, key):
        desk = self.win.dock.desk()
        if desk and task is desk.daily_task:
            desk.edited(self)
        elif desk and desk.board:
            desk.board.words()
        if not self.system and key == reward_budget.TRIP_ENABLED:
            self.open(keep_scroll=True)
