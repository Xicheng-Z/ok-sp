"""希尔伯特旅馆入场识别。只返回当前画面的一步建议，不发送输入。"""
import re
from unicodedata import normalize

from src.daily_flow.ocr import read_region_words as _read
from src.daily_flow.modules import hotel_difficulty as difficulty

HOTEL = '希尔伯特旅馆'
LAYER = '辉煌岁月层级'
SCROLL_AREA = (74, 138, 306, 978)
EVENT_TITLE = (103,43,241,91)


def same_event_list(reference, frame):
    """仅在已确认目录的一组滚动中，核对不随列表移动的标题。"""
    import cv2
    l,t,r,b = EVENT_TITLE
    title = reference[t:b,l:r,:3]
    current = frame[t:b,l:r,:3]
    return (title.std() > 12 and cv2.absdiff(title, current).mean() < 12
            and cv2.matchTemplate(current, title, cv2.TM_CCOEFF_NORMED)[0,0] > .91)


def _text(frame, task, box):
    return ''.join(_read(frame, task, *box))


def _bright(frame, box):
    l, t, r, b = box
    patch = frame[t:b, l:r, :3]
    min_ch = patch.min(axis=2)
    # 兼容纯白亮底与淡金/米白呼吸光效按钮（如城中大事「前往」按钮），禁用灰底或暗背景仍严格排除。
    lit = (min_ch > 175) | ((min_ch > 135) & (patch[:, :, 1] > 175) & (patch[:, :, 2] > 185))
    return int(lit.sum()) >= 3000


def _event_hotel_title_visible(frame, task):
    if _text(frame, task, (1620, 169, 1890, 218)) == HOTEL:
        return True
    return HOTEL in _text(frame, task, (1580, 155, 1900, 230))


def _event_go_text_visible(frame, task):
    if _text(frame, task, (1560, 953, 1735, 1026)) == '前往':
        return True
    return _text(frame, task, (1520, 945, 1780, 1030)) == '前往'


def event_page_reject_reason(frame, task):
    """城中大事已停留在希尔伯特旅馆详情页但未返回「前往」动作时，给出具体拒绝原因。"""
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920) or task is None:
        return None
    if _text(frame, task, EVENT_TITLE) != '城中大事':
        return None
    if not _event_hotel_title_visible(frame, task):
        return None
    if not _event_go_text_visible(frame, task):
        return '右下「前往」按钮文字未读到'
    if not _bright(frame, (1490, 969, 1810, 1007)):
        return '右下「前往」按钮亮底像素不足'
    return None


def _registration(frame, task):
    slots = difficulty.read_slots(frame)
    if not slots:
        return None
    selected, highest = slots
    wanted = difficulty.target(getattr(task, 'config', {}), highest)
    if not wanted or _text(frame,task,(1430,97,1650,138)) != LAYER:
        return None
    if _text(frame,task,(1539,953,1742,1026)) != '登记入住':
        return None
    if wanted != selected:
        # 点击徽章内侧，避开难度文字与选中光带。
        x = difficulty.CENTERS[difficulty.TIERS.index(wanted)]
        return '选择难度' + wanted, (x+17, 959)
    title = _text(frame,task,(1430,132,1565,174))
    if title in ('', '难度'):
        title = _text(frame,task,(1428,134,1530,176))
    # 缩放后宽裁区会把 III 读为 IIII/IIIII，或截掉竖线。只对 I 系列补读，
    # 最终仍要求 OCR、逐列笔画以及唯一高亮档三者一致。
    if (selected == 'III' and title != '难度III'
            and re.fullmatch(r'难度I{0,5}', title)):
        title = _text(frame,task,(1430,136,1524,169))
    if not difficulty.title_matches(frame, title, selected):
        return None
    # 金色按钮有明暗动画，分别核实文字两侧亮底。点击左翼以便悬停后再读文字。
    for x in (1510, 1700):
        wing = frame[970:1006,x:x+65,:3]
        if (wing.min(axis=2) > 116).mean() < .70 or wing[:,:,1].mean() < 160:
            return None
    return '登记入住难度' + wanted, (1518, 988)


def _hotel_in_list(frame, task):
    l,t,r,b = SCROLL_AREA
    boxes = task.ocr(frame=frame[t:b,l:r,:3], threshold=.80, log=False, screenshot=False)
    names = set()
    found = []
    for word in boxes or ():
        name = getattr(word,'name','')
        if not isinstance(name,str):
            continue
        name = ''.join(normalize('NFKC',name).split())
        names.add(name)
        if name == HOTEL:
            try:
                x = round(l+word.x+word.width/2)
                y = round(t+word.y+word.height/2)
            except (AttributeError,TypeError):
                continue
            if 90 <= x <= 285 and 160 <= y <= 960:
                found.append((x,y))
    if len(found) == 1:
        return '选择希尔伯特旅馆', found[0]
    # 初始活动目录还未滚到旅馆。仅在已见过的上方目录中建议向下滚动。
    if not found and len(names.intersection({'十四日推演','开幕签到','成长叙事','拾星入夜','课题搭档'})) >= 2:
        return '下翻活动列表', 'scroll'


def entry_action(frame, task, hit):
    """返回 (动作名称, 客户区坐标或 esc/f/scroll)，所有消费与未知页均不给动作。"""
    if frame is None or frame.shape[:2] != (1080,1920) or task is None:
        return None
    header = _text(frame,task,(100,29,297,98))
    if HOTEL in header:
        if LAYER in header:
            return _registration(frame, task)
        if (_text(frame,task,(1115,947,1350,1011)) == LAYER
                and '每周报酬' in _text(frame,task,(72,285,235,356))):
            return '选择辉煌岁月层级', (1235,981)
        return None

    interaction = _text(frame,task,(1050,537,1300,590))
    if interaction in (HOTEL,'开启战斗') and _text(frame,task,(913,533,983,599)) == 'F':
        if interaction == HOTEL:
            return '进入希尔伯特旅馆', 'f'
        if (re.fullmatch(r'1/[1-9][0-9]*', _text(frame,task,(49,111,160,187)).replace('进度',''))
                and LAYER in _text(frame,task,(50,238,370,276))
                and _text(frame,task,(72,287,365,328)) == '与目标交互后开启战斗'):
            return '第一房开启战斗', 'f'
        return None

    if _text(frame,task,EVENT_TITLE) == '城中大事':
        if _event_hotel_title_visible(frame, task):
            if _event_go_text_visible(frame, task) and _bright(frame,(1490,969,1810,1007)):
                return '前往希尔伯特旅馆', (1650,989)
            # 已确认在旅馆详情页，按钮文字或亮底短暂漏读时等待下一帧复核，禁止退回重复点击左侧页签。
            return None
        return _hotel_in_list(frame,task)
    if ((hit('menu_anchor',250,255,475,355,threshold=.84)
         or _text(frame,task,(402,469,497,497)) == '城中大事')
            and _text(frame,task,(402,589,497,618)) == '城中动向'
            and _text(frame,task,(402,469,497,497)) == '城中大事'):
        return '打开城中大事', (449,482)
    if (hit('hud_h',310,25,365,88,threshold=.84)
            and (hit('hud_tab',1780,1008,1895,1069,threshold=.84)
                 or hit('hud_j',38,134,108,220,threshold=.81))):
        return '打开主菜单', 'esc'
    return None

def room_start(frame, task):
    """This is not a generic F action; the runtime also binds it to the room counter."""
    if (_text(frame, task, (1050,537,1300,590)) != '开启战斗'
            or _text(frame, task, (72,287,365,328)) != '与目标交互后开启战斗'):
        return False
    # 红毯上孤立的 F 常被 OCR 丢弃。仅在漏读时用完整交互条补证，冲突键不放行。
    key = _text(frame, task, (913,533,983,599))
    if key:
        return key == 'F'
    return _text(frame, task, (870,505,1310,610)) == 'F开启战斗'


def hourglass_marker(frame):
    """识别场地中的蓝色战斗沙漏，返回 (center_x, center_y, width, height) 或 None。"""
    import cv2
    import numpy as np
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return None
    b, g, r = cv2.split(frame[220:780, 140:1780, :3].astype(np.int16))
    ice = ((b > 150) & (g > 130) & (b - r > 18) & (b >= g - 4)).astype('uint8')
    closed = cv2.morphologyEx(ice, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    candidates = []
    for u, v, w, h, area in cv2.connectedComponentsWithStats(closed)[2][1:]:
        u, v, w, h, area = map(int, (u, v, w, h, area))
        if area >= 450 and 20 <= w <= 280 and 48 <= h <= 420 and h >= 1.10 * w:
            candidates.append((140 + u + w // 2, 220 + v + h // 2, w, h, area))
    if not candidates:
        return None
    # 地面倒影可能与主体同轴分离；按横坐标聚合，若存在多个横向分离目标则拒判。
    primary = max(candidates, key=lambda c: c[4])
    if any(abs(c[0] - primary[0]) > 90 for c in candidates):
        return None
    return primary[:4]


def _battle_start_label(frame, task):
    """在「与目标交互后开启战斗」阶段读取战斗目标上方「战斗」+双剑位置。"""
    from src.daily_flow.modules import hotel_door
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920) or not callable(getattr(task, 'ocr', None)):
        return None
    found = []
    for word in task.ocr(frame=frame[80:520, 260:1820, :3], threshold=.80, log=False, screenshot=False) or ():
        name = getattr(word, 'name', None)
        if not isinstance(name, str) or ''.join(normalize('NFKC', name).split()) != '战斗':
            continue
        try:
            cx = round(word.x + word.width / 2) + 260
            ly = round(word.y) + 80
            w, h = word.width, word.height
        except (AttributeError, TypeError):
            continue
        if 20 <= w <= 130 and 10 <= h <= 75 and 300 <= cx <= 1780 and 95 <= ly <= 460:
            if hotel_door._battle_marker(frame, cx, ly):
                found.append((cx, ly))
    if len(found) == 1:
        return found[0]
    return None


def battle_start_offset(cx, width):
    """右越肩视角下战斗沙漏相对前进线的水平偏差。"""
    aim_x = max(760, min(900, 920 - round(width * .90)))
    return cx - aim_x


def battle_start_marker(frame, task=None):
    """综合蓝色沙漏与上方「战斗」双剑目标定位战斗交互点，返回 (offset, width) 或 None。"""
    from src.daily_flow.modules import hotel_door
    glass = hourglass_marker(frame)
    if glass is not None:
        cx, _, width, height = glass
        if width * height >= 3000 or width >= 48:
            return battle_start_offset(cx, width), width
        if task is not None:
            lbl = _battle_start_label(frame, task)
            if lbl and abs(lbl[0] - cx) <= max(90, width):
                return battle_start_offset(cx, width), width
        return battle_start_offset(cx, width), width
    if task is not None:
        lbl = _battle_start_label(frame, task)
        if lbl and hotel_door._hourglass_below(frame, lbl[0], lbl[1], min_area=200):
            return battle_start_offset(lbl[0], 36), 36
    return None


def battle_start_action(frame, task, *, tracked=False):
    """仅在任务提示明确为「与目标交互后开启战斗」时接近蓝色沙漏并按 F 开启战斗。"""
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920) or task is None:
        return None
    if _text(frame, task, (72, 287, 365, 328)) != '与目标交互后开启战斗':
        return None
    if room_start(frame, task):
        return '开启旅馆战斗', 'f'
    # 若中央出现其他非开启战斗的交互条（如商人或钩索），停止接近避免误触。
    option = _text(frame, task, (1050, 537, 1300, 590))
    key = _text(frame, task, (913, 533, 983, 599))
    if option or key:
        return None
    marker = battle_start_marker(frame, task)
    if marker is None:
        return None if tracked else ('寻找战斗目标', 'battle_scan')
    offset, width = marker
    if width >= 65 and 90 < abs(offset) <= 340:
        return '横移对准战斗目标', 'battle_a' if offset < 0 else 'battle_d'
    if abs(offset) > 90:
        return '对准战斗目标', 'battle_left' if offset < 0 else 'battle_right'
    return '靠近战斗目标', 'battle_walk'
