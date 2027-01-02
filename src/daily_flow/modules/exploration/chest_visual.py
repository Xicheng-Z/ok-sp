"""#871 / #875 共用的离线画面适配器。没有输入、路线或任务入口，未作实机授权。"""
from collections.abc import Callable
from dataclasses import dataclass, replace

import cv2
import numpy as np

from src.daily_flow import key_vision
from src.daily_flow.modules.exploration import chest_open, chest_read, chest_shape, chest_station, chest_view, step_scene


@dataclass(frozen=True)
class Evidence:
    """来自同一帧的外部复核。目标编号须经定位唯一匹配，不能从候选框或提示文字推断。"""
    target_id: str
    ordinary_without_conditions: bool = False
    unobstructed: bool = False  # 原位置清楚可见，没有人物、前景遮挡等
    free: bool = False  # 调用方另行核实免费、选项和范围
    sent: bool = False  # 由录像事件提供，不能根据提示消失猜测


def _changed(first: np.ndarray, current: np.ndarray) -> bool:
    # 全部四块都须可比较，变色、局部闪光和纯色遮挡不算消失。
    h, w = first.shape
    for rows in (slice(None, h//2), slice(h//2, None)):
        for cols in (slice(None, w//2), slice(w//2, None)):
            a, b = first[rows, cols], current[rows, cols]
            if min(a.std(), b.std()) < 8:
                return False
            score = cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0]
            if not np.isfinite(score) or abs(score) > .45:
                return False
    return True


class VisualEyes:
    """一个目标一次回放，作为 open_once 的 recognise。at 在第一帧之前取得。

    verify(frame, box) 每帧提供 Evidence。没有外部可见性、唯一普通箱及免费依据时不可操作。
    所有证据都从本轮取得，不使用站点的开箱前后图。任何跟丢都终止本次识别。
    """

    @classmethod
    def find(cls, task, target_id: str, frame: np.ndarray, *,
             verify: Callable[[np.ndarray, tuple[int, int, int, int]], Evidence | None]) -> 'VisualEyes | None':
        """从停稳后的 1920×1080 先导帧选框。无法选定时返回 None，不进入 open_once。"""
        box = chest_shape.candidate(frame)
        if box is None or not isinstance(target_id, str) or not target_id.strip() or not callable(verify):
            return None
        return cls(task, target_id, frame, box, verify)

    def __init__(self, task, target_id, frame, box, verify):
        self.task, self.target_id, self.box, self.verify = task, target_id, box, verify
        x, y, w, h = box
        self.at = x + w//2, y + h//2
        self.area = np.s_[y:y+h, x:x+w]
        self.first = cv2.cvtColor(frame[self.area], cv2.COLOR_BGR2GRAY)
        self.eyes = chest_view.Eyes(task, (box,), 0, page=lambda _: chest_open.WORLD)
        self.before = 0
        self.sent = self.lost = False
        self.changed = None

    def __call__(self, frame: np.ndarray) -> chest_open.View:
        if self.lost:
            return chest_open.View()
        self.lost = True
        if not chest_shape._full(frame):
            return chest_open.View()
        frame = np.ascontiguousarray(frame[:, :, :3])
        proof = self.verify(frame, self.box)
        if (not isinstance(proof, Evidence) or proof.target_id != self.target_id
                or proof.ordinary_without_conditions is not True or proof.unobstructed is not True
                or proof.free is not True or type(proof.sent) is not bool or self.sent and not proof.sent):
            return chest_open.View()
        scene = step_scene.read_scene(frame, self.task, stop_id=self.target_id, key='f')
        if not scene.clear:
            return chest_open.View()
        view = self.eyes(frame)
        if not view.clear or view.ground is not True or len(view.chests) != 1:
            return chest_open.View()
        whole = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if chest_station._elsewhere(whole, self.first, self.box):
            return chest_open.View()
        gray = whole[self.area]
        if not proof.sent:
            box = chest_shape.candidate(frame)
            if (not box or max(abs(a-b) for a, b in zip(self.box, box)) > chest_open.STILL_PIXELS
                    or not chest_station._matches(gray, self.first)
                    or view.chests[0].state is not chest_open.State.UNOPENED
                    or scene.target != self.target_id or not view.prompt or view.prompt.key != 'f'
                    or view.reward != chest_open.NONE or view.items
                    or not key_vision.f_prompt(frame) or not chest_read.plain_icon(frame)
                    or frame[545:585, 1150:1320].max() >= 128):
                return chest_open.View()
            self.before += 1
            self.lost = False
            return replace(view, prompt=replace(view.prompt, owner=0, free=True))

        if self.before < chest_open.CONFIRM_FRAMES + 1:
            return chest_open.View()
        self.sent = True
        if (scene.target is not None or not view.no_prompt or key_vision.f_prompt(frame)
                or view.chests[0].state is not chest_open.State.CHANGED
                or not _changed(self.first, gray) or chest_shape.remains(frame, self.box)):
            if self.changed is not None:  # 已经看见变化又失去依据，不把前一次列表沿用到下一轮
                return chest_open.View()
            self.lost = False
            return view
        # 在同框第一次变化之后还要连续与变化后的第一帧一致，不能逐帧漂移。
        if self.changed is None:
            self.changed = gray.copy()
            self.lost = False
            return view
        if not chest_station._matches(gray, self.changed):
            return chest_open.View()
        self.lost = False
        # 是否连续消失、是否有新列表及数量冲突全部留给 open_once，永不直接报告到账。
        return replace(view, chests=(), empty=(self.box,))
