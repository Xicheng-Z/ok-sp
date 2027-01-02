"""地产协助要读的画面：地产页右上角的协助图标、协助报告、协助总览和选人页。只读画面，不发输入。

坐标为 1920×1080，取自 4K 实录（未入库）。"""
from dataclasses import dataclass, field
from itertools import permutations
import re
from typing import Any
from unicodedata import normalize

from src.daily_flow.modules.gift_ui import read

CLAIMABLE, FREE, RUNNING, FULL, UNKNOWN = '可领', '空闲', '进行中', '已满', '未知'
OVERVIEW, PICK = '协助总览', '角色列表'      # 左上角的页名
REPORT = '协助报告'                         # 领取后弹出的报告，标题在上方中间

# 点击位置
ICON, TAB, START = (1838, 160), (164, 151), (1624, 989)  # 地产页的协助图标；总览的「协助」页签；「开始协助」
AGAIN, CLOSE = (1214, 989), (706, 988)      # 协助报告的「一键协助」和「关闭」
# 文字区域
TITLE_AREA, REPORT_AREA = (60, 38, 260, 94), (780, 200, 1130, 275)
BADGE_AREA, HINT_AREA = (1790, 190, 1885, 222), (1480, 130, 1795, 205)  # 协助图标的下面和左边
LIMIT_AREA, NAMES_AREA, BUTTONS_AREA = (1570, 128, 1850, 172), (335, 190, 800, 1000), (1570, 190, 1825, 1000)
START_AREA, PRICE_AREA = (1410, 961, 1838, 1017), (1400, 560, 1880, 961)    # 选人页的按钮；按钮和奖励之间，平时没有字
DONE_AREA, AGAIN_AREA = (553, 285, 900, 850), (1060, 961, 1368, 1017)   # 协助报告里的地产名，下面到完整的最后一行；「一键协助」
DONE_REWARD, DONE_FACES = (556, 69), ((1089, 44), (1209, 44))   # 协助报告一行里第一件奖励和两个头像：横坐标，比地产名低多少
DONE_STEP = 165                             # 协助报告相邻两行的纵向间距
BUTTON_X, NAME_Y, TIME_Y, BUTTON_Y = 1697, 232, 256, 320    # 总览第一行
ROWS, ROW_STEP = 4, 197.5                   # 按行距一屏放得下四行，实录里只有两行
ROW_REWARD, ROW_FACES = (344, 318), ((1245, 290), (1365, 290))  # 第一行的第一件奖励和两个头像
REWARD, SLOTS = (1751, 487), ((1570, 324), (1690, 324))     # 选人页的第一件奖励和协助小队的两个位置
CARD_X, CARD_Y, CARD_DX, CARD_DY = 380, 230, 424, 255   # 第一张角色卡的中间，和到右边、下边一张的距离
NOTE_Y = 44                                 # 卡上那句收益说明比中间低多少
CARD_ROWS = 3                               # 第四行只露出一半，读不到说明


@dataclass(frozen=True)
class Count:
    busy: int                   # 派出去几组
    total: int                  # 最多几组

    def __str__(self):
        return f'{self.busy}/{self.total}'


@dataclass(frozen=True)
class Row:
    name: str                   # 哪处地产
    button: str                 # 按钮上的字，读不到时为空
    timed: bool                 # 有没有剩余时间
    point: tuple[int, int]
    reward: Any = field(default=None, compare=False, repr=False)    # 第一件奖励的小图，每处地产不一样
    faces: tuple = field(default=(), compare=False, repr=False)     # 两个头像的小图

    @property
    def state(self):
        return {('召回', True): RUNNING, ('协助', False): FREE}.get((self.button, self.timed), UNKNOWN)


@dataclass(frozen=True)
class Done:
    """协助报告里的一行。读不全的行只占位，地名留空，不能用于续派。"""
    name: str                   # 哪处地产完成了
    reward: Any = field(default=None, compare=False, repr=False)
    faces: tuple = field(default=(), compare=False, repr=False)


@dataclass(frozen=True)
class Overview:
    count: Count
    rows: tuple[Row, ...]
    has_unnamed_row: bool = False


@dataclass(frozen=True)
class Team:
    filled: int                 # 协助小队站了几个人
    ready: bool                 # 「开始协助」亮没亮
    reward: Any = field(default=None, compare=False, repr=False)
    faces: tuple = field(default=(), compare=False, repr=False)


_TITLE_EDGE_RE = re.compile(r'^[^0-9A-Za-z\u4e00-\u4e27\u4e29-\u9fff]+|[^0-9A-Za-z\u4e00-\u4e27\u4e29-\u9fff]+$')
_BUTTON_BARS = '|丨｜'
_COUNT_RE = re.compile(r'[xX×+]?\d[\d,.]*|[xX×+]+', re.ASCII)
_ROW_TIME_RE = re.compile(r'(?<![0-9:])[0-9]{1,2}:[0-5][0-9]:[0-5][0-9](?![0-9:])', re.ASCII)


def _norm(text):
    return ''.join(normalize('NFKC', text).split())


def _read(frame, task, area):
    return [(norm, point) for text, point in read(frame, task, area) if (norm := _norm(text))]


def _join_x(items):
    return ''.join(text for text, _ in sorted(items, key=lambda item: item[1][0]))


def _lines(items, gap=14):
    lines = []
    for text, (x, y) in sorted(items, key=lambda item: (item[1][1], item[1][0])):
        if lines and abs(y - lines[-1][0]) <= gap:
            lines[-1][1].append((x, text))
        else:
            lines.append([y, [(x, text)]])
    return [''.join(text for _, text in sorted(words)) for _, words in lines]


def _cut(frame, x, y):
    """头像或奖励正中的一小块。派出后「协助开始」的动画会盖到头像边上，取大了就对不准。"""
    return frame[y-18:y+18, x-18:x+18, :3].copy()


def _textured(patch):
    return patch.std(axis=(0, 1)).max() > 10


def _icon_texture(patch, *, lit: bool) -> bool:
    """横纵两个方向都要有纹理，避免把暗地图上的亮分隔线当作头像或奖励。"""
    for axis in (0, 1):
        varied = patch.std(axis=axis).max(axis=1) > (6 if lit else 1)
        if lit:
            varied &= (patch.max(axis=2) > 170).any(axis=axis)
        if varied.sum() < 4:
            return False
    return True


def _portrait(frame, x, y):
    patch = _cut(frame, x, y)
    return patch if patch.max() > 170 and _textured(patch) and _icon_texture(patch, lit=True) else None


def alike(one, other):
    """两张小图是不是同一张，允许错开 4 像素。一片纯色和什么都对得上，不算。"""
    import cv2
    template = other[4:-4, 4:-4]
    if other.std() <= 10 or (template == template[0, 0]).all():
        return False
    return cv2.matchTemplate(one, template, cv2.TM_CCOEFF_NORMED).max() > .9


def same_team(one, other):
    return bool(one) and len(one) == len(other) and all(map(alike, one, other))


def same_report(now: tuple[Done, ...], locked: tuple[Done, ...]) -> bool:
    """同一报告逐行复读，地名、奖励、队伍缺一不可。跨页面的地名补核不适用于这里。"""
    return bool(now) and len(now) == len(locked) and all(
        row.name and row.name == original.name and same_team(row.faces, original.faces)
        and row.reward is not None and original.reward is not None and alike(row.reward, original.reward)
        for row, original in zip(now, locked)
    )


def page(frame, task):
    """协助总览、选人页或协助报告，其他画面为 None。协助总览的页名上方还有一行「城市地产」。"""
    for area, names in ((TITLE_AREA, (OVERVIEW, PICK)), (REPORT_AREA, (REPORT,))):
        texts = {_TITLE_EDGE_RE.sub('', line) for line in _lines(_read(frame, task, area))}
        if name := next((name for name in names if name in texts), None):
            return name
    return None


def _count(frame, task, area, label):
    m = re.search(label + r'([0-9]{1,2})/([0-9]{1,2})$', _join_x(_read(frame, task, area)))
    return Count(int(m[1]), int(m[2])) if m else None


def badge(frame, task):
    """地产页协助图标下面的次数。有完成的等着领时，那里只有一个数字，读不出次数。"""
    return _count(frame, task, BADGE_AREA, '^')


def finished(frame, task):
    """协助图标左边有没有写「协助完成，可领取奖励」。平时那里只有地图。"""
    return any('协助完成' in line for line in _lines(_read(frame, task, HINT_AREA)))


def entrance(frame, task):
    """地产页上协助这一块的状态。只看协助图标周围，和左上角的普通收益无关。"""
    if finished(frame, task):
        return CLAIMABLE
    count = badge(frame, task)
    if count is None or count.total <= 0 or count.busy > count.total:
        return UNKNOWN
    return FREE if count.busy < count.total else FULL


def overview(frame, task):
    """协助总览的次数和每一行。停在别的页签时没有次数，和没读全一样为 None。"""
    count = _count(frame, task, LIMIT_AREA, '协助上限[：:]?') if page(frame, task) == OVERVIEW else None
    if count is None or count.total <= 0 or count.busy > count.total:
        return None
    names, buttons, rows = _read(frame, task, NAMES_AREA), _read(frame, task, BUTTONS_AREA), []
    has_unnamed_row = False
    for i in range(ROWS):
        down = round(ROW_STEP*i)

        def at(texts, y):
            return _join_x(item for item in texts if abs(item[1][1] - y - down) < 20)

        button = at(buttons, BUTTON_Y).strip(_BUTTON_BARS)
        timed = bool(_ROW_TIME_RE.search(at(buttons, TIME_Y)))
        if name := at(names, NAME_Y):
            faces = tuple(patch for x, y in ROW_FACES if _textured(patch := _cut(frame, x, y + down)))
            rows.append(Row(name, button, timed,
                            (BUTTON_X, BUTTON_Y + down), _cut(frame, ROW_REWARD[0], ROW_REWARD[1] + down), faces))
        elif timed or button in ('召回', '协助'):
            has_unnamed_row = True
    return Overview(count, tuple(rows), has_unnamed_row) if rows else None


def running(view, done):
    """核对单处协助。多处同时完成时必须整份报告一起核对。"""
    return match_running(view, (done,))[0] is not None


def match_running(view: Overview, reports: tuple[Done, ...]) -> tuple[tuple[int, ...] | None, str]:
    """按报告顺序返回唯一对应的总览行下标和核对详情。无法唯一对应时下标为 None。"""
    if not reports:
        return None, '没有可核对的报告行'
    if view.has_unnamed_row:
        return None, '总览存在地名漏读的行，无法完整核对'
    active = [i for i, row in enumerate(view.rows) if row.state == RUNNING]
    if view.count.busy < len(reports) or view.count.busy < len(active):
        return None, f'已派队数与报告或计时行数矛盾，当前可见计时行 {len(active)} 处'
    names = [row.name for row in view.rows]
    reported = [item.name for item in reports]
    choices, problems = [], []
    by_reward = by_name = 0
    for number, item in enumerate(reports, 1):
        rewards = [i for i in active if item.reward is not None and view.rows[i].reward is not None
                   and alike(view.rows[i].reward, item.reward)]
        matches = [i for i in rewards if same_team(view.rows[i].faces, item.faces)]
        if matches:
            by_reward += 1
            choices.append(matches)
            continue

        # 两页可能把同一地名读成不同的字。只在两边全表都唯一且完全同名时补核。
        reason = '奖励吻合、头像不符' if rewards else '奖励不符、地名未能唯一对应'
        if item.name and item.name.strip() and names.count(item.name) == reported.count(item.name) == 1:
            index = names.index(item.name)
            if index not in active:
                reason = '同名行未确认计时'
            elif index not in rewards and same_team(view.rows[index].faces, item.faces):
                by_name += 1
                choices.append([index])
                continue
            elif not rewards:
                reason = '奖励不符、同名行头像不符'
        problems.append(f'报告第{number}处{reason}')

    detail = f'奖励和头像均吻合 {by_reward} 处，地名和头像补核 {by_name} 处'
    if problems:
        return None, '；'.join([detail, *problems])

    # 总览最多四行，只有整份报告的排法唯一时才能锁定各队所在行。
    assignments = [order for order in permutations(active, len(reports))
                   if all(i in options for i, options in zip(order, choices))]
    if not assignments:
        return None, f'{detail}；报告与计时行无法一一对应'
    if len(assignments) > 1:
        return None, f'{detail}；报告与计时行对应不唯一'
    return assignments[0], detail


def _unread_slot(frame, y: int, dark_names: list[int]) -> bool:
    """没有读到亮地名时查相同行位的图标。透出的暗地图文字或背景微弱纹理单独或部分出现时不能证明有一行。"""
    icons = (*DONE_FACES, DONE_REWARD)
    if any(_portrait(frame, x, y + down) is not None for x, down in icons):
        return True
    # 整行淡入时暗地名、暗头像、暗奖励三项齐全才拦截；只有部分微弱痕迹时留到点击后和总览核对。
    dim_name = any(abs(other - y) <= 12 for other in dark_names)
    dim_face = any(_icon_texture(_cut(frame, x, y + down), lit=False) for x, down in DONE_FACES)
    dim_reward = _icon_texture(_cut(frame, DONE_REWARD[0], y + DONE_REWARD[1]), lit=False)
    return dim_name and dim_face and dim_reward


def report(frame, task) -> tuple[Done, ...]:
    """按亮地名和头像定位报告，再向上、向下检查漏读行，保留整份报告的行数。"""
    if page(frame, task) != REPORT:
        return ()
    rows, dark_names, unfaced = [], [], []
    for name, (x, y) in sorted(_read(frame, task, DONE_AREA), key=lambda item: item[1][1]):
        if _COUNT_RE.fullmatch(name):
            continue
        if _cut(frame, x, y).max() <= 170:
            dark_names.append(y)
            continue
        faces = tuple(patch for left, down in DONE_FACES if (patch := _portrait(frame, left, y + down)) is not None)
        if faces:
            rows.append((y, Done(name, _cut(frame, DONE_REWARD[0], y + DONE_REWARD[1]), faces)))
        else:
            unfaced.append(y)
    if not rows:
        return ()

    # 同行附注不另算一处。没有地名框的行也要检查，首个读到的地名不一定在第一行。
    anchor = rows[0][0]
    first = anchor - (anchor - DONE_AREA[1]) // DONE_STEP * DONE_STEP
    for y in range(first, DONE_AREA[3], DONE_STEP):
        if any(abs(y - other) < 120 for other, _ in rows):
            continue
        if any(abs(y - other) <= 12 for other in unfaced) or _unread_slot(frame, y, dark_names):
            rows.append((y, Done('')))
    return tuple(row for _, row in rows)


def again(frame, task):
    """「一键协助」按钮上只有这四个字。多出来的字可能是价格，不点。"""
    return _join_x(_read(frame, task, AGAIN_AREA)) == '一键协助'


def cards(frame, task):
    """看得全的角色卡，照游戏的顺序，有额外收益的提到前面。说明看不懂的不算。"""
    bonus, plain = [], []
    for y in range(CARD_Y, CARD_Y + CARD_DY*CARD_ROWS, CARD_DY):
        for text, point in sorted(_read(frame, task, (235, y+NOTE_Y-25, 1310, y+NOTE_Y+25)), key=lambda item: item[1]):
            if '收益' in text:
                (plain if '没有' in text else bonus).append((CARD_X + CARD_DX*round((point[0]-CARD_X)/CARD_DX), y))
    return tuple(bonus + plain)


def _taken(frame, x, y):
    """协助小队的这个位置有没有人。空位是一块纯色加中间的「＋」，避开它看四角。"""
    return max(frame[y+dy:y+dy+22, x+dx:x+dx+22, :3].std() for dx in (-30, 8) for dy in (-30, 8)) > 10


def team(frame, task):
    """选人页右边的协助小队。不在选人页时为 None。"""
    if page(frame, task) != PICK:
        return None
    buttons = _read(frame, task, START_AREA)
    if (_join_x(buttons).strip(_BUTTON_BARS) != '开始协助'
            and sum(text.strip(_BUTTON_BARS) == '开始协助' for text, _ in buttons) != 1):
        return None
    return Team(sum(_taken(frame, *slot) for slot in SLOTS), bool(frame[966:1012, 1440:1520, 2].mean() > 150),
                _cut(frame, *REWARD), tuple(_cut(frame, *slot) for slot in SLOTS))


def free_of_charge(frame, task):
    """按钮上只有「开始协助」，它和奖励之间也没有别的字。多出来的字可能是价格，不点。"""
    return _join_x(_read(frame, task, START_AREA)) == '开始协助' and not _read(frame, task, PRICE_AREA)
