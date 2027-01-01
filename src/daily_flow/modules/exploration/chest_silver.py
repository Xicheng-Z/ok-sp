"""草地上的银色箱体。只读 1920×1080，要求完整底边、独立光柱和可辨的盖缝。"""
import cv2
import numpy as np

from . import chest_shape


def _bodies(frame):
    # 从提示下方找低饱和的金属外壳。去掉旋转亮片，再合并被装饰线分开的两块。
    b, g, r = cv2.split(frame[610:, 340:1625, :3].astype(np.int16))
    shell = ((g-b <= 21) & (g-r <= 10) & (abs(b-r) <= 28) & (np.maximum(b, r)-g <= 12)
             & (g >= 20) & (g < 198)).astype(np.uint8)
    for op, width in ((cv2.MORPH_OPEN, 29), (cv2.MORPH_CLOSE, 23)):
        shell = cv2.morphologyEx(shell, op, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width, width)))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(shell)
    for index, row in enumerate(stats[1:], 1):
        x, y, w, h, area = map(int, row)
        if (area < 22000 or not 230 <= w <= 475 or x == 0 or x+w == shell.shape[1]
                or y+h > shell.shape[0]-20):
            continue
        mask = labels[y:y+h, x:x+w] == index
        # 光柱可能与上沿连成一片，底边往上量两肩宽度，拒绝直立遮挡物。
        rows = mask.sum(axis=1)
        wide = np.flatnonzero(rows >= .46*w)
        if len(wide) and .49*w < h-wide[0] < .85*w:
            yield x+340, y+h+610, w, y+int(wide[0])+610, mask[wide[0]:]


def _lid(frame, light, body):
    x, bottom, w, shoulder, mask = body
    lx, y = light
    h = bottom-y
    if (not .38*w < lx-x < .66*w or not .52*w < h < .90*w or not 0 <= shoulder-y < .19*w
            or y < 660 or not .55 < mask.mean() < .86):
        return None
    # 盖上宽、中部饱满、底部收窄。中间不应被手臂切断。
    mid = mask[len(mask)//3:len(mask)//2, w//5:-w//5]
    if mid.mean() < .96 or mask[-len(mask)//10:].mean() > .55:
        return None
    gray = cv2.cvtColor(frame[y:bottom, x:x+w], cv2.COLOR_BGR2GRAY)
    cap = gray[h//4:h//2, w//4:3*w//4]
    base = gray[2*h//3:4*h//5, w//3:2*w//3]
    if cap.mean() < base.mean()+38 or base.mean() > 85 or cap.std() < 14:
        return None
    # 两边盖缝向中心下斜，积累纵向梯度，不能由几颗高光凑出。
    edges = abs(cv2.Sobel(cv2.GaussianBlur(gray, (5, 5), 0), cv2.CV_32F, 0, 1))
    edges = cv2.dilate(edges, np.ones((7, 1), np.uint8))
    for side in (edges, edges[:, ::-1]):
        cols = np.arange(w//10, w*4//10)
        starts = np.arange(h//5, h//2)[:, None]
        if not any((side[starts+(cols*slope).astype(int), cols] > 55).mean(axis=1).max() > .62
                   for slope in (.2, .35, .5)):
            return None
    return x, y, w, h


def silver_candidate(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """只给出候选，不推断普通箱、可交互、免费或无人遮挡。"""
    if not chest_shape._full(frame):
        return None
    spots = chest_shape._spots(frame)
    lights = chest_shape._lights(frame, spots)
    if len(lights) != 1:
        return None
    # 第二处被弱化的光柱。粒子在相邻区域也须分布到四个高度，避免把一行界面文字当成第二簇。
    other = spots[abs(spots[:, 0] - lights[0][0]) > 200]
    for left in range(340, 1625, 150):
        strip = other[(other[:, 0] >= left) & (other[:, 0] < left + 300), 1]
        for top in range(340, 1080, 120):
            group = strip[(strip >= top) & (strip < top + 360)]
            if len(group) >= 7 and np.ptp(group) >= 90 and len(np.unique(group // 40)) >= 4:
                return None
    if chest_shape._boxes(frame, lights[0]):
        return None  # 不在有另一类候选的画面选择银箱
    bodies = list(_bodies(frame))
    if len(bodies) != 1:
        return None
    return _lid(frame, lights[0], bodies[0])
