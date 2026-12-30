"""#871 单个已标定普通箱的同站画面证据。只读，不推断未核实路线上的交互归属。"""
from dataclasses import dataclass, field, replace

import cv2
import numpy as np

from src.daily_flow import key_vision
from src.daily_flow.modules.exploration import chest_open, chest_read, chest_view, step_scene

# 对已核准视角的保守初值。框中至少有六个 30 px 小格可交给 Watch。
MIN_WIDTH, MIN_HEIGHT = 90, 60
CONTRAST = 10.
SAME, LOCAL, RIVAL = .92, .82, .82


def _score(crop: np.ndarray, reference: np.ndarray) -> float:
    return float(cv2.matchTemplate(crop, reference, cv2.TM_CCOEFF_NORMED)[0, 0])


def _matches(crop: np.ndarray, reference: np.ndarray) -> bool:
    """整体和每个象限均须能核对，防止局部仍有箱体或遮挡，只靠外沿的纹理对上。"""
    if _score(crop, reference) < SAME:
        return False
    h, w = crop.shape
    for rows in (slice(None, h // 2), slice(h // 2, None)):
        for cols in (slice(None, w // 2), slice(w // 2, None)):
            part, expected = crop[rows, cols], reference[rows, cols]
            if min(part.std(), expected.std()) < CONTRAST / 2 or _score(part, expected) < LOCAL:
                return False
    return True


@dataclass(frozen=True, eq=False)
class Station:
    """一条已踏勘的免费单箱站。调用方须独立核对路线、楼层、免费依据和交互范围内只有一只普通箱。

    box 是 1920×1080 下箱体的 (x, y, 宽, 高)，closed 和 empty 为同一视角的未开箱、无遮挡空地 BGR 裁图。
    不接受地图点位、文字提示、按下操作键后的首帧或合成空白作为任一裁图。
    """
    target_id: str
    box: tuple[int, int, int, int]
    closed: np.ndarray = field(repr=False)
    empty: np.ndarray = field(repr=False)

    def __post_init__(self):
        if (not isinstance(self.target_id, str) or not self.target_id.strip()
                or not isinstance(self.box, tuple) or len(self.box) != 4 or any(type(n) is not int for n in self.box)):
            raise ValueError('宝箱站编号或框无效')
        x, y, w, h = self.box
        if (min(x, y) < 0 or w < MIN_WIDTH or h < MIN_HEIGHT or x + w > 1920 or y + h > 1080
                or any(x < right and x + w > left and y < bottom and y + h > top
                       for left, top, right, bottom in (chest_read.PROMPT, chest_read.ITEMS))):
            raise ValueError('宝箱框越界、过小或与提示和奖励区域重叠')
        for name in ('closed', 'empty'):
            value = getattr(self, name)
            if not isinstance(value, np.ndarray) or value.shape != (h, w, 3) or value.dtype != np.uint8:
                raise ValueError('宝箱和空地须提供同框的 BGR 裁图')
            image = value.copy()
            image.setflags(write=False)
            object.__setattr__(self, name, image)
        closed, empty = (cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) for image in (self.closed, self.empty))
        if min(closed.std(), empty.std()) < CONTRAST or _score(closed, empty) >= .5:
            raise ValueError('箱体和空地证据无法区分')
        if not all(_matches(image, image) for image in (closed, empty)):
            raise ValueError('箱体或空地参考图未通过四象限复核')


def _elsewhere(gray: np.ndarray, closed: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """原位以外还出现相同箱体时，无法排除相邻目标。无匹配本身不证明附近只有一个目标。"""
    scores = cv2.matchTemplate(gray, closed, cv2.TM_CCOEFF_NORMED)
    x, y, w, h = box
    scores[max(0, y - h // 2):y + h // 2, max(0, x - w // 2):x + w // 2] = 0
    return scores.max() >= RIVAL


class StationEyes:
    """每次 open_once 独立构造，先由到站定位绑定同一个 target_id。键盘仅支持已标定的 F 提示。"""

    def __init__(self, task, station: Station, key: str = 'f'):
        if key != 'f':
            raise ValueError('当前普通箱站只核验 F 键')
        x, y, w, h = station.box
        self.at = x + w // 2, y + h // 2
        self.station = station
        self.closed = cv2.cvtColor(station.closed, cv2.COLOR_BGR2GRAY)
        self.empty = cv2.cvtColor(station.empty, cv2.COLOR_BGR2GRAY)
        self.task = task
        self.eyes = chest_view.Eyes(task, (station.box,), 0, page=lambda frame: chest_open.WORLD)

    def __call__(self, frame: np.ndarray) -> chest_open.View:
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.shape not in (
                (1080, 1920, 3), (1080, 1920, 4)):
            return chest_open.View()
        frame = np.ascontiguousarray(frame[:, :, :3])
        scene = step_scene.read_scene(frame, self.task, stop_id=self.station.target_id, key='f')
        if not scene.clear:
            return chest_open.View()
        view = self.eyes(frame)
        if not view.clear or not view.ground or len(view.chests) != 1:
            return view
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        x, y, w, h = self.station.box
        crop = gray[y:y+h, x:x+w]
        if _elsewhere(gray, self.closed, self.station.box):
            return chest_open.View()
        if (scene.target == self.station.target_id and view.prompt and view.prompt.key == 'f'
                and view.chests[0].state is chest_open.State.UNOPENED and _matches(crop, self.closed)
                and key_vision.f_prompt(frame) and chest_read.plain_icon(frame)
                and frame[545:585, 1150:1320].max() < 128):  # 名称右侧应为半透明暗底，额外亮字或图标均拒绝
            return replace(view, prompt=replace(view.prompt, owner=0, free=True))
        if (scene.target is None and view.no_prompt and view.chests[0].state is chest_open.State.CHANGED
                and _matches(crop, self.empty)):
            # 还要由 open_once 核对连续四帧、同一份新列表及最后一帧。没有空地证据时只保留 CHANGED。
            return replace(view, chests=(), empty=(self.station.box,))
        return view
