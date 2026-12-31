"""通过 ok-script 读取局部文字；保留既有裁图及规范化规则。"""
import re
import weakref
from unicodedata import normalize


_kept = None, {}, {}   # 画面、这张上认过的、上一张上认过的：位置 → (那一块画面, 文字)
UID_AREA = (25, 1045, 215, 1075)


def uid(frame, task):
    """左下角的 UID。直接用识别引擎：task.ocr 读到的字会留在识别框里，画进诊断截图和悬浮层，遮挡就白做了。"""
    if frame is None:
        return None
    crop = crop_region(frame, UID_AREA, scale=2)
    if not getattr(crop, 'size', 0):
        return None
    result = task.executor.ocr_lib('default').ocr(crop)
    lines = sorted((result[0] if result else None) or (), key=lambda line: line[0][0][0])
    text = ''.join(norm(text) for _, (text, sure) in lines if sure >= .8)
    found = re.fullmatch(r'UID\D?([0-9]{6,24})', text)
    return found[1] if found else None


def keep(frame):
    """接下来几步都看这一张画面：同一处只认一次字，和上一张一模一样的地方也不重认。换了画面要重新调用。"""
    global _kept
    # 只保留区域副本，不因识别缓存延长整帧及其底层截图的生命周期。
    try:
        current = weakref.ref(frame)
    except TypeError:
        current = frame
    _kept = current, {}, _kept[1]
    return frame


def blank_hint(text, expected):
    """「点击空」和末尾的「关闭」或「继续」要读对，中间最多错一个字。"""
    return (len(text) == len(expected) and text.startswith('点击空') and text.endswith(expected[-2:])
            and sum(a != b for a, b in zip(text[3:-2], expected[3:-2])) <= 1)


def norm(text):
    """NFKC 归一化并去掉所有空白。"""
    return ''.join(normalize('NFKC', text).split())


def crop_region(frame, area, *, scale=1):
    """裁出三通道区域；scale != 1 时按 INTER_CUBIC 缩放。"""
    x0, y0, x1, y1 = area
    crop = frame[y0:y1, x0:x1, :3]
    if scale != 1 and getattr(crop, 'size', 0):
        import cv2
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return crop


def _tilt_crop(frame, area, tilt):
    """裁出比 area 大一圈的画面并转平。越出画面的那一圈用边缘像素补齐，旋转后四角不会缺。"""
    import cv2
    x0, y0, x1, y1 = area
    rim = 40  # 多取一圈再转，四角不会缺
    left, top = max(0, x0 - rim), max(0, y0 - rim)
    right, bottom = min(frame.shape[1], x1 + rim), min(frame.shape[0], y1 + rim)
    crop = frame[top:bottom, left:right, :3]
    if not crop.size:
        return frame[y0:y1, x0:x1, :3]  # 整块都在画面外：没有可转的画面
    pads = (top - (y0 - rim), y1 + rim - bottom, left - (x0 - rim), x1 + rim - right)
    if any(pads):
        crop = cv2.copyMakeBorder(crop, *pads, cv2.BORDER_REPLICATE)
    size = crop.shape[1::-1]
    return cv2.warpAffine(crop, cv2.getRotationMatrix2D((size[0]/2, size[1]/2), -tilt, 1), size)[rim:-rim, rim:-rim]


def read(frame, task, area, *, scale=1, tilt=0, threshold=.8):
    """一小块里的文字：[(去空白的文字, 中心点)]。tilt 为字往右上斜多少度，转平后再读，中心点也是转平后的。"""
    x0, y0, x1, y1 = area
    crop = _tilt_crop(frame, (x0, y0, x1, y1), tilt) if tilt else crop_region(frame, (x0, y0, x1, y1), scale=scale)
    if not getattr(crop, 'size', 0):
        return []
    if tilt and scale != 1:
        import cv2
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    boxes = task.ocr(frame=crop, threshold=threshold, log=False, screenshot=False)
    return [(re.sub(r'\s', '', b.name), (round(x0 + (b.x + b.width/2)/scale), round(y0 + (b.y + b.height/2)/scale)))
            for b in boxes or ()]


def find(frame, task, area, name, **options):
    """唯一含有这几个字的位置。图标有时被读成一个字粘在前后，所以不要求整句相同。"""
    points = [point for text, point in read(frame, task, area, **options) if name in text]
    return points[0] if len(points) == 1 else None


def read_region_words(frame, task, x, y, r, b):
    import numpy as np
    kept, known, before = _kept
    area, part = (x, y, r, b), frame[y:b, x:r, :3]
    if isinstance(kept, weakref.ReferenceType):
        kept = kept()
    if frame is not kept:
        return _words(part, task)
    if area not in known:
        old = before.get(area)
        same = False
        if old is not None and old[0].shape == part.shape:
            if part.dtype == old[0].dtype == np.uint8 and part.size and part.strides[1:] == (3, 1):
                import cv2
                # 全部通道的绝对差之和为零才复用，任一像素变化都重新识别。
                same = cv2.norm(old[0], part, cv2.NORM_L1) == 0
            else:
                same = np.array_equal(old[0], part)
        known[area] = old if same else (part.copy(), _words(part, task))
        before.pop(area, None)
    return known[area][1]


def region_text(frame, task, box):
    """读取一块区域的规范文字并拼成一整串；复用 read_region_words 的同帧缓存。"""
    return ''.join(read_region_words(frame, task, *box))


def _order_words(words):
    items = list(words or ())
    if len(items) < 2 or not all(hasattr(w, 'x') and hasattr(w, 'y') and hasattr(w, 'height') for w in items):
        return items
    rows = []
    for w in sorted(items, key=lambda w: (w.y + w.height / 2, w.x)):
        cy, band = w.y + w.height / 2, w.height * .5
        if rows and abs(cy - rows[-1][0]) <= max(rows[-1][1], band):
            rows[-1][2].append(w)
        else:
            rows.append((cy, band, [w]))
    return [w for _, _, row in rows for w in sorted(row, key=lambda w: (w.x, w.y))]


def _words(part, task):
    import cv2
    if not getattr(part, 'size', 0):
        return ()
    crop = cv2.resize(part, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    words = task.ocr(frame=crop, threshold=.75, log=False, screenshot=False)
    return tuple(norm(w.name) for w in _order_words(words))


# 地图右侧详情的地区行：从定位图标右边读起；下边不含那行装饰小字，它在 2K 窗口里会多读出一个「L08」。
PLACE_LINE = 1412, 112, 1640, 151


def region_is(frame, task, area, text):
    """这一块读出来拼在一起正好是 text。识别图差一点不到门槛时再看一眼用，不降门槛；没有文字识别时算没读到。"""
    return bool(text) and callable(getattr(task, 'ocr', None)) and region_text(frame, task, area) == text
