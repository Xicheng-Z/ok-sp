"""「破幕记录」要读的画面：主菜单里的入口、破幕页的记录图标、记录页的卡池、页码和每一行。只读画面，不发输入。

坐标为 1920×1080，取自 4K 实录（未入库）。记录页是不透明的平面，同一页再打开一次，一个像素都不差。"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from unicodedata import normalize

from src.daily_flow.ocr import UID_AREA, find, read, uid
from src.daily_flow.template_match import Feature, unique_hit
from src.gacha.names import STARS, closest, confirms_reread, matches_star, strip_noise
from src.gacha.sheets import Row

POOLS = {'2001': '限时剧目', '3001': '限时独白', '1001': '固定剧目', '1002': '固定独白', '4001': '首演剧目'}   # 游戏里的叫法
# 点击位置。破幕页上只点记录图标，它的位置现找，不写在这里
FIELD, NEXT = (1010, 379), (1061, 799)      # 记录页的「破幕类型」下拉框、右翻页
BACK = (858, 799)                           # 左翻页，只看亮不亮
MENU_FIRST = (241, 517)                     # 主菜单第二页左边的箭头，翻回第一页
# 文字区域
ENTRY_AREA = (1290, 455, 1425, 508)         # 主菜单第一页的「破幕」
STAGE_AREA, PULL_AREA = (102, 40, 240, 92), (1190, 960, 1870, 1020)     # 破幕页的页名，左边避开花饰的尖角；破幕按钮，只认不点
BOX_AREA, FIELD_AREA = (860, 255, 1040, 312), (535, 360, 760, 400)      # 记录页的标题；正在看的卡池
OPTION_AREA, ROW = (535, 418, 760, 672), 442     # 下拉框展开后的五个卡池，最后一个只露出上半截；第一个的中线，往下每隔 52 一个
HEAD_AREA, BUSY_AREA = (1250, 460, 1430, 497), (845, 455, 1075, 512)    # 表头「破幕时间」；「网络繁忙」的提示
ICON = Feature.auto('gacha_record', 200, 950, 800, 1025)
# 表格
LINES, TOP, STEP, HALF = 5, 526, 46.6, 15   # 每页最多 5 行，第一行的中线，行距，一行取上下各多少
NAME, POOL, TIME, NUMBER = (624, 896), (965, 1130), (1234, 1445), (880, 781, 1040, 817)
GAP = 6                                     # 字与字之间最多空 4，UP 标记前面空 9 以上
KEPT = timedelta(days=200)                  # 游戏只留最近半年


@dataclass(frozen=True)
class Page:
    number: int     # 「1/8」的 1
    total: int
    pool: str       # 第一行写着的卡池；一行都没有时为空
    rows: tuple[Row, ...]


def entry(frame, task):
    """主菜单第一页的「破幕」。"""
    return find(frame, task, ENTRY_AREA, '破幕')


def stage(frame, task):
    """破幕页上记录图标的位置。页名、破幕按钮和图标都认出来才给。"""
    title, pull = (normalize('NFKC', ''.join(text for text, _ in sorted(read(frame, task, area), key=lambda word: word[1])))
                   for area in (STAGE_AREA, PULL_AREA))
    if title.strip('·•・‧∙.。') != '破幕' or ('破幕1次' not in pull and '破幕10次' not in pull):
        return None
    return unique_hit(frame, task.executor.feature_set, ICON, .84)


def box(frame, task):
    """记录页开着。"""
    return find(frame, task, BOX_AREA, '破幕记录') is not None


def opened(frame, task):
    """记录页开着，表头也显示出来了。标题里带「破幕记录」的公告没有表头。"""
    return box(frame, task) and find(frame, task, HEAD_AREA, '破幕时间') is not None


def chosen(frame, task):
    """下拉框里写着的卡池。"""
    return normalize('NFKC', ''.join(text for text, _ in sorted(read(frame, task, FIELD_AREA), key=lambda word: word[1])))


def _merged_options(words):
    """把同一行拆开的 OCR 碎片按 x 拼回卡池名，避免拆框导致下拉项漏认。"""
    rows = []
    for text, point in sorted(words, key=lambda word: (word[1][1], word[1][0])):
        if rows and abs(point[1]-rows[-1][2]) <= 12:
            parts, xs, y = rows[-1]
            parts.append((point[0], text))
            xs.append(point[0])
            rows[-1] = parts, xs, (y*(len(xs)-1)+point[1])/len(xs)
        else:
            rows.append(([(point[0], text)], [point[0]], float(point[1])))
    return [(''.join(text for _, text in sorted(parts)), (round(sum(xs)/len(xs)), round(y))) for parts, xs, y in rows]


def options(frame, task):
    """下拉框展开后的卡池：{名字: 位置}，没展开是空的。最后的「固定独白」只露出上半截，小窗口里认不出，按前两个的间隔往下数一个。"""
    words = [(text, point) for raw, point in read(frame, task, OPTION_AREA) if (text := normalize('NFKC', raw))]
    found = {text: point for text, point in words if text in POOLS.values()}
    rest = [(text, point) for text, point in words if text not in POOLS.values()]
    for text, point in _merged_options(rest):
        if text in POOLS.values() and text not in found:
            found[text] = point
    if '首演剧目' in found and '固定剧目' in found:
        x, y = found['固定剧目']
        step = y-found['首演剧目'][1]
        target = round(y+.8*step)
        if 35 <= step <= 70 and OPTION_AREA[1] <= target <= OPTION_AREA[3]:
            found['固定独白'] = x, target
    return found


def lacks(frame, task, name):
    """下拉框展开着，从第一行到「固定独白」一行不缺，却没有这个卡池。中间空着一行的是字没认出来，不算。"""
    found = options(frame, task)
    rows = sorted(y for _, y in found.values())
    return (name not in found and '固定独白' in found and rows[0] < ROW+20
            and all(below-above < 70 for above, below in zip(rows, rows[1:])))


def busy(frame, task):
    """翻得太快时弹出的「网络繁忙，请稍后再试」。"""
    return find(frame, task, BUSY_AREA, '网络繁忙') is not None


def table(frame):
    """五行的画面，用来看翻过去了没有。"""
    return frame[TOP-HALF:TOP+201, 434:1486, :3]    # 不含上面的表头，提示「网络繁忙」时那里会被盖住


def page(frame, task):
    """正在看的这一页；还在加载、有一处没认清或前后矛盾时为 None。"""
    return _look(frame, task)[0]


def doubt(frame, task):
    """这一页显示出来了却不算数，是哪一处没认清；还没显示出来、或者认得出时是空的。"""
    return _look(frame, task)[1]


def _look(frame, task):
    """(这一页, 哪一处没认清)，至少有一样是空的。"""
    import cv2
    import numpy as np
    shown = _shown(frame)
    if shown is None or not shown and find(frame, task, HEAD_AREA, '破幕时间') is None:
        return None, ''
    raws = [_cell(frame, line, NAME) for line in range(shown)]
    names = [_name(raw) for raw in raws]
    if None in names:
        return None, f'第 {names.index(None)+1} 行的名字'
    # 要读的挤在一张图上，一次读完：每行是名字和时间，最下面是页码和第一行的卡池。时间换个大小再摆一份，两份一样才算
    high = 2*HALF+8
    sheet = np.full((high*(shown+1), 940, 3), 217, np.uint8)

    def place(line, x, cell):
        sheet[high*line:high*line+cell.shape[0], x:x+cell.shape[1]] = cell
    for line, (name, _, _) in enumerate(names):
        when = _cell(frame, line, TIME)
        place(line, 0, name)
        place(line, 300, when)
        place(line, 590, cv2.resize(when, None, fx=1.2, fy=1.2))
    x0, y0, x1, y1 = NUMBER
    place(shown, 0, frame[y0:y1, x0:x1, :3])
    place(shown, 300, _cell(frame, 0, POOL))
    words = {}
    for text, (x, y) in sorted(read(sheet, task, (0, 0, 940, len(sheet)), scale=1.5), key=lambda word: word[1]):
        spot = y//high, (x >= 300)+(x >= 590)
        words[spot] = words.get(spot, '')+text
    number, pool = _number(words.get((shown, 0), '')), words.get((shown, 1), '')
    if not number:      # 和别的字挤在一起没认清，单独放大再看一次
        again = sorted(read(frame, task, NUMBER, scale=2.5), key=lambda word: word[1])
        number = _number(''.join(text for text, _ in again))
    if not number or shown and pool not in POOLS.values():
        return None, '卡池名' if number else '页码'
    number, total = number
    if _lit(frame, NEXT) != (number < total) or _lit(frame, BACK) != (number > 1):    # 页码读错时和箭头对不上
        return None, '翻页箭头'
    if shown < LINES and number < total:
        return None, '行数'
    rows = [_row(task, *names[line], *(words.get((line, column), '') for column in range(3)), raws[line])
            for line in range(shown)]
    unclear = next((f'第 {line} 行的{row}' for line, row in enumerate(rows, 1) if isinstance(row, str)), '')
    return None if unclear else Page(number, total, pool if shown else '', tuple(rows)), unclear


def _cell(frame, line, column, channels=3):
    middle = round(TOP+STEP*line)
    return frame[middle-HALF:middle+HALF, column[0]:column[1], :channels]


def _shown(frame):
    """显示着几行。时间都是黑字，一行有 700 到 1000 个深色点，窗口越小字越淡；加载时会整个变淡，有一行说不清就是 None。"""
    import cv2
    import numpy as np

    state = []
    for line in range(LINES):
        stamp = _cell(frame, line, TIME, 4)
        if stamp.dtype == np.uint8 and stamp.shape[2] in (3, 4) and stamp.size:
            black = cv2.countNonZero(cv2.inRange(stamp, (0, 0, 0, 0), (149, 149, 149, 255)))
        else:
            black = int((stamp[:, :, :3].max(2) < 150).sum())
        if black < 400 and not _blank_name(_cell(frame, line, NAME)):
            return None
        state.append(black >= 400)
    return sum(state) if state == sorted(state, reverse=True) else None


def _blank_name(cell):
    import cv2
    import numpy as np

    # 各通道的中位数都在极值之间；极差小于 20 时不可能有相差 20 的像素。
    if cell.dtype == np.uint8 and cell.size:
        for channel in cv2.split(cell):
            low, high, _, _ = cv2.minMaxLoc(channel)
            if high - low >= 20:
                break
        else:
            return True
    return _ink(cell).max() < 20


def _ink(cell):
    """每个点和底色差多少。"""
    import numpy as np
    return np.abs(cell-np.median(cell, (0, 1))).max(2)


def _sub_spans(columns, ink, cell):
    """按空列切块，合回同一字内的短笔画：[(x0, x1, y0, y1, pixels, star), ...]。"""
    import numpy as np

    def measure(x0, x1):
        seg = ink[:, x0:x1+1]
        rows = np.flatnonzero(seg.any(1))
        return x0, x1, int(rows[0]), int(rows[-1]), int(seg.sum()), _star(cell[:, x0:x1+1][seg])

    spans = []
    for block in np.split(columns, np.flatnonzero(np.diff(columns) > 1)+1):
        span = measure(int(block[0]), int(block[-1]))
        if spans and _same_purple_glyph(spans[-1], span, ink, cell):
            span = measure(spans.pop()[0], span[1])
        spans.append(span)
    return spans


def _same_purple_glyph(left, right, ink, cell):
    # 1080p 每字占 20 列。「小」的左右点须落在竖钩高度内，不能跨空隙吞掉 UP 或点号。
    if right[0]-left[1] > GAP or right[1]-left[0] >= 20:
        return False
    stroke, body = sorted((left, right), key=lambda s: s[3]-s[2])
    # 只给高而窄的偏旁补笔画，已够一个完整字宽的紫字旁边仍按独立噪点检查。
    bx0, bx1, top, bottom, _, star = body
    if star != 4 or not bx1-bx0 < 12 <= bottom-top:
        return False
    x0, x1, y0, y1, pixels, _ = stroke
    if not top <= y0 < y1 <= bottom or not 6 <= y1-y0 < 12 or x0 == x1 or pixels < 12:
        return False
    # 淡紫短笔画仍须有过半像素呈紫色，不能让整字的中位数掩盖黑、金笔画。
    points = cell[:, x0:x1+1][ink[:, x0:x1+1]]
    return _purple_pixels(points, 21)*2 > pixels


def _is_dot_span(span, cell_h, expected_star):
    """是否是居中且与名字同色的「·」「-」小符号（排除顶部/底部及异色噪点）。"""
    x0, x1, y0, y1, pixels, star = span
    return (star == expected_star and x1-x0 < 8 and y1-y0 < 6 and pixels >= 6
            and y0 >= 8 and y1 <= cell_h - 8)


def _name(cell):
    """名字这一格：(去掉标记的画面, 星级, 是不是 UP)。三星黑字、四星紫字、五星金字，UP 右边多一个金色双箭头。"""
    import numpy as np
    cell = cell[:, :, :3]
    ink = _ink(cell) > 40
    columns = np.flatnonzero(ink.any(0))
    if not len(columns):
        return None
    spans = _sub_spans(columns, ink, cell)
    cell_h = cell.shape[0]
    if spans[0][3] - spans[0][2] < 12 or not spans[0][5]:
        return None
    base_star = spans[0][5]

    groups = [[spans[0]]]
    for span in spans[1:]:
        if span[0] - groups[-1][-1][1] > GAP:
            groups.append([span])
        else:
            groups[-1].append(span)

    cell, up = cell.copy(), False
    end = len(groups)
    if len(groups) > 1:
        last_group = groups[-1]
        # 真实 UP 双箭头是单个连续金色子块（10 <= w < 20, h >= 8）；若右侧紧邻附加子块一律不裁剪而走拒认。
        if len(last_group) == 1:
            lx0, lx1, ly0, ly1, _, lstar = last_group[0]
            if 10 <= lx1 - lx0 < 20 and ly1 - ly0 >= 8 and lstar == 5:
                prev_span = groups[-2][-1]
                # 仅在五星金字且紧邻左侧是居中同色「·」「-」符号时，右侧视为名字末字（如「凯撒·兰」）。
                if not (base_star == 5 and _is_dot_span(prev_span, cell_h, 5)):
                    cell[:, lx0-2:], ink[:, lx0:], up = np.median(cell, (0, 1)), False, True
                    end -= 1

    kept_groups = groups[:end]
    kept_spans = [s for g in kept_groups for s in g]
    if any(s[5] != base_star for s in kept_spans):
        return None
    # 非 UP 时每个保留子块都必须是正常字高或居中内部点号，彻底杜绝顶部/底部伪点号与桥接噪点绕过。
    if not up:
        for idx, span in enumerate(kept_spans):
            if span[3] - span[2] >= 12:
                continue
            if idx < len(kept_spans) - 1 and _is_dot_span(span, cell_h, base_star):
                continue
            return None
    # 核验所有 > GAP 的保留尾段：五星金字仅在紧邻左侧有居中金点号时允许非 UP 尾段（拒绝无点号的双 UP / 异常宽 UP）。
    for idx in range(1, len(kept_groups)):
        grp = kept_groups[idx]
        is_last = idx == len(kept_groups) - 1
        if len(grp) == 1 and not is_last and _is_dot_span(grp[0], cell_h, base_star):
            continue
        if base_star == 5 and not _is_dot_span(kept_groups[idx-1][-1], cell_h, 5):
            return None
        gx0, gx1 = grp[0][0], grp[-1][1]
        if gx1 - gx0 < 10 or any(sub[3] - sub[2] < 12 for sub in grp):
            return None

    star = _star(cell[ink])
    return (cell, star, up) if star == base_star else None


def _purple_pixels(ink, contrast):
    blue, green, red = ink.T
    return int(((blue > red) & (red > green) & (blue.astype(float)-green >= contrast)).sum())


def _star(ink):
    """按字的颜色分星级，说不清为 0。实录：黑字的红绿蓝最多差 20，紫字 56 到 79，金字 97 到 120。"""
    import numpy as np
    blue, green, red = np.median(ink, 0)
    if max(blue, green, red)-min(blue, green, red) < 40:
        # 压缩后紫字中位色差可降到 26；须超过黑字上限，且至少一成像素仍达到原紫色门槛。
        if blue > red > green and blue-green > 20 and _purple_pixels(ink, 40)*10 >= len(ink):
            return 4
        return 3
    return 4 if blue > red > green else 5 if red > green > blue else 0


def _number(text):
    """「23/29」→ (23, 29)，读不成是 None。页数多了以后，斜线常被认成全角的「／」，2560×1440 和 4K 的窗口里最多。"""
    found = re.fullmatch(r'(\d+)/(\d+)', normalize('NFKC', text))
    return found and tuple(map(int, found.groups()))


def _lit(frame, point):
    """翻页箭头亮着：黑底；到头了是灰底。"""
    import numpy as np
    x, y = point
    return bool(np.median(frame[y-9:y+10, x-9:x+10, :3].max(2)) < 90)


def _read_text(cell, task, scale):
    return ''.join(text for text, _ in sorted(read(cell, task, (0, 0, cell.shape[1], cell.shape[0]), scale=scale),
                                              key=lambda word: word[1]))


def _row(task, cell, star, up, name, time, again, raw=None):
    """一条记录；认不清时是「名字」或「时间」。"""
    raw_name = re.sub(r'\s', '', normalize('NFKC', name))
    if raw_name and raw_name[-1] in '·•・-—':
        return '名字'
    digits = re.sub(r'\D', '', time)
    if len(digits) != 14 or digits != re.sub(r'\D', '', again):
        return '时间'
    name = closest(raw_name, star=star, strict=True) if up else strip_noise(raw_name)
    if not matches_star(name, star):
        return '名字'
    if name not in STARS:
        other_raw = re.sub(r'\s', '', normalize('NFKC', _read_text(cell, task, 2.5)))
        if not other_raw or other_raw[-1] in '·•・-—':
            return '名字'
        if raw_name == other_raw:
            name = raw_name  # 新名字可能恰好是旧名字的前缀，保留两次一致的原文。
        else:
            other_exact = strip_noise(other_raw)
            if up or not confirms_reread(raw_name, other_exact, star):
                return '名字'
            name = other_exact
        if up and raw is not None:
            # 无法仅凭原格更长字符串区分「真实 UP 末字漏读」与「非 UP 金色末字误擦」；
            # 已知名字的严格前缀或原格命中已知名字一律拒认，绝不静默将 UP 改判为非 UP。
            if any(known.startswith(name) and len(known) > len(name) for known in STARS):
                return '名字'
            if closest(_read_text(raw, task, 2.5)) in STARS:
                return '名字'
    try:
        when = datetime.strptime(digits, '%Y%m%d%H%M%S')
    except ValueError:
        return '时间'
    now = datetime.now()
    return Row(name, str(when), star, up) if now-KEPT < when < now+timedelta(days=1) else '时间'
