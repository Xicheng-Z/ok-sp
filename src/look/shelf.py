"""「路线」「辅助」两页。路线是一页小卡片，点右边的键只做这一件；辅助一样占一行，常用的选项直接摆在外面。"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from ok.ui.qt.tasks import tasks_page as base
from src import axis_local, task_registry as registry
from src.daily_flow import axis
from src.look.controls import LEFT, Chips, Segments, Toggle, blend, font, gradient, short, solid, symbol, tone, wide
from src.look.board import SPACE_X, Board, More, Sliding, Tile, summary
from src.look.desk_meta import common, spec, symbol_of
from src.look.desk_meta import short as brief
from src.look.motion import OUT, POP, SLIDE, Spring, cut
from src.look.today import Today, columns, sizes
from src.task_registry import DAILY, LIVE

SINGLE, ASSIST = '路线', '辅助'
SAY = {SINGLE: '采集、刷怪物材料、跑图都在这里。点右边的箭头就开始，点卡片改设置', ASSIST: '滑开就在帮忙，关掉就不管。点卡片改更多设置'}
# 摆在外面的字要短。没写在这里的开关不摆出来，仍在它自己的设置页里
TICKS = {'左键长按普攻': '普攻', '右键格挡': '格挡', 'Shift 闪避': '闪避'}
CHOICES = {'只提醒，我自己打': '只提醒我', '程序打': '替我打'}
FOLLOW = {'AxisTask': '打轴'}      # 有自己一整页的那几样
TRIAL = '试验'
DOORS = {'路线编辑': ('路线编辑', 'pen', '离线画路线，现在还不能拿来跑')}     # 不是任务的页，放在「路线」最下面


def name_of(task):
    return base.display_name(task).replace('（实验）', '').replace('（常驻）', '')


def paint_head(p, box, r, tile, px, room, d):
    """图标、名字、一句话，两页同一种画法。"""
    whole, on, middle = p.opacity(), cut(tile.on.x * 1.25), box.center().y()
    solid(p, box, r, tone('tile'))
    if on > 0:
        k = .7 + .3 * on
        inner = QRectF(0, 0, box.width() * k, box.height() * k)
        inner.moveCenter(box.center())
        p.setOpacity(whole * on)
        solid(p, inner, r * k, gradient(inner))
    for name, strength in (('text_secondary', 1 - on), ('ink', on)):
        if strength > .01:
            p.setOpacity(whole * strength)
            symbol(p, tile.symbol, tone(name), round(box.width() * .48), box.center().x(), middle, d)
    p.setOpacity(whole)
    big = px > 16
    x, small = box.right() + (18 if big else 14), 13.5 if big else 13
    p.setFont(font(px, 600))
    p.setPen(tone('text'))
    p.drawText(QRectF(x, middle - (26 if big else 23), room, 24 if big else 22), LEFT, short(tile.name, px, 600, room))
    tile.say.draw(p, QRectF(x, middle + (3 if big else 2), room, 20), LEFT, tone('warning' if tile.live else 'text_secondary'),
                  face=font(small), elide=True)


def other_tasks(desk, tiles):
    """按实际清单去重。历练和重案用日常的开关键，接着跑的卡片带自己的任务。"""
    page, daily = desk.page, desk.daily_task
    covered = {tile.task for tile in tiles}
    keys = set()
    if daily is not None:
        covered.add(daily)
        for _, rows in Today.items(daily):
            for row in rows:
                if len(row) == 7:
                    covered.add(row[-1])
                else:
                    keys.add(row[0])
    elif page.onetime_tasks:
        covered.add(page.onetime_tasks[0])  # 竖栏「任务」
    hosts = {type(t).__name__ for t in page.trigger_tasks}
    for task in page.onetime_tasks:
        if task in covered:
            continue
        item = registry.definition(task)
        if item:
            if item.kind in (registry.PAGE, registry.LAUNCH, registry.BACKGROUND) or item.advanced_for in hosts:
                continue
            if item.kind == registry.MANUAL and task.name in keys:
                continue
        yield task


class Shelf(Board):
    """沿用日常的方向键、打开和滚动，不建日常清单，也不能拖动排序。"""
    running = False

    def __init__(self, desk, name, parent):
        Sliding.__init__(self, desk, None, parent)
        self.name, self.only, self.heads, self.tops = name, False, [], []
        for title, items in registry.grouped(desk.page.onetime_tasks, desk.page.trigger_tasks):
            if name == SINGLE:
                items = [(t, flag) for t, flag in items if type(t).__name__ in
                         ('GatherTask', 'HerdTask', 'WorkshopRouteTask')]
            if items and title != DAILY and (title == LIVE) == (name == ASSIST):
                self.heads.append(title)
                self.tiles += [self.make(task, len(self.heads) - 1) for task, _ in items]
        if name == SINGLE or len(self.heads) == 1:
            self.heads[:1] = ['']       # 只有一组，或者大标题已经说明白了，第一组就不写名字
        doors = [page for page in DOORS if name == SINGLE and page in desk.window().dock.pages]
        if doors:
            self.heads.append(TRIAL)
            self.tiles += [Door(self, page, len(self.heads) - 1) for page in doors]
        if name == SINGLE and (others := list(other_tasks(desk, self.tiles))):
            self.heads.append('其他')
            self.tiles += [self.make(task, len(self.heads) - 1) for task in others]
        self.place(True)
        self.refresh()

    def walk(self):
        return self.tiles

    def columns(self):
        return columns(self) if self.name == SINGLE else (1, self.width())

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.tiles and event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason):
            self.focus = self.focus or self.tiles[0]
            self.reveal(self.focus)
            self.update()

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.AltModifier or event.key() == Qt.Key_Escape:
            return Sliding.keyPressEvent(self, event)
        super().keyPressEvent(event)

    def open(self, tile):
        if getattr(tile, 'deep', True):
            tile.click(tile.rect().center())
        else:
            tile.switch.click()     # 没有单独一页的，用键盘选中后就是拨开关

    toggle = open

    def head(self, group):
        """这一组的名字占多高。"""
        return 30 if self.heads[group] else 0

    def put(self, tile, x, y, still):
        tile.slot = x, y
        for spring, to in zip((tile.x, tile.y), tile.slot):
            spring.jump(to) if still else spring.aim(to, SLIDE)

    def end(self, bottom, still):
        self.fit(bottom, still, lambda spring, to, feel: spring.jump(to) if still else spring.aim(to, feel))
        self.update()

    def paintEvent(self, event):
        d = self.devicePixelRatioF()
        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
            p.setClipRect(event.rect())
            p.setFont(font(14, 500))
            p.setPen(tone('text_secondary'))
            for title, top in zip(self.heads, self.tops):
                if title:
                    p.drawText(QRectF(self.LEFT + 4, top - self.offset, 300, 22), LEFT, title)
            for tile in self.tiles:
                tile.paint(p, d)
            self.desk.soften(p, self)
            if self.focus and self.hasFocus():
                p.setPen(tone('link'))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(self.focus.rect().adjusted(1.5, 1.5, -1.5, -1.5), 22, 22)
            self.fade_edge(p, d)
            self.fade_edge(p, d, True)

    def mousePressEvent(self, event):
        self.focus = None
        self.update()
        self.down = tile = self.hit(event.position()) if event.button() == Qt.LeftButton else None
        if tile:
            tile.press.aim(tile.sink, OUT)

    mouseDoubleClickEvent = mousePressEvent

    def mouseMoveEvent(self, event):
        self.hover(event.position())

    def mouseReleaseEvent(self, event):
        tile, self.down = self.down, None
        if tile:
            tile.press.aim(1, POP)
            if self.hit(event.position()) is tile:
                tile.click(event.position())


class Single(Tile):
    """点右边的键就做，正在做的亮起来。"""
    sink = .97

    def __init__(self, owner, task, group):
        self.now = Spring(0, POP, .002)
        super().__init__(owner, name_of(task), name_of(task), symbol_of(task), summary(task).split(' · ')[0],
                         task=task, group=group, on=False)
        self.now.heard.append(self.moved)

    def click(self, at):
        desk = self.owner.desk
        desk.play(self.task) if at.x() > self.rect().right() - 60 else desk.page.select_task(self.task)

    def show_now(self):
        on = bool(base.task_active(self.task))
        if self.now.to != float(on):
            self.now.aim(float(on), POP)
            self.on.aim(float(on), (.50, 1.) if on else (.30, 1.))
            self.live = on
            self.say.put('正在做，按 F10 停止' if on else self.words())

    def face(self, p, rect, d, count=0., turn=0., arrow=1.):
        middle = rect.center().y()
        box = QRectF(rect.left() + 16, middle - 23, 46, 46)
        paint_head(p, box, 16, self, 15.5, rect.right() - 74 - box.right(), d)
        spot, k = QRectF(rect.right() - 52, middle - 18, 36, 36), max(cut(self.light.x), cut(self.now.x))
        solid(p, spot, 18, blend(tone('tile'), tone('go_end'), k))
        symbol(p, 'stop' if self.now.to else 'play', blend(tone('text_secondary'), tone('on_go'), k), 14, spot.center().x(), middle, d)


class Door(Single):
    """点开是另一页，不是任务。"""

    def __init__(self, owner, page, group):
        self.page, self.now = page, Spring(0, POP, .002)
        name, icon, text = DOORS[page]
        Tile.__init__(self, owner, page, name, icon, text, group=group, on=False)

    def click(self, _):
        self.owner.desk.open_page(self.page)

    def show_now(self):
        pass

    def face(self, p, rect, d, count=0., turn=0., arrow=1.):
        middle = rect.center().y()
        box = QRectF(rect.left() + 16, middle - 23, 46, 46)
        paint_head(p, box, 16, self, 15.5, rect.right() - 60 - box.right(), d)
        symbol(p, 'next', blend(tone('text_secondary'), tone('text'), cut(self.light.x)), 16, rect.right() - 32, middle, d)


class Singles(Shelf):
    tall, gap = 82, 11

    def make(self, task, group):
        return Single(self, task, group)

    @property
    def step(self):
        return self.tall + self.gap

    def place(self, still=False):
        n, wide_ = columns(self)
        rows = [-(-sum(t.group == g for t in self.tiles) // n) for g in range(len(self.heads))]
        self.tall, _, self.gap = sizes(self.height(), lambda tall, _, gap: 2 * self.TOP - 14 - gap
                                       + sum(self.head(g) + 6 + r * (tall + gap) for g, r in enumerate(rows)))
        y, self.tops = float(self.TOP) - (6 if self.head(0) else 0), []
        for group, count in enumerate(rows):
            self.tops.append(y)
            y += self.head(group)
            for i, tile in enumerate(t for t in self.tiles if t.group == group):
                tile.w, tile.high = wide_, self.tall
                self.put(tile, self.LEFT + i % n * (wide_ + SPACE_X), y + i // n * self.step, still)
            y += count * self.step + 6
        self.end(y - 6 - self.gap, still)

    def refresh(self):
        for tile in self.tiles:
            tile.show_now()


def few(task, key):
    """两三格就放得下的选项，做成滑块；放不下的是空的。"""
    words = [CHOICES.get(o, str(o)) for o in spec(task, key).get('options') or ()]
    return words if len(words) in (2, 3) and max(map(len, words)) <= 5 else []


def deep(task):
    """还有这一行里放不下的设置，才另有一页。"""
    return bool(getattr(task, 'advanced_keys', ())) or any(
        brief(key) not in TICKS and not few(task, key) for key in common(task))


class Helper(Tile):
    """一样辅助占一行：名字、常用的选项、开关。窗口窄了，选项换到下面。"""
    sink = .994

    def __init__(self, owner, task, group):
        super().__init__(owner, name_of(task), name_of(task), symbol_of(task), summary(task), task=task, group=group, on=bool(task.enabled))
        self.options, self.reads, self.link = [], [], None
        desk = owner.desk
        ticks = {key: TICKS[brief(key)] for key in common(task) if brief(key) in TICKS}
        if ticks:
            chips = Chips(ticks.values(), self.ticked(ticks), owner, 40, True)
            chips.setFixedSize(chips.sizeHint())
            chips.changed.connect(lambda chosen: [self.write(key, text in chosen) for key, text in ticks.items()])
            self.add(chips, '要它做的', lambda: chips.set_chosen(self.ticked(ticks)))
        for key in common(task):
            if words := few(task, key):
                options = list(spec(task, key)['options'])
                bar = Segments(words, self.at_(key, options), 40, 92 * len(words) + 8, owner)
                bar.picked.connect(lambda i, key=key, options=options: self.write(key, options[i]))
                self.add(bar, brief(key), lambda bar=bar, key=key, options=options:
                         bar.current == self.at_(key, options) or bar.set_current(self.at_(key, options)))
        page = FOLLOW.get(type(task).__name__)
        if page in desk.window().dock.pages:
            self.link = More(owner, '', 'next', 14)
            self.link.clicked.connect(lambda: desk.open_page(page))
            self.add(self.link, '用哪套轴', lambda: None)
            self.show_axis()
        self.switch = Toggle(bool(task.enabled), owner, 1.25)
        self.switch.setAccessibleName(self.name)
        self.deep = deep(task)
        if not self.deep:
            self.sink = 1.
            self.switch.setToolTip(getattr(task, 'instructions', None) or '')
        self.switch.toggled.connect(lambda on: (desk.switch(task, on), owner.refresh()))

    def add(self, control, name, read):
        control.setAccessibleName(name)
        self.options.append(control)
        self.reads.append(read)

    def ticked(self, ticks):
        return [text for key, text in ticks.items() if self.task.config.get(key)]

    def at_(self, key, options):
        value = self.task.config.get(key)
        return options.index(value) if value in options else -1

    def write(self, key, value):
        if self.task.config.get(key) != value:
            self.task.config[key] = value

    def show_axis(self):
        try:
            name = axis_local.selected(axis.Store())
        except (OSError, ValueError):
            name = ''
        self.link.text = short(name or '选一套轴', 14, 400, 150)
        self.link.setFixedSize(round(wide(self.link.text, 14)) + 48, 40)
        self.link.update()

    def needs(self):
        return sum(o.width() for o in self.options) + 10 * max(0, len(self.options) - 1)

    def click(self, _):
        if self.deep:
            self.owner.desk.page.select_task(self.task)

    def middle(self, rect):
        return rect.top() + 42 if self.owner.low and self.options else rect.center().y()

    def lay(self):
        """把真的控件放到这一行里，跟着滚。"""
        rect, low = self.rect(), self.owner.low
        middle = self.middle(rect)
        x, y = (rect.left() + 94, rect.top() + 80) if low else (rect.left() + self.owner.left, middle - 20)
        for control in self.options:
            control.move(round(x), round(y))
            x += control.width() + 10
        self.switch.move(round(rect.right() - 26 - self.switch.width()), round(middle - self.switch.height() / 2))

    def face(self, p, rect, d, count=0., turn=0., arrow=1.):
        middle = self.middle(rect)
        box = QRectF(rect.left() + 22, middle - 27, 54, 54)
        end = rect.right() - 100 if self.owner.low or not self.options else rect.left() + self.owner.left - 14
        paint_head(p, box, 19, self, 17.5, end - box.right() - 18, d)


class Veil(QWidget):
    """滚到边上的控件也要淡出，所以上下各有一层盖在控件上面。"""

    def __init__(self, owner, bottom=False):
        super().__init__(owner)
        self.bottom = bottom
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def cover(self):
        owner = self.parentWidget()
        self.setGeometry(0, owner.height() - owner.DEEP if self.bottom else 0, owner.width(), owner.DEEP)
        self.raise_()
        self.update()

    def paintEvent(self, _):
        with QPainter(self) as p:
            p.translate(0, -self.y())
            self.parentWidget().fade_edge(p, self.devicePixelRatioF(), self.bottom)


class Helpers(Shelf):
    low, left, veils = False, 0, ()

    def __init__(self, desk, name, parent):
        super().__init__(desk, name, parent)
        self.heads, self.veils = [], (Veil(self), Veil(self, True))
        self.slid()

    def make(self, task, group):
        return Helper(self, task, group)

    def showEvent(self, event):
        super().showEvent(event)
        for tile in self.tiles:
            if tile.link:       # 从打轴页回来，用的那套可能换了
                tile.show_axis()
        self.place(True)

    def place(self, still=False):
        if not self.tiles:
            return
        room = min(max(self.width() - self.LEFT - 14, 420), 1240)
        words = 94 + max(max(wide(t.name, 17.5, 600), wide(t.words(), 13.5)) for t in self.tiles) + 26
        most = room - 110 - max(t.needs() for t in self.tiles)       # 选项最晚从哪开始还放得下
        self.low, self.left = most < words, max(words, min(.46 * room, most))
        n = len(self.tiles)
        tall = 84 if self.low else round(cut((self.height() - 2 * self.TOP + 12) / n - 12, 84, 110))
        self.step, y = tall + 12, float(self.TOP)
        for tile in self.tiles:
            tile.w, tile.high = room, tall + (48 if self.low and tile.options else 0)
            self.put(tile, self.LEFT, y, still)
            y += tile.high + 12
        self.end(y - 12, still)
        self.slid()

    def slid(self):
        for tile in self.tiles:
            tile.lay()
        for veil in self.veils:
            veil.cover()

    def refresh(self):
        for tile in self.tiles:
            on = bool(tile.task.enabled)
            tile.switch.show_as(on)
            if tile.on.to != float(on):
                tile.on.aim(float(on), (.50, 1.) if on else (.30, 1.))
            for read in tile.reads:
                read()


PAGES = {SINGLE: Singles, ASSIST: Helpers}
