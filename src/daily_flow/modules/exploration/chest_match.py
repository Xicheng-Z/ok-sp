"""用随包灰度图核对小箱旁的静止位置。每帧全图匹配，不提供行走方向。"""
from math import hypot

import cv2
import numpy as np

from .locate import Match, MinimapSpec, Rules

# 1920×1080 小地图的圆环。裁图留出描述子所需的边界，中心与街道定位保持一致。
SPEC = MinimapSpec(1.368, 75., 15., True)
_RATIO = .54  # 降采样底图，避免同时保留原图所有描述子


class ChestMatcher:
    """给 Tracker 提供单帧匹配。初始化时传入 load_resource_ground 解码的主图，切换资源须重建。"""
    # 近似搜索不能证明全图唯一。另查高度重复的街区，仍可能漏掉比例或朝向不同的相似地点。
    spec = SPEC
    rules = Rules()

    def __init__(self, ground: np.ndarray):
        self.detector = cv2.SIFT_create(contrastThreshold=.022)
        reduced = cv2.resize(ground, None, fx=_RATIO, fy=_RATIO, interpolation=cv2.INTER_AREA)
        self.overview = cv2.resize(ground, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
        keys, desc = self.detector.detectAndCompute(reduced, None)
        if len(keys) < 16:
            raise ValueError('灰度底图缺少可区分的地标')
        self.xy = np.float32([k.pt for k in keys]) / _RATIO
        self.index = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=90))
        self.index.add([desc])
        self.index.train()
        y, x = np.mgrid[:185, :185]
        radius = np.hypot(x-92, y-92.5)
        self.mask = np.uint8((radius < SPEC.outer) & (radius > SPEC.inner))*255

    @staticmethod
    def crop(frame: np.ndarray) -> np.ndarray | None:
        """从完整画面取得一份独立的小地图。调用方另行核对大世界和地面。"""
        if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
                or frame.shape not in ((1080, 1920, 3), (1080, 1920, 4))):
            return None
        return cv2.cvtColor(frame[50:235, 98:283], cv2.COLOR_BGR2GRAY)

    def locate(self, crop, near=None, radius=None) -> Match:
        if not isinstance(crop, np.ndarray) or crop.shape != self.mask.shape or crop.dtype != np.uint8:
            return Match('invalid')
        keys, desc = self.detector.detectAndCompute(crop, self.mask)
        if desc is None:
            return Match('texture')
        pairs = self.index.knnMatch(desc, k=2)
        hits = [a for a, b in pairs if a.distance < .82*b.distance]
        if len(hits) < 16:
            return Match('few')
        src = np.float32([keys[m.queryIdx].pt for m in hits])
        dst = self.xy[[m.trainIdx for m in hits]]
        matrix, keep = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2., maxIters=3500)
        if matrix is None or not np.isfinite(matrix).all():
            return Match('invalid')
        valid = keep.ravel().astype(bool)
        a, b = src[valid], dst[valid]
        if (len(a) < 16 or len(a) < .55*len(src) or len(np.unique(np.rint(b/5), axis=0)) < 10
                or cv2.contourArea(cv2.convexHull(a)) < 1500):
            return Match('ambiguous')
        residual = np.linalg.norm(a @ matrix[:, :2].T + matrix[:, 2] - b, axis=1)
        if not 1.30 < hypot(*matrix[:, 0]) < 1.44 or np.median(residual) >= .8:
            return Match('scale')
        x, y = matrix @ np.array([92., 92.5, 1.])
        if near is not None and hypot(x-near[0], y-near[1]) > radius:
            return Match('jump')
        if self._repeated(x, y):
            return Match('ambiguous')
        return Match('ok', (float(x), float(y)))

    def _repeated(self, x, y):
        # 取约一个小地图直径的街区。缩图时像素相位会改变，同一街区的两份副本也可能通过描述子比值检验。
        left, top = round(x / 4) - 24, round(y / 4) - 24
        if left < 0 or top < 0:
            return True
        area = self.overview[top:top + 49, left:left + 49]
        if area.shape != (49, 49) or area.std() < 2:
            return True
        scores = cv2.matchTemplate(self.overview, area, cv2.TM_CCOEFF_NORMED)
        scores[max(0, top - 1):top + 2, max(0, left - 1):left + 2] = 0
        return not scores.max() < .90
