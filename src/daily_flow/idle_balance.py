"""读取空闲行程和精力的余额与上限，不判定扣减或到账。"""
from unicodedata import normalize

from src.daily_observation import Balance, parse_balance  # noqa: F401  各玩法从这里取

AREA = (1736, 40, 1842, 83)
CONFIDENCE = .90


def _parse_idle(text):
    clean = normalize('NFKC', text or '').strip()
    if clean.endswith('+'):
        clean = clean[:-1].rstrip()
    return parse_balance(clean, digits=4)


def _same_row(lines):
    """要求带框精读的坐标有效（非退化多边形）且多框位于同一水平行，禁止把不同行的数字与分母拼成余额。"""
    spans = []
    for pts, _ in lines:
        if not pts or any(len(p) < 2 for p in pts):
            return False
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        lo, hi = min(ys), max(ys)
        if max(xs) <= min(xs) or hi <= lo:
            return False
        spans.append(((lo + hi) / 2, hi - lo, lo, hi))
    for i, (cy1, h1, lo1, hi1) in enumerate(spans):
        for cy2, h2, lo2, hi2 in spans[i + 1:]:
            min_h = min(h1, h2)
            overlap = min(hi1, hi2) - max(lo1, lo2)
            if abs(cy1 - cy2) > min_h * .5 or overlap < min_h * .5:
                return False
    return True


def read_idle_balance(frame, task):
    # 扣减后的行程在录像中只出现 9 帧，先 2 倍放大走单行识别；未过线时对同一裁图做带框精读，仍逐框要求 >= 0.90。
    import cv2
    import numpy as np

    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] < 3:
        return None
    x0, y0, x1, y1 = AREA
    if frame.shape[0] < y1 or frame.shape[1] < x1:
        return None
    crop = cv2.resize(frame[y0:y1, x0:x1, :3], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    engine = task.executor.ocr_lib('default')
    result = engine.ocr(crop, det=False)
    answers = (result[0] if result else None) or ()
    if len(answers) == 1:
        text, score = answers[0]
        if score >= CONFIDENCE:
            balance = _parse_idle(text)
            if balance is not None:
                return balance
    boxed = engine.ocr(crop)
    lines = (boxed[0] if boxed else None) or ()
    if not lines or any(not (score >= CONFIDENCE) for _, (_, score) in lines) or not _same_row(lines):
        return None
    ordered = sorted(lines, key=lambda line: min(p[0] for p in line[0]))
    return _parse_idle(' '.join(text.strip() for _, (text, _) in ordered))
