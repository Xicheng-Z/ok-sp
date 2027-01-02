"""小地图对应城市底图坐标。只给出通过独立帧核对的位置，不从键鼠时长推测位移。

输入为已验证的大世界 1920×1080 游戏画面。坐标按 exploration.geo 的像素中心约定；
图面朝上为镜头前方，朝向从北顺时针。楼层、游戏状态和输入许可由调用方检查。
"""
from math import atan2, degrees, ceil, cos, dist, isfinite, radians, sin
from time import monotonic

import cv2
import numpy as np

from src.daily_flow.modules import street_ground as street
from src.daily_flow.modules.exploration import locate

# 同版本 4 张室外原始截图独立搜索均为 1.37 左右；不通过地形核验时不能沿用此假设移动。
SCALE = 1.37
START_RADIUS = 112.
R = street.RIM
_Y, _X = np.mgrid[-R:R+1, -R:R+1]
_SECTOR = (np.arctan2(_Y, _X)*4/np.pi + 4).astype(np.int32) % 8
_DISC = np.hypot(_Y, _X) <= 63


def facing(frame):
    """角色相对镜头的朝向，只供短步起步判断。右为正，不能用于替代地图旋转角。"""
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.shape not in ((1080, 1920, 3), (1080, 1920, 4))):
        return None
    # 主世界的金色箭头由尖端和独立菱形尾部组成。两块要同时满足面积、间距和位置。
    b, g, r = cv2.split(frame[115:170, 162:218, :3].astype(np.int16))
    gold = ((r >= 220) & (g >= 200) & (b >= 135) & (b < 220)
            & (r-g >= -5) & (r-g < 30) & (g-b >= 28) & (g-b < 65))
    _, _, stats, centers = cv2.connectedComponentsWithStats(gold.astype(np.uint8))
    pieces = [(s[4], point) for s, point in zip(stats[1:], centers[1:]) if s[4] > 20]
    if len(pieces) != 2:
        return None
    (large, tip), (small, tail) = sorted(pieces, key=lambda pair: -pair[0])
    if (not 112 <= large <= 156 or not 51 <= small <= 80 or not 7. <= dist(tip, tail) <= 9.5
            or dist(.75*tip+.25*tail, (28., 28.)) > 3.):
        return None
    dx, dy = tip-tail
    return degrees(atan2(dx, -dy))


def _agrees(picture, expected, mask):
    """高分不能只来自一面墙、一条河或中央标记。分扇区剔除无纹理、遮挡和不一致的扇区。"""
    used = good = 0
    for k in range(8):
        choose = (_SECTOR == k) & mask
        if choose.sum() < 340:
            continue
        a, b = picture[choose], expected[choose]
        a, b = a-a.mean(), b-b.mean()
        aa, bb = a@a, b@b
        if bb < 36*len(b):
            continue
        used += 1
        if aa >= 16*len(a) and a@b > .45*np.sqrt(aa*bb):
            good += 1
    return used >= 5 and good >= .75*used


def _projection(ground, pos, yaw, pad):
    u, v = pos[0]-.5, pos[1]-.5
    size = 2*(R+pad)+1
    affine = cv2.getRotationMatrix2D((u, v), yaw, 1/SCALE)
    affine[:, 2] += R+pad-u, R+pad-v
    return cv2.warpAffine(ground, affine, (size, size)).astype(np.float32)


def _correlator(shape, picture, mask):
    """street._alike 的底图全可见特例。只在同一帧的不同角度间复用与朝向无关的三项。"""
    def total(a, b):
        return cv2.matchTemplate(a, b, cv2.TM_CCORR)

    known = np.ones(shape, np.float32)
    weight = mask.astype(np.float32)
    b = picture*weight
    n = np.maximum(total(known, weight), 1)
    sb = total(known, b)
    spread_b = np.maximum(total(known, b*picture)-sb*sb/n, 1)
    missing = n < .5*weight.sum()

    def correlate(view):
        sa = total(view, weight)
        spread = np.maximum(total(view*view, weight)-sa*sa/n, 1)*spread_b
        score = (total(view, b)-sa*sb/n)/np.sqrt(spread)
        score[missing] = -1
        return score

    return correlate


def _fit(ground, picture, mask, pose, reach):
    """上次位置为中心，旋转底图，做扣除遮挡的局部互相关，不写回底图或累积相对位移。"""
    u, v, heading = pose
    pad = ceil(reach/SCALE)+1
    correlate = _correlator((2*(R+pad)+1,)*2, picture, mask)
    best, yaw, shift = -1., heading, (0., 0.)
    for offsets in ((0, -4, 4), (-2, 2), (-1, 1), (-.5, .5)):
        base = yaw
        for delta in offsets:
            turn = base + delta
            view = _projection(ground, (u, v), turn, pad)
            score, x, y = street._top(correlate(view))
            if score > best:
                best, yaw, shift = score, turn, (x-pad, y-pad)
        if best > .96:
            break
    if best < .76:
        return None, best
    c, s = cos(radians(yaw)), sin(radians(yaw))
    x, y = shift
    pos = (float(u+SCALE*(c*x-s*y)), float(v+SCALE*(s*x+c*y)))
    if dist((u, v), pos) > reach or not _agrees(picture, _projection(ground, pos, yaw, 0), mask):
        return None, best
    return (*pos, float(yaw % 360)), best


def _landmarks(atlas, gray, mask):
    """全图特征索引独立提名落点。限制唯一地标数、覆盖面积、缩放和内点误差。"""
    keys, descriptors = atlas.sift.detectAndCompute(gray, mask.astype(np.uint8)*255)
    if descriptors is None or len(keys) < 8:
        return None
    pairs = atlas.index.knnMatch(descriptors, k=2)
    hits = {m.trainIdx: m.queryIdx for m, n in pairs if m.distance < .8*n.distance}
    if len(hits) < 8:
        return None
    src = np.float32([keys[i].pt for i in hits.values()])
    dst = atlas.points[list(hits)]
    matrix, inliers = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2.)
    if matrix is None or abs(np.linalg.norm(matrix[:, 0])-SCALE) > .035:
        return None
    keep = inliers.ravel().astype(bool)
    a, b = src[keep], dst[keep]
    if (len(a) < max(8, .65*len(src)) or len(np.unique(np.rint(b/5), axis=0)) < 6
            or cv2.contourArea(cv2.convexHull(a)) < 650
            or np.median(np.linalg.norm(a@matrix[:, :2].T+matrix[:, 2]-b, axis=1)) > 1.):
        return None
    u, v = matrix @ np.array([R, R, 1.]) + .5
    return (float(u), float(v)), degrees(atan2(matrix[1, 0], matrix[0, 0]))


class Locator:
    """near 为传送落点参考值；省略时首帧覆盖全城。失去跟踪时必须先松键，再传入下一帧。"""

    def __init__(self, ground, near=None, *, atlas=None):
        self.atlas = atlas
        if near is not None and (len(near) != 2 or not all(isfinite(x) for x in near)):
            raise ValueError('传送落点坐标无效')
        self.ground, self.near = ground, near
        spec = locate.MinimapSpec(SCALE, 63, 15, True, 'camera')
        self.matcher = locate.Matcher(ground, spec, locate.Rules(mismatch_ratio=.66))
        self._last = self._frame = None
        self._locked = False
        self._stamp = 0.
        self.reason = '等待定位'
        self.score = 0.

    def _reject(self, reason):
        self._locked = False
        self.reason = reason
        return None

    def sample(self, frame):
        now = monotonic()
        self.score = 0.
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.shape not in (
                (1080, 1920, 3), (1080, 1920, 4)):
            return self._reject('需要归一化大世界画面')
        if self._frame is not None and np.may_share_memory(frame, self._frame):
            return self._reject('小地图画面重复')
        self._frame = frame
        view = street._read(frame)
        if view is None:
            return self._reject('小地图区域不完整')
        gray, seen = view
        mask = (seen > 0) & _DISC
        # 遮挡或脱敏时，纯黑区域与街道交界也能产生强边缘，不能拿来定位。
        if mask.sum() < 5000 or (gray[mask] == 0).mean() > .35 or gray[mask].std() < 6:
            return self._reject('小地图遮挡或缺少纹理')
        picture = gray.astype(np.float32)
        if self._locked:
            if now-self._stamp > 1.:
                return self._reject('定位帧中断')
            reach = min(18., 4.+25*(now-self._stamp))
            pose, self.score = _fit(self.ground, picture, mask, self._last, reach)
            if pose is None:
                return self._reject('小地图跟踪丢失')
            self._last, self._stamp = pose, now
            self.reason = '已定位'
            return pose

        # 启动或已停手后，重新进行所有朝向的搜索；首次失败不改变 near，避免跳到远处相似街区。
        near = self.near if self._last is None else self._last[:2]
        reach = START_RADIUS if self._last is None else 18.
        crop = cv2.inpaint(gray, street.INSIDE-seen, 3, cv2.INPAINT_TELEA)
        hit = self.matcher.locate(crop, near, reach)
        # 全城搜索有地图边缘竞争者时，用独立地标核实。绝不只按最高分或上次点位放行。
        if (near is None and self.atlas and hit.reason == 'ambiguous' and hit.position is not None
                and hit.score >= .78 and hit.score-hit.runner_up >= .2 and hit.agree >= .9):
            hint = _landmarks(self.atlas(), gray, seen)
            if hint and dist(hint[0], hit.position) <= 2.:
                local = self.matcher.locate(crop, hint[0], 4.)
                if (local.ok and local.rotation is not None and dist(local.position, hit.position) <= 2.
                        and abs((local.rotation-hint[1]+180) % 360-180) <= 4):
                    hit = local
        self.score = hit.score
        if not hit.ok or hit.rotation is None:
            return self._reject(locate.REASONS.get(hit.reason, '底图未匹配') if not hit.ok else '朝向无法确定')
        candidate = (*hit.position, hit.rotation)
        pose, self.score = _fit(self.ground, picture, mask, candidate, 4.)
        if pose is None or (near is not None and dist(near, pose[:2]) > reach):
            return self._reject('落点或地形未通过复核')
        self._last, self._stamp, self._locked = pose, monotonic(), True
        self.reason = '等待第二帧确认'
        return None
