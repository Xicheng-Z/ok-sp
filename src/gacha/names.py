"""破幕记录里会出现的名字，用来改正认错的字。"""
import re
from unicodedata import normalize

FIVE = ('灰姑娘', '厄什栗', '红蔷薇', '雷可司', '库拉蒂', '汀思黎', '摩戈', '馨西亚二世', '雾宁', '海基',
        '石中流火之谜', '血洗礼之谜', '隐秘齿轮之谜', '秩序与罚之谜', '爱与死之谜', '骑士精神之谜', '午间梦之谜')
FOUR = ('法索', '阿芙', '格林', '劳伦', '尔阁', '边沁', '咯噔队长', '蓝舌', '考狄莱', '梭闪', '菲斯', '古科')
OTHER = tuple(name+'之谜' for name in (  # 四星和三星的武器，星级看画面上的颜色
    '假真心', '繁盛辉光', '办公室', '堇花凋零', '始圣母', '心跳率', '细针脚', '象牙塔', '野家族', '机械造物', '断尾',
    '糊涂', '醇厚', '铅弹', '馥郁', '功勋', '守护', '宝匣', '螯肢', '重金', '秘教', '炮声', '狂速', '硬币', '刃风',
    '婉歌', '异类', '尖啸'))
STARS = {**dict.fromkeys(OTHER, 0), **dict.fromkeys(FOUR, 4), **dict.fromkeys(FIVE, 5)}
_NOISE = re.compile(r'[»«><·•・‧∙.,，。:：;；!！?？~`\'"()（）\[\]【】《》|\\/_—–-]+')


def strip_noise(text: str) -> str:
    """去掉空白与常见 OCR 杂符、标点、尾标。"""
    return _NOISE.sub('', re.sub(r'\s', '', normalize('NFKC', text)))


def matches_star(name: str, star: int | None) -> bool:
    """已知名字是否与画面颜色读出的星级相符；未给星级或未收录名字不按词表拦。"""
    if star is None or name not in STARS:
        return True
    expected = STARS[name]
    return star in (3, 4) if expected == 0 else expected == star


def _is_one_edit_apart(short: str, long: str) -> bool:
    """len(long) == len(short) + 1 时，判断是否只差插入/删除 1 个字。"""
    i = 0
    while i < len(short) and short[i] == long[i]:
        i += 1
    return short[i:] == long[i+1:]


def _allow_fuzzy(name: str, text: str) -> bool:
    """二字名和新出名字分不开，不改；二字词干的「…之谜」仅在词干完整时允许纠错。"""
    own = name.removesuffix('之谜')
    return len(own) > 2 or (name.endswith('之谜') and text.startswith(own))


def closest(text: str, *, star: int | None = None, strict: bool = False) -> str:
    """给出首读的候选名。截断和插删补全须由同一格的放大读数确认。

    先清洗空白与常见 OCR 杂符/标点/尾标；未命中名单时保留原串（仅 NFKC 与去空白）。
    等长只差一字且唯一匹配时改正；strict=False 时还允许长度 >= 3 的唯一前缀截断或编辑距离 1 唯一匹配。
    """
    raw = re.sub(r'\s', '', normalize('NFKC', text))
    compact = _NOISE.sub('', raw)
    if not compact:
        return raw
    if compact in STARS:
        return compact
    candidates = [name for name in STARS if matches_star(name, star)]
    near = [name for name in candidates
            if len(name) == len(compact) and sum(a != b for a, b in zip(name, compact)) == 1]
    if len(near) == 1 and _allow_fuzzy(near[0], compact):
        return near[0]
    if strict or len(compact) < 3:
        return raw
    prefixed = [name for name in candidates if name.startswith(compact)]
    if len(prefixed) == 1:
        return prefixed[0]
    ed1 = [name for name in candidates
           if (len(name) == len(compact)+1 and _is_one_edit_apart(compact, name))
           or (len(name) == len(compact)-1 and _is_one_edit_apart(name, compact))]
    if len(ed1) == 1 and _allow_fuzzy(ed1[0], compact):
        return ed1[0]
    return raw


def confirms_reread(seen: str, target: str, star: int) -> bool:
    """放大读数仅去杂符后须命中同星级全名，再核对首读的候选或字序。"""
    if target not in STARS or not matches_star(target, star) or len(target) <= 2:
        return False
    candidate = closest(seen, star=star)
    if candidate in STARS:
        return candidate == target

    clean = strip_noise(seen)
    if len(clean) == 2:
        return target.startswith(clean)
    if target.endswith('之谜') and clean.endswith('之迷'):
        # 首读可能同时错了词干的一字和「谜」，放大读数不做这种纠错。
        return closest(clean[:-1]+'谜', star=star, strict=True) == target
    # 漏字时只接受有序子序列，且「之谜」不能凑足词干的两个字。
    stem = target.removesuffix('之谜')
    letters = iter(target)
    return (3 <= len(clean) < len(target) and clean[0] in stem and clean[1] in stem
            and all(char in letters for char in clean))
