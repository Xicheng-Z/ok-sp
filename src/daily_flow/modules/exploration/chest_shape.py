"""普通箱画面候选的离线实验。光柱只是搜索线索，缺少完整轮廓时不外推边界。"""
import cv2
import numpy as np


def _spots(frame):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.ndim != 3
            or frame.shape[1] != 1920 or not 900 <= len(frame) <= 1080 or frame.shape[2] not in (3, 4)):
        return np.empty((0, 2))
    # 先去掉提示行和常驻图标。粒子要与背景分离，整片亮墙不计。
    dots = cv2.inRange(frame[:, :, :3], (224, 224, 224), (255, 255, 255))
    dots[:340] = dots[:, :340] = dots[:, 1625:] = dots[470:660, 880:1400] = 0
    _, _, stats, centers = cv2.connectedComponentsWithStats(dots)
    return centers[(stats[:, 4] >= 3) & (stats[:, 4] <= 65) & (stats[:, 2:4].max(axis=1) <= 12)]


def lights(frame: np.ndarray) -> tuple[tuple[int, int], ...]:
    """找下半屏被白色粒子围绕的窄亮带。允许录像切掉底部，仅供诊断。"""
    return _lights(frame, _spots(frame))


def _lights(frame, spots):
    if not 7 <= len(spots) <= 600:
        return ()
    # 每隔 20 像素测一条横截面，中央须连续亮于两侧。允许一处短暂断开。
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    samples = cv2.resize(gray[:len(gray)//20*20], (192, len(gray)//20), interpolation=cv2.INTER_AREA)
    blur = cv2.GaussianBlur(samples.astype(np.float32), (5, 1), 0)
    mid = blur[:, 12:-12]
    peak = (mid - np.maximum(blur[:, :-24], blur[:, 24:]) > 45) & (mid > 105)
    runs = cv2.boxFilter(peak.astype(np.uint8), -1, (1, 7), normalize=False, borderType=cv2.BORDER_CONSTANT)
    hits = []
    for row, column in zip(*np.where(runs >= 6)):
        x, y = int(column * 10 + 125), int(row * 20 + 10)
        if not 360 < x < 1610 or y < 460:
            continue
        nearby = spots[(abs(spots[:, 0] - x) < 185) & (abs(spots[:, 1] - y) < 180)]
        # 人物衣服上一排亮扣加一个远点也会横跨光柱，要求两侧和纵向均有分布。
        if (len(nearby) >= 7 and np.ptp(nearby[:, 1]) >= 90 and len(np.unique(nearby[:, 1] // 40)) >= 4
                and sum(nearby[:, 0] < x - 30) >= 2 and sum(nearby[:, 0] > x + 30) >= 2):
            hits.append((x, y))
    # 合并同一条光柱的响应。不能只取最亮的一根。
    groups = []
    for x, y in sorted(hits):
        if not groups or x - groups[-1][0][0] > 120:
            groups.append([])
        groups[-1].append((x, y))
    return tuple((int(np.median([x for x, _ in group])), max(y for _, y in group)) for group in groups)


def _outline(contour, gray, light):
    x, y, w, h = cv2.boundingRect(contour)
    lx, ly = light
    if (not 120 <= w <= 480 or not 85 <= h <= 360 or not 1.05 <= w/h <= 2.8
            or not x + .23*w < lx < x + .77*w or not ly - .20*h < y <= ly + 185
            or y + h > 1030 or x < 340 or x + w >= 1625
            or (x < 1400 and x + w > 880 and y < 660)
            or not .68 <= cv2.contourArea(contour)/(w*h) <= .99):
        return False
    # 上沿两侧向下弯，底边近水平，不能是矩形灯牌或一段孤立的弧。
    xx, yy = contour[:, 0, :].T - np.array([[x], [y]])
    parts = [yy[(xx >= w*a) & (xx <= w*b)] for a, b in ((.05, .15), (.4, .6), (.85, .95))]
    if any(not len(part) for part in parts):
        return False
    left, middle, right = parts
    if (middle.min() > .06*h or min(left.min(), right.min()) < .07*h
            or max(left.min(), right.min()) > .45*h or min(p.max() for p in parts) < .91*h):
        return False
    # 寻找横跨箱身的盖缝。上沿、底边本身不能充当盖缝。
    body = gray[y:y+h, x+w//8:x+w-w//8]
    dy = cv2.Sobel(cv2.GaussianBlur(body, (5, 5), 0), cv2.CV_32F, 0, 1)
    seam = cv2.dilate(abs(dy), np.ones((5, 1), np.uint8))
    return bool(np.max((seam[h//3:3*h//4] > 65).mean(axis=1)) > .66)


def _full(frame):
    return (isinstance(frame, np.ndarray) and frame.dtype == np.uint8
            and frame.shape in ((1080, 1920, 3), (1080, 1920, 4)))


def candidate(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """仅在全尺寸画面找到唯一、闭合且远离界面的候选时返回 (x,y,w,h)。不判断归属和免费。"""
    if not _full(frame):
        return None
    spots = _spots(frame)
    points = _lights(frame, spots)
    if len(points) != 1:
        return None
    # 第二根光柱在亮背景上可能没有足够反差，远处还有另一簇粒子就不选。
    other = spots[abs(spots[:, 0] - points[0][0]) > 200]
    for x in range(340, 1625, 150):
        group = other[(other[:, 0] >= x) & (other[:, 0] < x + 300)]
        if len(group) >= 7 and np.ptp(group[:, 1]) >= 90:
            return None
    boxes = _boxes(frame, points[0])
    return next(iter(boxes)) if len(boxes) == 1 else None


def remains(frame: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """按下后，光柱散去但原位仍有箱形轮廓，也不能作空地。"""
    if not _full(frame):
        return True
    x, y, w, _ = box
    dots = _spots(frame)
    return len(dots) > 600 or bool(_lights(frame, dots) or _boxes(frame, (x + w//2, y)))


def _boxes(frame, point):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 110)
    joined = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    outlines, _ = cv2.findContours(joined, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    # 画面中的墙、窗会围住目标。遍历内层轮廓，同一道边的内外响应只计一次。
    return {cv2.boundingRect(c) for c in outlines if _outline(c, gray, point)}
