"""打轴页的新样子：上面一排方案，中间是这一套的步骤，下面一条能加的动作，改一步在小窗里。

存取、录制和核对仍由 src/axis_page.py 做，这里只管摆放和点击。关掉新界面就原样还回去。"""
from dataclasses import replace
from functools import cache
from math import ceil
from types import SimpleNamespace

from src.look.patching import restore


@cache
def widgets():
    """首次打开打轴时才加载 Qt。经典界面和离线工具都不需要这些控件。"""
    from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap
    from PySide6.QtWidgets import QAbstractButton, QApplication, QBoxLayout, QFrame, QLineEdit, QScrollArea, QVBoxLayout, QWidget

    from ok.ui.qt.kit import Label
    from ok.ui.qt.tasks import tasks_page as base
    from src import axis_cells, axis_share
    from src.axis_overlay import COLORS, avatar
    from src.daily_flow import axis as data, axis_advice, axis_edit as edit
    from src.daily_flow.axis import EMPTY, KINDS, Axis, AxisError, number
    from src.look import glass, plates, shell
    from src.look.controls import (CENTER, LEFT, VEIL, Drawn, Menu, Pill, Roll, Segments, Select, Stepper, Toggle, behind, blend, font,
                                   frosted, gradient, short, soft_shadow, solid, symbol, tone, wide)
    from src.look.board import More, Panel, Tile, picture
    from src.look.motion import CLOSE, LIGHT, OUT, PAGE, POP, SLIDE, WINDOW, Spring, clock, cut, mix

    EDGE, END, SPACE, PEEK = 26, 14, 12, 34     # 左边、右边各留多少，两块之间隔多少，下一张露出多少
    # 其余打法在小窗里换。闪避和格挡看到提示才按，时机不固定，不当成一步来排
    ADD = 'switch', 'skill', 'ultimate', 'finish', 'attack', 'wait'
    WHO = {'只提醒，我自己打': '只提醒我', '程序打': '替我打'}
    SAY = '点一套就换上，点一格就改'
    LAND = .34, .82      # 松手以后落进空位的手感
    SECTION = {'opening': ('启动', '开场只打一遍'), 'loop': ('循环', '打完从头再来')}
    TIME = {'charge': '按多久', 'gauge': '最多打多久', 'hold_skill': '按多久', 'wait': '等多久'}


    def face(p, name, slot, spot):
        """圆头像，没有图就写第一个字。"""
        color, image = QColor(COLORS.get(slot, '#C9D2E0')), avatar(name) if name and name != EMPTY else None
        if image is None:
            solid(p, spot, spot.width() / 2, tone('tile'))
            p.setFont(font(spot.width() * .42, 600))
            p.setPen(tone('text_secondary'))
            p.drawText(spot, CENTER, name[:1] if name and name != EMPTY else '?')
        else:
            p.save()
            p.setClipPath(glass.shape(spot, spot.width() / 2), Qt.IntersectClip)
            p.drawPixmap(spot, image, QRectF(image.rect()))
            p.restore()
        p.setPen(QPen(color, 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(spot)


    # ---- 一排方案 ----

    class Scheme(Tile):
        """一套方案：名字和队伍。正在用的亮着。"""

        def __init__(self, owner, name, team, on):
            self.team = team
            super().__init__(owner, name, name, 'bars', '', on=on)

        def rect(self):
            return QRectF(self.x.x - self.owner.shift.x, self.y.x, self.w, self.high)

        def paint(self, p, d, count=0., scene=None):
            """横着滚，所以位置自己算。"""
            rect = self.rect()
            p.save()
            p.translate(rect.center())
            p.scale(self.press.x, self.press.x)
            p.translate(-rect.center())
            near = (self.spot[0] - self.w / 2, self.spot[1] - self.high / 2, self.light.x) if self.light.x > .01 else None
            glass.plate(p, rect, 'tile', d, lit=cut(self.on.x * 2.5), spread=self.on.x, near=near)
            self.face(p, rect, d)
            p.restore()

        def face(self, p, rect, d, count=0., turn=0., arrow=1.):
            on, low = cut(self.on.x * 1.25), rect.height() < 70
            x, size = rect.left() + 18, 24 if low else 30
            room = rect.width() - 36 - (4 * 28 + 8 + 22 * on if low else 76 * on)
            p.setFont(font(15.5, 600))
            p.setPen(tone('text'))
            p.drawText(QRectF(x, rect.top() + (rect.height() / 2 - 12 if low else 11), room, 24), LEFT, short(self.name, 15.5, 600, room))
            first = rect.right() - 18 - 4 * 28 + 4 if low else x
            for i, name in enumerate(self.team[:4]):
                face(p, name, i + 1, QRectF(first + i * (size + (4 if low else 6)), rect.top() + (rect.height() / 2 - 12 if low else 41), size, size))
            if low and on > .01:
                symbol(p, 'tick', tone('link'), 16, first - 14, rect.center().y(), d, scale=on)
            if on > .01 and not low:
                whole = p.opacity()
                p.setOpacity(whole * on)
                dot = QRectF(rect.right() - 36, rect.top() + 14, 20, 20)
                solid(p, dot, 10, tone('track_on'))
                symbol(p, 'tick', tone('on_go'), 12, dot.center().x(), dot.center().y(), d)
                p.setFont(font(12.5))
                p.setPen(tone('text_secondary'))
                p.drawText(QRectF(rect.right() - 98, rect.top() + 13, 56, 22), Qt.AlignRight | Qt.AlignVCenter, '正在用')
                p.setOpacity(whole)


    class Adder(Scheme):
        """最后一张：加一套。录的时候变成停止。"""

        def __init__(self, owner):
            self.busy = False
            super().__init__(owner, '', (), False)

        def rect(self):
            return QRectF(self.x.x, self.y.x, self.w, self.high)

        def face(self, p, rect, d, count=0., turn=0., arrow=1.):
            side = min(42, rect.height() - 20)
            ring, on = QRectF(rect.left() + 18, rect.center().y() - side / 2, side, side), cut(self.on.x * 1.25)
            solid(p, ring, side / 2, tone('tile'))
            if on > 0:
                whole = p.opacity()
                p.setOpacity(whole * on)
                solid(p, ring, side / 2, gradient(ring))
                p.setOpacity(whole)
            symbol(p, 'stop' if self.busy else 'plus', blend(tone('text'), tone('ink'), on), 16, ring.center().x(), ring.center().y(), d)
            x, room = ring.right() + 14, rect.right() - ring.right() - 26
            p.setFont(font(15.5, 600))
            p.setPen(tone('text'))
            p.drawText(QRectF(x, rect.center().y() - 22, room, 22), LEFT, '停止录制' if self.busy else '加一套')
            p.setFont(font(13))
            p.setPen(tone('text_secondary'))
            words = '打完会自动停，也可以按 F10' if self.busy else '录、粘贴、从工坊挑'
            p.drawText(QRectF(x, rect.center().y() + 2, room, 20), LEFT, short(words, 13, 400, room))


    class Strip(Panel):
        """一排方案，放不下时横着滚，「加一套」一直在最右边。"""
        TOP = 36

        def __init__(self, view):
            super().__init__(None, None, view)
            self.view, self.high, self.limit, self.cards, self.current, self.seen = view, 84, 0, [], '', 0
            self.shift = Spring(0, (.24, 1.), .05, [self.update])
            self.add = Adder(self)
            self.setAccessibleName('方案')

        def focusInEvent(self, event):
            if self.focus not in self.tiles:
                self.focus = next((t for t in self.cards if t.name == self.current), self.tiles[0])
            self.update()

        def focusOutEvent(self, event):
            self.update()

        def keyPressEvent(self, event):
            key = event.key()
            if key in (Qt.Key_Left, Qt.Key_Right):
                i = self.tiles.index(self.focus) if self.focus in self.tiles else 0
                self.focus = self.tiles[int(cut(i + (1 if key == Qt.Key_Right else -1), 0, len(self.tiles) - 1))]
                self.reveal(tile=self.focus)
                self.update()
            elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.focus in self.tiles:
                self.activate(self.focus)
            else:
                super().keyPressEvent(event)

        def activate(self, tile):
            self.focus = tile
            self.view.more(self) if tile is self.add else self.view.page.open(tile.name)

        def fill(self, rows, current):
            """rows 是 (名字, 队伍, 正在用)。名字没变的留着原来那张，亮起和移动才接得上。"""
            old, fresh = {t.name: t for t in self.cards}, []
            for name, team, on in rows:
                tile = old.pop(name, None)
                if tile is None:
                    tile = Scheme(self, name, team, on)
                    fresh.append(tile)
                tile.team = team
                if tile.on.to != float(on):
                    tile.on.aim(float(on), (.50, 1.) if on else (.30, 1.))
            seen = {t.name: t for t in (*self.cards, *fresh)}
            self.cards = [seen[name] for name, _, _ in rows]
            self.tiles = [*self.cards, self.add]
            if current != self.current or self.focus not in self.tiles:
                self.focus = seen.get(current, self.tiles[0])
            self.current = current
            self.place(not self.isVisible(), fresh)
            self.reveal()

        def place(self, still=False, fresh=()):
            room = max(200, self.width() - EDGE - END)
            across = max(2, int((room + SPACE) // (228 + SPACE)))
            each = min(300., (room - SPACE * (across - 1)) / across)
            over = len(self.cards) + 1 > across
            last = EDGE + room - each       # 放不下时「加一套」钉在最右边，前面露出下一张的一条边
            self.seen = last - SPACE - EDGE if over else room
            wide_ = (self.seen - PEEK - SPACE * (across - 1)) / (across - 1) if over else each
            for i, tile in enumerate(self.tiles):
                pinned = over and tile is self.add
                x = last if pinned else EDGE + i * ((wide_ if over else each) + SPACE)
                tile.w, tile.high, tile.slot = each if pinned else wide_, self.high, (x, self.TOP)
                tile.y.jump(self.TOP)
                tile.x.jump(x) if still or tile in fresh else tile.x.aim(x, SLIDE)
            self.limit = max(0., len(self.cards) * (wide_ + SPACE) - SPACE - self.seen) if over else 0.
            if self.shift.to > self.limit:
                self.shift.jump(self.limit) if still else self.shift.aim(self.limit)
            self.update()

        def reveal(self, still=False, tile=None):
            """正在看的那套滚进来。"""
            tile = tile or next((t for t in self.cards if t.name == self.current), None)
            if tile in self.cards and self.limit:
                left = tile.slot[0] - EDGE
                to = cut(cut(self.shift.to, left + tile.w - self.seen + PEEK + SPACE, left), 0, self.limit)
                self.shift.jump(to) if still else self.shift.aim(to)
            self.update()

        def resizeEvent(self, _):
            self.place(True)
            self.reveal(True)

        def wheelEvent(self, event):
            delta = event.pixelDelta().y() or event.angleDelta().y() or event.angleDelta().x()
            if not delta or not self.limit:
                return event.ignore()
            self.shift.aim(cut(self.shift.to - delta * 1.2, 0, self.limit))
            event.accept()

        def hit(self, pos):
            if self.add.rect().contains(pos):
                return self.add
            if self.limit and pos.x() > self.add.rect().left() - SPACE:
                return None
            return super().hit(pos)

        def mousePressEvent(self, event):
            ready = event.button() == Qt.LeftButton and not self.view.menu_open()
            self.down = tile = self.hit(event.position()) if ready else None
            if tile:
                tile.press.aim(.97, OUT)

        def mouseMoveEvent(self, event):
            self.hover(event.position())

        def mouseReleaseEvent(self, event):
            tile, self.down = self.down, None
            if tile:
                tile.press.aim(1, POP)
                if self.hit(event.position()) is tile:
                    self.activate(tile)

        def paintEvent(self, event):
            d = self.devicePixelRatioF()
            with QPainter(self) as p:
                p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                self.faded(p, d)
                if self.hasFocus() and self.focus in self.tiles:
                    p.setPen(QPen(tone('link'), 2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(self.focus.rect().adjusted(2, 2, -2, -2), 22, 22)

        def faded(self, p, d):
            """滚出去的那边淡掉，看得出后面还有。"""
            image = QPixmap(round(self.width() * d), round(self.height() * d))
            image.setDevicePixelRatio(d)
            image.fill(Qt.transparent)
            edge = max(1., self.add.rect().left() - 4) if self.limit else self.width()
            with QPainter(image) as q:
                q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                for tile in self.cards:
                    if tile.rect().right() > 0 and tile.rect().left() < edge:
                        tile.paint(q, d)
                q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                brush = QLinearGradient(0, 0, edge, 0)
                left = cut(self.shift.x / 40)
                brush.setColorAt(0, QColor(0, 0, 0, round(255 * (1 - left))))
                brush.setColorAt(min(.1, 40 / edge), Qt.black)
                more = cut((self.limit - self.shift.x) / 40)
                brush.setColorAt(max(.8, 1 - (PEEK + SPACE) / edge), Qt.black)
                brush.setColorAt(1, QColor(0, 0, 0, round(255 * (1 - more))))
                q.fillRect(QRectF(0, 0, edge, self.height()), brush)
                q.fillRect(QRectF(edge, 0, self.width(), self.height()), Qt.transparent)
                q.setCompositionMode(QPainter.CompositionMode_SourceOver)
                self.add.paint(q, d)
                q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                fade = QLinearGradient(0, 0, 0, self.height())
                for pos, color in ((0, Qt.transparent), (.19, Qt.black), (.81, Qt.black), (1, Qt.transparent)):
                    fade.setColorAt(pos, color)
                q.fillRect(self.rect(), fade)
            p.drawPixmap(0, 0, image)


    # ---- 这一套的名字和队伍 ----

    class Name(Drawn, QAbstractButton):
        """点一下就能改名字。"""

        def __init__(self, view):
            super().__init__(view)
            self.view, self.edit, self.name = view, None, ''
            self.over = Spring(0, LIGHT, .004, [self.update])
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.TabFocus)
            self.setToolTip('点一下改名字')
            self.clicked.connect(self.write)

        def put(self, name):
            self.name = name
            self.setAccessibleName(f'方案名字：{name}，点一下能改')
            self.update()

        def need(self, room):
            return round(min(room, wide(self.name, 20, 600) + 44))

        def enterEvent(self, _):
            self.over.aim(1)

        def leaveEvent(self, _):
            self.over.aim(0)

        def write(self):
            page = self.view.page
            self.edit = line = QLineEdit(self.name, self.view)
            line.setFont(font(20, 600))
            line.setMaxLength(page.title.maxLength())
            line.setStyleSheet(f'QLineEdit {{background: transparent; border: none; border-bottom: 2px solid {tone("track_on").name()};'
                               f' padding: 0; color: {tone("text").name()}; selection-background-color: {tone("track_on").name()}}}')
            line.setGeometry(self.x(), self.y(), max(260, self.width()), self.height())

            def done():
                if self.edit is not line:
                    return
                self.edit, text = None, line.text()
                line.hide()
                line.deleteLater()
                self.show()
                self.view.faces.show()
                if text.strip() and text != self.name:
                    page.title.setText(text)
                    page.rename()

            line.editingFinished.connect(done)
            self.hide()
            self.view.faces.hide()
            line.show()
            line.setFocus()
            line.selectAll()

        def paintEvent(self, _):
            with self.start() as p:
                room = self.width() - 44
                p.setFont(font(20, 600))
                p.setPen(tone('text'))
                p.drawText(QRectF(0, 0, room + 4, self.height()), LEFT, short(self.name, 20, 600, room + 4))
                x = min(room, wide(self.name, 20, 600)) + 20
                symbol(p, 'pen', blend(tone('text_secondary'), tone('text'), self.over.x), 15, x, self.height() / 2, self.devicePixelRatioF())
                self.ring(p, self.rect(), 10)


    class Faces(Drawn, QAbstractButton):
        """四个头像，点一下换人。"""

        def __init__(self, view):
            super().__init__(view)
            self.view, self.team, self.over = view, (), Spring(0, LIGHT, .004, [self.update])
            self.setFixedSize(4 * 42 + 26, 40)
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.TabFocus)
            self.setAccessibleName('换队伍')
            self.setToolTip('点一下换队伍里的人')
            self.clicked.connect(lambda: view.show_pop(TeamPop(view)))

        def enterEvent(self, _):
            self.over.aim(1)

        def leaveEvent(self, _):
            self.over.aim(0)

        def paintEvent(self, _):
            with self.start() as p:
                for i in range(4):
                    face(p, self.team[i] if i < len(self.team) else EMPTY, i + 1, QRectF(1 + i * 42, 3, 34, 34))
                symbol(p, 'down', blend(tone('text_secondary'), tone('text'), self.over.x), 11, 4 * 42 + 10, 20, self.devicePixelRatioF())
                self.ring(p, self.rect(), 20)


    class Head(QWidget):
        """一段的名字，后面跟一句说明。"""

        def __init__(self, title, note):
            super().__init__()
            self.title, self.note = title, note
            self.setFixedHeight(30)

        def paintEvent(self, _):
            with QPainter(self) as p:
                p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
                p.setFont(font(14.5, 600))
                p.setPen(tone('text'))
                p.drawText(QRectF(16, 0, 80, 26), LEFT, self.title)
                if self.width() <= 52:
                    return
                p.setFont(font(13))
                p.setPen(tone('text_secondary'))
                p.drawText(QRectF(16 + wide(self.title, 14.5, 600) + 11, 0, 320, 26), LEFT, self.note)


    # ---- 小窗 ----

    class Body(QWidget):
        """小窗里的内容。左边的字自己画，右边是真的控件。"""

        def __init__(self, pop):
            super().__init__(pop)
            self.pop, self.words = pop, []

        def paintEvent(self, _):
            with QPainter(self) as p:
                p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                self.pop.head(p, self.devicePixelRatioF())
                for text, note, y, on in self.words:
                    p.setOpacity(1 if on else .42)
                    p.setFont(font(14))
                    p.setPen(tone('text'))
                    p.drawText(QRectF(self.pop.SIDE, y, 200, 36), LEFT, text)
                    if note:
                        p.setFont(font(12 if text else 12.5))
                        p.setPen(tone('text_secondary'))
                        x = self.pop.SIDE + (wide(text, 14) + 10 if text else 2)
                        p.drawText(QRectF(x, y, self.pop.WIDE - x - 12, 26 if not text else 36), LEFT, note)


    class Pop(QWidget):
        """从一处长出来的玻璃小窗，其余地方暗下去。点外面或按 Esc 收回去。"""
        WIDE, SIDE, TOP = 372, 22, 20

        def __init__(self, view):
            super().__init__(view.window())
            self.view, self.page, self.host = view, view.page, view.window()
            self.previous = self.host.focusWidget()
            self.on = self.gone = False
            self.image, self.frost, self.box, self.plate = None, None, None, QRectF()
            self.body = Body(self)
            self.body.hide()
            self.grow, self.tall = Spring(0, WINDOW, .002, [self.follow]), Spring(0, PAGE, .5, [self.follow])
            self.setFocusPolicy(Qt.StrongFocus)
            self.hide()

        # 各自要写的
        def spot(self):
            """从哪一块长出来，窗口坐标。"""

        def head(self, p, d):
            """最上面画什么。"""

        def rows(self):
            """要摆的几行：(左边的字, 小注, 控件, 能不能用)。没有左边的字，控件就占满一行。"""
            return []

        def glow(self, p):
            """暗下去以后，长出来的那一处照样亮着。"""

        def lay(self):
            words, y, shown = [], self.TOP, set()
            for text, note, control, on in self.rows():
                shown.add(control)
                if control is None:         # 只有一句说明
                    words.append(('', text, y - 7, True))
                    y += 26
                    continue
                if text:
                    words.append((text, note, y, on))
                    size = control.size() if isinstance(control, (Toggle, Segments)) else control.sizeHint()
                    control.move(self.WIDE - self.SIDE - size.width(), round(y + 18 - size.height() / 2))
                    y += 46
                else:
                    control.setGeometry(self.SIDE, y, self.WIDE - 2 * self.SIDE, 40)
                    y += 52
                control.setEnabled(on)
                control.show()
            for control in self.body.findChildren(QWidget, options=Qt.FindDirectChildrenOnly):
                if control not in shown and not isinstance(control, Menu):
                    control.hide()
            self.body.words = words
            if not self.body.isVisible():
                self.body.resize(self.WIDE, y + 8)
            self.body.update()
            self.tall.aim(y + 8) if self.on else self.tall.jump(y + 8)

        def big(self):
            a, w, h, high = self.spot(), self.host.width(), self.host.height(), self.tall.x
            x = a.right() + 14 if a.right() + 28 + self.WIDE <= w else a.left() - 14 - self.WIDE
            if self.box is None:
                self.box = QPointF(cut(x, 14, w - 14 - self.WIDE), cut(a.center().y() - self.tall.to / 2, 14, max(14, h - 14 - self.tall.to)))
            self.box.setY(cut(self.box.y(), 14, max(14, h - 14 - high)))
            return QRectF(self.box.x(), self.box.y(), self.WIDE, high)

        def open(self):
            self.lay()
            self.frost = behind(self.host, self.big().toAlignedRect())
            self.image = picture(self.body)
            self.setGeometry(self.host.rect())
            self.on = True
            self.follow()
            self.show()
            self.raise_()
            self.setFocus(Qt.PopupFocusReason)
            self.grow.aim(1, WINDOW)
            self.host.installEventFilter(self)

        def close(self):
            if self.on:
                self.on, self.gone = False, True
                self.body.clearFocus()
                self.image = picture(self.body)
                self.body.hide()
                self.host.removeEventFilter(self)
                self.setAttribute(Qt.WA_TransparentForMouseEvents)
                if self.previous and self.previous.isVisible():
                    self.previous.setFocus(Qt.PopupFocusReason)
                self.grow.aim(0, CLOSE)
            return True

        def follow(self):
            x = self.grow.x
            if self.gone and x < .012:
                self.hide()
                self.deleteLater()
                return
            if self.frost is None:      # 还在量大小，没打开
                return
            a, b = self.spot(), self.big()
            self.plate = QRectF(mix(a.x(), b.x(), x), mix(a.y(), b.y(), x), max(8., mix(a.width(), b.width(), x)), max(8., mix(a.height(), b.height(), x)))
            if self.on and x == 1 and not self.grow.v:
                # 高矮变化时跟着玻璃一起长，最下面的先不露到外面
                self.body.setGeometry(round(b.x()), round(b.y()), self.WIDE, round(b.height()))
                self.body.show()
            self.update()

        def eventFilter(self, obj, event):
            if event.type() in (QEvent.Resize, QEvent.WindowDeactivate):
                self.close()
            return False

        def mousePressEvent(self, event):
            if not self.plate.contains(event.position()):
                self.close()

        def keyPressEvent(self, event):
            self.close() if event.key() == Qt.Key_Escape else super().keyPressEvent(event)

        def paintEvent(self, _):
            x, d, night = cut(self.grow.x), self.devicePixelRatioF(), glass.dark()
            with QPainter(self) as p:
                p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                p.fillRect(self.rect(), QColor(0, 0, 0, round(96 * x)) if night else QColor(24, 28, 48, round(58 * x)))
                self.glow(p)
                p.setOpacity(cut(x * 5))        # 快收到底时淡掉，不剩一块空玻璃
                path = glass.shape(self.plate, 25)
                frosted(p, path, self.plate, self.frost)
                veil = QColor(*VEIL[glass.state['set'], night])
                veil.setAlpha(max(veil.alpha(), 150))
                p.setBrush(veil)
                p.drawPath(path)
                glass.plate(p, self.plate, 'window', d)
                if not self.body.isVisible() and self.image:
                    p.setClipPath(path)
                    p.setOpacity(cut((x - .35) * 2))
                    p.drawPixmap(self.plate.topLeft(), self.image)


    class Line(QLineEdit):
        """小窗里写一句话的地方。"""

        def __init__(self, hint, parent):
            super().__init__(parent)
            self.setPlaceholderText(hint)
            self.setFont(font(13.5))
            fill, text = tone('tile'), tone('text')
            self.setStyleSheet(f'QLineEdit {{background: rgba({fill.red()},{fill.green()},{fill.blue()},{fill.alpha()}); border: none;'
                               f' placeholder-text-color: {tone("text_secondary").name()};'
                               f' border-radius: 20px; padding: 0 18px; color: {text.name()}; selection-background-color: {tone("track_on").name()}}}')

        def keyPressEvent(self, event):
            event.ignore() if event.key() == Qt.Key_Escape else super().keyPressEvent(event)


    class StepPop(Pop):
        """改一步：换打法、改时间、写备注、删掉。"""

        def __init__(self, view, key, i):
            super().__init__(view)
            self.key, self.i, body = key, i, self.body
            self.TOP = 98
            step, self.loading = self.steps[i], True
            self.ways = edit.ways(step)
            width = self.WIDE - 2 * self.SIDE
            self.how = Segments([word for _, word in self.ways], 0, 40, width, body) if self.ways else None
            if self.how:
                self.how.picked.connect(lambda k: self.write(edit.turn(self.steps, self.i, self.ways[k][0])))
            self.time = Stepper(1., .01, 90., .05, lambda v: f'{number(v)} 秒' if v else '马上松开', body)
            self.time.changed.connect(lambda v: self.write(edit.retime(self.steps, self.i, float(v))))
            self.carry = Toggle(False, body)
            self.carry.toggled.connect(lambda on: self.write(edit.carry(self.steps, self.i, on)))
            self.count = Segments(['按时间', '按次数'], 0, 36, 136, body)
            self.count.picked.connect(lambda k: self.put(edit.by_count(self.step, bool(k), self.actor())))
            self.taps = Stepper(1, 1, 9000, 1, lambda v: f'{v} 下', body)
            self.taps.changed.connect(lambda v: self.put(replace(self.step, taps=int(v))))
            self.after = Segments(['重新打', '下一步'], 0, 36, 136, body)
            self.after.picked.connect(lambda k: self.put(replace(self.step, counts=k)))
            self.skip, self.link = Toggle(False, body), Toggle(False, body)
            self.skip.toggled.connect(lambda on: self.put(replace(self.step, optional=on)))
            self.link.toggled.connect(lambda on: self.put(replace(self.step, joined=on)))
            self.note = Line('打到这步时，提醒自己一句', body)
            self.note.textEdited.connect(self.write_note)
            self.mark = More(body, '从这里开始循环', None, 14)
            self.mark.clicked.connect(lambda: (self.close(), self.page.mark_loop()))
            self.off = More(body, '删掉这一步', None, 14)
            self.off.clicked.connect(self.drop)
            self.loading = False
            spot = self.page.boards[key].cell(i).center().toPoint()
            view.area.ensureVisible(spot.x(), self.page.boards[key].y() + spot.y(), 0, 44)
            self.sync()

        @property
        def program(self):
            task = self.page.task()
            return bool(task and task.config.get('谁来打') == '程序打')

        @property
        def steps(self):
            return list(getattr(self.page.axis, self.key))

        @property
        def step(self):
            return self.steps[self.i]

        def actor(self):
            axis = self.page.axis
            slot = axis.slot(self.i + (len(axis.opening) if self.key == 'loop' else 0))
            return axis.team[slot - 1] if 0 < slot <= len(axis.team) else ''

        def spot(self):
            board = self.page.boards[self.key]
            return board.cell(self.i).translated(QPointF(board.mapTo(self.host, QPoint())))

        def glow(self, p):
            board, page = self.page.boards[self.key], self.page
            if self.i < len(board.steps):
                axis_cells.draw(p, self.spot(), edit.display(board.steps[self.i]), board.slot(self.i), page.axis.team, selected=True)

        def head(self, p, d):
            board, axis = self.page.boards[self.key], self.page.axis
            if self.i >= len(board.steps):
                return
            step, slot = board.steps[self.i], board.slot(self.i)
            axis_cells.draw(p, QRectF(self.SIDE - 3, 17, 66, 66), edit.display(step), slot, axis.team)
            name = '换人' if step.switches else KINDS[edit.way(step)].name
            if step.kind == 'gauge':
                name = '打到圆盘满'
            elif KINDS[step.kind].key == 'lmb':
                name = '普攻'
            who = self.actor()
            p.setFont(font(17.5, 600))
            p.setPen(tone('text'))
            p.drawText(QRectF(self.SIDE + 76, 26, 240, 26), LEFT, name)
            p.setFont(font(13))
            p.setPen(tone('text_secondary'))
            p.drawText(QRectF(self.SIDE + 76, 52, 240, 20), LEFT, ' · '.join(filter(None, (who, f'{SECTION[self.key][0]}第 {self.i + 1} 步'))))

        def write(self, result):
            """改完交给原来那页存，返回后照新的样子重新摆。"""
            if self.loading:
                return
            steps, self.i = result
            self.page.section = self.key
            self.page._edit(steps, self.i)

        def put(self, step):
            if not self.loading:
                steps = self.steps
                steps[self.i] = step
                self.write((steps, self.i))

        def write_note(self, text):
            try:
                data.check_note(text)
            except AxisError as error:
                self.note.setText(self.step.note)
                return self.view.tell(str(error), 'warning')
            self.put(replace(self.step, note=text))

        def drop(self):
            result = edit.drop(self.steps, self.i)
            self.close()
            self.page.section = self.key
            self.page._edit(*result)

        def sync(self):
            """页面存好以后回到这里：控件照着存下来的显示。"""
            if self.i >= len(self.steps):
                return self.close()
            step, steps, kind = self.step, self.steps, edit.way(self.step)
            self.loading = True
            if self.how:
                at = [k for k, _ in self.ways].index(kind)
                if at != self.how.current:
                    self.how.set_current(at)
            held = edit.pair(steps, self.i)
            if KINDS[kind].longest and not step.staged:
                self.time.low, self.time.top = 0. if held else .01, KINDS['wait' if held else kind].longest
                self.time.set_value(float(edit.seconds(steps, self.i)))
            for toggle, on in ((self.carry, step.kind in edit.CARRY),
                               (self.skip, step.optional), (self.link, step.joined)):
                toggle.show_as(on)
            if step.staged:
                self.taps.set_value(step.taps)
            self.count.set_current(int(step.staged))
            self.after.set_current(step.counts if step.counts <= 1 else -1)
            if self.note.text() != step.note:
                self.note.setText(step.note)
            self.loading = False
            self.lay()

        def rows(self):
            step, steps, board = self.step, self.steps, self.page.boards[self.key]
            kind, info, rows = edit.way(step), KINDS[edit.way(step)], []
            if self.how:
                rows.append(('', '', self.how, True))
            if kind == 'charge':
                rows.append(('经典模式才有用，简化模式按住是自己连招', '', None, True))
            elif kind == 'ambush':
                rows.append(('圆盘满了才换，满之前接着普攻' if self.program else '等左下角的环满了再切', '', None, True))
            if kind == 'attack':
                rows.append(('怎么算打完', '', self.count, True))
                rows.append(('打几下', '', self.taps, True) if step.staged else ('打多久', '', self.time, True))
                threshold = f'第 {step.counts} 下起算数' if step.counts > 1 else ''
                rows.append(('被打断后', threshold, self.after, True))
            elif info.longest:
                held = step.kind in edit.CARRY
                rows.append(('换完再按多久' if held else TIME[kind], '', self.time, True))
            if kind == 'charge':
                can = edit.can_carry(steps, self.i)
                rows.append(('按着换人', '' if can else '后面接着换人才能用', self.carry, can))
            if info.lit:
                rows.append(('没亮就跳过', '', self.skip, True))
            if self.i >= board.first and step.kind != 'release':
                rows.append(('紧跟上一步按', '', self.link, True))
            if not self.program or step.note:       # 替我打时程序不看备注
                rows.append(('', '', self.note, True))
            if not self.page.mark.isHidden() and self.key == 'loop' and self.i > 0:
                rows.append(('', '', self.mark, True))
            return [*rows, ('', '', self.off, True)]


    class TeamPop(Pop):
        """换队伍里的人。名录里没有的新角色可以自己写。"""
        WIDE = 340

        def __init__(self, view):
            from src.daily_flow.char_catalog import CHARACTERS
            super().__init__(view)
            self.TOP, self.names = 62, [c.zh_name for c in CHARACTERS]
            self.picks, self.line, self.which = [], Line('写名字，按回车', self.body), None
            self.line.returnPressed.connect(self.wrote)
            for n in range(4):
                pick = Select([''], 0, self.body)
                pick.picked.connect(lambda i, n=n: self.pick(n, i))
                pick.setAccessibleName(f'{n + 1} 号位')
                self.picks.append(pick)
            self.sync()

        def team(self):
            found = list(self.page.axis.team)
            return found + [EMPTY] * (4 - len(found))

        def options(self, name):
            extra = [name] if name != EMPTY and name not in self.names else []
            return ['空着', *extra, *self.names, '自己写…']

        def spot(self):
            faces = self.view.faces
            return QRectF(QPointF(faces.mapTo(self.host, QPoint())), faces.size())

        def big(self):
            spot = super().big()
            a = self.spot()
            self.box = QPointF(cut(a.left() - 20, 14, self.host.width() - 14 - self.WIDE), min(a.bottom() + 12, self.host.height() - 14 - spot.height()))
            return QRectF(self.box, spot.size())

        def head(self, p, d):
            p.setFont(font(17.5, 600))
            p.setPen(tone('text'))
            p.drawText(QRectF(self.SIDE, 18, 240, 28), LEFT, '队伍')
            p.setFont(font(13))
            p.setPen(tone('text_secondary'))
            p.drawText(QRectF(self.SIDE + 48, 18, 240, 28), LEFT, '按游戏里 1～4 的顺序')
            for i, name in enumerate(self.team()):
                face(p, name, i + 1, QRectF(self.SIDE, self.TOP + i * 46, 36, 36))

        def rows(self):
            rows = [('　　', '', pick, True) for pick in self.picks]
            return rows + ([('', '', self.line, True)] if self.which is not None else [])

        def pick(self, n, i):
            name = self.options(self.team()[n])[i]
            if name == '自己写…':
                self.which = n
                self.lay()
                return self.line.setFocus()
            self.write(n, EMPTY if name == '空着' else name)

        def wrote(self):
            n, self.which = self.which, None
            self.write(n, data.team_name(self.line.text()) or EMPTY)
            self.line.clear()

        def write(self, n, name):
            team = self.team()
            team[n] = name
            while team and team[-1] == EMPTY:
                team.pop()
            self.page.change(team=tuple(team)) if tuple(team) != self.page.axis.team else self.sync()

        def sync(self):
            for pick, name in zip(self.picks, self.team()):
                options = self.options(name)
                pick.set_options(options, options.index(name) if name != EMPTY else 0)
            self.lay()


    class Choices(Menu):
        """「加一套」：每行一个图标、名字和一句话。"""
        ROW, WIDE, PAD, ROUND = 62, 340, 10, 25

        def __init__(self, anchor, rows):
            d = anchor.devicePixelRatioF()

            def drawn(sign, name, say, main):
                def draw(p, spot):
                    box = QRectF(spot.x() - 1, spot.y() - 1, 44, 44)
                    solid(p, box, 15, tone('go_end' if main else 'tile'))
                    symbol(p, sign, tone('on_go' if main else 'text'), 19, box.center().x(), box.center().y(), d)
                    p.setFont(font(15, 600))
                    p.setPen(tone('text'))
                    p.drawText(QRectF(box.right() + 14, box.top(), 260, 22), LEFT, name)
                    p.setFont(font(13))
                    p.setPen(tone('text_secondary'))
                    p.drawText(QRectF(box.right() + 14, box.top() + 22, 270, 20), LEFT, say)
                    p.setFont(font(13.5))
                return draw
            super().__init__(anchor, [('', drawn(sign, name, say, i == 0)) for i, (sign, name, say, _) in enumerate(rows)], -1,
                             lambda i: rows[i][3]())


    # ---- 拿起一格 ----

    class ScrollEdge(plates.Edge):
        # 卡片里面没有外沿的影子，只在还有步骤没滚出来时淡出。
        def paintEvent(self, event):
            if self.left():
                super().paintEvent(event)


    class Drag(QObject):
        """已有的步骤和下面的备选动作同一种手感：点一下是点，按住一动就拿起来跟着手走，别的格子让开，松手落进去。"""

        def __init__(self, view):
            super().__init__(view)
            self.view, self.from_, self.ghost, self.base, self.target = view, None, None, {}, None
            self.places = {**view.page.boards, None: view.palette_}
            self.policies = {place: place.focusPolicy() for place in self.places.values()}
            self.index = 0
            for key, place in self.places.items():
                place.setFocusPolicy(Qt.StrongFocus)
                place.installEventFilter(self)
                if key:
                    self.cover(place)

        @staticmethod
        def cover(board):
            """空出来的那一格只画个浅底，两边的连线也先不画。"""
            draw, link = board.draw, board.link
            board.gap = -1

            def drawn(painter, i, step):
                if i != board.gap:
                    return draw(painter, i, step)
                solid(painter, board.cell(i).adjusted(3, 3, -3, -3), 10, tone('tile'))

            def linked(painter, i, faint):
                if board.gap < 0 or board.gap not in (i, (i or len(board.steps)) - 1):
                    link(painter, i, faint)
            board.draw, board.link = drawn, linked

        def leave(self):
            for key, place in self.places.items():
                place.setFocusPolicy(self.policies[place])
                place.removeEventFilter(self)
                if key:
                    for name in ('draw', 'link', 'gap'):
                        vars(place).pop(name, None)

        def eventFilter(self, obj, event):
            kind = event.type()
            if kind == QEvent.KeyPress and not self.from_ and self.view.page.axis:
                return self.keyboard(obj, event)
            if kind in (QEvent.FocusIn, QEvent.FocusOut):
                obj.update()
            if kind == QEvent.MouseButtonPress and self.view.menu_open():
                return True         # 这一下只是关掉菜单
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                key = next(k for k, place in self.places.items() if place is obj)
                i = -1 if key and obj.between(event.position()) >= 0 else obj.at(event.position())
                self.from_ = (key, i, event.position(), obj.cell(i).center()) if i >= 0 and self.ghost is None else None
                return i >= 0           # 点两格中间、点空白处，仍交给原来的格子
            if not self.from_:
                return False
            key, i, start, center = self.from_
            if kind == QEvent.MouseMove:
                if self.ghost is None and (event.position() - start).manhattanLength() > 6:
                    self.lift(obj, key, i, start - center)
                if self.ghost:
                    self.move(event.globalPosition())
                return True
            if kind == QEvent.MouseButtonRelease:
                self.from_ = None
                if self.ghost:
                    self.drop()
                elif obj.at(event.position()) == i:
                    self.view.page.add(obj.steps[i]) if key is None else self.view.edit_step(key, i)
                return True
            return False

        def keyboard(self, obj, event):
            page, key = self.view.page, event.key()
            section = next(k for k, place in self.places.items() if place is obj)
            n = obj.columns() if section else len(obj.steps)
            step = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -n, Qt.Key_Down: n}.get(key)
            if not step and key not in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                return False
            if section is None:
                if step:
                    self.index = int(cut(self.index + step, 0, len(obj.steps) - 1))
                    obj.update()
                else:
                    page.add(obj.steps[self.index])
            elif not obj.steps:
                page.pick(section)
            else:
                i = obj.selected
                if not step:
                    self.view.edit_step(section, max(0, i))
                elif i >= 0 and event.modifiers() & Qt.AltModifier:
                    page.shift(step)
                else:
                    obj.selected = int(cut(i + step, 0, len(obj.steps) - 1)) if i >= 0 else 0
                    page.pick(section)
                cell = obj.cell(max(0, obj.selected)).center().toPoint()
                at = obj.mapTo(self.view.area.widget(), cell)
                self.view.area.ensureVisible(at.x(), at.y(), 0, 40)
            return True

        def lift(self, place, key, i, hold):
            page = self.view.page
            self.base = {k: list(getattr(page.axis, k)) for k in page.boards}
            self.step, self.home = place.steps[i], (key, i) if key else None
            if key:
                del self.base[key][i]
            self.ghost = Ghost(self.view, self.step, place.slot(i), page.axis.team, place.mapTo(self.view.window(), place.cell(i).center().toPoint()), hold)
            self.target = ()
            for spot in self.places.values():
                spot.hover = -1
                spot.update()

        def move(self, pos):
            view, host = self.view, self.view.window()
            at = host.mapFromGlobal(pos.toPoint())
            self.ghost.follow(QPointF(at))
            view.nudge(at)
            target = None
            for key, board in view.page.boards.items():
                here, area = board.mapFrom(host, at), view.area.viewport()
                if board.rect().adjusted(-10, -6, 10, 6).contains(here) and area.rect().contains(area.mapFrom(host, at)):
                    across, size = board.columns(), axis_cells.TILE + axis_cells.GAP
                    row, col = max(0, here.y()) // size, int(cut((here.x() - board.edge) // size, 0, across - 1))
                    target = key, min(row * across + col, len(self.base[key]))
            if target != self.target:
                self.target = target
                self.show(target)

        def show(self, target):
            """别的格子让开。放不下去的地方就全部回到原位。"""
            for key, board in self.view.page.boards.items():
                steps, at = list(self.base[key]), None
                if (target or self.home) and (target or self.home)[0] == key:
                    at = (target or self.home)[1]
                    steps.insert(at, self.step)
                board.steps, board.gap, board.selected = tuple(steps), -1 if at is None else at, -1
                board.updateGeometry()
            for glide in self.view.glides:
                glide.follow()
                glide.board.update()

        def drop(self):
            page, ghost, target = self.view.page, self.ghost, self.target or self.home
            boards = page.boards
            if not self.target:
                self.show(None)
            if target:
                key, at = target
                board = boards[key]
                QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                spot = QPointF(board.mapTo(self.view.window(), axis_cells.cell(at, board.columns(), board.edge).center().toPoint()))
            else:
                spot = None

            def landed():
                for place in boards.values():
                    place.gap = -1
                    place.update()
                self.ghost = None
            if self.target and self.target != self.home:
                key, at = self.target
                fields = {k: tuple(b.steps) for k, b in boards.items() if tuple(b.steps) != tuple(getattr(page.axis, k))}
                page.section = key
                for name, place in boards.items():
                    place.selected = at if name == key else -1
                page.change(**fields)       # 只在松手时存一次
            ghost.land(spot, landed)


    class Ghost(QWidget):
        """拿在手里的那一格。松手后自己落到空位上。"""

        def __init__(self, view, step, slot, team, home, hold):
            super().__init__(view.window())
            self.step, self.slot, self.team, self.hold, self.done, self.kept = step, slot, team, hold, None, False
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.x_, self.y_ = Spring(home.x(), LAND, .05, [self.shift]), Spring(home.y(), LAND, .05, [self.shift])
            self.up = Spring(0, POP, .002, [self.shift])
            self.x_.jump(home.x())
            self.y_.jump(home.y())
            self.setFixedSize(150, 150)
            self.shift()
            self.show()
            self.raise_()
            self.up.aim(1)

        def shift(self):
            self.move(round(self.x_.x) - 75, round(self.y_.x) - 75)
            self.update()
            if self.done and not any(s in clock.moving for s in (self.x_, self.y_, self.up)):
                done, self.done = self.done, None
                clock.after(0, lambda: (done(), self.hide(), self.deleteLater()))

        def follow(self, pos):
            """格子跟着手：抓住哪一点，那一点就一直在手底下。"""
            self.x_.jump(pos.x() - self.hold.x())
            self.y_.jump(pos.y() - self.hold.y())

        def land(self, spot, done):
            self.done = done
            if spot is None:
                self.up.aim(-1, OUT)        # 没地方放：缩小消失
            else:
                self.kept = True            # 落进去就是选中的那一格，边框一直亮着
                self.x_.aim(spot.x())
                self.y_.aim(spot.y())
                self.up.aim(0, LAND)
            self.shift()

        def paintEvent(self, _):
            up = self.up.x
            with QPainter(self) as p:
                p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                p.setOpacity(cut(1 + up * 1.2) if up < 0 else 1)
                side = 74 * (1 + (.09 if up > 0 else .4) * up)
                box = QRectF(75 - side / 2, 75 - side / 2, side, side)
                if up > .02:
                    soft_shadow(p, box.adjusted(3, 3, -3, -3), 11, round(8 * up), round(18 * up), .34 * cut(up))
                axis_cells.draw(p, box, edit.display(self.step), self.slot, self.team, selected=self.kept or up > .3)


    # ---- 整页 ----

    class View(QWidget):
        def __init__(self, page, win, glides=()):
            super().__init__(page)
            self.page, self.win, self.pop, self.teams, self.glides = page, win, None, {}, glides
            self.say, self.tint = Roll(self.speak, SAY, shift=9, eps=.004), 'text_secondary'
            self.box, self.bar, self.high = QRectF(), QRectF(), 84
            self.editor_card, self.action_card = QWidget(self), QWidget(self)
            for card in (self.editor_card, self.action_card):
                plates.box(card)
                card.setAttribute(Qt.WA_TransparentForMouseEvents)
            task = page.task()
            self.who = Segments(list(WHO.values()), 0, 40, 192, self)
            self.who.setAccessibleName('谁来打')
            self.who.picked.connect(lambda i: self.set_who(list(WHO)[i]))
            self.dots, self.power = Pill('round', '', 'dots', self), Toggle(bool(task and task.enabled), self, 1.25)
            self.dots.setAccessibleName('更多')
            self.dots.clicked.connect(self.menu)
            self.power.setAccessibleName('打开打轴')
            self.power.toggled.connect(self.switch)
            self.heading = QWidget(self)
            title = QVBoxLayout(self.heading)
            title.setContentsMargins(EDGE, 10, 0, 0)
            title.addWidget(Label('打轴', 'display'))
            shell.headline(self.heading)
            self.heading.setGeometry(0, 0, 200, 54)
            self.strip = Strip(self)
            self.strip.lower()
            self.name, self.faces = Name(self), Faces(self)
            self.use, self.share = Pill('soft', '用这套', 'tick', self), Pill('soft', '分享到工坊', 'box', self)
            self.use.clicked.connect(lambda: page.open(page.axis.name))
            self.share.clicked.connect(lambda: axis_share.share(page, page.axis))
            self.sub = QWidget(self)        # 上面那句太长时，停在上面看全文
            self.first = Pill('go', '放一套示例', 'plus', self)
            self.first.clicked.connect(lambda: page.create(data.parse(axis_advice.SAMPLE)))
            self.build()
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.sync()

        def build(self):
            """步骤的格子和备选动作沿用原来那两样控件，只换地方放。"""
            page = self.page
            self.area = QScrollArea(self)
            self.area.setWidgetResizable(True)
            self.area.setFrameShape(QFrame.NoFrame)
            self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            inner = QWidget()
            inner.setObjectName('scrollContents')
            self.area.setWidget(inner)
            layout = QVBoxLayout(inner)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            self.homes, self.rows = [], []
            for key, board in page.boards.items():
                self.homes.append((board, board.parentWidget().layout()))
                row = QBoxLayout(QBoxLayout.TopToBottom)
                row.setSpacing(0)
                head = Head(*SECTION[key])
                head.setToolTip(head.note)
                row.addWidget(head)
                row.addWidget(board, 1)
                layout.addLayout(row)
                self.rows.append((row, head))
            layout.addStretch(1)
            palette = self.palette_ = page.palette_tiles
            self.homes.append((palette, palette.parentWidget().layout()))
            palette.setParent(self)
            fill = palette.fill

            def less(team):
                fill(team)
                palette.steps = tuple(s for s in palette.steps if s.kind in ADD)
                palette.update()
            palette.fill, palette.cell = less, self.cell
            less(palette.team)
            self.drag = Drag(self)
            paint = palette.paintEvent

            def focused(event):
                paint(event)
                if palette.hasFocus():
                    with QPainter(palette) as p:
                        p.setRenderHint(QPainter.Antialiasing)
                        p.setPen(QPen(tone('link'), 2))
                        p.drawRoundedRect(palette.cell(self.drag.index).adjusted(1, 1, -1, -1), 11, 11)
            palette.paintEvent = focused
            self.edges = [ScrollEdge(self.area, side) for side in ('top', 'bottom')]

        def cell(self, i):
            side = min(74., (self.palette_.width() - 8 * 6) / 9)
            gap = min(18., (self.palette_.width() - 9 * side) / 8)
            return QRectF(i * (side + gap), 0, side, side)

        # ---- 摆放 ----
        def resizeEvent(self, _):
            self.arrange()

        def arrange(self):
            h, right = self.height(), min(self.width() - END, EDGE + 1100)
            room = right - EDGE
            self.high = 84 if h >= 600 else 56
            self.power.move(right - self.power.width(), 17)
            self.dots.move(self.power.x() - 16 - 44, 10)
            self.who.move(self.dots.x() - 14 - self.who.width(), 12)
            self.sub.setGeometry(EDGE, 52, round(room), 26)
            self.strip.high = self.high
            self.strip.setGeometry(0, 92 - Strip.TOP, right + END, self.high + 2 * Strip.TOP)
            label = 116 if room > 900 else 0
            side = min(74., (room - 44 - label - 48) / 9)
            self.bar = QRectF(EDGE, h - side - 40, room, side + 26)
            self.palette_.setGeometry(round(EDGE + 22 + label), round(self.bar.top() + 13), round(room - 44 - label), ceil(side))
            top = 92 + self.high + SPACE
            found = self.page.axis is not None
            self.palette_.setVisible(found)
            self.box = QRectF(EDGE, top, room, max(90, (self.bar.top() - SPACE if found else h - 14) - top))
            self.editor_card.setGeometry(self.box.toRect())
            self.action_card.setGeometry(self.bar.toRect())
            self.action_card.setVisible(found)
            x, y = self.box.left() + 22, round(self.box.top() + 13)
            tail = self.box.right() - 20
            for button in (self.share, self.use):
                if not button.isHidden():
                    tail -= button.sizeHint().width()
                    button.move(round(tail), y + 6)
                    tail -= 10
            self.name.setGeometry(round(x), y, self.name.need(max(80, tail - x - self.faces.width() - 16)), 40)
            self.faces.move(self.name.geometry().right() + 14, y)
            compact = self.box.height() < 300
            for row, head in self.rows:
                row.setDirection(QBoxLayout.LeftToRight if compact else QBoxLayout.TopToBottom)
                head.setFixedWidth(52 if compact else round(room - 12))
            inset = 42 if compact else 50
            self.area.setGeometry(round(x - 16), y + inset, round(room - 12), max(20, int(self.box.bottom() - y - inset - 4)))
            self.first.move(round(self.box.center().x() - self.first.sizeHint().width() / 2), round(self.box.center().y() + 18))
            self.first.setVisible(not found and not self.page.options())
            self.update()

        # ---- 跟着页面走 ----
        def team_of(self, name):
            page = self.page
            if page.draft and page.draft.name == name:
                return page.draft.team
            file = page.store._file(name)
            try:
                stamp = file.stat().st_mtime_ns
                if self.teams.get(name, (0,))[0] != stamp:
                    self.teams[name] = stamp, page.store.load(name, draft=True).team
                return self.teams[name][1]
            except (AxisError, OSError, UnicodeError):
                return ()

        def sync(self):
            page, found = self.page, self.page.axis
            self.strip.fill([(name, self.team_of(name), name == page.active) for name in page.options()], found.name if found else '')
            for widget in (self.name, self.faces, self.share, self.area):
                widget.setVisible(found is not None and not (widget in (self.name, self.faces) and self.name.edit))
            self.use.setVisible(found is not None and found.name != page.active and page.use_button.isEnabled())
            if found:
                self.name.put(found.name)
                self.faces.team = found.team
                self.faces.update()
                self.share.setEnabled(page.share_button.isEnabled())
            self.arrange()
            self.tick()
            if self.pop and self.pop.on:
                self.pop.sync() if found else self.pop.close()

        def told(self, words, color):
            """原来写在页面里的那句。能用就不多说，不能用才说哪里不对。"""
            self.warn = (words, color) if color in ('warning', 'danger') else None

        warn = shown = None

        def tick(self):
            page, task = self.page, self.page.task()
            if task:
                self.power.show_as(bool(task.enabled))
                at = list(WHO).index(task.config.get('谁来打')) if task.config.get('谁来打') in WHO else -1
                if at != self.who.current:
                    self.who.set_current(at)
            busy, add = page.recorder is not None, self.strip.add
            if add.busy != busy:
                add.busy = busy
                add.on.aim(float(busy))
                self.strip.update()
            found, text, tint = page.axis, SAY, 'text_secondary'
            if busy:
                text, tint = page.record_note.text() or '正在录，自己打就行', 'warning'
            elif self.warn:
                text, tint = self.warn[0], 'warning'
            elif found is None and not page.options():
                text = '还没有方案。先放一套示例来改，或者点「加一套」'
            elif found and found.name != page.active:
                text = '正在看，还没换上。点「用这套」才换'
            elif not page.advice.isHidden():
                text = page.advice.text()
            self.tint = tint
            if self.say.put(text.replace('\n', ' '), 1, self.isVisible()):
                self.sub.setToolTip(text if text != SAY else '')
            self.update(0, 50, self.width(), 30)
            wait = 200 if busy else 600
            if self.isVisible() and self.timer.interval() != wait:
                self.timer.start(wait)

        def speak(self):
            self.update(0, 50, self.width(), 30)

        def tell(self, words, tone_='success', title=None, long=5000):
            from ok.ui.qt.kit import show_toast
            show_toast(self.page, words, title=title, tone=tone_, duration=long)

        def showEvent(self, event):
            super().showEvent(event)
            self.timer.start(600)
            self.tick()

        def hideEvent(self, event):
            self.timer.stop()
            if self.pop:
                self.pop.close()
            super().hideEvent(event)

        # ---- 点了以后 ----
        def set_who(self, value):
            if (task := self.page.task()) and task.config.get('谁来打') != value:
                task.config['谁来打'] = value

        def switch(self, on):
            task = self.page.task()
            if task and bool(task.enabled) != on:
                base.set_trigger_enabled(task, on)

        def show_pop(self, pop):
            if self.pop and self.pop.on:
                self.pop.close()
            self.pop = pop
            pop.destroyed.connect(lambda: setattr(self, 'pop', None) if self.pop is pop else None)
            pop.open()

        def menu_open(self):
            return any(menu.isVisible() for menu in self.window().findChildren(Menu, options=Qt.FindDirectChildrenOnly))

        def edit_step(self, key, i):
            page = self.page
            page.boards[key].selected = i
            page.pick(key)
            self.show_pop(StepPop(self, key, i))

        def nudge(self, at):
            """拿着一格走到上下边缘时，里面跟着滚。"""
            area, bar = self.area.viewport(), self.area.verticalScrollBar()
            y = area.mapFrom(self.window(), at).y()
            if bar.maximum() and -60 < y < area.height() + 60:
                bar.setValue(bar.value() - 9 if y < 26 else bar.value() + 9 if y > area.height() - 26 else bar.value())

        def record(self):
            page = self.page
            page.record()
            if page.recorder is None and page.record_note.text():
                self.tell(page.record_note.text(), 'warning')
            self.tick()

        def more(self, anchor):
            """「加一套」。录的时候点它就是停。"""
            page = self.page
            if page.recorder:
                return self.record()
            found = page.axis
            rows = [('clock', '录一遍', '自己打一场，打完自动排好', self.record),
                    ('box', '从工坊挑', '别人分享的，点一下就加进来', lambda: self.win.dock.pick('工坊')),
                    ('log', '粘贴别人发的', '先复制那段文字，再点这里', page.bring_in)]
            if found and any(name != EMPTY for name in found.team):
                rows.append(('bolt', '照常见打法搭个底', '按这队四个人先排好，自己再改', self.suggest))
            if found:
                rows.append(('cards', '复制现在这套', '留着原来的，改新的', lambda: page.create(page.axis)))
            rows.append(('plus', '从空白开始', '自己一格一格加', lambda: page.create(Axis())))
            spot = QWidget(self)        # 菜单从这张卡片下面长出来
            spot.setGeometry(self.strip.add.rect().translated(QPointF(self.strip.pos())).toRect())
            spot.setAttribute(Qt.WA_TransparentForMouseEvents)
            spot.show()
            menu = Choices(spot, rows)
            menu.destroyed.connect(spot.deleteLater)
            self.strip.add.on.aim(1)
            menu.grow.heard.append(lambda: menu.opened or self.strip.add.on.to and self.strip.add.on.aim(0))
            menu.popup()

        def suggest(self):
            team = self.page.axis.team
            self.page.create(replace(Axis(), name=f'{next(n for n in team if n != EMPTY)}队（参考）', team=team, loop=axis_advice.suggest(team)))
            self.tell('排好了。这是按各角色常见打法排的起点，可以照自己的习惯改。')

        def menu(self):
            page = self.page
            rows = [('怎么用', self.explain), ('更多设置', self.settings)]
            if page.draft:
                rows.append(('重新整理这次录的', page.result))
            if page.axis:
                rows += [('复制成文字', page.send_out), ('删掉这套', page.remove)]
            self.list = Menu(self.dots, [name for name, _ in rows], -1, lambda i: rows[i][1]())
            self.list.popup()

        def explain(self):
            from ok.ui.qt.kit import Dialog
            text = ('点一套就换上，下一场战斗开始用。\n点一格改这一步，按住拖动换位置。点两格中间把它们连起来，后一步就紧跟着按。\n'
                    '「只提醒我」不会替你按键，屏幕上方显示现在该按什么。「替我打」只接手有倒计时的战斗，你一动手它就让开。\n'
                    '右上角的问号表示没亮就跳过，黄点是写给自己的提醒，打到那步时显示在屏幕上方。处决等红圈，奇袭技等满环。\n'
                    '闪避和格挡不用排进去。简化模式里「替我打」看到提示会自己应对，经典模式先自己留意。「只提醒我」时你按了也不算错。\n'
                    '简化模式按住左键会自己连招；经典模式松手出重击，化解和轴外的闪避要自己按。')
            dialog = Dialog(self.page, '打轴怎么用', text, ok_text='知道了', cancel_text='', width=560, scroll_message=True)
            dialog.exec()
            dialog.deleteLater()

        def settings(self):
            desk, task = self.win.dock.desk(), self.page.task()
            if desk and task:
                self.win.dock.pick('辅助')
                desk.page.select_task(task)

        def paintEvent(self, _):
            with QPainter(self) as p:
                p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                self.say.draw(p, QRectF(EDGE + 1, 55, self.box.width(), 20), LEFT, tone(self.tint), face=font(13), elide=True)
                if not self.palette_.isHidden() and self.palette_.x() > EDGE + 60:
                    y = self.bar.center().y()
                    p.setFont(font(14.5, 600))
                    p.setPen(tone('text'))
                    p.drawText(QRectF(EDGE + 22, y - 24, 100, 24), LEFT, '点一下加上')
                    p.setFont(font(13))
                    p.setPen(tone('text_secondary'))
                    p.drawText(QRectF(EDGE + 22, y, 110, 20), LEFT, '也能拖进去')
                if self.page.axis is None and not self.page.options():
                    p.setFont(font(17.5, 600))
                    p.setPen(tone('text'))
                    p.drawText(QRectF(self.box.x(), self.box.center().y() - 40, self.box.width(), 28), CENTER, '还没有方案')


    return SimpleNamespace(View=View, Choices=Choices)


def __getattr__(name):
    if name in ('View', 'Choices'):
        return getattr(widgets(), name)
    raise AttributeError(name)


def dress(page, win, glides=()):
    """沿用原页的编辑、存盘和录制。"""
    view = widgets().View(page, win, glides)
    page.scroll.hide()
    page.layout().addWidget(view)
    refresh, say, result = page.refresh, page._say, page.result

    def refreshed(*args, **kwargs):
        refresh(*args, **kwargs)
        name = page.axis.name if page.axis else None
        for glide in glides:
            if name != view.shown:      # 换了一套，不从上一套滑过去
                glide.steps, glide.spots = (), []
            glide.follow()
        view.shown = name
        view.sync()

    def told(words, color):
        say(words, color)
        view.told(words, color)

    def finished(*args):
        result(*args)
        view.tell(page.record_note.text(), 'success' if page.axis else 'warning', '录好了' if page.axis else None, 9000)

    page.refresh, page._say, page.result = refreshed, told, finished
    page.refresh(page.status.text() if page.axis is None else '')

    def undo():
        for name in ('refresh', '_say', 'result'):
            vars(page).pop(name, None)
        palette = view.palette_
        view.drag.leave()
        for name in ('fill', 'cell', 'paintEvent'):
            vars(palette).pop(name, None)
        for widget, home in view.homes:
            home.insertWidget(1, widget) if widget is palette else home.addWidget(widget)
        page.layout().removeWidget(view)
        view.hide()
        view.deleteLater()
        page.scroll.show()
        page.refresh()

    restore(page, undo)
