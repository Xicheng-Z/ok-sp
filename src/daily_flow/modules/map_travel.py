"""地图快速传送：玩家在地图上点开一个地点后，替他点「快速移动」，或点「前往」并确认。

输入为归一化后的 1920×1080 帧。先看右侧详情栏的金色竖边，有了才读按钮文字，平时几乎不占处理器。
按钮有金、黑两种底色，「前往」右边可能是「追踪」或「取消追踪」，所以按文字认，不按位置认。
坐标取自 4K 实录（未入库）。"""
import re

import numpy as np

TRAVEL, GOTO, CONFIRM = '快速移动', '前往', '确认'
EDGE_X = range(1318, 1327)
EDGE_ROWS = slice(100, 900)
EDGE_MIN = 40.      # 实录 860 帧：详情栏打开时 65–72，其他画面最高 20
TITLE = (1360, 30, 1800, 240)
BUTTONS = (1380, 950, 1890, 1025)
DIALOG_TEXT = (640, 495, 1280, 560)
DIALOG_BUTTONS = (620, 610, 1300, 670)
QUESTION = '是否快速移动到距离最近的思维图钉处并追踪目标'
RETRY = 1.5         # 点了没反应，隔多久再点
TRIES = 3
FADE = 1.           # 取消确认框后，详情栏淡入完要多久
GONE = 1.           # 详情栏和确认框都不见多久，才算这次结束


def panel_open(frame):
    """地图右侧的地点详情栏开着：左边缘是一条贯穿上下的金色细线。"""
    rows = frame[EDGE_ROWS, EDGE_X.start:EDGE_X.stop + 5, :3].astype(np.int16)
    light = rows.sum(axis=2) // 3
    gold = rows[..., 2] - rows[..., 0]
    n = len(EDGE_X)
    return float(np.median(np.minimum(light[:, :n] - light[:, 5:5+n], gold[:, :n]), axis=0).max()) >= EDGE_MIN


def dialog_look(frame):
    """提示框的样子：左边黑色「取消」、右边金色「确认」，四周压暗。只用来决定要不要读字。"""
    cancel, confirm = (frame[628:634, x0:x1, :3].mean(axis=(0, 1)) for x0, x1 in ((680, 860), (1030, 1100)))
    around = frame[760:900, 300:1200, :3].mean()
    return cancel.mean() < 60 and around < 70 and confirm.min() > 120 and confirm[2] - confirm[0] > 15


def title_mark(frame):
    x0, y0, x1, y1 = TITLE
    return frame[y0:y1, x0:x1, :3].max(axis=2) > 130


def same_title(a, b):
    """同一个地点。两个地点可能只差地名里一两个字，所以数不同的点，不看平均。"""
    return a is not None and b is not None and int((a != b).sum()) < 60


def _read(frame, task, area):
    x0, y0, x1, y1 = area
    boxes = task.ocr(frame=frame[y0:y1, x0:x1, :3], threshold=.8, log=False, screenshot=False)
    return [(re.sub(r'[\s?？]', '', b.name), (x0 + b.x + b.width // 2, y0 + b.y + b.height // 2)) for b in boxes]


def _only(texts, name):
    found = [point for text, point in texts if text == name]
    return found[0] if len(found) == 1 else None


def panel_button(frame, task):
    """详情栏里要点的按钮：('快速移动'|'前往', 中心点)；没有就是 None。"""
    texts = _read(frame, task, BUTTONS)
    travel, goto = _only(texts, TRAVEL), _only(texts, GOTO)
    if travel and len(texts) == 1:
        return TRAVEL, travel
    if goto and len(texts) == 2 and (_only(texts, '追踪') or _only(texts, '取消追踪')):
        return GOTO, goto
    return None


def confirm_button(frame, task):
    """「是否快速移动到距离最近的思维图钉处并追踪目标？」的「确认」。别的提示框一律不碰。"""
    if not _only(_read(frame, task, DIALOG_TEXT), QUESTION):
        return None
    texts = _read(frame, task, DIALOG_BUTTONS)
    point = _only(texts, CONFIRM)
    return (CONFIRM, point) if point and _only(texts, '取消') else None


class Travel:
    """记住这个地点点过没有。同一个地点只办一次：玩家取消后栏还开着，不会又替他点。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.title = None       # 正在处理的地点
        self.done = False
        self.tries = 0
        self.clicked_at = None
        self.gone_since = None
        self.dialog = False     # 上一眼是不是确认框
        self.fade_until = 0.

    def look(self, frame, task, now):
        """这一帧该点什么：(名称, 中心点) 或 None。"""
        if dialog_look(frame):
            self.gone_since = None
            if not self.dialog:  # 刚弹出来，重新计次
                self.dialog, self.done, self.tries, self.clicked_at = True, False, 0, None
            return self._due(now) and confirm_button(frame, task) or None
        if panel_open(frame):
            self.gone_since = None
            title = title_mark(frame)
            if self.dialog:     # 从确认框退回来：玩家取消了，这个地点不再点
                self.reset()
                self.done, self.fade_until = True, now + FADE
            if now < self.fade_until:   # 栏还在淡入，标题每帧都在变
                self.title = title
            elif not same_title(self.title, title):
                self.reset()
                self.title = title
            return self._due(now) and panel_button(frame, task) or None
        if self.gone_since is None:
            self.gone_since = now
        elif now - self.gone_since >= GONE:
            self.reset()
        return None

    def _due(self, now):
        return not self.done and self.tries < TRIES and (self.clicked_at is None or now - self.clicked_at >= RETRY)

    def clicked(self, now):
        self.tries += 1
        self.clicked_at = now
