"""红藤手牌、点选与取消的画面核验。输入是 OK 归一化后的 BGR 客户区。

移植自 silverpalace-auto/recog.py，cb9afc49b2a3a82a46810cbf821d21b014a68244。
Copyright (c) 2026 Gloaming02. MIT，见 licenses/silverpalace-auto-MIT.txt。
只使用本项目清单内的牌角；普通、抬起各有一套实测尺寸，无需学习或生成模板。
"""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from src.daily_flow.modules.vine_rules import MASKED, RANKS


HAND_COUNTS = (8, 9, 11)


def _slot_x(count, i):
    if count == 11:
        # 上游 v1.0.20 的 before/raised 两张实机图；本项目自有模板复读。
        return round(534 + 80.1*i)
    return 546 + 110*i if count == 8 else 534 + 98*i


def card_center_x(count, i):
    return _slot_x(count, i)+35


def _layout(band, count):
    """按亮带估计重叠间距。牌数以牌桌 8/8、9/9 为准，不从上一手继承。"""
    import numpy as np

    columns = np.flatnonzero((band[:, 300:1700] > 215).sum(axis=0) > 60) + 300
    if not len(columns):
        return ()
    span = int(columns[-1] - columns[0]) + 1
    pitch = 110 if abs(span - count*110) <= 10 else (span - 110) / (count - 1)
    lefts = [round(int(columns[0]) + i*pitch) for i in range(count)]
    # 首尾灰纹截短亮带，背景亮块也可能拉宽亮带。此时逐格按本地布局找牌头，
    # 不能把剩下的可见牌挪到其他格，也不能改变点击坐标。
    anchors = [_slot_x(count, i)-16 for i in range(count)]
    if any(abs(left-base) > 12 for left, base in zip(lefts, anchors)):
        lefts = anchors
    return [_card_top(band, left) for left in lefts]


@lru_cache(maxsize=1)
def _templates():
    """仅缓存二值牌角。缺失任一点数时，不能用最相近的其他点数替代。"""
    import cv2
    import numpy as np

    assets = Path(__file__).resolve().parents[3] / 'assets'
    templates = {'r': {}, 's': {}}
    try:
        for line in (assets / 'templates.sha256').read_text(encoding='utf8').splitlines():
            digest, name = line.split()
            key = name.removeprefix('sp_auto_vine_').split('_')[0]
            if (not name.startswith('sp_auto_vine_') or len(key) != 2
                    or key[0] not in templates or key[1] not in RANKS):
                continue
            raw = (assets / 'templates' / name).read_bytes()
            if sha256(raw).hexdigest() != digest:
                return None
            gray = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
            if gray is None or gray.shape != ((31, 32) if key[0] == 'r' else (36, 37)):
                return None
            glyph = (gray < 110).astype(np.uint8)
            if glyph.min() == glyph.max():
                return None
            templates[key[0]][key[1]] = glyph
    except (OSError, ValueError, cv2.error):
        return None
    if all(len(group) == len(RANKS) for group in templates.values()):
        return templates


# 「弃牌」两字的局部复核（#187）。按钮半透明，角色的亮色袖口会透过来，整块模板得分随底色下降。
# 这里只比较笔画边缘的方向和位置：缓变的底色几乎没有梯度，不影响结果；两字分别核对，取较差的一个，
# 所以同样含「牌」字的「出牌」不能顶替。合成对照见 tasks/187-vine-discard/HANDOFF.md。
DISCARD_AT = (650, 675)              # 模板原位置，也是 1080p 下的按钮文字位置
DISCARD_ROWS = (4, 28)               # 模板内两字所在的行
DISCARD_COLUMNS = ((5, 28), (27, 50))  # 「弃」「牌」各自的列
DISCARD_SHIFT = 3                    # 允许的位移（像素）；两字的位移还须一致（相差不超过 1）
DISCARD_EDGE = .55                   # 边缘相关度下限。合成正例最低约 .57、中位约 .92，「出牌」等反例最高约 .42
DISCARD_CONTRAST = .30               # 笔画对比度相对模板的下限，排除几乎淡出的按钮


def _edges(image):
    import cv2

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return cv2.merge([cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)])


@lru_cache(maxsize=1)
def _discard_glyphs():
    """清单内「弃牌」模板的两字边缘。文件缺失或校验不符时返回 None，局部复核随之不成立。"""
    import cv2
    import numpy as np

    assets = Path(__file__).resolve().parents[3] / 'assets'
    name = f'sp_auto_vine_discard_1920x1080_{DISCARD_AT[0]}_{DISCARD_AT[1]}.png'
    try:
        raw = (assets / 'templates' / name).read_bytes()
        if f'{sha256(raw).hexdigest()}  {name}' not in (
                assets / 'templates.sha256').read_text(encoding='utf8').splitlines():
            return None
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape != (35, 52, 3):
            return None
        edges = _edges(image)
    except (OSError, ValueError, cv2.error):
        return None
    return tuple(edges[slice(*DISCARD_ROWS), slice(*columns)].copy() for columns in DISCARD_COLUMNS)


def discard_lettering(frame):
    """返回 (边缘相关度, 相对对比度)，均取两字中较差者；画面或模板不可用、两字错位时返回 None。"""
    import cv2
    import numpy as np

    if (not isinstance(frame, np.ndarray) or frame.shape not in ((1080, 1920, 3), (1080, 1920, 4))
            or frame.dtype != np.uint8):
        return None
    glyphs = _discard_glyphs()
    if not glyphs:
        return None
    left, top = DISCARD_AT
    pad = DISCARD_SHIFT + 1  # 多取一像素，Sobel 的边界外推不进入比较
    edges = _edges(frame[top+DISCARD_ROWS[0]-pad:top+DISCARD_ROWS[1]+pad, left-pad:left+52+pad, :3])
    found = []
    for (first, last), glyph in zip(DISCARD_COLUMNS, glyphs):
        area = edges[1:-1, first+1:last+2*pad-1]
        scores = cv2.matchTemplate(area, glyph, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        patch = area[y:y+glyph.shape[0], x:x+glyph.shape[1]]
        found.append((score, float((patch*glyph).sum() / (glyph*glyph).sum()), x, y))
    one, two = found
    if abs(one[2]-two[2]) > 1 or abs(one[3]-two[3]) > 1:
        return None
    return min(one[0], two[0]), min(one[1], two[1])


def discard_confirmed(frame) -> bool:
    seen = discard_lettering(frame)
    return seen is not None and seen[0] >= DISCARD_EDGE and seen[1] >= DISCARD_CONTRAST


def _card_top(band, left):
    """检测连续亮边和牌身。只查两个已知牌位附近，排除上方亮按钮。"""
    import numpy as np

    rows = (band[:100, left+52:left+83] > 215).mean(axis=1) > .8
    runs = rows[:-3] & rows[1:-2] & rows[2:-1] & rows[3:]
    for y in np.flatnonzero(runs):
        if (band[y:y+150, left+8:left+100] > 200).mean() > .5:
            # 背景亮线不能代替白色牌头。假亮边之后仍需找到真实牌面。
            if (band[y:y+40, left+8:left+83] > 200).mean() >= .7:
                return 720 + int(y)


def _rank_scores(gray, templates):
    import cv2
    import numpy as np

    glyph = (gray < 110).astype(np.uint8)
    return sorted(((cv2.matchTemplate(glyph, t, cv2.TM_CCOEFF_NORMED).max(), r)
                   for r, t in templates.items()), reverse=True)


def _rank(frame, x, y, templates):
    """按本地牌角尺寸留出偏移余量，复核最高分与次高分的间隔。"""
    import cv2
    import numpy as np

    gray = cv2.cvtColor(frame[y-28:y+29, x-33:x+32, :3], cv2.COLOR_BGR2GRAY)
    scores = _rank_scores(gray, templates)
    score, rank = scores[0]
    gap = score - scores[1][0]
    if gap >= .15 and score >= .65:
        score = max(score, .85)
    if score >= .8 and scores[1][0] < .8:
        return rank
    # 鼠标悬停会使未选牌略微倾斜。只按可见白边估计一次角度，不遍历角度猜点数。
    if y != 827 or score < .70 or gap < .05 or scores[1][0] >= .8:
        return None
    edge = frame[793:820,x:x+72,:3].min(axis=2) > 215
    heights = edge.argmax(axis=0)
    valid = (heights >= 5) & (heights <= 25)
    if valid.sum() < 66:
        return None
    slope = (np.median(heights[-12:])-np.median(heights[:12])) / 60
    intercepts = heights - slope*np.arange(72)
    if not .03 <= abs(slope) <= .16 or np.std(intercepts[valid]) > 1.4:
        return None
    rotation = cv2.getRotationMatrix2D((33,28), round(np.degrees(np.arctan(slope))), 1)
    upright = cv2.warpAffine(gray, rotation, (65,57), borderMode=cv2.BORDER_REPLICATE)
    corrected = _rank_scores(upright, templates)
    if (corrected[0][1] == rank and corrected[0][0] >= .78 and corrected[0][0] > score
            and corrected[1][0] < .8 and corrected[0][0] - corrected[1][0] >= .08):
        return rank


def _suit(frame, x, y):
    """保留本地颜色票数和领先幅度，并用上游 HSV 分区排除冲突。"""
    import cv2

    area = frame[y+21:y+110, x+5:x+77, :3]
    b, g, r = cv2.split(area.astype('int16'))
    counts = sorted((int(mask.sum()), name) for mask, name in (
        ((r-b > 38) & (r-g > 37), 'R'), ((g-r > 21) & (g-b > 7), 'G'),
        ((b-r > 28) & (b-g > 17), 'B'), ((r-b > 40) & (g-b > 25) & (r-g < 60), 'Y')))
    count, name = counts[-1]
    if count < 400 or count <= 1.4 * counts[-2][0]:
        return None
    h, s, v = cv2.split(cv2.cvtColor(area, cv2.COLOR_BGR2HSV))
    # 国服录像中绿色羽毛饱和度约 70，原版的 S > 90 会滤掉整个图案。
    h = h[(s > 45) & (v > 60)]
    votes = {'R': (h < 8) | (h > 165), 'Y': (h >= 12) & (h <= 32),
             'G': (h >= 40) & (h <= 90), 'B': (h >= 95) & (h <= 130)}
    if h.size >= 40 and votes[name].mean() >= .6:
        return name


def _gray_card(frame, x, y):
    """原有灰纹保护：各段须有连续中灰纹理，排除桌面、纯色遮挡和噪声。"""
    import numpy as np

    area = frame[y-13:y+141, x-10:x+73, :3].astype('int16')
    if area.shape != (154, 83, 3):
        return False
    neutral = np.ptp(area, axis=2) <= 12
    gray = area.mean(axis=2)
    if neutral.mean() < .95 or not 65 <= gray.mean() <= 150 or not 15 <= gray.std() <= 55:
        return False
    for part in np.array_split(gray, 3):
        if ((part > 45) & (part < 192)).mean() < .78 or part.std() < 10:
            return False
    return all(1.5 < np.abs(np.diff(gray, axis=axis)).mean() < 24 for axis in (0, 1))


def _scan(frame, hit, count):
    import numpy as np

    if (type(count) is not int or count not in HAND_COUNTS or not isinstance(frame, np.ndarray)
            or frame.shape not in ((1080, 1920, 3), (1080, 1920, 4)) or frame.dtype != np.uint8):
        return None
    templates = _templates()
    if not templates:
        return None
    a = frame[720:970]
    band = np.minimum(np.minimum(a[..., 0], a[..., 1]), a[..., 2])
    tops = _layout(band, count)
    if not tops:
        return None
    cards, raised = [], []
    for i, top in enumerate(tops):
        x = _slot_x(count, i)
        up = top is not None and top < 809 - 15
        if top is not None and abs(top - (742 if up else 809)) > 10:
            return None  # 发牌、抬起或落下途中
        y, prefix = (764, 's') if up else (827, 'r')
        suit = _suit(frame, x, y)
        if top is None and (suit or frame[753:777, x+29:x+62, :3].mean() > 210
                            or not _gray_card(frame, x, y)):
            return None
        rank = _rank(frame, x, y, templates[prefix])
        if hit is not None:
            found = [r for r in RANKS if hit(prefix+r, x-33, y-28, x+32, y+29, threshold=.825)]
            if found != ([rank] if rank else []):
                return None
        # 复核另一高度，不能把重影、遮挡或双重牌角解释为成功点选。
        if _rank(frame, x, 827 if up else 764, templates['r' if up else 's']):
            return None
        if top is None and not rank:
            cards.append(MASKED)
            continue
        if not rank or not suit or rank+suit in cards:
            return None
        cards.append(rank+suit)
        if up:
            raised.append(i)
    if len(raised) > 5 or count - cards.count(MASKED) < 5:
        return None
    return tuple(cards), tuple(raised)


def read_hand(frame, hit, count=8):
    """与 Player.step 的 match 回调配套，返回 (牌面, 抬起的零基索引) 或 None。"""
    if callable(hit):
        return _scan(frame, hit, count)


def selection_matches(frame, before, after) -> bool:
    """逐次核验点选；旧状态可已有抬起牌。必须由新画面证实唯一变化。"""
    if not all(isinstance(s, dict) and s.get('page') == 'hand' for s in (before, after)):
        return False
    count = before.get('hand_size')
    cards = before.get('cards')
    if (count not in HAND_COUNTS or not isinstance(cards, tuple) or len(cards) != count
            or before.get('action') not in ('play', 'discard')
            or any(type(s.get(k)) is not int for s in (before, after) for k in ('hand_size', 'plays', 'discards'))
            or before.get('plays') not in range(1, 5) or before.get('discards') not in range(5)
            or (before['action'] == 'discard' and not before['discards'])
            or any(before.get(k) != after.get(k)
                   for k in ('cards', 'hand_size', 'plays', 'discards', 'scores', 'action', 'choice'))):
        return False
    old, new, choice = before.get('selected'), after.get('selected'), before.get('choice')
    for slots in (old, new, choice):
        if (not isinstance(slots, tuple) or len(slots) > 5
                or any(type(i) is not int or not 0 <= i < count or cards[i] == MASKED for i in slots)
                or len(set(slots)) != len(slots)):
            return False
    changed = set(old) ^ set(new)
    if not choice or len(changed) != 1:
        return False
    i = changed.pop()
    if (i in new) != (i in choice):
        return False
    if before.get('click') != (card_center_x(count, i), 780 if i in old else 965):
        return False
    # after 已通过当前帧的 OK 唯一匹配，再独立重读牌角、花色、灰纹和上下位置。
    if _scan(frame, None, count) != (cards, new):
        return False
    if count == 11:
        # 和上游的下缘证据交叉验证；不单靠它接受 OCR 冲突或无牌面。
        for j in range(count):
            if cards[j] == MASKED:
                continue
            x = card_center_x(count, j)
            strip = frame[955:963,x-10:x+20,:3]
            white = (strip.min(axis=2)>200).mean()
            if (white >= .10 if j in new else white < .60):
                return False
    return True
