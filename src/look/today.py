"""「一键日常」那一页：点左侧图标增减，点卡片展开设置。跑完的结果直接写在卡片上。"""
from math import ceil
from time import monotonic

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget, QPushButton

from src.daily_flow import consumption_plan as cp
from src.daily_flow import plain, reward_budget
from src.daily_flow.modules import energy_refill
from src.look import glass, style
from src.look.controls import (
    Cast, Stepper, Roll, CENTER, LEFT, Segments, blend, font, gradient, lines, short, solid, symbol, tone, wide,
)
from src.look.board import SPACE_X, Board, Tile, daily_items
from src.look.motion import LIGHT, OUT, PAGE, POP, SLIDE, Spring, clock, cut, mix

# 今天会做的多高、还能加的多高、隔多远。窗口矮时收紧，高时舒展，正好铺满一页；再矮才滚动
TIGHT, LOOSE = (68, 47, 8), (82, 56, 11)
HEAD, LEAST, MOST = 42, 300, 400    # 下面每组的名字占的高度，一张卡最窄、最宽
WEEKLY = '自动重案回顾'
DO = 82     # 单跑按钮和点击区域一起给「小窗 › / 整页 ›」留位，悬停时不挪动。
TONES = dict(ok='success', look='warning', now='warning', none='text_secondary')


def columns(view):
    """一行放几张、每张多宽。"""
    room = max(view.width() - view.LEFT - 14, LEAST)
    n = max(1, min(5, int((room + SPACE_X) // (LEAST + SPACE_X))))
    return n, min(float(MOST), (room - SPACE_X * (n - 1)) / n)


def sizes(height, need):
    """窗口高就舒展，矮就收紧，正好铺满一页。need(多高, 矮的多高, 隔多远) 给出一共要多高。"""
    a, b = need(*TIGHT), need(*LOOSE)
    k = cut((height - a) / max(1, b - a))
    return [round(mix(x, y, k)) for x, y in zip(TIGHT, LOOSE)]


class Item(Tile):
    """没加的小卡也保留刚跑完的结果。"""

    def __init__(self, owner, *args, **more):
        self.m, self.swap = Spring(0, PAGE, .002), Spring(1, POP, .004)
        self.kind, self.past, self.needs, self.seat = '', '', False, None
        super().__init__(owner, *args, **more)
        self.m.jump(self.on.x)
        self.m.heard.append(self.moved)
        self.swap.heard.append(self.moved)
        self.action = Spring(0, LIGHT, .003, [self.moved])
        self.action_picked = bool(self.on.to)
        self.hot = Spring(0, LIGHT, .003, [self.moved])

    @property
    def high(self):
        return mix(self.owner.low.x, self.owner.tall.x, cut(self.m.x))

    @property
    def least(self):
        return self.w

    def words(self):
        task = self.owner.task
        self.needs = self.owner.picked(self) and bool(plain.missing(task, self.key))
        return plain.summary(self.task, self.key) or super().words()

    def become(self, kind):
        """右下角的小圆换一种：编号、做好了、没有可领的、要看一眼。"""
        if kind != self.kind:
            self.past, self.kind = self.kind, kind
            self.swap.jump(0)
            self.swap.aim(1)

    # ---- 小窗里的那一句 ----
    def question(self, sheet):
        text = plain.advice(self.owner.task, self.key) if self.kind == 'look' else ''
        if self.key == cp.AUTO and not text:
            return Ask(sheet, self)
        return Note(sheet, text) if text else None

    def settings(self):
        return list(self.every)

    def full_page(self):
        """平时看得见的超过四条就进整页，四条以内开小窗；打开某一条才跟着出现的不算。"""
        return len(self.settings()) + (self.key == cp.AUTO) > 4

    def open_hint(self) -> str:
        board = self.owner
        if board.running or board.desk.sheet or board.held:
            return ''
        if board.hovered is self or (board.focus is self and board.hasFocus()):
            return '整页' if self.full_page() else '小窗'
        return ''

    def wanted(self):
        config = self.owner.task.config
        if self.key == cp.AUTO:
            mode = config.get(cp.TRAIN_MODE_KEY) if config.get(cp.ALLOW) is True else ''
            own = mode == cp.MODE_COUNT or mode == cp.MODE_ALL and config.get(cp.GOAL) is not True
            return [*([cp.EDIT_TRAIN_PLAN_KEY] if own else ()), cp.GOAL]
        if self.key == WEEKLY:
            return self.settings()

    def edited(self, key):
        if self.key == WEEKLY and key in cp.WEEK_COUNT_KEYS.values():
            plain.answer(self.owner.task, self.key, None)

    # ---- 画 ----
    def icon_box(self, rect):
        m = cut(self.m.x)
        side = mix(34, 46, m)
        return QRectF(rect.left() + mix(14, 16, m), rect.center().y() - side / 2, side, side)

    def on_icon(self, pos):
        # 命中区只跟着卡片走，不受按压和图标缩放的影响。
        area = QRectF(0, 0, 40, 40)
        area.moveCenter(self.icon_box(self.rect()).center())
        return area.contains(pos)

    def draw_action(self, p, box, whole, heat):
        shown = cut((self.action.x - .36) / .64)
        p.setOpacity(whole * shown)
        p.setBrush(Qt.NoBrush)
        width = 1.9
        center = box.center()
        if self.action_picked:
            p.setPen(QPen(blend(tone('ink'), tone('danger'), heat), width, Qt.SolidLine, Qt.RoundCap))
            radius = 11 * mix(.78, 1, shown) - width / 2
            p.drawEllipse(center, radius, radius)
            half = QPointF(radius * .49, 0)
            p.drawLine(center - half, center + half)
        else:
            p.setPen(QPen(blend(tone('text_secondary'), tone('ink'), heat), width, Qt.SolidLine, Qt.RoundCap))
            radius = 10.5 * mix(.78, 1, shown) - width / 2
            p.drawEllipse(center, radius, radius)
            half = QPointF(radius * .49, 0)
            vhalf = QPointF(0, radius * .49)
            p.drawLine(center - half, center + half)
            p.drawLine(center - vhalf, center + vhalf)

    def face(self, p, rect, d, count=0., turn=0., arrow=1.):
        whole, m, on = p.opacity(), cut(self.m.x), cut(self.on.x * 1.25)
        box = self.icon_box(rect)
        side, mid = box.width(), rect.center().y()
        heat = cut(self.hot.x)
        solid(p, box, side * .35, tone('tile'))
        if on < 1 and heat > 0 and not self.action_picked:
            p.setOpacity(whole * (1 - on) * heat * .85)
            solid(p, box, side * .35, gradient(box))
        if on > 0:
            k = .7 + .3 * on
            inner = QRectF(0, 0, side * k, side * k)
            inner.moveCenter(box.center())
            p.setOpacity(whole * on)
            fill = gradient(inner)
            if heat:
                tint = blend(tone('ink'), tone('danger'), .13)
                for stop, color in fill.stops():
                    fill.setColorAt(stop, blend(color, tint, heat))
            solid(p, inner, side * .35 * k, fill)
        fade = cut(self.action.x * 2.3)
        for name, strength in (('text_secondary', 1 - on), ('ink', on)):
            if strength > .01 and fade < 1:
                p.setOpacity(whole * strength * (1 - fade))
                symbol(p, self.symbol, tone(name), 22, box.center().x(), mid, d, scale=mix(.78, 1, m) * (1 - .2 * fade))
        if self.action.x > .36:
            self.draw_action(p, box, whole, heat)
        p.setOpacity(whole)
        self._mark(p, box, d, count, whole)
        x = box.right() + mix(12, 14, m)
        cleared_k = cut(self.owner.triangle.x)
        room = rect.right() - x - mix(42 + (DO + 26 - 42) * cleared_k, 42, m)
        hint = self.open_hint() if not turn and arrow > .01 else ''
        if hint:
            hint_width = wide(hint, 12)
            p.setFont(font(12))
            p.setPen(tone('text_secondary'))
            p.setOpacity(whole * arrow * .85)
            hint_x = rect.right() - 34 - hint_width
            p.drawText(QRectF(hint_x, mid - 10, hint_width + 2, 20), LEFT, hint)
            room = min(room, hint_x - x - 10)
        y = mix(mid - 11, mid - 23, m)
        if self.kind:
            y = mid - 22 - m
        for px, weight, strength, color in ((14.5, 500, 1 - m, 'text_secondary'), (15.5, 600, m, 'text')):
            if strength > .01:
                p.setOpacity(whole * strength)
                p.setFont(font(px, weight))
                p.setPen(tone(color))
                p.drawText(QRectF(x, y, room, 22), LEFT, short(self.name, px, weight, room))
        say = 1. if self.kind else cut(m * 1.8 - .8)
        if say > .01:
            p.setOpacity(whole * say)
            gold = self.live or self.kind == 'look' or not self.kind and self.needs
            color = 'warning' if gold else TONES.get(self.kind, 'text_secondary')
            self.say.draw(p, QRectF(x, mid + 2, room, 20), LEFT, tone(color), face=font(13, 500 if gold else 400), elide=True)
        if m < .99 and cleared_k > .01:
            p.setOpacity(whole * (1 - m) * cleared_k)
            focused = self.owner.single_buttons[self].hasFocus()
            solid(p, QRectF(rect.right() - DO - 16, mid - 16, 32, 32), 16, tone('track_on' if focused else 'tile'))
            symbol(p, 'play', tone('on_go' if focused else 'text'), 14, rect.right() - DO, mid, d,
                   turn=90 * (cleared_k - 1))
        if arrow > .01:      # 没有设置的卡片也可以展开后单跑
            p.setOpacity(whole * arrow)
            symbol(p, 'next', tone('text_secondary'), 13, rect.right() - 24, mid, d, turn=turn)
        p.setOpacity(whole)

    def _mark(self, p, box, d, count, whole):
        k, t = cut(self.badge.x, 0, 1.3), self.swap.x
        if self.kind:
            k = max(k, t)
        if k < .02:
            return
        p.save()
        p.translate(box.right() - 5, box.bottom() - 5)
        p.scale(k, k)
        for kind, size in ((self.past, 1 - t * 1.7), (self.kind, t)) if t != 1 else ((self.kind, 1.),):
            if size > .02:
                p.save()
                p.scale(size, size)
                p.setOpacity(whole * cut(size))
                self.dot(p, kind, d)
                p.restore()
        p.restore()

    def dot(self, p, kind, d):
        p.setPen(Qt.NoPen)
        p.setBrush(glass.color((0, 0, 0), .22))
        p.drawEllipse(QPointF(0, 1.4), 11, 11)
        gold = tone('track_on') if kind != 'look' or style.is_dark() else tone('warning')
        p.setBrush({'ok': tone('badge_ok'), 'none': tone('badge_none')}.get(kind, gold))
        p.drawEllipse(QPointF(0, 0), 10.4, 10.4)
        if kind == 'ok':
            symbol(p, 'tick', QColor('#ffffff'), 12, 0, 0, d)
        elif kind == 'none':
            solid(p, QRectF(-4.5, -1.1, 9, 2.2), 1.1, QColor('#ffffff'))
        elif kind == 'look':
            symbol(p, 'bang', tone('on_go'), 12, 0, 0, d)
        else:
            self.number.draw(p, QRectF(-11, -11, 22, 21.5), CENTER, tone('on_go'), face=font(12, 700), elide=True)


class Ask(QWidget):
    """「花多少精力」：全部花完，还是自己定。选好就自己收回去。"""

    def __init__(self, sheet, item):
        super().__init__(sheet.rows)
        self.sheet, self.item = sheet, item
        config = item.owner.task.config
        mode = config.get(cp.TRAIN_MODE_KEY) if config.get(cp.ALLOW) is True else ''
        self.bar = Segments(['全部花完', '自己定'], {cp.MODE_ALL: 0, cp.MODE_COUNT: 1}.get(mode, -1), 42 - 2, sheet.WIDE - 36, self)
        self.bar.px = 14
        self.bar.setAccessibleName('花多少精力')
        self.bar.move(10, 4)
        self.bar.picked.connect(self.answer)
        self.resize(sheet.WIDE - 16, 54)

    def answer(self, i):
        task, sheet = self.item.owner.task, self.sheet
        plain.answer(task, self.item.key, ('all', 'own')[i])
        sheet.edited(cp.TRAIN_MODE_KEY)
        if not plain.missing(task, self.item.key) and i == 0:
            clock.after(.55, lambda: sheet.on and sheet.desk.sheet is sheet and sheet.desk.close_sheet())


class Note(QWidget):
    """金色的那几项点开，先说该怎么办。"""

    def __init__(self, sheet, text):
        super().__init__(sheet.rows)
        self.lines = lines(text, 13.5, 400, sheet.WIDE - 16 - 24, 3)
        self.setAccessibleName(text)
        self.resize(sheet.WIDE - 16, 21 * len(self.lines) + 16)

    def paintEvent(self, _):
        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
            p.setFont(font(13.5))
            p.setPen(tone('text'))
            for i, text in enumerate(self.lines):
                p.drawText(QRectF(12, 3 + 21 * i, self.width() - 20, 21), LEFT, text)


class Line:
    """标题下面那一句，可以分几段颜色。换的时候旧的上去，新的从下面进来。"""
    PX = 14.5

    def __init__(self, host):
        self.now, self.old, self.s = [], [], Spring(1, PAGE, .004, [host])

    def put(self, pieces, animate=True):
        pieces = [(text, kind) for text, kind in pieces if text]
        if pieces == self.now:
            return
        self.old, self.now = self.now if animate else [], pieces
        self.s.jump(0 if animate else 1)
        if animate:
            self.s.aim(1)

    def width(self):
        return sum(wide(text, self.PX, 600) for text, _ in self.now)

    def draw(self, p, x, y):
        t, whole = cut(self.s.x), p.opacity()
        for pieces, move, strength in ((self.old, -9 * t, 1 - 2 * t), (self.now, 9 * (1 - t), t * 1.5 - .5)):
            if strength <= .003:
                continue
            p.setOpacity(whole * cut(strength))
            at = x
            for text, kind in pieces:
                p.setFont(font(self.PX, 600 if kind != 'none' else 500))
                p.setPen(tone(TONES.get(kind, 'text')))
                step = wide(text, self.PX, 600)
                p.drawText(QRectF(at, y + move, step + 8, 24), LEFT, text)
                at += step
        p.setOpacity(whole)


class Today(Board):
    make = Item
    first_slot = 1
    energy = None

    def __init__(self, desk, task, parent):
        self.tall, self.low, self.gap = Spring(LOOSE[0], PAGE, .05), Spring(LOOSE[1], PAGE, .05), LOOSE[2]
        self.hovered = self.last_shift = None
        # 还没加的照原来的分组摆：每组的名字、它在哪、看不看得见
        self.parts = [(name, Spring(0, PAGE, .05), Spring(0, PAGE, .004)) for name, _ in self.items(task)]
        desk.only = True
        super().__init__(desk, task, parent)
        for spring in (self.tall, self.low, *(s for _, *pair in self.parts for s in pair)):
            spring.heard.append(self.update)
        self.heads = self.parts
        self.triangle = Spring(0, PAGE, .002, [self.update])
        self.single_buttons = {}
        for tile in self.tiles:
            b = PlanButton(self)
            b.setAttribute(Qt.WA_TransparentForMouseEvents)
            b.setAccessibleName('只跑' + tile.name)
            b.clicked.connect(lambda _, tile=tile: self.single(tile))
            self.single_buttons[tile] = b
        self.sync_actions()

    def sync_actions(self):
        cleared = bool(self.desk.plans and self.desk.plans.cleared)
        self.triangle.aim(float(cleared))
        enabled = not self.desk.locked()
        if not enabled and self.hovered:
            self.hover(None)
        for tile, b in self.single_buttons.items():
            b.setVisible(cleared and not self.picked(tile) and not self.running)
            b.setEnabled(enabled)
            b.setGeometry(round(tile.slot[0] + tile.w - DO - 22), round(tile.slot[1] - self.offset), 44, round(self.low.to))

    def changed(self):
        super().changed()
        self.desk.save_plan()

    def told(self, tile, back):
        super().told(tile, back)
        self.desk.save_plan()

    def single(self, tile):
        if not self.desk.plans or not self.desk.plans.cleared or self.picked(tile) or self.desk.locked():
            return
        self.desk.run_one(tile)

    def scene(self, p, d, skip=None, frost=None):
        if self.energy is not skip:
            self.energy.paint(p, d)
        super().scene(p, d, skip, frost)

    def hit(self, pos):
        if self.energy.rect().contains(pos) and not self.held:
            return self.energy
        # 和 Board.scene 的绘制顺序一致，换行时从下方经过的卡片不能接走前面那张的点击。
        def layer(tile):
            if tile is self.held or tile.up.x > .01:
                return 2
            return 0 if tile.dive.x > .01 else 1

        hits = (t for t in reversed(self.tiles) if t.o.to and t.rect().contains(pos))
        return max(hits, key=layer, default=None)

    def hover(self, pos):
        super().hover(pos)
        tile = self.hit(pos) if pos is not None and not self.held else None
        if tile and (self.desk.locked() or self.desk.came or self.desk.sheet):
            tile = None
        if self.hovered is not tile:
            if self.hovered:
                self.hovered.action.aim(0)
                self.hovered.hot.aim(0)
            self.hovered = tile
            if tile:
                tile.action_picked = self.picked(tile)
                tile.action.aim(1)
        if tile:
            tile.action_picked = self.picked(tile)
            if tile.hot.to != (hot := tile.on_icon(pos)):
                tile.hot.aim(hot)

    def scrolled(self):
        if self.hovered and self.offset != self.scroll.x:
            self.hover(None)
        super().scrolled()

    def mouseMoveEvent(self, event):
        if self.last_shift and (event.position() - self.last_shift[0]).manhattanLength() >= 5:
            self.last_shift = None
        super().mouseMoveEvent(event)
        if self.held and self.hovered:
            self.hover(None)
            self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        hand = self.down
        if not hand or event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        tile, pos = hand['tile'], event.position()
        picked = self.picked(tile)
        if hand['up']:
            super().mouseReleaseEvent(event)
            self.hover(None)
            self.last_shift = pos, monotonic(), tile
            return
        self.down = None
        tile.press.aim(1, POP)
        zone = hand['zone']
        if zone == 'repeat':
            self.last_shift = pos, monotonic(), tile
            return
        if zone == 'run':
            if self.hit(pos) is tile and self.zone(tile, pos) == 'run':
                self.single(tile)
            return
        if zone in ('add', 'remove'):
            if self.hit(pos) is tile and tile.on_icon(pos):
                self.toggle(tile, (pos.x() - tile.x.x - tile.w / 2, pos.y() - tile.rect().top() - tile.high / 2))
                if self.picked(tile) != picked:
                    self.hover(None)
                    self.last_shift = pos, monotonic(), tile
            else:
                self.hover(pos)
            return
        if self.hit(pos) is tile and self.zone(tile, pos) == 'set':
            if self.running:
                self.toggle(tile)
            else:
                self.open(tile)
        self.hover(pos)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if self.down:
            pos = event.position()
            zone = self.zone(self.down['tile'], pos)
            # 刚补位的卡片不能接走原地连点。移到别处仍可立即点下一张。
            if self.last_shift and zone in ('add', 'remove'):
                at, when, _ = self.last_shift
                nearby = (pos - at).manhattanLength() < 5
                if nearby and monotonic() - when < QApplication.doubleClickInterval() / 1000:
                    zone = 'repeat'
            self.down['zone'] = zone

    mouseDoubleClickEvent = mousePressEvent

    def keyPressEvent(self, event):
        key, line = event.key(), self.walk()
        if key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self.focus in line:
            self.pending_sheet = None
            self.desk.stage.stop()
            if key == Qt.Key_Space:
                self.toggle(self.focus)
            elif self.running:
                self.toggle(self.focus)
            else:
                self.open(self.focus)
            return
        super().keyPressEvent(event)

    @staticmethod
    def items(task):
        return [(name, [row for row in rows if row[0] is not None]) for name, rows in daily_items(task)]

    # ---- 排位置 ----
    @property
    def step(self):
        return self.tall.to + self.gap

    def fixed(self, tile):
        return not self.picked(tile)

    def picked(self, tile):
        # 单跑只改变执行范围，清单仍显示玩家原来的选择和编号。
        if self.desk.temporary:
            return tile.key in self.desk.temporary.picked
        return super().picked(tile)

    def walk(self):
        return [self.energy] + [t for t in self.line() if self.picked(t)] + [t for t in self.tiles if not self.picked(t)]

    def zone(self, tile, pos):
        """左侧图标增减；清空态下未选卡的 ▶ 单跑；其余区域点开设置。"""
        if tile is self.energy:
            return 'set'
        if tile.on_icon(pos):
            return 'remove' if self.picked(tile) else 'add'
        far, on = tile.rect().right() - pos.x(), self.picked(tile)
        if not on and self.desk.plans and self.desk.plans.cleared and DO - 18 <= far < DO + 26:
            return 'run'
        return 'set'

    def arrow(self, tile, pos):
        return self.zone(tile, pos) == 'set'

    def columns(self):
        return columns(self)

    def sizes(self, up, low, heads):
        return sizes(self.height(), lambda tall, small, gap: 2 * self.TOP - gap + up * (tall + gap)
                     + heads * HEAD + low * (small + gap))

    def place(self, still=False):
        if self.hovered and not self.held:
            self.hover(None)
        n, w = self.columns()
        chosen = [t for t in self.line() if self.picked(t)]
        others = [[t for t in self.tiles if t.group == part and not self.picked(t)] for part in range(len(self.parts))]
        up = -(-(len(chosen) + self.first_slot) // n)
        tall, small, self.gap = self.sizes(up, sum(-(-len(own) // n) for own in others), sum(map(bool, others)))

        def move(spring, to, feel=PAGE, now=False):
            spring.jump(to) if still or now else spring.aim(to, feel)

        def put(tile, i, top, step, part):
            x, y = self.LEFT + i % n * (w + SPACE_X), top + i // n * step
            before, tile.seat = tile.seat, (part, i // n)
            tile.w, tile.slot = w, (x, y)
            if tile is self.held:
                return
            # 在同一段里换了行的从底下过去，不和别的卡片叠着横穿
            if not still and before and before[0] == part and before[1] != i // n and tile.dive.x < .08:
                tile.dive.jump(1)
                tile.dive.aim(0, (.52, 1.))
            move(tile.x, x, SLIDE)
            move(tile.y, y, SLIDE)

        move(self.tall, tall)
        move(self.low, small)
        move(self.count, 1.)
        if self.energy is None:
            self.energy = EnergyCard(self)
        self.energy.say.put(self.energy.words(), animate=not still)
        put(self.energy, 0, self.TOP, tall + self.gap, 0)
        for i, tile in enumerate(chosen):
            if tile.no != i + 1:
                tile.number.put(str(i + 1), 1 if i + 1 > tile.no else -1, not still)
                tile.no = i + 1
            put(tile, i + self.first_slot, self.TOP, tall + self.gap, 0)
            move(tile.m, 1)
            move(tile.o, 1)
        y, dim = self.TOP + up * (tall + self.gap), .45 if self.running else 1.
        for part, ((_, top, shown), own) in enumerate(zip(self.parts, others), 1):
            if own:
                move(top, y + 5, now=shown.x < .02)     # 刚冒出来的名字直接在原位显出来，不从别处飞过来
            move(shown, dim if own else 0)
            for i, tile in enumerate(own):
                put(tile, i, y + HEAD, small + self.gap, part)
                move(tile.m, 0)
                single = self.desk.temporary
                move(tile.o, 1. if single and single.tile.key == tile.key else dim)
            if own:
                y += HEAD - (-len(own) // n) * (small + self.gap)
        self.fit(y - self.gap, still, move)
        if hasattr(self, 'single_buttons'):
            self.sync_actions()
        self.update()

    def show_only(self, only, still=False):
        self.cancel()
        self.focus = None
        self.only = self.desk.only = True
        self.scroll_to(0, still, (.40, 1.))
        self.place(still)
        self.desk.hint()

    # ---- 点一下 ----
    def toggle(self, tile, at=(0., 0.)):
        if self.running or self.desk.locked():
            tile.x.v += 240
            tile.x.aim(tile.x.to, (.24, .34))
            return self.desk.hint('正在运行或排队，结束后再改')
        if tile is self.energy:
            return self.open(tile)
        self.change(tile, at)

    def open(self, tile):
        if tile is self.energy and (self.running or self.desk.locked()):
            return
        self.reveal(tile)
        if self.scroll in clock.moving or self.waiting is not None:
            self.pending_sheet = tile
        else:
            self.desk.open_sheet(self, tile, cut(self.count.x))

    def change(self, tile, at=(0., 0.)):
        back, on = self.keep(), not self.picked(tile)
        self.task.config[tile.key] = on
        tile.tick(on, at)
        tile.become('')
        self.changed()
        self.place()
        self.desk.hint(f'已{"加上" if on else "拿掉"}「{tile.name}」', back)
        if on and plain.missing(self.task, tile.key):
            clock.after(.36, lambda: self.ask(tile))

    def ask(self, tile):
        """加上的这一项还差一步，就把它的小窗打开问一句。"""
        if self.desk.board is self and self.isVisible() and self.picked(tile) and not self.down and not self.running:
            self.open(tile)

    # ---- 跑起来、跑完 ----
    def follow(self, active):
        if active != self.running:
            self.running = active
            if active:
                self.desk.close_sheet()
                if not self.desk.temporary:
                    self.scroll_to(0, feel=(.40, 1.))
                self.desk.hint()        # 「撤销」不留到跑起来以后，马上写做到第几项
            self.place()
        self.energy.say.put(self.energy.words())
        if self.desk.sheet and self.desk.sheet.tile is self.energy:
            self.desk.sheet.ask.setEnabled(not self.desk.locked())
        said = plain.cards(self.task)
        single = self.desk.temporary
        for tile in self.tiles:
            included = tile.key == single.tile.key if single else self.picked(tile)
            say = said.get(tile.key) if not active or included else None
            now = active and say is not None and say.kind == 'now'
            if now and not tile.glow.to:
                tile.flow.jump(0)
                tile.glow.aim(1)
                tile.flow.aim(.9, (30., 1.))
            elif not now and tile.glow.to:
                tile.flow.aim(1, (.26, 1.))
                tile.glow.aim(0, (.5, 1.))
            tile.live = now
            tile.become(say.kind if say and say.kind in ('ok', 'none', 'look') else '')
            tile.say.put(say.text if say and say.text and say.kind != 'wait' else tile.words())
        self.sync_actions()
        self.desk.headline()
        self.update()


class EnergyCard(Item):
    """只占一个格子，不进入任务、排序、运行和撤销清单。"""

    def __init__(self, owner):
        super().__init__(owner, '__energy__', '精力与体力药', 'bolt', '')

    def words(self):
        config = self.task.config
        limit = config[reward_budget.ENERGY_LIMIT]
        count = energy_refill.allowed(config)
        top = f'最多花 {limit}' if config[reward_budget.ENABLED] else '精力不限'
        return top + (' · 不喝药' if not count else f' · 最多喝药 {count} 瓶')

    def question(self, sheet):
        return EnergyEditor(sheet)

    def face(self, p, rect, d, count=0., turn=0., arrow=1.):
        if self.hide < .98:
            tint = QColor(tone('track_on'))
            wash = QLinearGradient(rect.topLeft(), rect.topRight())
            for stop, alpha in ((0, 46), (1, 8)):
                tint.setAlpha(alpha)
                wash.setColorAt(stop, tint)
            border = rect.adjusted(1, 1, -1, -1)
            solid(p, border, 23, wash)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(tone('track_on'), 1.8))
            p.drawRoundedRect(border, 23, 23)
        box, mid = self.icon_box(rect), rect.center().y()
        solid(p, box, box.width() * .35, gradient(box, 'go', 'go_end'))
        symbol(p, self.symbol, tone('on_go'), 24, box.center().x(), mid, d)
        x = box.right() + 14
        room = rect.right() - x - 36
        p.setFont(font(15.5, 600))
        p.setPen(tone('text'))
        p.drawText(QRectF(x, mid - 23, room, 22), LEFT, self.name)
        tag = '全部任务共用'
        label = QRectF(x + wide(self.name, 15.5, 600) + 8, mid - 21, wide(tag, 11, 500) + 14, 18)
        if label.right() < rect.right() - 30:
            tint = QColor(tone('track_on'))
            tint.setAlpha(34)
            solid(p, label, 9, tint)
            p.setFont(font(11, 500))
            p.setPen(tone('link'))
            p.drawText(label, CENTER, tag)
        self.say.draw(p, QRectF(x, mid + 2, room, 20), LEFT, tone('text'), face=font(13, 500), elide=True)
        symbol(p, 'next', tone('text_secondary'), 13, rect.right() - 24, mid, d, turn=turn)


class EnergyEditor(QWidget):
    """打开只读旧设置，玩家主动调节时才联动两个数。"""

    def __init__(self, sheet):
        super().__init__(sheet.rows)
        self.sheet = sheet
        self.resize(sheet.WIDE - 16, 226)
        self.mode = Segments(['设上限', '不限'], 0, 40, self.width() - 20, self)
        self.mode.move(10, 2)
        self.limit = Stepper(0, 0, reward_budget.MAXIMUM[reward_budget.ENERGY_LIMIT], energy_refill.GAIN, str, self)
        self.bottles = Stepper(0, 0, energy_refill.LIMIT_MAX, 1, lambda n: f'{n} 瓶' if n else '不喝', self)
        for control, key, name, y in (
                (self.limit, reward_budget.ENERGY_LIMIT, '消耗精力上限', 56),
                (self.bottles, energy_refill.LIMIT, '体力药', 104)):
            control.setAccessibleName(name)
            control.move(self.width() - control.width() - 10, y)
            control.w.heard.append(self.line_up)
            control.changed.connect(lambda value, key=key: self.edit(key, value))
        self.own, self.drug, self.cells = (Spring(0, PAGE, .01, [self.update]) for _ in range(3))
        self.mode.picked.connect(lambda index: self.edit(reward_budget.ENABLED, index == 0))
        self.sync()
        for spring in (self.own, self.drug, self.cells):
            spring.jump(spring.to)

    def line_up(self):
        """数字变宽时右边对齐不动。"""
        for control in (self.limit, self.bottles):
            control.move(self.width() - control.width() - 10, control.y())

    def edit(self, key, value):
        # 直接输入数字时，排队造成的失焦也能触发提交。
        if not self.sheet.desk.locked() and self.sheet.desk.sheet is self.sheet:
            config = self.sheet.task.config
            full, gain = reward_budget.FULL, energy_refill.GAIN
            if key == reward_budget.ENABLED:
                if value:
                    config[reward_budget.ENERGY_LIMIT] = full + gain * energy_refill.allowed(config)
                config[key] = value
            elif key == reward_budget.ENERGY_LIMIT:
                config[key] = value
                config[energy_refill.LIMIT] = max(0, (value - full) // gain)
            else:
                config[key] = value
                if config[reward_budget.ENABLED]:
                    config[reward_budget.ENERGY_LIMIT] = full + gain * value if value else min(self.limit.value, full)
        self.sync()

    def sync(self):
        config = self.sheet.task.config
        enabled = config[reward_budget.ENABLED]
        self.mode.set_current(0 if enabled else 1)
        self.limit.setVisible(enabled)
        self.limit.set_value(config[reward_budget.ENERGY_LIMIT])
        count = energy_refill.allowed(config)
        self.bottles.set_value(count)
        own = min(config[reward_budget.ENERGY_LIMIT], reward_budget.FULL) if enabled else reward_budget.FULL
        self.own.aim(ceil(own / energy_refill.GAIN))
        self.drug.aim(count)
        self.cells.aim(4 + max(2, count))
        self.sheet.tile.say.put(self.sheet.tile.words())
        self.setEnabled(not self.sheet.desk.locked())
        self.update()
        self.sheet.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
            width = self.width() - 28

            def text(x, y, words, size=12, color='text_secondary', weight=400, align=LEFT):
                p.setFont(font(size, weight))
                p.setPen(tone(color))
                p.drawText(QRectF(x, y, self.width() - x - 10, 20), align, words)

            unlimited = self.limit.isHidden()
            text(14, 64, '消耗精力上限', 14, 'text', 500)
            if unlimited:
                text(14, 64, '有多少花多少', 13, align=Qt.AlignRight | Qt.AlignVCenter)
            text(14, 104, '体力药', 14, 'text', 500)
            text(14, 123, '每瓶补 60')
            own = reward_budget.FULL if unlimited else min(self.limit.value, reward_budget.FULL)
            count = self.bottles.value
            step = (width + 4) / self.cells.x
            p.save()
            p.setClipRect(QRectF(14, 150, width, 24))
            for i in range(ceil(self.cells.x - .01)):
                rect = QRectF(14 + step * i, 158, step - 4, 9)
                solid(p, rect, 4.5, tone('track'))
                lit = cut(self.own.x - i if i < 4 else self.drug.x - (i - 4))
                if lit:
                    color = QColor(tone('pill' if i < 4 else 'track_on'))
                    color.setAlphaF(color.alphaF() * lit)
                    solid(p, rect, 4.5, color)
            p.restore()
            text(14, 172, '现有精力' if unlimited else f'自带最多 {own}')
            text(14 + max(96, 4 * step), 172, f'药 {count}×60' if count else '不喝药',
                 color='link' if count else 'text_secondary')
            text(14, 199, '先花自带的，不够再喝药', 12.5, 'text')


class PlanButton(QPushButton):
    """文字和底色由同一块画布画，按钮保留键盘焦点和读屏语义。"""

    def paintEvent(self, event):
        pass

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if isinstance(self.parent(), PlanRow):
            self.parent().show_button(self)
        else:
            board = self.parent()
            board.focus = next(t for t, button in board.single_buttons.items() if button is self)
            board.reveal(board.focus)
            board.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.parent().update()


class PlanRow(Cast, QWidget):
    def __init__(self, desk):
        super().__init__(desk.right)
        self.cast()
        self.desk, self.buttons, self.gone = desk, [], []
        self.left, self.span, self.scroll = [Spring(0, PAGE, .05, [self.layout_buttons]) for _ in range(3)]
        self.lit = Spring(1, OUT, .01, [self.update])       # 亮块有多亮，清空时原地淡掉
        self.end = 0
        self.hide()

    def sync(self):
        store = self.desk.plans
        names = [*store.names, None]
        if len(self.buttons) > len(names):      # 删掉的那块原地淡出去，后面的滑过来补上
            for button in [b for b in self.buttons if b.name not in names]:
                self.buttons.remove(button)
                left = Spring(1, OUT, .01, [self.update, self.around])
                self.gone = [g for g in self.gone if g[2].x > .02]
                self.gone.append((QRectF(button.geometry()), button.label, left))
                left.aim(0) if self.isVisible() else left.jump(0)
                button.hide()
                button.deleteLater()
        x = 0
        for i, name in enumerate(names):
            if i == len(self.buttons):
                b = PlanButton(self)
                b.setCursor(Qt.PointingHandCursor)
                b.label = Roll(self)
                b.position = Spring(x, PAGE, .05, [self.layout_buttons])
                b.clicked.connect(lambda _, b=b: self.desk.choose_plan(b))
                b.setContextMenuPolicy(Qt.CustomContextMenu)
                b.customContextMenuRequested.connect(lambda _, b=b: self.desk.plan_menu(b))
                self.buttons.append(b)
                b.show()
            b = self.buttons[i]
            b.name = name
            label = f'{name}  {store.count(name)} 项' if name else ''
            b.label.put(label, animate=self.isVisible())
            b.setAccessibleName(('当前方案，' if name == store.active and not store.cleared else '') +
                                (label or '把当前勾选存为新方案'))
            b.setToolTip(label or '存为新方案')
            b.resize(min(260, round(wide(label, 15, 600)) + 48) if name else 44, 44)
            b.position.aim(x)
            x += b.width() + 10
        self.end = x - 10
        target = self.buttons[list(store.names).index(store.active)]
        self.left.aim(target.position.to)
        self.span.aim(target.width())
        self.lit.aim(0 if store.cleared else 1)
        self.show_button(target)
        self.layout_buttons()

    def show_button(self, b):
        x = b.position.to
        right = x + b.width()
        if len(self.buttons) > 1 and b is self.buttons[-2]:
            right = self.end
        self.slide(cut(self.scroll.to, right - self.width(), x))
        self.update()

    def slide(self, x):
        # 停在牌子之间，最后一套和加号一起露出来。
        limit = max(0, self.end - self.width())
        target = cut(x, 0, limit)
        stops = [b.position.to for b in self.buttons]
        self.scroll.aim(next((s for s in stops if s >= target), 0))

    def resizeEvent(self, event):
        self.slide(self.scroll.to)

    def wheelEvent(self, event):
        delta = event.pixelDelta() if not event.pixelDelta().isNull() else event.angleDelta()
        distance = delta.x() or delta.y()
        if distance > 0:
            self.slide(max((b.position.to for b in self.buttons if b.position.to < self.scroll.to), default=0))
        elif distance < 0:
            self.slide(self.scroll.to + 1)

    def layout_buttons(self):
        for b in self.buttons:
            b.move(round(b.position.x - self.scroll.x), 0)
        self.update()
        self.around()

    def mood(self):
        return (*((b.x(), b.width()) for b in self.buttons), *((r.x(), round(left.x, 2)) for r, _, left in self.gone))

    def halo(self, p):
        """影子落在这一排外面；滑出去一半的，影子也跟着淡。"""
        for r, there in [*((QRectF(b.geometry()), 1.) for b in self.buttons), *((QRectF(r), left.x) for r, _, left in self.gone)]:
            inside = there * cut((min(r.right(), self.width()) - max(r.left(), 0)) / r.width())
            if inside > 0:
                p.save()
                r.translate(self.pos())
                self.outside(p, r, 22)
                p.setOpacity(inside)
                glass.plate(p, r, 'pill', self.devicePixelRatioF(), radius=22)
                p.restore()

    def paintEvent(self, event):
        with self.start() as p:
            p.setOpacity(1 if self.isEnabled() else .45)
            d, whole = self.devicePixelRatioF(), p.opacity()
            for r, label, left in self.gone:
                if left.x > .02:
                    p.save()
                    p.setOpacity(whole * left.x)
                    label.draw(p, r.adjusted(10, 0, -10, 0), CENTER, tone('text'), face=font(15, 600), elide=True)
                    p.setClipPath(glass.shape(r, 22))
                    p.setCompositionMode(QPainter.CompositionMode_DestinationOver)
                    glass.plate(p, r, 'pill', d, radius=22)
                    p.restore()
            for b in self.buttons:
                r = QRectF(b.geometry())
                if r.right() > self.width() and self.scroll not in clock.moving:
                    continue
                p.save()
                p.setClipPath(glass.shape(r, 22))
                glass.plate(p, r, 'pill', d, radius=22)
                p.restore()
                if b.hasFocus():
                    p.setPen(tone('warning'))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 21, 21)
                if not b.name:
                    symbol(p, 'plus', tone('text_secondary'), 16, r.center().x(), 22, d)
            thumb = QRectF(self.left.x - self.scroll.x, 0, self.span.x, 44)
            for active in (False, True):
                if active:
                    if thumb.width() < 1 or self.lit.x < .01:
                        break
                    p.setOpacity(whole * cut(self.lit.x))
                    solid(p, thumb, 22, gradient(thumb))
                    p.setClipPath(glass.shape(thumb, 22))
                for b in self.buttons:
                    if b.name and (b.geometry().right() < self.width() or self.scroll in clock.moving):
                        r = QRectF(b.geometry())
                        is_active = active and b.name == self.desk.plans.active and not self.desk.plans.cleared
                        b.label.draw(p, r.adjusted(10, 0, -24 if is_active else -10, 0), CENTER,
                                     tone('ink' if active else 'text'), face=font(15, 600), elide=True)
                        if is_active:
                            symbol(p, 'down', tone('ink'), 10, r.right() - 15, 22, d)


class ClearButton(Cast, QPushButton):
    def __init__(self, desk):
        super().__init__(desk.right)
        self.cast()
        self.fade = Spring(0, PAGE, .002, [self.update])
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(desk.clear_plan)
        self.hide()

    def sync(self, cleared):
        self.setAccessibleName('恢复清空前的方案' if cleared else '临时清空日常勾选')
        self.fade.aim(float(cleared))

    def halo(self, p):
        r = QRectF(self.geometry()).adjusted(1, 1, -1, -1)
        self.outside(p, r, 21)
        glass.plate(p, r, 'pill', self.devicePixelRatioF(), radius=21)

    def paintEvent(self, event):
        with self.start() as p:
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            d, k, whole = self.devicePixelRatioF(), cut(self.fade.x), 1 if self.isEnabled() else .45
            p.setOpacity(whole)
            p.save()
            p.setClipPath(glass.shape(r, 21))
            glass.plate(p, r, 'pill', d, radius=21)
            p.restore()
            color = blend(tone('text'), tone('warning'), k)
            p.setPen(color)
            pen = p.pen()
            pen.setWidthF(2.5 if self.hasFocus() else 1.4)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 21, 21)
            p.setFont(font(15, 600))
            for text, mark, size, turn, alpha in [('清空', 'plus', 20, 45, 1 - k), ('恢复', 'reset', 16, 0, k)]:
                p.setOpacity(whole * alpha)
                symbol(p, mark, color, size, r.center().x() - 21, 22, d, turn=turn)
                p.drawText(r.translated(12, 0), CENTER, text)
