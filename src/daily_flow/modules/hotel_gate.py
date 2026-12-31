"""旅馆里开着的门：图标和名字都认不出来时，只看门洞在哪。

各层、各种门的颜色和形状都不同：辉煌岁月金色，窃语与秘辛蓝白，摩登时代银白；木门、石门、拱门、厂房大门。
只有一样相同：门洞的内边和地上那条亮边一直在动，门框、墙和地板不动。关着的门、红灯、窗、画、前台、电话都不动。
所以不认颜色：站着不动连看几张，把动过的格子记下来，找它们围出来的、立在地上的长方形。
"""
from typing import NamedTuple

import cv2
import numpy as np

ROWS, COLS = 135, 240       # 一格是 1080p 画面里的 8×8 像素
MOVED = 3                   # 颜色差得比这多才算动过
LOOSE, MOST = .009, .3      # 零散的动格、全部动格超过这个比例，是镜头还没停稳或转到了别处
HORIZON = 48, 64            # 地平线在第几行：镜头往下看 2～9 度
TALL = 1.3, 3.6             # 门洞高是镜头离地高度的几倍：房门约 1.7，厂房大门约 3.4
SURE, MAYBE = .75, .5       # 录像里开着的门多在 .85 以上，别的东西最高 .6
EACH = .1                   # 每相邻两张之间，三条边上都有这么多在动：门洞最少 .16，刚灭的火、刚消失的字最多 .08
SHOTS = 3, 5                # 至少、最多用几张
NEARBY = 66                 # 补给房不大，门洞底边都在这一行以下；商人的上半身在动，底边在这以上
BLIND = ((0, 0, 46, 44), (62, 34, 103, ROWS), (0, 60, 76, ROWS),            # 左上角的字；人物；小窗和队伍
         (212, 0, COLS, 11), (75, 0, 165, 15), (190, 48, 227, 55))          # 右上角的按键；顶上的提示；「入住招待券 x220」
BAR = 103, 66, 180, 76      # F 提示
WIDE = 4, 5, 6, 7, 8, 10, 12, 14, 17, 20, 24, 29, 35, 42
# 大的上半截常被挡住，厂房大门又宽，高矮都要试。窄的一定是瘦高的；墙上发紫光的吊环是圆的，不是门
SIZES = [(w, h) for w in WIDE for h in sorted({round(w*k) for k in (.6, .75, .95, 1.2, 1.5, 1.8, 2.1, 2.5)})
         if 10 <= h <= 76 and (w >= 17 or h >= 1.7*w)]


class Gate(NamedTuple):
    """一个门洞，1920×1080 画面坐标。"""
    x: float        # 中心
    y: float        # 底边
    wide: float
    score: float


def _shot(frame):
    small = cv2.resize(frame[:, :, :3], (4*COLS, 4*ROWS), interpolation=cv2.INTER_AREA)
    around = np.ones((3, 3), np.uint8)
    return small, cv2.erode(small, around), cv2.dilate(small, around)


def _moved(one, two):
    """两张画面里哪几格在动：挪一个像素就能解释的不算。"""
    (a, low, high), (b, dark, light) = one, two
    change = cv2.max(cv2.max(cv2.subtract(a, light), cv2.subtract(dark, a)), cv2.max(cv2.subtract(b, high), cv2.subtract(low, b)))
    if change.dtype != np.uint8:
        return (change.max(axis=2) > MOVED).reshape(ROWS, 4, COLS, 4).sum(axis=(1, 3)) >= 2
    # 每格 4×4 个点，没动的记 255。动 1 个时均值约 239，动 2 个时约 223，取中点避开舍入误差。
    still = cv2.inRange(change, (0, 0, 0), (MOVED, MOVED, MOVED))
    return cv2.resize(still, (COLS, ROWS), interpolation=cv2.INTER_AREA) < 231


def _loose(cells, known):
    """周围没有几个同伴的动格占多少。镜头在动时，各处的边线都会零零散散地动。"""
    near = cv2.boxFilter(cells.astype(np.float32), -1, (5, 5), normalize=False, borderType=cv2.BORDER_CONSTANT)
    return (cells & (near <= 4)).sum()/known.sum()


def _lively(steps, known, x, t, r, b):
    """左、右、下三条边在每相邻两张之间都在动。火灭了、字消失了只动一次，不是门洞。"""
    edge = known[t:b, x:r].copy()
    edge[:-2, 2:-2] = False
    return all(step[t:b, x:r][edge].mean() >= EACH for step in steps)


def _frames(cells, known, steps=()):
    """各种大小、各处的长方形里最像门洞的：(分数, 左, 上, 右, 下)，按格算，好的在前。

    左、右、下三条边都在动，外面一圈不动，里面动不动都行。有一条边看不到时，另外两条要更像。"""
    # _lively 要求每对相邻画面都有变化，全静止的一步即可排除全部尺寸。
    if any(not step.any() for step in steps):
        return []
    cells = cells.astype(np.uint8)

    def spread(w, h, x, y):
        return cv2.dilate(cells, np.ones((h, w), np.uint8), anchor=(x, y), borderType=cv2.BORDER_CONSTANT, borderValue=0)

    def down(a):
        return np.vstack([np.zeros((1, COLS), np.float32), a.cumsum(axis=0, dtype=np.float32)])

    def along(a):
        return np.hstack([np.zeros((ROWS, 1), np.float32), a.cumsum(axis=1, dtype=np.float32)])
    edges = {n: (down(spread(n, 1, 0, 0)), down(spread(n, 1, n-1, 0)), along(spread(1, n, 0, n-1)), along(spread(1, n, 0, 0)))
             for n in (1, 2, 3)}
    seen_down, seen_along = down(known), along(known)
    found = []
    for w, h in SIZES:
        n = 1 if w < 8 else 2 if w < 18 else 3                              # 边上看几格宽
        right, left, up, below = edges[n]                                   # 从这一格往右、往左、往上、往下 n 格里动没动
        # 各尺寸下的候选位置是连续矩形。直接切片取前缀和，避免逐行、逐列索引复制。
        start = max(h+2, int(np.ceil(HORIZON[0]+h/TALL[1])))
        stop = min(110, int(HORIZON[1]+h/TALL[0]))+1
        end = COLS-w-4
        top, bottom = slice(start-h, stop-h), slice(start, stop)
        x, r = slice(4, end), slice(4+w, end+w)

        def side(moved, offset):
            at = slice(4+offset, end+offset)
            seen = seen_down[bottom, at]-seen_down[top, at]
            return np.where(seen > .5*h, (moved[bottom, at]-moved[top, at])/np.maximum(seen, 1), np.nan)

        def flat(moved, offset, unseen):
            at = slice(start+offset, stop+offset)
            seen = seen_along[at, r]-seen_along[at, x]
            return np.where(seen > .5*w, (moved[at, r]-moved[at, x])/np.maximum(seen, 1), unseen)
        three = np.stack([side(right, 0), side(left, w-1), flat(up, -1, np.nan)])
        count = np.isfinite(three).sum(axis=0)
        mean, least = np.nansum(three, axis=0)/np.maximum(count, 1), np.nan_to_num(three, nan=9).min(axis=0)
        outside = np.maximum(np.nan_to_num(side(left, -2)), np.nan_to_num(side(right, w+1)))
        outside = np.maximum(outside, .7*flat(up, -h-2, 0))
        score = np.where(count == 3, np.minimum(mean, least+.2), np.where((count == 2) & (least >= .75), mean-.1, -1))
        score = score+.1*flat(below, -h, .5)-.7*outside+.002*h               # 上边也在动更像；一样像时要大的
        for i in np.argpartition(-score, 9, axis=None)[:9].tolist():
            row, col = divmod(i, score.shape[1])
            box = 4+col, start+row-h, 4+col+w, start+row
            if score[row, col] > MAYBE and _lively(steps, known, *box):
                found.append((float(score[row, col]), *box))
    return sorted(found, reverse=True)


class Gates:
    """站着不动时每张画面给它一次，返回看准的门洞，近的在前；None 表示要再给一张才说得准。镜头转过就从头来。"""

    def __init__(self):
        self.shots, self.steps, self.cells = [], [], None
        self.best = 0.                      # 最像的一处多像，写日志用
        self.steady = True

    def __call__(self, frame, bar=False, near=False):
        """bar：画面里有 F 提示；near：在补给房里。"""
        known = np.ones((ROWS, COLS), bool)
        for x, y, r, b in BLIND+(BAR,)*bar:
            known[y:b, x:r] = False
        shot, self.best, self.steady = _shot(frame), 0., True
        cells = [_moved(old, shot) & known for old in self.shots]
        if cells and (_loose(cells[-1], known) > LOOSE or cells[-1].sum() > MOST*known.sum()):
            self.steady, self.shots = False, []
        if not self.shots:
            self.shots, self.steps, self.cells = [shot], [], np.zeros((ROWS, COLS), bool)
            return None
        self.shots = (self.shots+[shot])[-SHOTS[1]:]
        self.steps.append(cells[-1])
        self.cells = np.logical_or.reduce([self.cells, *cells])
        gates = []
        for score, x, y, r, b in _frames(self.cells & known, known, self.steps):
            if (not near or b >= NEARBY) and all(r <= g[1] or x >= g[3] for g in gates):
                gates.append((score, x, y, r, b))
        self.best = max((g[0] for g in gates), default=0.)
        sure = [Gate(4.*(x+r), 8.*b, 8.*(r-x), score) for score, x, y, r, b in gates if score >= SURE]
        if gates and (len(self.shots) < SHOTS[0] or not sure and len(self.shots) < SHOTS[1]):
            return None
        return tuple(sorted(sure, key=lambda g: -g.y))
