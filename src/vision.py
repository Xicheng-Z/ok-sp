"""截图副本的 UID 遮挡和 OCR 文本清理。"""
from collections.abc import Iterable

# 简中 PC 身份区（识别坐标 1920×1080，右、下不含）：仅左下 UID。
IDENTITY_BOXES = ((0, 995, 530, 1080),)


def _place(box, x, y, w, h):
    """识别坐标区域放进有效画面 (x, y, w, h) 后完整覆盖它的客户区整数区域。"""
    l, t, r, b = box
    return x + l*w//1920, y + t*h//1080, x + (r*w + 1919)//1920, y + (b*h + 1079)//1080


def _picture_extent(lines):
    """估算有图像内容的行段。只在中部取样，避免 UID 和两侧边框干扰。"""
    import numpy as np
    n = lines.shape[1]
    band = lines[:, n//4:3*n//4]
    # 排除留边上孤立的亮点和细字。暗场允许较小的色差，灰色留边容忍压缩噪声。
    a = band[:, :-2:6]
    sample = np.minimum(np.minimum(a, band[:, 1:-1:6]), band[:, 2::6])
    low, high = sample.min(axis=1), sample.max(axis=1)
    spread = (high - low).max(axis=1)
    dark = (high.max(axis=1) <= 24) & (low.min(axis=1) < 5)
    textured = spread > np.where(dark, 8, 16)
    starts = np.flatnonzero(textured[:-2] & textured[1:-1] & textured[2:])
    if starts.size:
        return int(starts[0]), int(starts[-1]) + 3
    return None


def _uid_viewport(frame):
    """只用于截图副本，不改变输入和识别侧的有效区域。每次从当前帧定位。"""
    from src.resolution import MIN_SIZE, Viewport, _aspect_16_9, detect_content_area
    h, w = frame.shape[:2]
    full = (0, 0, w, h)
    if min(h, w) < 32 or frame.dtype.name != 'uint8':
        return full
    rgb = frame[..., None] if frame.ndim == 2 else frame[..., :3]
    area, _ = detect_content_area(frame)
    # 黑边中有亮边、文字或灰底时，检测器可能把留边当成画面。
    rows = _picture_extent(rgb)
    cols = _picture_extent(rgb.swapaxes(0, 1))
    if area is None and not rows and not cols:
        return full
    top, bottom = rows or (0, h)
    left, right = cols or (0, w)
    width, height = right - left, bottom - top
    # 4K 客户区内的 720p 有效画面不足半幅。按支持的最小画面限制，
    # 避免把任意一小块有纹理的面板当成整幅游戏画面。
    if (width >= min(w//2, MIN_SIZE[0]) and height >= min(h//2, MIN_SIZE[1])
            and _aspect_16_9(width, height) and (width, height) != (w, h)):
        return left, top, width, height
    if area and area != full:
        return area
    # 非标准比例使用项目已有的居中识别坐标，避免将 UID 误投到外层留边。
    if not _aspect_16_9(w, h):
        try:
            return Viewport.full((w, h)).reference_rect()
        except RuntimeError:
            pass
    return full


def private_screenshot(frame):
    """保留每一页的截图和预览，只在副本上遮挡左下 UID。无法定位时按当前帧尺寸换算。"""
    if frame is None:
        return None
    masked = frame.copy()
    if not frame.size or frame.ndim not in (2, 3):
        return masked
    try:
        area = _uid_viewport(frame)
    except Exception:
        # 保存钩子失败时也不能把原图直接交还给框架。
        area = (0, 0, frame.shape[1], frame.shape[0])
    for box in IDENTITY_BOXES:
        l, t, r, b = _place(box, *area)
        block = masked[t:b, l:r]
        block[...] = 0
        if masked.ndim == 3 and masked.shape[2] == 4:
            block[:, :, 3] = 255
    return masked


def recognized_text(boxes: Iterable[object] | None) -> list[str]:
    result = []
    for box in boxes or ():
        value = getattr(box, 'name', None)
        if isinstance(value, str) and value.strip():
            result.append(value.strip())
    return result
