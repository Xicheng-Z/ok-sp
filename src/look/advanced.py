"""低频偏好按用途放在同一页，直接编辑运行任务使用的配置。"""
from types import SimpleNamespace

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ok import og
from ok.ui.qt.kit import Label, theme

from src import combat_preferences as prefs, task_settings
from src.daily_flow import reward_budget
from src.daily_flow.modules import gift_plan, weekly_review
from src.look import glass
from src.look.controls import Chips, Field, Pill, Segments, font, tone
from src.look.desk_meta import short, shown
from src.task_registry import MAP_ACCESS

CATEGORIES = ('战斗', '日常', '旅馆', '活动', '路线')
TIME = '总超时（秒）'
ACTIONS = {
    prefs.ATTACK: '普攻', prefs.SKILL: '技能 E', prefs.ULTIMATE: '大招 Q',
    prefs.PARRY: '格挡', prefs.DODGE: '闪避', prefs.FINISH: '追击 F',
}
NAMES = {
    prefs.SINGLE: '接手无计时的单目标战斗', prefs.LOCK_ONCE: '开场锁敌',
    '优先后台输入（PostMessage，实验）': '后台战斗（实验）',
    '没开简化模式时自动打开': '战后自动开启简化模式',
    'E_s 自动出售知情者换卡': '自动出售知情者换卡',
    'WindowPos 鼠标增量跟随': '移窗时跟随鼠标移动',
    '前台点击使用 PostMessage（实验）': '前台使用消息点击（实验）',
    '自动刷新三选一': '自动刷新选牌（每次 20 招待券）',
    '自动点会员特权': '用会员印章升级特权',
    '通关后进入下一关': '不领奖时继续下一关',
    '胜利领奖后继续下一关': '领奖后继续下一关',
    '仅显示当前危情等级所需材料': '只找当前危情等级需要的材料',
    MAP_ACCESS: '允许更改小地图锁定',
}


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
    daily = tasks.get('DailyUnifiedTask')
    if category == '战斗':
        shared = global_settings(task_settings.COMBAT_SECTION)
        if not shared:
            owner = next((t for t in tasks.values() if hasattr(t, 'shared_preferences')), None)
            if owner:
                shared = SimpleNamespace(config=owner.shared_preferences, default_config=prefs.DEFAULTS,
                                         config_type={}, config_description=task_settings.COMBAT_HELP)
        yield '自动战斗 · 不影响打轴', shared, [prefs.ATTACK, prefs.LOCK_ONCE, prefs.SINGLE, prefs.RESTORE]
        yield '常驻战斗', tasks.get('CombatAssist'), ['没开简化模式时自动打开', '优先后台输入（PostMessage，实验）', TIME]
        yield '只打一场', tasks.get('CombatTask'), [TIME]
        yield '打轴 · 独立于自动战斗', tasks.get('AxisTask'), [
            '经典预警方式', prefs.PARRY, prefs.DODGE, prefs.FINISH, TIME]
    elif category == '日常':
        yield '一键日常', daily, [TIME, '保存执行报告', reward_budget.ENABLED]
        yield '历练、重案回顾和旅馆 · 仅用紫色稳定剂（每瓶 +60）', global_settings('高级'), ['体力不足时使用体力瓶', '每轮体力瓶上限']
        yield '历练和重案回顾', daily, ['仅显示当前危情等级所需材料', '查看历练试算', weekly_review.LEDGER_UI_KEY]
        yield '单独运行历练', tasks.get('TrainingTask'), [TIME]
        yield '单独运行重案回顾', tasks.get('WeeklyReviewTask'), [TIME, '保存执行报告']
        yield '每日送礼', daily, [gift_plan.SKIP, gift_plan.ANY, gift_plan.ORDER, gift_plan.RESERVE]
        yield '自动悬赏', tasks.get('BountyTask'), ['跳过这些悬赏', TIME]
        yield '自动刷狼人', tasks.get('StreetHuntTask'), ['去哪些巡逻点', TIME]
    elif category == '旅馆':
        hotel = tasks.get('HotelTask')
        yield '选人和登记', hotel, ['旅馆自动选人', '旅馆目标阵容', '配队推荐', '选人后自动登记']
        yield '选牌和支援', hotel, ['旅馆智能选卡', '自动刷新三选一', '伤害类型偏向', '优先牌名', '自动放支援技', '支援技顺序']
        yield '通关和奖励', hotel, ['四层速刷', '自动点会员特权', '领取旅馆免费奖励', TIME]
    elif category == '活动':
        vine = tasks.get('VineTask')
        yield '咖啡工坊', tasks.get('CoffeeTask'), ['当前关为末关', TIME]
        yield '速清空闲行程', tasks.get('CoffeeIdleTask'), [TIME]
        yield '红藤秘弈 · 出牌和商店', vine, ['两倍速出牌', '使用秘密线索升级牌型', '自动更换商品', 'E_s 自动出售知情者换卡']
        yield '红藤秘弈 · 换关和换人', vine, [
            '通关后进入下一关', '胜利领奖后继续下一关', '通关后切换下一位已解锁角色', '失败重挑战次数', '当前关为末关', TIME]
    elif category == '路线':
        yield '小地图 · 仅勾选的任务可以改为锁定玩家视角', global_settings(task_settings.MAP_SECTION), [MAP_ACCESS]
        yield '刷怪物材料', tasks.get('HerdTask'), ['一二号位都力竭时停止', TIME]
        yield '自动采集', tasks.get('GatherTask'), [TIME]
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
        super().__init__(task, prefs.ATTACK, 'line', name='自动执行', parent=parent)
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


class Group(QWidget):
    """The same Field widgets used on task cards, sharing a single background."""

    def __init__(self, task, keys, edited, parent):
        super().__init__(parent)
        self.fields = []
        for key in keys:
            if key == prefs.ATTACK:
                field = Actions(task, self)
            else:
                name = '最长运行时间' if key == TIME else NAMES.get(key, short(key))
                field = Field(task, key, 'line', name=name, parent=self)
            field.changed.connect(edited)
            self.fields.append(field)
        self.fit()

    def resizeEvent(self, event):
        self.fit()

    def fit(self):
        y, width = 8, max(220, self.width() - 24)
        for field in self.fields:
            height = max(48, field.preferred_height(width))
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
        self.setObjectName('SystemSettings' if system else 'AdvancedSettings')
        theme.install(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(28, 0, 28, 0)
        self.tabs = None
        if not system:
            self.tabs = Segments(CATEGORIES, 0, 40)
            self.tabs.setAccessibleName('设置分类')
            self.tabs.picked.connect(self.open)
            header.addWidget(self.tabs)
        header.addStretch()
        back = Pill('back', '返回', 'back')
        back.clicked.connect(lambda: win.dock.go('设置', win.dock.pages['设置']))
        header.addWidget(back)
        layout.addLayout(header)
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

    def showEvent(self, event):
        self.open(self.tabs.current if self.tabs else 0)

    def open(self, index, *, keep_scroll=False):
        previous = self.scroll.verticalScrollBar().value() if keep_scroll else 0
        category, tasks = '系统', {}
        if self.tabs:
            self.tabs.set_current(index)
            category = CATEGORIES[index]
            tasks = {type(t).__name__: t for t in og.executor.get_all_tasks()}
        body = Contents()
        body.setObjectName('advancedContents')
        column = QVBoxLayout(body)
        column.setContentsMargins(28, 4, 28, 32)
        column.setSpacing(8)
        for title, task, keys in sections(category, tasks):
            if task is None or not (visible := shown(task, keys)):
                continue
            heading = Label(title, 'section')
            heading.setFont(font(14, 600))
            heading.setContentsMargins(6, 8, 0, 0)
            column.addWidget(heading)
            column.addWidget(Group(task, visible, lambda key, t=task: self.edited(t, key), body))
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
        if self.tabs and key in (reward_budget.ENABLED, '当前关为末关'):
            self.open(self.tabs.current, keep_scroll=True)
