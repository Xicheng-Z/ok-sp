"""过渡时盖在上面的照片：每一帧只挪照片，不用重画真的内容。"""
from math import floor

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QPixmap, QRegion
from PySide6.QtWidgets import QWidget


class Strips:
    """一长条内容分成几条照，用到哪条照哪条；照片一直贴着 base 往上往下排，挪的时候落在整像素上。"""
    HIGH = 160

    def __init__(self, body, base):
        self.body, self.base, self.all = body, base, {}

    def take(self, top, bottom):
        """这一段要用到的先照好，走远了的扔掉。"""
        first, last = (floor((y - self.base) / self.HIGH) for y in (top, bottom))
        wide = self.body.width()
        self.all = {k: self.all.get(k) or shoot(self.body, QRect(0, self.base + k * self.HIGH, wide, self.HIGH))
                    for k in range(first, last + 1)}

    def draw(self, p, y):
        """y 是内容最上面画在哪。"""
        for k, image in self.all.items():
            p.drawPixmap(QPointF(0, y + self.base + k * self.HIGH), image)


def shoot(body, rect):
    """把控件的这一块连同里面的东西照下来，透明底；超出它的地方空着。"""
    d = body.devicePixelRatioF()
    image = QPixmap(rect.size() * d)
    image.setDevicePixelRatio(d)
    image.fill(Qt.transparent)
    part = rect & body.rect()
    if not part.isEmpty():
        body.render(image, part.topLeft() - rect.topLeft(), QRegion(part), QWidget.DrawChildren)
    return image
