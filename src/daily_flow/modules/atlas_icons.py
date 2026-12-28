"""在已定位的大地图上复核图标。形状和颜色都对上才判断图钉状态。"""
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

OPEN = '图钉已开启'
CLOSED = '图钉未开启'
OTHER = '入口可见，需核对快速移动'
UNKNOWN = '未辨认'
PIN = 'T_Navigation_Transmission_Open'
LOCK = 'T_Navigation_Transmission_Close'


@lru_cache(maxsize=96)
def _picture(root, name):
    if not re.fullmatch(r'T_Navigation_[A-Za-z0-9_]+', name):
        return None
    paths = list(Path(root).glob('*/图片/'+name+'__*.png'))
    if len(paths) != 1 or paths[0].stat().st_size > 2000000:
        return None
    image = cv2.imdecode(np.frombuffer(paths[0].read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    if image is not None and image.ndim == 3 and image.shape[2] == 4:
        return image


@lru_cache(maxsize=96)
def shapes(root, name):
    image = _picture(root, name)
    if image is None:
        return []
    out = []
    # 先预乘 alpha，避免透明边缘的颜色参与缩放。
    alpha = image[..., 3:4].astype(np.float32)/255
    rgba = np.concatenate([image[..., :3]*alpha, alpha], axis=2)
    for width in range(32, 130):
        height = round(width*image.shape[0]/image.shape[1])
        a = cv2.resize(rgba, (width, height), interpolation=cv2.INTER_LINEAR if width % 4 else cv2.INTER_AREA)
        x, y, w, h = cv2.boundingRect((a[..., 3] > .25).astype('uint8'))
        if not w or not h:
            continue
        part = a[y:y+h, x:x+w]
        ref = (part[..., :3]+105*(1-part[..., 3:4])).clip(0, 255).astype(np.uint8)
        valid = part[..., 3] > .68
        if valid.sum() < 35:
            continue
        out.append((cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY), valid, width//2-x, height//2-y))
    return out


def recognize(root, frame, target, predicted, radius=15):
    """投影位置附近局部匹配，返回状态与图标中心。未确认时绝不回退到盲点。"""
    pin = target['kind'] == 'pin'
    name = PIN if pin else target.get('icon') or ''
    px, py = (round(k) for k in predicted)
    bgr = frame[:, :, :3]
    best, at, tint = .0, None, 0
    for template, mask, dx, dy in shapes(root, name):
        h, w = template.shape
        x, y = px-radius-dx, py-radius-dy
        scan = bgr[y:y+h+radius*2, x:x+w+radius*2]
        if scan.shape[:2] != (h+radius*2, w+radius*2):
            continue
        score = cv2.matchTemplate(cv2.cvtColor(scan, cv2.COLOR_BGR2GRAY), template, cv2.TM_CCOEFF_NORMED)
        _, value, _, (i, j) = cv2.minMaxLoc(score)
        if value > best:
            sample = scan[j:j+h, i:i+w][mask].astype(np.float32)
            tint = np.mean(sample[:, 0]-sample[:, 2])
            best, at = value, (x+i+dx, y+j+dy)
    if best < (.64 if pin else .69):
        return UNKNOWN, None
    if not pin:
        return OTHER, at
    if tint >= 26:
        return OPEN, at
    if abs(tint) <= 13:
        return CLOSED, at
    return UNKNOWN, None
