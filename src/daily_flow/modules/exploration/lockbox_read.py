"""觅闻锁箱的四轮盘和奖励栏。只读 FrameGate 归一化后的画面，复用任务的本地 OCR。"""
from collections import Counter
from dataclasses import dataclass
from math import isfinite
import re
from unicodedata import normalize

import cv2
import numpy as np


@dataclass(frozen=True)
class Dials:
    digits: str
    selected: int
    page = 'lockbox'


@dataclass(frozen=True)
class Payout:
    """只记录奖励首行两端的数量。数字本身不能判断物品名称或归属。"""
    first: int
    last: int


_CENTERS = (613, 853, 1108, 1349)


def _selected(frame):
    # 选中的一列有完整金色轮廓，不用亮度最高的单个数字定位。
    values = []
    for x in _CENTERS:
        patch = frame[458:654, x-48:x+48, :3]
        b, g, r = cv2.split(patch)
        values.append(int(np.count_nonzero((g > 160) & (r >= g) & (b < g))))
    peak = max(values)
    if 1100 < peak < 5400 and sum(values) - peak <= 150:
        return values.index(peak)
    return None


def _lines(ocr, blocks):
    result = ocr.ocr(blocks, det=False)
    rows = result[0] if result else None
    if not rows or len(rows) != len(blocks):
        return []
    return [(normalize('NFKC', text).strip(), score) if isinstance(text, str) and
            isfinite(score) and 0 <= score <= 1 else ('', 0.) for text, score in rows]


def _read_dials(frame, ocr, selected):
    blocks = [frame[926:963, 1761:1865], frame[975:1008, 1762:1822]]
    blocks.extend(frame[y-14:y+14, x-14:x+14] for y in (947, 991) for x in (1706, 1742))
    # 单字识别易把 1 和按键框混淆。只拼接中排四个数，在两种字符宽度下检查一致性。
    for w, h in ((26, 34), (23, 34)):
        row = np.hstack([frame[562-h:562+h, x-w:x+w, 0] for x in _CENTERS])
        for gray in (np.clip(255. - row * 3.35, 0, 255), np.where(row >= 50, 0, 255)):
            line = cv2.copyMakeBorder(gray.astype('uint8'), 6, 6, 10, 10, cv2.BORDER_CONSTANT, value=255)
            blocks.append(cv2.cvtColor(line, cv2.COLOR_GRAY2BGR))
    rows = _lines(ocr, blocks)
    if [s for s, score in rows[:2] if score >= .90] != ['选择密码', '切换']:
        return None
    if ''.join(s for s, score in rows[2:6] if score >= .65) != 'WSAD':
        return None
    votes = Counter(s for s, score in rows[6:] if score >= .80 and re.fullmatch('[0-9]{4}', s))
    if len(votes) == 1 and sum(votes.values()) >= 3:
        return Dials(next(iter(votes)), selected)
    return None


def read(frame, ocr):
    """返回盘面或本次观察到的六列奖励。未知布局绝不用于按键。"""
    if getattr(frame, 'shape', ()) not in ((1080, 1920, 3), (1080, 1920, 4)) or frame.dtype != np.uint8:
        return None
    image = frame[:, :, :3]
    selected = _selected(image)
    if selected is not None:
        return _read_dials(image, ocr, selected)
    rows = _lines(ocr, [image[588:624, 916:1000], image[705:739, 675:714], image[705:739, 1243:1309]])
    if not rows or rows[0][0] != '已获得' or any(score < .90 for _, score in rows):
        return None
    if not all(re.fullmatch('[1-9][0-9]{0,4}', s) for s, _ in rows[1:]):
        return None
    return Payout(int(rows[1][0]), int(rows[2][0]))
