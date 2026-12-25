"""视角真的转了多少度：拿转之前、转之后的两张画面来比。量出来的比例全程序共用。

同样的鼠标移动量，游戏转多少度并不固定：跟镜头灵敏度成正比；游戏里改过图像设置以后，同一个灵敏度又会变成约 4.2 倍
（12-25 实机：灵敏度 5 时每单位 .0064 度，改过帧率后 .0270 度，换回原来的帧率也不恢复）。所以不能写死，要当场量。"""
import time

import cv2
import numpy as np

START = .0064                   # 还没量过时先当作每个鼠标单位转这么多度
LOWEST, HIGHEST = .0008, .08    # 灵敏度 1～10、两种状态都在这个范围里
FURTHEST = 35.                  # 两张画面差这么多度以内才比得出来
SETTLE = .35                    # 转视角有时要这么多秒才转完
PROBE = 150                     # 量的时候先转多少单位；转得太少看不准就加到五倍
FOCAL = 960                     # 1920×1080 画面的焦距
TOP, BOTTOM, LEFT, RIGHT = 60, 480, 380, 1800       # 只比这一块：没有左边的字、角色和近处的地面


class TurnRate:
    """现在每个鼠标单位转多少度。known 表示这次运行里量过。"""
    def __init__(self):
        self.value, self.known = START, False

    def units(self, degrees):
        """要转 degrees 度该发多少单位，右正左负。"""
        return round(degrees/self.value)

    def learn(self, units, degrees):
        """发出 units 个单位、画面转了 degrees 度。比例合理就记下，返回记下了没有。"""
        value = degrees/units
        if not LOWEST <= value <= HIGHEST:
            return False
        self.value, self.known = value, True
        return True


TURN = TurnRate()


def _points(picture):
    grey = cv2.cvtColor(picture[TOP:BOTTOM, LEFT:RIGHT, :3], cv2.COLOR_BGR2GRAY)
    grey = cv2.resize(grey, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    keys, marks = cv2.SIFT_create(1500, contrastThreshold=.02).detectAndCompute(grey, None)
    return np.float64([k.pt for k in keys]).reshape(-1, 2)*2+(LEFT, TOP), marks


def turned(before, after):
    """从 before 到 after 视角横着转了多少度，右正左负；对不上、转得太多都返回 None。两张都是 1920×1080。"""
    (p, a), (q, b) = _points(before), _points(after)
    if min(len(p), len(q)) < 12:
        return None
    pairs = [m for m, n in cv2.BFMatcher().knnMatch(a, b, k=2) if m.distance < .7*n.distance]
    p, q = p[[m.queryIdx for m in pairs]], q[[m.trainIdx for m in pairs]]
    level = np.abs(p[:, 1]-q[:, 1]) < 90
    angles = np.degrees(np.arctan((p[level, 0]-960)/FOCAL)-np.arctan((q[level, 0]-960)/FOCAL))
    if len(angles) < 12:
        return None
    best = angles[(np.abs(angles[:, None]-angles) < 1).sum(axis=1).argmax()]
    same = angles[np.abs(angles-best) < 1.5]
    angle = float(np.median(same))
    return angle if len(same) >= max(12, .4*len(pairs)) and abs(angle) <= FURTHEST else None


def measure(native, picture, guard, wait=time.sleep):
    """站着不动时原地转一小下、再转回来，量出比例记进 TURN。两次要对得上，试几次都不行返回 False，比例不变。

    picture() 取一张刚截到的 1920×1080 画面。约 1 秒。"""
    units, last = PROBE, picture()
    for _ in range(4):
        angles = []
        for step in (units, -units):
            native.view_turn(step, guard)
            wait(SETTLE)
            now = picture()
            angles.append(turned(last, now))
            last = now
        if None in angles:
            continue
        there, back = angles
        angle = (there-back)/2
        if abs(there+back) > max(.2, .15*abs(angle)):       # 去和回差得多：画面自己在动
            continue
        if .7 <= angle or units > PROBE and angle >= .2:
            return TURN.learn(units, angle)
        units = PROBE*5
    return False
