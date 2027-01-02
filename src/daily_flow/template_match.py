"""可独立调用的 OK FeatureSet 单目标匹配。"""
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

_RESIZED_CACHE_LIMIT = 64
_resized_cache: OrderedDict = OrderedDict()
_resized_lock = Lock()


def _resized_template(template, scale):
    key = (id(template), template.shape, template.dtype, scale)
    with _resized_lock:
        cached = _resized_cache.get(key)
        if cached is not None and cached[0] is template:
            _resized_cache.move_to_end(key)
            return cached[1]
    import cv2
    resized = cv2.resize(template, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    resized.setflags(write=False)
    with _resized_lock:
        _resized_cache[key] = (template, resized)
        if len(_resized_cache) > _RESIZED_CACHE_LIMIT:
            _resized_cache.popitem(last=False)
    return resized


@dataclass(frozen=True)
class Feature:
    name: str
    region: tuple[float, float, float, float]  # x0,y0,x1,y1

    @classmethod
    def auto(cls, name: str, left: float, top: float, right: float, bottom: float) -> 'Feature':
        """给短名加 sp_auto_ 前缀，将 1920×1080 的搜索区域换成 OK 的相对坐标。"""
        return cls('sp_auto_' + name, (left / 1920, top / 1080, right / 1920, bottom / 1080))


def valid_point(point):
    return (isinstance(point, tuple) and len(point) == 2
            and all(type(v) is int for v in point)
            and 0 <= point[0] < 1920 and 0 <= point[1] < 1080)


def unique_hit(frame, features, spec, threshold=.92, *, gray=False, scale=1.0, below=0, trim_right=0):
    """Only existing OK FeatureSet; no OCR, image saves, or diagnostic output.

    below、trim_right：跳过被遮住的上面几行或右边几列，返回的仍是整个图标的中心。"""
    if not features or not features.check_size(frame):
        return None
    feature = features.get_feature_by_name(frame, spec.name)
    if feature is None:
        return None
    x, y, r, b = spec.region
    h, w = frame.shape[:2]
    import cv2
    template = feature.mat
    options = {'use_gray_scale': True} if gray else {}
    if scale != 1.0:
        template = _resized_template(template, scale)
        options['template'] = template
    if below:
        below = round(below*scale)
        options['template'] = template = template[below:]
    if trim_right:
        trim_right = round(trim_right*scale)
        options['template'] = template = template[:, :-trim_right]
    if (template.shape[0] > (b-y)*h or template.shape[1] > (r-x)*w
            or max(v[0] for v in cv2.meanStdDev(template)[1]) < 5):
        raise RuntimeError('无效视觉模板')
    # Existing matcher receives normalized region; reject clipped/ambiguous results.
    hits = features.find_feature(frame, spec.name, threshold=threshold,
                                 x=x, y=y, to_x=r, to_y=b, limit=2, **options) or ()
    if len(hits) > 1:
        raise RuntimeError('视觉目标存在多个匹配')
    if not hits:
        return None
    hit = hits[0]
    if (hit.width <= 0 or hit.height <= 0 or
            not (x*w <= hit.x and hit.x+hit.width <= r*w and
                 y*h <= hit.y and hit.y+hit.height <= b*h)):
        return None
    cx, cy = hit.center()
    cx += trim_right/2
    cy -= below/2
    p = round(cx*1920/w), round(cy*1080/h)
    return p if valid_point(p) else None
