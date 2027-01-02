"""#871 与大世界检查同时处理巡宝小地图。只有同帧检查通过后才能使用结果。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import cv2
import numpy as np

from .geo import angle_diff
from .locate import Match, Matcher
from .step_scene import SPEC, minimap

# 教堂北区实机小地图中，白色标记在灰度图上远亮于道路。只处理含有亮芯的小块。
_BRIGHT = 170
_WHITE = 220
_MAX_COMPONENT = 300
_MAX_FRACTION = .10
_MAX_SECTOR = .25
_RADIUS = int(SPEC.outer)
_Y, _X = np.mgrid[-_RADIUS:_RADIUS + 1, -_RADIUS:_RADIUS + 1]
_RING = (np.hypot(_Y, _X) >= SPEC.inner) & (np.hypot(_Y, _X) <= SPEC.outer)
_SECTORS = (np.floor((np.arctan2(_Y, _X) + np.pi) * 4 / np.pi) % 8).astype(np.uint8)
_COUNTS = np.bincount(_SECTORS[_RING])


def patrol_crop(crop):
    """仅在取样环内将小块高亮标记压到背景中值。过大、集中或成片遮挡均停止。"""
    if not isinstance(crop, np.ndarray) or crop.dtype != np.uint8 or crop.shape != _RING.shape:
        return None
    bright = (crop > _BRIGHT) & _RING
    white = bright & (crop > _WHITE)
    if not np.any(white):
        return crop
    if bright.sum() > _COUNTS.sum() * _MAX_FRACTION or np.any(
        np.bincount(_SECTORS[bright], minlength=8) > _COUNTS * _MAX_SECTOR
    ):
        return None
    count, labels, stats, _ = cv2.connectedComponentsWithStats(bright.astype(np.uint8))
    if stats[1:, cv2.CC_STAT_AREA].max() > _MAX_COMPONENT:
        return None
    markers = np.zeros(count, dtype=bool)
    markers[labels[white]] = True
    result = crop.copy()
    result[markers[labels]] = np.median(crop[_RING & ~bright])
    return result


class PatrolMatcher(Matcher):
    """Tracker 仍以原始裁图检查重复捕获，预计算只交给同一帧消费一次。"""

    _prepared = None

    @contextmanager
    def prepare(self, frame):
        """在任务线程读界面时用一份独立的灰度小图做全图搜索。工作线程不读任务、账号或输入设备。"""
        self._prepared = None
        raw = minimap(frame)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self._match, raw)
            yield
            self._prepared = raw, pending.result()

    def locate(self, crop, near=None, radius=None):
        cached, self._prepared = self._prepared, None
        if cached is None:
            return self._match(crop, near, radius)
        raw, match = cached
        if not isinstance(crop, np.ndarray) or crop.dtype != raw.dtype or not np.array_equal(raw, crop):
            return Match('invalid')
        if near is None or not match.ok:
            return match
        # Tracker 的局部跟踪还须独立通过。与本帧全图判断冲突时不采用局部解。
        local = self._match(crop, near, radius)
        if local.ok and (match.rotation is None or local.rotation is None
                         or np.linalg.norm(np.subtract(match.position, local.position)) > 1.5
                         or angle_diff(match.rotation, local.rotation) > 8.):
            return Match('ambiguous')
        return local

    def _sweep(self, crop, f, angles, near, radius, templates):
        """大图全图初筛分四组遍历原角度，逐像素保留最高分。同分时仍选原顺序的首个方向。"""
        sweep = super()._sweep
        if (near is not None or f != self.scout or f == self.coarse
                or len(angles) < 4 or self.whole.size < 200_000):
            return sweep(crop, f, angles, near, radius, templates)

        def search(group):
            return sweep(crop, f, group, near, radius, {})

        with ThreadPoolExecutor(max_workers=4) as pool:
            first, *rest = pool.map(search, np.array_split(angles, 4))
        if first is None or any(result is None for result in rest):
            return None
        best, turn, x, y = first
        for score, direction, _, _ in rest:
            np.copyto(turn, direction, where=score > best)
            np.maximum(best, score, out=best)
        return best, turn, x, y

    def _match(self, crop, near=None, radius=None):
        if self.spec != SPEC:
            return Match('invalid')
        cleaned = patrol_crop(crop)
        if cleaned is None:
            return Match('covered')
        return super().locate(cleaned, near, radius)
