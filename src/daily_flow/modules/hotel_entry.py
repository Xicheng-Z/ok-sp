"""希尔伯特旅馆入场识别。只返回当前画面的一步建议，不发送输入。"""
from math import isfinite
import re
from unicodedata import normalize

from src.daily_flow.ocr import read_region_words as _read
from src.daily_flow.modules import hotel_difficulty as difficulty

HOTEL = '希尔伯特旅馆'
LAYER = '辉煌岁月层级'
TODO_TITLE = '待办事项'
_TODO_SIBLINGS = ('城中漫游', '历练', '假想实验', '作战范式')


def _text(frame, task, box):
    return ''.join(_read(frame, task, *box))


def _norm(text):
    return ''.join(normalize('NFKC', text).split())


def _ocr_boxes(frame, task, left, top, right, bottom, *, threshold=.80):
    """复用 ok-script 区域 OCR 返回整帧坐标下的 (规范文本, (cx, cy), (x1, y1, x2, y2))。"""
    ocr = getattr(task, 'ocr', None)
    if not callable(ocr):
        return []
    boxes = ocr(
        frame=frame[:, :, :3],
        x=left / 1920,
        y=top / 1080,
        to_x=right / 1920,
        to_y=bottom / 1080,
        threshold=threshold,
    )
    out = []
    for word in boxes or ():
        raw_name = getattr(word, 'name', None)
        if not isinstance(raw_name, str):
            continue
        name = _norm(raw_name)
        if not name:
            continue
        values = tuple(getattr(word, key, None) for key in ('x', 'y', 'width', 'height'))
        if all(isinstance(v, (int, float)) and isfinite(v) for v in values):
            x, y, w, h = values
            cx, cy = round(x + w / 2), round(y + h / 2)
            bbox = (round(x), round(y), round(x + w), round(y + h))
        else:
            try:
                cx, cy = word.center()
            except (AttributeError, TypeError):
                continue
            if not (isinstance(cx, (int, float)) and isinstance(cy, (int, float)) and isfinite(cx) and isfinite(cy)):
                continue
            cx, cy = round(cx), round(cy)
            bbox = (cx, cy, cx, cy)
        out.append((name, (cx, cy), bbox))
    return out


def _todo_header(frame, task):
    """核对左上「待办事项」主标题及当前页签副标题。"""
    top = _text(frame, task, (90, 22, 260, 68))
    if top != TODO_TITLE:
        return False, ''
    sub = _text(frame, task, (90, 52, 290, 102))
    return True, sub


def _is_sibling_tab(name):
    if name in _TODO_SIBLINGS:
        return True
    return any(name.endswith(sib) and len(name) <= len(sib) + 2 for sib in _TODO_SIBLINGS)


def _find_todo_hotel_tab(frame, task):
    """在待办事项顶部页签栏动态定位唯一的「希尔伯特旅馆」页签，并要求至少一个同行页签交叉核验。"""
    words = _ocr_boxes(frame, task, 240, 190, 1680, 280, threshold=.80)
    hotel_tabs = []
    siblings = set()
    for name, (cx, cy), bbox in words:
        if not (280 <= cx <= 1640 and 200 <= cy <= 268):
            continue
        if name == HOTEL:
            hotel_tabs.append(((cx, cy), bbox))
        elif _is_sibling_tab(name):
            siblings.add(name)
    if len(hotel_tabs) == 1 and siblings:
        return hotel_tabs[0]
    return None


def _tab_is_selected(frame, tab_center, sub_title):
    """交叉核验左上副标题与顶部「希尔伯特旅馆」页签亮底选中态（过滤过渡未渲染帧）。"""
    if HOTEL not in sub_title:
        return False
    cx, cy = tab_center
    y1, y2 = max(0, cy - 20), min(1080, cy + 20)
    x1, x2 = max(0, cx - 85), min(1920, cx + 85)
    patch = frame[y1:y2, x1:x2, :3]
    if patch.size == 0:
        return False
    # 实机未选中/过渡帧亮底比例 <= 0.11，选中亮白底 >= 0.69。
    return float((patch.min(axis=2) > 155).mean()) >= 0.35


def _find_todo_hotel_card(frame, task):
    """动态识别「希尔伯特旅馆」页签下的左侧活动卡片，返回避开「积分兑换」的主画作安全点击坐标。"""
    words = _ocr_boxes(frame, task, 240, 280, 920, 860, threshold=.75)
    titles = []
    weeklies = []
    exchanges = []
    for name, (cx, cy), bbox in words:
        if name == HOTEL and 320 <= cx <= 840 and 520 <= cy <= 760:
            titles.append(((cx, cy), bbox))
        elif '每周积分' in name and 260 <= cx <= 720 and 290 <= cy <= 460:
            weeklies.append(((cx, cy), bbox))
        elif '积分兑换' in name and 260 <= cx <= 720 and 680 <= cy <= 840:
            exchanges.append(((cx, cy), bbox))
    if len(titles) != 1 or not weeklies:
        return None
    (tx, _), (_, ty1, _, _) = titles[0]
    _, (_, _, _, wy2) = weeklies[0]
    if ty1 <= wy2 + 60:
        return None
    click_x = tx
    click_y = round(wy2 + (ty1 - wy2) * 0.50)
    if exchanges:
        exchange_top = min(box[1] for _, box in exchanges)
        if click_y > exchange_top - 80:
            click_y = exchange_top - 120
    if not (320 <= click_x <= 840 and 380 <= click_y <= 660):
        return None
    art = frame[max(0, click_y - 40):min(1080, click_y + 40),
                max(0, click_x - 60):min(1920, click_x + 60), :3]
    if art.size == 0 or float(art.std()) <= 8.0:
        return None
    return click_x, click_y


def todo_entry_inspect(frame, task):
    """检查待办事项入口页面，返回 (action, reject_reason)。"""
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920) or task is None:
        return None, None
    is_todo, sub_title = _todo_header(frame, task)
    if not is_todo:
        return None, None
    tab = _find_todo_hotel_tab(frame, task)
    if tab is None:
        return None, '待办事项页签栏未就绪，等待新帧'
    tab_center, _ = tab
    if HOTEL not in sub_title:
        return ('切换希尔伯特旅馆页签', tab_center), None
    if not _tab_is_selected(frame, tab_center, sub_title):
        return None, '希尔伯特旅馆页签切换过渡中，等待亮底稳定'
    card_pos = _find_todo_hotel_card(frame, task)
    if card_pos is None:
        return None, '希尔伯特旅馆活动卡片加载中，等待渲染完成'
    return ('点击希尔伯特旅馆卡片', card_pos), None


def todo_entry_reject_reason(frame, task):
    """待办事项页尚未满足点击条件时返回具体原因，便于日志诊断。"""
    action, reject = todo_entry_inspect(frame, task)
    return None if action else reject


def _menu_todo_pos(frame, task, hit):
    """在主菜单中定位「待办事项」入口，优先复用 sp_auto_roam_entry 模板，再用区域 OCR 核验。"""
    menu_context = bool(
        hit('menu_anchor', 250, 255, 475, 355, threshold=.84)
        or hit('menu_label', 380, 575, 515, 625, threshold=.85)
        or _text(frame, task, (402, 582, 502, 622)) == '城中动向'
    )
    if not menu_context:
        return None
    roam = hit('roam_entry', 501, 445, 619, 515, threshold=.85)
    if roam is not None:
        return roam
    if _text(frame, task, (402, 582, 502, 622)) != '城中动向':
        return None
    matches = [
        center
        for name, center, _ in _ocr_boxes(frame, task, 501, 455, 615, 508, threshold=.80)
        if name == TODO_TITLE and 510 <= center[0] <= 608 and 462 <= center[1] <= 502
    ]
    if len(matches) == 1:
        return matches[0]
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


def _prompt_key_f(frame, task, expected_label):
    """核对交互提示按键为 F；孤立 F 偶发漏读时仅用完整交互条精确补证，冲突键绝不放行。"""
    key = _text(frame, task, (913, 533, 983, 599))
    if key:
        return key == 'F'
    return _text(frame, task, (870, 505, 1310, 610)) == 'F' + expected_label


def entry_action(frame, task, hit):
    """返回 (动作名称, 客户区坐标或 esc/f)，彻底经由「待办事项」进入旅馆，所有消费与未知页均不给动作。"""
    if frame is None or frame.shape[:2] != (1080,1920) or task is None:
        return None
    header = _text(frame,task,(100,29,297,98))
    if HOTEL in header and TODO_TITLE not in header:
        if LAYER in header:
            return _registration(frame, task)
        if (_text(frame,task,(1115,947,1350,1011)) == LAYER
                and '每周报酬' in _text(frame,task,(72,285,235,356))):
            return '选择辉煌岁月层级', (1235,981)
        return None

    interaction = _text(frame,task,(1050,537,1300,590))
    if interaction in (HOTEL,'开启战斗') and _prompt_key_f(frame, task, interaction):
        if interaction == HOTEL:
            return '进入希尔伯特旅馆', 'f'
        if (re.fullmatch(r'1/[1-9][0-9]*', _text(frame,task,(49,111,160,187)).replace('进度',''))
                and LAYER in _text(frame,task,(50,238,370,276))
                and _text(frame,task,(72,287,365,328)) == '与目标交互后开启战斗'):
            return '第一房开启战斗', 'f'
        return None

    todo_action, _ = todo_entry_inspect(frame, task)
    if todo_action is not None:
        return todo_action
    if _todo_header(frame, task)[0]:
        return None

    todo_pos = _menu_todo_pos(frame, task, hit)
    if todo_pos is not None:
        return '打开待办事项', todo_pos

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
    return _prompt_key_f(frame, task, '开启战斗')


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
    for name, (cx, _), (x1, ly, x2, y2) in _ocr_boxes(frame, task, 260, 80, 1820, 520, threshold=.80):
        if name != '战斗':
            continue
        w, h = x2 - x1, y2 - ly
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
