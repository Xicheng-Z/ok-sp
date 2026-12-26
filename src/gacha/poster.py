"""「保存图片」：把总览和两个限定池的五星画成一张长图。排法照小程序的分享长图（utils/poster.js）。"""
from PySide6.QtCore import QPointF, QRectF, QStandardPaths, Qt
from PySide6.QtGui import (
    QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QScrollArea

from ok.ui.qt.kit import Button, Label, Switch, show_toast
from ok.ui.qt.kit.dialogs import Dialog
from src.gacha import TITLE
from src.gacha.board import GOLD, PALE, STAR, WHITE, spark
from src.gacha.paint import (
    BARS, BOLD, CENTER, LEFT, RIGHT, bar, day, filled_bar, stamp, up_mark, write)

WIDE, SCALE = 360, 3  # 按 360 宽排，存成三倍大
ROWS = 12  # 一张最多放几个五星，多了分成几张
INK, BLUE, GREY, RULE = QColor('#192c54'), QColor('#304780'), QColor('#556685'), QColor('#e1e6ef')
TRACK, SPENT = QColor(255, 255, 255, 36), QColor('#8f9bb8')
TONES = {tone: QColor(dark) for tone, (_, dark) in BARS.items()}

# 随程序带的精简版 OpenCV 没有二维码编码器。下面是项目主页网址的点阵。
QR = (
    '#######..#..##..####..#######',
    '#.....#.#..#####.#..#.#.....#',
    '#.###.#.######..####..#.###.#',
    '#.###.#..###.###..##..#.###.#',
    '#.###.#.#....##.#.#...#.###.#',
    '#.....#.##.#.##...##..#.....#',
    '#######.#.#.#.#.#.#.#.#######',
    '........##..#.#..##..........',
    '##.#..##..#....##..#..###.##.',
    '####...#..##..##....#.#..#..#',
    '...####.###......#.###..####.',
    '.#####........##...##...#.##.',
    '##.#..#.#...#....#.#.##..#.##',
    '##...#.#.####....#..##.......',
    '..#...#.#.#.#.......#.#######',
    '.#####.#.#..###..##.###..#.#.',
    '##.#.###...#.##.###.#..#...#.',
    '.###.#.#.##.....##..####.#..#',
    '#.##..###....#.......#.##..##',
    '..#.#...#.##.#.#.##.##.##..##',
    '##...##.#.###.####.######.#..',
    '........#.####....###...#.###',
    '#######.##.####.###.#.#.#..#.',
    '#.....#....###......#...#####',
    '#.###.#...##..#####.#####...#',
    '#.###.#.##.#.##....##.######.',
    '#.###.#...##.##....##...###.#',
    '#.....#.##.#....######..#..#.',
    '#######.##..##.#.#..######.#.',
)


def pages(summary):
    """每张放哪些：[[(卡池统计, 从第几个起, 五星)]]。只列两个限定池，歪出来的也在里面。"""
    found = []
    for stats in summary.pools[:2]:
        for start in range(0, len(stats.golds), ROWS):
            part = stats, start, stats.golds[start:start+ROWS]
            if found and sum(len(golds) for *_, golds in found[-1])+len(part[2]) <= ROWS:
                found[-1].append(part)
            else:
                found.append([part])
    return found or [[]]


def draw(summary, page=0, uid='', show_link=True):
    """画第几张，返回 QImage；uid 空着就不写 UID。"""
    parts = pages(summary)
    show_link = show_link and summary.total > 0
    high = 359+(92 if show_link else 45)+sum(46+43*len(golds) for *_, golds in parts[page])
    image = QImage(WIDE*SCALE, high*SCALE, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(SCALE, SCALE)
    _top(painter, summary, uid, high)
    y = 359
    for stats, start, golds in parts[page]:
        y = _group(painter, stats, start, golds, y)
    painter.fillRect(QRectF(21, y+4, 318, .6), QColor(255, 255, 255, 64))
    where = f'  ·  {page+1} / {len(parts)}' if len(parts) > 1 else ''
    if show_link:
        _footer(painter, y, where)
    else:
        _text(painter, '白银之城   ·   破幕记录', 22, y+23, 11, PALE)
        _text(painter, f'本地记录{where}', 337, y+23, 11, PALE, align=RIGHT)
    painter.end()
    return image


def _text(painter, text, x, y, pixels, color=WHITE, bold=False, align=LEFT):
    """x 是左边、中间还是右边看 align，y 是这行字的正中。返回写了多宽。"""
    left = {LEFT: x, CENTER: x-WIDE, RIGHT: x-2*WIDE}[align]
    weight = BOLD if bold else QFont.Weight.Normal
    return write(painter, QRectF(left, y-20, 2*WIDE, 40), text, pixels, color, weight, align)


def _footer(painter, y, where):
    spark(painter, QPointF(28, y+26), 7)
    used = _text(painter, 'ok-sp', 41, y+26, 21, GOLD, True)
    _text(painter, '白银之城自动化助手', 51+used, y+28, 13, PALE)
    _text(painter, '一键日常 · 自动战斗 · 自动旅馆 · 抽卡总结', 22, y+51, 12)
    _text(painter, ('' if where else '开源免费  ')+'github.com/Xicheng-Z/ok-sp'+where, 22, y+71, 11, PALE)

    # 每格 2 个逻辑单位，四边各留 4 格空白。
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(WHITE)
    top = y+18+y%2  # 对齐偶数坐标，缩到一半时每格仍有 3 个完整像素
    painter.drawRoundedRect(QRectF(264, top-8, 74, 74), 6, 6)
    for row, line in enumerate(QR):
        for col, cell in enumerate(line):
            if cell == '#':
                painter.fillRect(272+2*col, top+2*row, 2, 2, INK)


def _top(painter, summary, uid, high):
    everything = QRectF(0, 0, WIDE, high)
    back = QLinearGradient(0, 0, 120, 770)
    for at, color in ((0, '#334d87'), (.42, '#1c315d'), (1, '#111f40')):
        back.setColorAt(at, QColor(color))
    painter.fillRect(everything, back)
    fog = QRadialGradient(269, 73, 146)
    fog.setColorAt(0, QColor(147, 172, 247, 160))
    fog.setColorAt(1, QColor(117, 146, 234, 0))
    painter.fillRect(QRectF(0, 0, WIDE, 225), fog)
    painter.setPen(QPen(QColor(255, 255, 255, 66), .65))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for radius in (73, 86, 92, 110, 138):
        painter.drawEllipse(QPointF(275, 100), radius, radius)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 119))
    for i in range(80):
        painter.drawEllipse(QRectF(i*109 % 360, i*49 % 624, 1.2, 1.2))
    spark(painter, QPointF(28, 28), 9)
    spark(painter, QPointF(275, 100), 34)
    spark(painter, QPointF(196, 74), 5)
    spark(painter, QPointF(330, 58), 4)
    _text(painter, f'ok-sp {TITLE}', 44, 28, 15, bold=True)
    _text(painter, '抽卡总览', 23, 67, 13, PALE)
    _text(painter, summary.title, 22, 105 if uid else 114, 30, GOLD, True)
    if uid:
        _text(painter, f'UID {uid}', 23, 148, 13)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(WHITE)
    painter.drawRoundedRect(QRectF(13, 181, 334, 168), 15, 15)
    painter.fillRect(QRectF(32, 263, 296, 1), RULE)
    for i, (number, unit, name) in enumerate(summary.scores):
        x, y = (70, 180, 290, 99, 261)[i], 210 if i < 3 else 294
        if i in (1, 2, 4):
            painter.fillRect(QRectF({1: 116, 2: 244, 4: 180}[i], y-8, 1, 38), RULE)
        with_unit = unit and number != '—'
        used = _text(painter, number, x-9*bool(with_unit), y, 27 if unit else 24, BLUE if unit else INK, True, CENTER)
        if with_unit:
            _text(painter, unit, x-5+used/2, y+4, 13, BLUE)
        _text(painter, name, x, y+27, 12, GREY, align=CENTER)


def _group(painter, stats, start, golds, y):
    """一个卡池：标题一行，下面每个五星一行。返回画到哪了。"""
    spark(painter, QPointF(26, y+21), 6)
    _text(painter, stats.pool.name, 39, y+21, 15, bold=True)
    count = f'五星 {len(stats.golds)} 个' if len(golds) == len(stats.golds) else f'第 {start+1}–{start+len(golds)} 个'
    _text(painter, f'{count}  ·  {stats.total} 抽', 337, y+21, 12, PALE, align=RIGHT)
    y += 46
    for gold in golds:
        middle = y+19
        used = _text(painter, gold.name, 22, middle-7, 12, STAR, True)
        if gold.up:
            up_mark(painter, 22+used+6, middle-7, STAR)
        _text(painter, day(gold.time), 22, middle+9, 10, PALE)
        tone = TONES['full' if gold.full else gold.tone]
        if not gold.pool.weapon:
            slot = QRectF(128, middle-3, 136, 6)
            if gold.full:
                filled_bar(painter, slot, gold, 1., tone, SPENT, TRACK)
            else:
                bar(painter, slot, gold.pulls/gold.pool.hard, tone, track=TRACK)
        _text(painter, f'{gold.pulls} 抽', 312, middle, 13, WHITE if gold.pool.weapon else tone, True, RIGHT)
        stamp(painter, QPointF(330, middle), gold, 9, QColor('#ffadba' if gold.full else '#ff958d'))
        y += 43
    return y


class Share(Dialog):
    """保存前先看图：可以翻页、选要不要写 UID，存成 PNG 或者复制出去。"""

    def __init__(self, parent, summary, uid):
        super().__init__(parent, '保存图片', ok_text='保存图片', cancel_text='关闭', width=460)
        self.summary, self.uid, self.page, self.count = summary, uid, 0, len(pages(summary))
        self.show_uid = Switch()
        self.show_uid.toggled.connect(self._draw)
        self.show_link = Switch(checked=True)
        self.show_link.toggled.connect(self._draw)
        self.back, self.next, self.where = Button('', 'chevron-left', 'subtle'), Button('', 'chevron-right', 'subtle'), Label()
        self.back.clicked.connect(lambda: self._turn(-1))
        self.next.clicked.connect(lambda: self._turn(1))
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(Label('显示 UID'))
        line.addWidget(self.show_uid)
        line.addWidget(Label('带上 ok-sp 地址'))
        line.addWidget(self.show_link)
        line.addStretch(1)
        for widget in (self.back, self.where, self.next):
            line.addWidget(widget)
            widget.setVisible(self.count > 1)
        self.body.addLayout(line)
        self.view, self.picture = QScrollArea(), Label()
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.view.setWidget(self.picture)
        self.body.addWidget(self.view)
        copy = Button('复制图片', 'image')
        copy.clicked.connect(self._copy)
        self._buttons.insertWidget(0, copy)
        self._draw()

    def _draw(self, *_):
        self.image = draw(self.summary, self.page, self.uid if self.show_uid.isChecked() else '',
                          self.show_link.isChecked())
        ratio = self.devicePixelRatioF()
        shown = QPixmap.fromImage(self.image.scaledToWidth(round(396*ratio), Qt.TransformationMode.SmoothTransformation))
        shown.setDevicePixelRatio(ratio)
        self.picture.setPixmap(shown)
        self.picture.resize(shown.deviceIndependentSize().toSize())
        self.view.setFixedHeight(min(self.picture.height(), max(240, self.window().height()-250)))
        self.where.setText(f'{self.page+1} / {self.count}')
        self.back.setEnabled(self.page > 0)
        self.next.setEnabled(self.page < self.count-1)

    def _turn(self, step):
        self.page += step
        self.view.verticalScrollBar().setValue(0)
        self._draw()

    def _copy(self):
        QGuiApplication.clipboard().setImage(self.image)
        show_toast(self, '图片已复制', tone='success')

    def accept(self):
        """存完不关，多张时可以接着存下一张。"""
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        name = TITLE+(f' {self.page+1}' if self.count > 1 else '')
        path, _ = QFileDialog.getSaveFileName(self, '保存图片', f'{folder}/{name}.png', 'PNG 图片 (*.png)')
        if path:
            good = self.image.save(path, 'PNG')
            show_toast(self, '图片已保存' if good else '没保存成功，换个文件夹再试', tone='success' if good else 'danger')
