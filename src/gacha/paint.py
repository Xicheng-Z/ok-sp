"""抽卡总结的画法：颜色、文字、保底条、头像和歪满印章。页面和保存的图片都用这一套。"""
import math
import time
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from ok.ui.qt.kit.theme import theme

# 颜色照小程序的设计手册，前一个用在浅色主题，后一个用在深色主题
BARS = {'low': ('#189960', '#4ce69a'), 'mid': ('#c68018', '#ffbd53'), 'high': ('#cf534c', '#ff8078'),
        'full': ('#9e1f2a', '#e04b55')}
DIGITS = {'low': ('#087448', '#4ce69a'), 'mid': ('#995900', '#ffbd53'), 'high': ('#b43e37', '#ff8078'),
          'full': ('#8a1822', '#ff7a83')}
STAMPS = {'歪': ('#c74c46', '#ff958d'), '满': ('#942b3e', '#ffadba')}
TRACK = ('#121e3264', '#1affffff')  # 半透明，压在选中和悬停的底色上也看得见
SPENT = ('#a4abba', '#6c7182')  # 超级保底里，前面歪掉的那些抽数
UP = ('#9a6a12', '#f4d49c')
TILE = ('#eceef4', '#2a2a35')
ART = Path(__file__).resolve().parents[2]/'assets'/'chars'
# 出了新的五星，把图放进 ART 后在这里加一行；没有图的用名字的第一个字
PICTURES = {
    '灰姑娘': 'avatars/cinderella', '厄什栗': 'avatars/cinderella', '红蔷薇': 'avatars/red-rose', '雷可司': 'avatars/rex',
    '库拉蒂': 'avatars/gratia', '汀思黎': 'avatars/tinsley', '摩戈': 'avatars/morgane', '馨西亚二世': 'avatars/cynthia-ii',
    '雾宁': 'avatars/detective-muninn', '海基': 'gacha/munin', '石中流火之谜': 'gacha/m-burning-stone',
    '血洗礼之谜': 'gacha/m-bloodbath', '隐秘齿轮之谜': 'gacha/m-unrecognised-gear', '秩序与罚之谜': 'gacha/m-ordinance',
    '爱与死之谜': 'gacha/m-love-and-death', '骑士精神之谜': 'gacha/m-chivalry', '午间梦之谜': 'gacha/m-daydream'}
HUGIN = 'gacha/hero-hugin'  # 大卡和图片上的雾宁立绘
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter
BOLD = QFont.Weight.DemiBold
_pixmaps = {}


def paint(name):
    """主题里的颜色名、一对浅深颜色或 QColor，都换成现在该用的颜色。"""
    if isinstance(name, tuple):
        return QColor(name[theme.is_dark()])
    return theme.color(name) if isinstance(name, str) else name


def soft(name, alpha):
    color = QColor(paint(name))
    color.setAlphaF(alpha)
    return color


def day(text):
    """2026-12-18 10:00:00 → 12 月 18 日；不是今年的写上年份。"""
    year, month, number = text[:10].split('-')
    text = f'{int(month)} 月 {int(number)} 日'
    return text if year == time.strftime('%Y') else f'{year} 年 {text}'


def write(painter, rect, text, pixels=13, color='text', weight=QFont.Weight.Normal, align=LEFT):
    """写一行字，放不下就省略结尾；返回写了多宽。"""
    font = QFont(painter.font())
    font.setPixelSize(pixels)
    font.setWeight(weight)
    painter.setFont(font)
    painter.setPen(paint(color))
    text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, math.ceil(rect.width())+1)
    painter.drawText(rect, int(align | Qt.TextFlag.TextSingleLine), text)
    return painter.fontMetrics().horizontalAdvance(text)


def bar(painter, rect, share, color, grown=1., track=TRACK):
    """圆头的进度条：底槽加一段颜色。"""
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(paint(track))
    painter.drawRoundedRect(rect, rect.height()/2, rect.height()/2)
    if share > 0:
        length = max(rect.height(), rect.width()*min(1., share)*grown)
        painter.setBrush(paint(color))
        painter.drawRoundedRect(QRectF(rect.x(), rect.y(), length, rect.height()), rect.height()/2, rect.height()/2)


def filled_bar(painter, rect, gold, grown=1., color=BARS['full'], spent=SPENT, track=TRACK):
    """超级保底的条：前面歪掉的抽数是灰的，这一次接着画深红，合起来正好满格。"""
    shape = QPainterPath()
    shape.addRoundedRect(rect, rect.height()/2, rect.height()/2)
    painter.save()
    painter.setClipPath(shape, Qt.ClipOperation.IntersectClip)
    painter.fillRect(rect, paint(track))
    left = rect.x()
    for i, (_, pulls, _) in enumerate(gold.cycle, 1):
        last = i == len(gold.cycle)
        wide = rect.width()*pulls/gold.pool.hard*grown
        painter.fillRect(QRectF(left, rect.y(), wide-(0 if last else 2), rect.height()), paint(color if last else spent))
        left += wide
    painter.restore()


def pixmap(file, pixels):
    """按屏幕实际像素缩好再存着，画的时候不再缩放。"""
    if (file, pixels) not in _pixmaps:
        _pixmaps[file, pixels] = QPixmap(str(ART/f'{file}.png')).scaled(
            pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return _pixmaps[file, pixels]


def draw_pixmap(painter, rect, file):
    ratio = painter.device().devicePixelRatioF()*painter.transform().m11()
    image = pixmap(file, round(rect.width()*ratio))
    painter.drawPixmap(rect, image, QRectF(image.rect()))


def picture(painter, rect, name, weapon=False, tile=TILE):
    """角色是圆头像，武器的图自带银框；没有图的写名字的第一个字。"""
    shape = QPainterPath()
    if weapon:
        shape.addRoundedRect(rect, rect.width()/6, rect.width()/6)
    else:
        shape.addEllipse(rect)
    if name not in PICTURES:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(paint(tile))
        painter.drawPath(shape)
        write(painter, rect, name[:1], round(rect.width()*.4), 'text_secondary', BOLD, CENTER)
        return
    painter.save()
    if not weapon:
        painter.setClipPath(shape, Qt.ClipOperation.IntersectClip)
    draw_pixmap(painter, rect, PICTURES[name])
    painter.restore()


def stamp(painter, center, gold, radius=11, color=None, back=None):
    """歪、满：斜着的红圈小章。"""
    mark = '满' if gold.full else '歪' if gold.off else ''
    if not mark:
        return
    color = color or paint(STAMPS[mark])
    painter.save()
    painter.translate(center)
    painter.rotate(-11)
    painter.setPen(QPen(color, radius/8))
    painter.setBrush(back or Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QPointF(0, 0), radius, radius)
    write(painter, QRectF(-radius, -radius, 2*radius, 2*radius-1), mark, round(radius*1.1), color, BOLD, CENTER)
    painter.restore()


class Painted(QWidget):
    """自己画的一块。play() 时内容在 0.3 秒内长出来，其余时间不动，也不占处理器。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.shown = 1.
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(300)
        self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._motion.setStartValue(0.)
        self._motion.setEndValue(1.)
        self._motion.valueChanged.connect(self._step)
        theme.changed.connect(self.update)

    def play(self):
        self._motion.stop()
        if self.isVisible():
            self._step(0.)
            self._motion.start()
        else:
            self._step(1.)

    def _step(self, value):
        self.shown = value
        self.update()
