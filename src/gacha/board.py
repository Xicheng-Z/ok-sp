"""抽卡总结页里自己画的几块：大卡、卡池列表、出金记录、导入进度。内容由 page 给，这里只管画和认点击。"""
import math
import re

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from ok.ui.qt.kit import Label
from ok.ui.qt.kit.popover import Popover
from ok.ui.qt.kit.theme import theme
from src.gacha.paint import (
    BARS, BOLD, CENTER, DIGITS, FIVE, RIGHT, TRACK, Painted, bar, day, filled_bar, paint, soft, stamp, up_mark, write)
from src.gacha.stats import Pool, PoolStats, short, tone

GAP = 14
GOLD, PALE, WHITE, STAR = QColor('#ffe0a5'), QColor('#d6def5'), QColor('#ffffff'), QColor('#f4d49c')
LINE = QColor(255, 255, 255, 38)


def spark(painter, center, radius):
    """四角星。"""
    points = [QPointF(center.x()+math.cos(i*math.pi/4)*radius*(.27 if i % 2 else 1),
                      center.y()+math.sin(i*math.pi/4)*radius*(.27 if i % 2 else 1)) for i in range(8)]
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(STAR)
    painter.drawPolygon(points)


class Banner(Painted):
    """深蓝底和一圈圈光环，照小程序首页的大卡；浅色和深色主题都是这套颜色。"""

    def backdrop(self, painter, center, size, reach):
        """center 是光环的圆心，size 是最里面一圈的半径，reach 是亮光照到多远。"""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        wide, high = self.width(), self.height()
        card = QPainterPath()
        card.addRoundedRect(QRectF(0, 0, wide, high), 16, 16)
        painter.setClipPath(card)
        back = QLinearGradient(0, 0, wide, high)
        for at, color in ((0, '#192953'), (.67, '#2e4380'), (1, '#17294c')):
            back.setColorAt(at, QColor(color))
        painter.fillRect(self.rect(), back)
        glow = QRadialGradient(center, reach)
        for at, alpha in ((0, 255), (.35, 190), (.7, 50), (1, 0)):
            glow.setColorAt(at, QColor(96, 119, 176, alpha))
        painter.fillRect(self.rect(), glow)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for radius, alpha in ((1, 56), (1.48, 40), (2.04, 26)):
            painter.setPen(QPen(QColor(221, 230, 255, alpha), 1))
            painter.drawEllipse(center, size*radius, size*radius)

    def paintEvent(self, _event):
        painter = QPainter(self)
        center = QPointF(self.width()/2, self.height()/2)
        self.backdrop(painter, center, 150, 330)
        for x, y, size in ((0, -150, 15), (-201, 94, 6), (285, -112, 7)):  # 都落在光环上
            spark(painter, center+QPointF(x, y), size)
        painter.end()


class Hero(Banner):
    """有记录时的大卡：称号和五个总数，换数据时数字从 0 数上去。点一下看这些数是怎么算的。"""
    clicked = Signal()
    WIDE = 1000  # 再窄就把总数排到称号下面

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary, self._over = None, False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def fill(self, summary):
        self.summary = summary
        self.play()

    def fit(self, width):
        self.setFixedHeight(146 if width >= self.WIDE else 194)

    def paintEvent(self, _event):
        painter = QPainter(self)
        beside, line = self.width() >= self.WIDE, 116
        star = QPointF(self.width()-98, 73 if beside else line/2)
        self.backdrop(painter, star, 46, 170)
        spark(painter, star, 24)
        spark(painter, star+QPointF(-62, -28), 6)
        spark(painter, star+QPointF(56, 34), 4)
        used = write(painter, QRectF(26, 22, 200, 18), '抽卡总览', 12, WHITE if self._over else PALE)
        write(painter, QRectF(26+used+6+2*self._over, 21, 20, 18), '›', 14, WHITE if self._over else PALE)
        write(painter, QRectF(26, 43, 300, 42), self.summary.title, 30, GOLD, BOLD)
        write(painter, QRectF(26, 90, 310, 18), self.summary.note, 12, PALE)
        area = QRectF(334, 0, self.width()-334-196, 146) if beside else QRectF(26, line, self.width()-44, 78)
        if not beside:
            painter.fillRect(QRectF(26, line, self.width()-52, 1), LINE)
        each, top = area.width()/5, area.center().y()
        for i, (number, unit, name) in enumerate(self.summary.scores):
            left = area.x()+i*each
            if i or beside:
                painter.fillRect(QRectF(left, top-20, 1, 42), LINE)
                left += 16
            used = write(painter, QRectF(left, top-27, each, 32), counted(number, self.shown), 25,
                         GOLD if unit else WHITE, BOLD)
            if unit and number != '—':
                write(painter, QRectF(left+used+4, top-21, 30, 26), unit, 12, PALE)
            write(painter, QRectF(left, top+8, each-18, 18), name, 12, PALE)
        painter.end()

    def enterEvent(self, _event):
        self._over = True
        self.update()

    def leaveEvent(self, _event):
        self._over = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


def counted(number, shown):
    """数到一半时该显示的数：'73%'、'56.4' 都行；不是数字的原样返回。"""
    found = re.match(r'\d+(\.\d+)?', number)
    if not found or shown >= 1:
        return number
    return f'{float(found[0])*shown:.{len(found[1] or ".")-1}f}{number[found.end():]}'


class Pools(Painted):
    """卡池列表，点一个就只看那个卡池；选中的底色滑过去。宽的时候竖排在左边，窄的时候排成三列。"""
    picked = Signal(str)
    HEAD, ROW, SPACE = 46, 76, 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary, self.current, self.columns = None, '', 1
        self._hover, self._from = None, None  # 全部卡池的 id 是空的，所以没指着时用 None
        self._glide = QVariantAnimation(self)
        self._glide.setDuration(220)
        self._glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._glide.setStartValue(0.)
        self._glide.setEndValue(1.)
        self._glide.valueChanged.connect(lambda _: self.update())
        self.setMouseTracking(True)

    def fill(self, summary):
        self.summary = summary
        self.play()

    def pick(self, key):
        if key == self.current:
            return
        self._from, self.current = self._place(), key
        self._glide.start()
        self.picked.emit(key)

    def set_columns(self, columns):
        self.columns = columns
        self._glide.stop()
        lines = math.ceil(6/columns)
        self.setFixedHeight(self.HEAD+5*(self.ROW+self.SPACE) if columns == 1 else lines*(self.ROW+self.SPACE)-self.SPACE)

    def cells(self):
        """[(卡池 id，空的是全部, 位置, 统计)]"""
        found = []
        for i, stats in enumerate([None, *self.summary.pools]):
            if self.columns == 1:
                top = i and self.HEAD+self.SPACE+(i-1)*(self.ROW+self.SPACE)
                rect = QRectF(0, top, self.width(), self.ROW if i else self.HEAD)
            else:
                wide = (self.width()-self.SPACE*(self.columns-1))/self.columns
                rect = QRectF(i % self.columns*(wide+self.SPACE), i//self.columns*(self.ROW+self.SPACE), wide, self.ROW)
            found.append((stats.pool.id if stats else '', rect, stats))
        return found

    def _place(self):
        """选中的底色现在在哪。"""
        here = next(rect for key, rect, _ in self.cells() if key == self.current)
        if self._from is None or self._glide.state() != QVariantAnimation.State.Running:
            return here
        part, there = self._glide.currentValue(), self._from
        return QRectF(*(a+(b-a)*part for a, b in zip(there.getRect(), here.getRect())))

    def paintEvent(self, _event):
        if not self.summary:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        place = self._place()
        painter.setBrush(soft('accent', .2 if theme.is_dark() else .1))
        painter.drawRoundedRect(place, 9, 9)
        for key, rect, stats in self.cells():
            if key == self._hover and key != self.current:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(paint('control_hover'))
                painter.drawRoundedRect(rect, 9, 9)
            inner = rect.adjusted(14, 0, -14, 0)
            self._pool(painter, inner, stats) if stats else self._all(painter, inner)
        painter.end()

    def _all(self, painter, rect):
        line = QRectF(rect.x(), rect.center().y()-12, rect.width(), 24)
        if self.columns > 1:  # 这时格子和其他卡池一样高，写成两行
            line.translate(0, -11)
            write(painter, line.translated(0, 22), f'共 {self.summary.total} 抽', 12, 'text_secondary')
        write(painter, line, '全部卡池', weight=BOLD)
        write(painter, line, f'{len(self.summary.golds)} 个五星', 12, 'text_secondary', align=RIGHT)

    def _pool(self, painter, rect, stats):
        at = stats.total if stats.ended else stats.pity
        line = QRectF(rect.x(), rect.y()+10, rect.width(), 22)
        write(painter, line, stats.pool.name, weight=BOLD)
        cap = write(painter, line, f' / {stats.pool.hard}', 12, 'text_tertiary', align=RIGHT)
        write(painter, line.adjusted(0, -1, -cap, -1), counted(str(at), self.shown), 17, weight=BOLD, align=RIGHT)
        color = 'text_disabled' if stats.ended else BARS[tone(at, stats.pool.hard)]
        bar(painter, QRectF(rect.x(), rect.y()+37, rect.width(), 6), at/stats.pool.hard, color, self.shown)
        write(painter, QRectF(rect.x(), rect.y()+49, rect.width(), 18), stats.status, 12, 'text_secondary')

    def _at(self, point):
        return next((key for key, rect, _ in self.cells() if rect.contains(point)), None) if self.summary else None

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and self.summary:
            stats = next((one for _, rect, one in self.cells() if rect.contains(QPointF(event.pos()))), None)
            QToolTip.showText(event.globalPos(), progress(stats) if stats and stats.total else '', self)
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):
        self._point_at(self._at(event.position()))

    def leaveEvent(self, _event):
        self._point_at(None)

    def _point_at(self, key):
        if key != self._hover:
            self._hover = key
            self.setCursor(Qt.CursorShape.ArrowCursor if key is None else Qt.CursorShape.PointingHandCursor)
            self.update()

    def mousePressEvent(self, event):
        key = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and key is not None:
            self.pick(key)


def progress(stats):
    """本池抽了多少，离上次五星多远。"""
    words = [f'本池 {stats.total} 抽', f'距上次五星 {stats.since} 抽']
    return ' · '.join(words+['歪了仍累计 UP 保底']*(stats.since != stats.pity))


class Records(Painted):
    """每个卡池一张卡片，里面是它的五星，从新到旧；也可以不分卡池，全部按时间排。角色画彩色长条，武器只写抽数。"""
    HEAD, SIDE = 50, 18

    def __init__(self, parent=None):
        super().__init__(parent)
        self.summary, self.only, self.cards, self.by_time = None, '', False, False
        self._placed, self._hover, self.detail = (0, [], 0), None, None
        self._anchor = QWidget(self)  # 不显示，只用来告诉详情该弹在哪
        self._anchor.hide()
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMouseTracking(True)

    def fill(self, summary=None, only=None, cards=None, by_time=None):
        self.summary = summary or self.summary
        self.only = self.only if only is None else only
        self.cards = self.cards if cards is None else cards
        self.by_time = self.by_time if by_time is None else by_time
        self._placed, self._hover = (0, [], 0), None
        self.close_detail()
        self.updateGeometry()
        self.play()

    # 排位置 --------------------------------------------------------------
    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(width)[2]

    def sizeHint(self):
        return QSize(420, self.heightForWidth(420))

    def minimumSizeHint(self):
        return QSize(300, 60)

    def _arrange(self, width):
        """(宽, [(卡片, 统计, [(位置, 五星)])], 总高)。几张卡片并排时，下一张接在最短的那列。"""
        if self._placed[0] == width or not self.summary:
            return self._placed
        pools = [stats for stats in self.summary.pools if (stats.pool.id == self.only if self.only else stats.golds)]
        if self.by_time and pools and not self.only:
            pools = [PoolStats(Pool('', '最近出金', 0), 0, self.summary.golds, 0, 0, 0)]
        columns = max(1, min(len(pools), 3, (width+GAP)//(400+GAP)))
        wide, bottoms, found = (width-GAP*(columns-1))/columns, [0.]*columns, []
        head = self.HEAD+22*bool(self.only)  # 只看一个卡池时多写一行保底情况
        for stats in pools:
            column = bottoms.index(min(bottoms))
            left, top = column*(wide+GAP), bottoms[column]
            items, bottom = self._items(stats, QRectF(left+self.SIDE, top+head, wide-2*self.SIDE, 0))
            found.append((QRectF(left, top, wide, bottom-top+12), stats, items))
            bottoms[column] = bottom+12+GAP
        self._placed = width, found, math.ceil(max(bottoms)-GAP+1) if found else 60
        return self._placed

    def _items(self, stats, area):
        """一张卡片里每个五星的位置，和最下面的边。"""
        if not stats.golds:
            return [], area.y()+30*bool(stats.total)
        if self.cards:
            across, tall = int((area.width()+8)//(116+8)), 84
            wide = (area.width()+8)/across
            return ([(QRectF(area.x()+i % across*wide, area.y()+i//across*(tall+8), wide-8, tall), gold)
                     for i, gold in enumerate(stats.golds)], area.y()+math.ceil(len(stats.golds)/across)*(tall+8)-4)
        across = max(1, int((area.width()+28)//(360+28)))
        wide, top, items = (area.width()+28)/across-28, area.y(), []
        for i in range(0, len(stats.golds), across):
            line = stats.golds[i:i+across]
            tall = max(self._tall(gold)+20*(len(gold.cycle) > 1) for gold in line)
            items += [(QRectF(area.x()+k*(wide+28), top, wide, tall), gold) for k, gold in enumerate(line)]
            top += tall+4
        return items, top

    def _tall(self, gold):
        """一行多高：武器没有长条，矮一点；和角色混排时一样高，才对得齐。"""
        return 40 if gold.pool.weapon and (self.only or not self.by_time) else 56

    # 画 ------------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(min(1., self.shown*1.4))
        painter.translate(0, 10*(1-self.shown))
        cards = self._arrange(self.width())[1]
        if not cards:
            self._card(painter, QRectF(self.rect()))
            write(painter, QRectF(self.rect()).adjusted(self.SIDE, 0, 0, 0), '还没有五星记录', color='text_tertiary')
        for card, stats, items in cards:
            if not card.adjusted(0, -12, 0, 12).intersects(QRectF(event.rect())):
                continue
            self._card(painter, card)
            self._head(painter, card, stats)
            for i, (rect, gold) in enumerate(items):
                if rect.adjusted(0, -12, 0, 12).intersects(QRectF(event.rect())):
                    self._gold(painter, rect, gold, min(1., self.shown*(1+.04*min(i, 8))))
        painter.end()

    def _card(self, painter, rect):
        painter.setPen(QPen(paint('border'), 1))
        painter.setBrush(paint('surface'))
        painter.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), 12, 12)

    def _head(self, painter, card, stats):
        line = QRectF(card.x()+self.SIDE, card.y()+12, card.width()-2*self.SIDE, 26)
        used = write(painter, line, stats.pool.name, 15, weight=BOLD)
        words = [f'{stats.total} 抽'] if stats.total and not self.only else []
        if stats.golds:
            words.append(f'五星 {len(stats.golds)} 个')
            if stats.total:
                words.append(f'平均 {short(stats.average)} 抽出金')
        write(painter, line.adjusted(used+10, 1, 0, 1), ' · '.join(words), 12, 'text_secondary')
        if self.only:
            words = stats.status+(f' · {progress(stats)}' if stats.total else '')
            write(painter, line.translated(0, 23), words, 12, 'text_secondary')
        if stats.total and not stats.golds:
            write(painter, line.translated(0, 50), '这个池还没有五星记录', color='text_tertiary')

    def _gold(self, painter, rect, gold, grown):
        if self.cards:
            self._as_card(painter, rect, gold)
            return
        if gold is self._hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(paint('control_hover'))
            painter.drawRoundedRect(rect.adjusted(-8, 0, 8, 0), 10, 10)
        weapon = gold.pool.weapon
        line = QRectF(rect.x(), rect.y(), rect.width(), self._tall(gold))
        stamp(painter, QPointF(line.right()-12, line.center().y()), gold)
        number = line.adjusted(0, 0, -34, 0)
        unit = write(painter, number.translated(0, 1), ' 抽', 12, 'text_secondary', align=RIGHT)
        color = DIGITS['full'] if gold.full else 'text' if weapon else DIGITS[gold.tone]
        write(painter, number.adjusted(0, 0, -unit, 0), str(gold.pulls), 17, color, BOLD, RIGHT)
        text = QRectF(line.x(), line.center().y()-(10 if weapon else 21), number.right()-line.x()-64, 20)
        used = write(painter, text, gold.name, color=FIVE, weight=BOLD)+8
        if gold.up:
            used += up_mark(painter, text.x()+used, text.center().y())+8
        write(painter, text.adjusted(used, 0, 0, 0), day(gold.time), 12, 'text_tertiary')
        if not weapon:
            slot = QRectF(text.x(), line.y()+33, text.width(), 9)
            if gold.full:
                filled_bar(painter, slot, gold, grown)
            else:
                bar(painter, slot, gold.pulls/gold.pool.hard, BARS[gold.tone], grown)
        if len(gold.cycle) > 1:
            self._full(painter, QRectF(text.x(), line.bottom()-2, rect.right()-text.x(), 18), gold)

    def _full(self, painter, rect, gold):
        """超级保底：一个小标签，后面写是哪几个五星凑满的。"""
        chip = QRectF(rect.x(), rect.y(), 56, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(soft(DIGITS['full'], .18 if theme.is_dark() else .1))
        painter.drawRoundedRect(chip, 5, 5)
        write(painter, chip, '超级保底', 11, DIGITS['full'], BOLD, CENTER)
        write(painter, rect.adjusted(64, 0, 0, 0), composed(gold), 12, 'text_secondary')

    def _as_card(self, painter, rect, gold):
        painter.setPen(QPen(paint('border'), 1))
        painter.setBrush(paint('control_hover' if gold is self._hover else 'surface_alt'))
        painter.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), 10, 10)
        line = QRectF(rect.x()+10, rect.y()+9, rect.width()-20, 20)
        write(painter, line, gold.name, color=FIVE, weight=BOLD)
        write(painter, line.translated(0, 19), day(gold.time), 11, 'text_tertiary')
        count = line.translated(0, 45)
        used = write(painter, count, str(gold.pulls), 19, DIGITS['full' if gold.full else gold.tone], BOLD)
        write(painter, count.adjusted(used+4, 2, 0, 2), '抽', 12, 'text_secondary')
        if gold.up:
            up_mark(painter, line.right()-24, count.center().y()+1)
        stamp(painter, QPointF(rect.right()-14, rect.y()+16), gold, 9)

    # 鼠标 ----------------------------------------------------------------
    def _at(self, point):
        return next(((rect, gold) for _, _, items in self._placed[1] for rect, gold in items if rect.contains(point)),
                    (None, None))

    def mouseMoveEvent(self, event):
        self._point_at(self._at(event.position())[1])

    def leaveEvent(self, _event):
        self._point_at(None)

    def _point_at(self, gold):
        if gold is not self._hover:
            self._hover = gold
            self.setCursor(Qt.CursorShape.PointingHandCursor if gold else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event):
        rect, gold = self._at(event.position())
        if gold and event.button() == Qt.MouseButton.LeftButton:
            self.open(rect, gold)

    def open(self, rect, gold):
        """在这个五星旁边弹出详情；它在窗口下半边时往上弹。"""
        self.close_detail()
        self._anchor.setGeometry(rect.toRect())
        self.detail = Detail(self, gold)
        middle = self._anchor.mapTo(self.window(), self._anchor.rect().center()).y()
        self.detail.popup(self._anchor, above=middle > self.window().height()*.55, gap=4)

    def close_detail(self):
        if self.detail:
            self.detail.close_popover()
            self.detail.deleteLater()
            self.detail = None


class Detail(Popover):
    """一个五星的详情：哪个卡池、什么时候、是不是 UP；吃满保底的写上是哪几个五星凑满的。"""

    def __init__(self, parent, gold):
        super().__init__(parent)
        self.setFixedWidth(330)
        words = QVBoxLayout(self)
        words.setContentsMargins(18, 14, 18, 16)
        words.setSpacing(3)
        first = QHBoxLayout()
        first.setSpacing(8)
        name = Label(gold.name, 'subtitle')
        name.setStyleSheet(f'color: {paint(FIVE).name()}')
        first.addWidget(name, 1)
        number = Label(f'{gold.pulls} 抽', 'subtitle')
        tone = 'full' if gold.full else gold.tone
        color = 'text' if gold.pool.weapon and not gold.full else DIGITS[tone]
        number.setStyleSheet(f'color: {paint(color).name()}')
        first.addWidget(number)
        if gold.off or gold.full:
            first.addWidget(Mark(gold))
        words.addLayout(first)
        words.addWidget(Label(gold.pool.name+' · UP'*gold.up, 'secondary'))
        words.addWidget(Label(f'{day(gold.time)} {gold.time[11:16]}', 'secondary'))
        if gold.full:
            words.addSpacing(6)
            full = Label(f'超级保底 · 累计 {gold.pool.hard} 抽', 'strong')
            full.setStyleSheet(f'color: {paint(DIGITS["full"]).name()}')
            words.addWidget(full)
            if len(gold.cycle) > 1:
                words.addWidget(Label(composed(gold), 'secondary', word_wrap=True))
        if gold.off:
            words.addSpacing(6)
            words.addWidget(Label('UP 保底继续累计'))


class Mark(Painted):
    """详情里抽数右边的歪满印章。"""

    def __init__(self, gold):
        super().__init__()
        self.gold = gold
        self.setFixedSize(26, 26)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        stamp(painter, QPointF(13, 13), self.gold)
        painter.end()


def composed(gold):
    """海基 62 抽（歪）+ 红蔷薇 38 抽"""
    text = ' + '.join(f'{name} {pulls} 抽{"（歪）" if off else ""}' for name, pulls, off in gold.cycle)
    return text.replace('） +', '）+')  # 全角括号右边本来就空半格


class Steps(Painted):
    """导入进度：五段对应五个卡池，读完一段满一段；正在读的一段随条数往前走。"""

    def __init__(self, parent=None, color='accent', track=TRACK):
        super().__init__(parent)
        self.color, self.track = color, track
        self.done, self.count = -1, 0  # 读完了几个卡池，-1 是没在导入
        self.setFixedHeight(4)

    def set(self, done, count=0):
        self.done, self.count = done, count
        self.update()

    def paintEvent(self, _event):
        if self.done < 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        wide = (self.width()-4*6)/5
        for i in range(5):
            share = 1. if i < self.done else 1-math.exp(-self.count/150) if i == self.done else 0.
            bar(painter, QRectF(i*(wide+6), 0, wide, 4), share, self.color, track=self.track)
        painter.end()
