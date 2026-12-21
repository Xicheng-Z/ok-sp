"""希尔伯特旅馆战后三选一。每帧只给出一个候选操作，不发送输入。"""
from src.daily_flow.modules import hotel_policy
from src.daily_flow.modules.hotel_catalog import exact_item
from src.daily_flow.ocr import read_region_words as _read
from src.daily_flow.modules.hotel_special import (
    CHOICE_CONFIRM,
    CHOICE_COST,
    CHOICE_LABEL,
    MODAL_TITLE,
    ROOM_TITLE,
    choice_button,
    confirm_button_issue,
)
from src.daily_flow.modules.hotel_strategy import CFG_SMART_CARDS, choose_card_index, remember_selection

CARD_CENTERS = ((506, 512), (960, 512), (1416, 512))
NAME_X = CENTERS = (506, 962, 1416)
CLICK_X = tuple(p[0] for p in CARD_CENTERS)
BUFF_KINDS = frozenset(('催化剂', '礼宾卡'))
RESHAPE_TITLE = '催化剂重塑'
RESHAPE_PROMPT_BOX = (750, 35, 1220, 95)
RESHAPE_LEFT_NAME = (600, 442, 905, 492)
RESHAPE_RIGHT_NAME = (1015, 442, 1320, 492)
RESHAPE_CONFIRM_ACTION = ('确认催化剂重塑', CHOICE_CONFIRM)
_COST_KEYWORDS = ('消耗', '购买', '花费', '扣除', '支付', '精力', '兑换')


def card_names(frame, task, kind='礼宾卡') -> tuple[str, str, str] | None:
    """只读标题带，避免把卡面说明里的其他牌名当作标题。"""
    if not callable(getattr(task, 'ocr', None)):
        return None
    # 催化剂标题在 720p 客户区 y≈305，归一化后约 458。
    top, bottom = (426, 490) if kind == '催化剂' else (393, 456)
    return tuple(''.join(_read(frame, task, x - 126, top, x + 126, bottom)) for x in NAME_X)


def group_names(frame, task, kind):
    """只用三张不同的、本类已知的完整牌名区分同房不同组。"""
    if kind not in BUFF_KINDS:
        return None
    names = card_names(frame, task, kind)
    if not names or len(names) != 3:
        return None
    items = tuple(exact_item(kind, name) for name in names)
    canonical = tuple(item.name for item in items if item is not None)
    return canonical if len(set(canonical)) == 3 else None


def _edge_stats(frame, kind):
    def light(x, y, r, b):
        return frame[y:b, x:r, :3].min(axis=2)

    edges = [light(x, 270, r, 403) for x, r in (
        (322, 366), (651, 690), (784, 812), (1111, 1139), (1237, 1268), (1571, 1606))]
    if kind == '礼宾卡':
        white = [edge > 220 for edge in edges]
        bright = [mask.any(axis=1).sum() for mask in white]
        conflict = [(mask[:, :-1] & mask[:, 1:]).any(axis=1).sum() for mask in white]
        return bright, conflict, 50, 65
    bright = [(edge > 179).sum() for edge in edges]
    return bright, bright, 60, 180


def selected_slot(frame, kind) -> int | None:
    """读取当前页面唯一高亮的卡列索引 (0/1/2)；未选、单边亮或多列高亮均返回 None。"""
    shape = getattr(frame, 'shape', ())
    if (len(shape) != 3 or shape[:2] != (1080, 1920) or shape[2] < 3
            or not hasattr(frame, '__array_interface__') or kind not in BUFF_KINDS):
        return None
    bright, conflict, dark_limit, lit_limit = _edge_stats(frame, kind)
    lit = [i for i in range(3) if min(bright[i * 2], bright[i * 2 + 1]) > lit_limit]
    if len(lit) != 1:
        return None
    idx = lit[0]
    other_edges = [v for i, v in enumerate(conflict) if i // 2 != idx]
    return idx if max(other_edges) <= dark_limit else None


def cards_action(frame, task, *, selected_x=None, pending_kind=None, team=None, preferred_tags=(), picked_tags=(), smart=None, takeover=False) -> tuple[str, tuple[int, int]] | None:
    """识别催化剂/礼宾卡三选一页。

    先按用户设置筛选候选，智能评分只在同一优先级内生效，
    但确认前仍严格核验目标卡亮边、其余两卡未高亮以及金色 F 确认按钮无费用遮挡。
    """
    shape = getattr(frame, 'shape', ())
    if (len(shape) != 3 or shape[:2] != (1080, 1920) or shape[2] < 3
            or not hasattr(frame, '__array_interface__') or not callable(getattr(task, 'ocr', None))):
        return None

    def light(x, y, r, b):
        return frame[y:b, x:r, :3].min(axis=2)

    # 两种页面的槽位略有横向差异。先核对 1、2、3 键帽都在，排除确认后的单卡动画。
    centers = NAME_X
    for x in centers:
        key = light(x-24, 774, x+24, 804)
        # 选中后的流光会照亮键帽外侧，核对键帽内部的暗底和数字。
        inner = key[6:24,12:36]
        if (not 55 <= (key > 120).sum() <= 340
                or ((key < 75).mean() < .42 and not (
                    (inner < 75).mean() >= .35 and (inner > 120).sum() >= 35))):
            return None

    title = ''.join(_read(frame, task, 1345, 29, 1479, 87))
    if title not in ('查看催化剂', '查看礼宾卡'):
        return None
    kind = title[2:]
    for x in centers:
        # 礼宾卡说明是浅色纸面，催化剂说明是蓝底亮字，三列应与标题一致。
        ratio = (light(x-105, 501, x+105, 576) > 165).mean()
        if kind == '礼宾卡' and ratio < .58:
            return None
        if kind == '催化剂' and not .015 < ratio < .40:
            return None

    button = choice_button(frame, task, kind)
    if pending_kind is not None and pending_kind != kind:
        # 已切到另一类完整、免费的未选择页面：旧卡位不能替新页确认。
        if pending_kind not in BUFF_KINDS or selected_x not in CLICK_X or button != '选择':
            return None
        selected_x = None
    if not button or (selected_x is not None and button != '确认'):
        return None
    target_idx = 1
    names = None
    strategy = None
    cfg = getattr(task, 'config', None) or {}
    mode = cfg.get(hotel_policy.MODE, hotel_policy.OPTIONS[0])
    if selected_x is not None:
        if selected_x not in CLICK_X:
            return None
        target_idx = CLICK_X.index(selected_x)
    elif mode in hotel_policy.OPTIONS[:2]:
        names = card_names(frame, task, kind)
        slots = hotel_policy.candidates(kind, names, mode, priority=hotel_policy.priorities(task, kind),
                                        track=cfg.get(hotel_policy.TRACK, '通用'))
        target_idx = slots[0]
        active_team = team if team is not None else getattr(task, '_hotel_team', None)
        use_smart = smart if smart is not None else cfg.get(CFG_SMART_CARDS, active_team is not None)
        if use_smart and len(slots) > 1:
            pref = preferred_tags or getattr(task, '_hotel_preferred_tags', ())
            picked = picked_tags or getattr(task, '_hotel_picked_tags', ())
            choice = choose_card_index(kind, names, team=active_team, preferred_tags=pref,
                                       picked_tags=picked, fallback_index=target_idx, eligible_indices=slots)
            if choice.used_strategy and choice.index in slots:
                target_idx = choice.index
                strategy = choice

    # 金色礼宾卡悬停时有大片金边，选中才有贯穿两侧的近白色光条。
    # 金边闪烁时单列高光可超过半数行。冲突检查要求横向相邻的白光，
    # 确认仍须同一目标两边都发亮，兼容缩放后的细白线。
    bright, conflict, dark_limit, lit_limit = _edge_stats(frame, kind)
    if takeover and selected_x is None and button == '确认':
        current_idx = selected_slot(frame, kind)
        if current_idx is None:
            return None
        remember_selection(task, kind, CLICK_X[target_idx], names, target_idx)
        info_set = getattr(task, 'info_set', None)
        if strategy is not None and callable(info_set):
            info_set('旅馆选卡策略', strategy.reason)
        if current_idx != target_idx:
            return '选择' + kind, CARD_CENTERS[target_idx]
        return '确认' + kind, CHOICE_CONFIRM
    other_edges = [v for i, v in enumerate(conflict) if i // 2 != target_idx]
    if max(other_edges) > dark_limit:
        return None
    left, right = bright[target_idx * 2], bright[target_idx * 2 + 1]
    if button == '选择' and max(conflict) <= dark_limit and selected_x is None:
        remember_selection(task, kind, CLICK_X[target_idx], names, target_idx)
        info_set = getattr(task, 'info_set', None)
        if strategy is not None and callable(info_set):
            info_set('旅馆选卡策略', strategy.reason)
        return '选择' + kind, CARD_CENTERS[target_idx]
    if button == '确认' and min(left, right) > lit_limit:
        return '确认' + kind, CHOICE_CONFIRM
    return None


def _reshape_layout_issue(frame) -> str | None:
    """核验催化剂重塑的左右双卡对比布局与中间右指箭头，不依赖具体卡片颜色、名称或等级。"""
    import cv2
    import numpy as np

    gray = cv2.cvtColor(frame[:, :, :3], cv2.COLOR_BGR2GRAY)
    left_card = float(gray[230:765, 590:915].mean())
    right_card = float(gray[230:765, 1005:1330].mean())
    left_bg = float(gray[260:740, 340:540].mean())
    right_bg = float(gray[260:740, 1380:1580].mean())
    mid_gap = float(gray[260:740, 925:995].mean())

    # 左右双卡须相对外侧暗背景清晰凸出，且两卡之间有暗缝分隔（排除三选一布局与居中弹窗遮挡）。
    if (max(left_bg, right_bg) > 85
            or left_card < left_bg + 18
            or right_card < right_bg + 18
            or mid_gap > min(left_card, right_card) - 10):
        return '左右双卡对比布局未确认或存在遮挡'

    # 中间右指尖括号箭头（>）：暗缝中的独立亮图形，左宽右尖、上下居中。
    patch = frame[455:535, 925:995, :3]
    min_ch = patch.min(axis=2)
    bright = min_ch > 170
    count = int(bright.sum())
    if not (80 <= count <= 1400) or float((min_ch < 95).mean()) < 0.70:
        return '中间重塑箭头未确认'
    ys, xs = np.where(bright)
    w = int(xs.max() - xs.min() + 1)
    h = int(ys.max() - ys.min() + 1)
    if not (10 <= w <= 48 and 18 <= h <= 60):
        return '中间重塑箭头尺寸异常'
    mid_y = (float(ys.min()) + float(ys.max())) / 2.0
    right_ys = ys[xs >= xs.max() - 3]
    left_ys = ys[xs <= xs.min() + 3]
    right_span = int(right_ys.max() - right_ys.min()) if right_ys.size else h
    left_span = int(left_ys.max() - left_ys.min()) if left_ys.size else 0
    if (abs(float(right_ys.mean()) - mid_y) > max(8.0, h * 0.30)
            or left_span < max(10, int(h * 0.50))
            or right_span > max(14, int(h * 0.55))):
        return '中间重塑箭头形状未确认'
    return None


def catalyst_reshape_inspect(frame, task) -> tuple[tuple[str, tuple[int, int]] | None, tuple[str, str] | None, str | None]:
    """独立识别「催化剂重塑」页，返回 (action, (左卡名, 右卡名), 拒绝原因)。

    通过左上「催化剂重塑」、顶部重塑提示、左右对比双卡布局、中间箭头、有效目标名以及
    右下免费金色 F 确认按钮交叉核验；绝不点击右卡循环刷新图标。
    """
    shape = getattr(frame, 'shape', ())
    if (len(shape) != 3 or shape[:2] != (1080, 1920) or shape[2] < 3
            or not hasattr(frame, '__array_interface__') or not callable(getattr(task, 'ocr', None))):
        return None, None, None
    title = ''.join(_read(frame, task, *ROOM_TITLE))
    if title != RESHAPE_TITLE:
        return None, None, None

    prompt_text = ''.join(_read(frame, task, *RESHAPE_PROMPT_BOX))
    if not ('催化剂' in prompt_text and '重塑' in prompt_text):
        return None, None, f'顶部重塑提示未确认(当前={prompt_text or "空"})'
    if any(word in prompt_text for word in _COST_KEYWORDS):
        return None, None, f'顶部提示包含费用字样({prompt_text})'

    btn_issue = confirm_button_issue(frame, task, expected_title=RESHAPE_TITLE)
    if btn_issue is not None:
        return None, None, btn_issue

    layout_issue = _reshape_layout_issue(frame)
    if layout_issue is not None:
        return None, None, layout_issue

    left_name = ''.join(_read(frame, task, *RESHAPE_LEFT_NAME))
    right_name = ''.join(_read(frame, task, *RESHAPE_RIGHT_NAME))
    if not left_name or not right_name:
        return None, None, f'重塑目标名称未完整读取(左={left_name or "空"}, 右={right_name or "空"})'
    if any(word in left_name or word in right_name for word in _COST_KEYWORDS):
        return None, None, '卡片区域出现费用或消费提示'
    return RESHAPE_CONFIRM_ACTION, (left_name, right_name), None


def reshape_action(frame, task) -> tuple[str, tuple[int, int]] | None:
    """便捷封装：仅返回通过全部核验的催化剂重塑确认动作，否则返回 None。"""
    action, _, _ = catalyst_reshape_inspect(frame, task)
    return action


def card_page_reject_reason(frame, task, title: str) -> str:
    """当页面仅识别出选卡标题而未通过选卡核验时，返回具体缺失或拦截原因。"""
    if _read(frame, task, *MODAL_TITLE):
        return '存在弹窗干扰'
    cost_words = _read(frame, task, *CHOICE_COST)
    if cost_words:
        return f'确认区出现费用文字({"".join(cost_words)})'
    x, y, r, b = CHOICE_COST
    if frame[y:b, x:r, :3].max() >= 120:
        return '确认区存在费用图标或非空像素'
    label = ''.join(_read(frame, task, *CHOICE_LABEL))
    if label not in ('确认', 'F确认'):
        return f'右下确认按钮文字未就绪(当前={label or "空"})'
    if title in ('催化剂选择', '礼宾卡选择'):
        # 核对 1/2/3 键帽是否齐全
        missing_caps = []
        for idx, cx in enumerate(NAME_X, 1):
            key = frame[774:804, cx - 24:cx + 24, :3].min(axis=2)
            inner = key[6:24, 12:36]
            if (not 55 <= (key > 120).sum() <= 340
                    or ((key < 75).mean() < .42 and not (
                        (inner < 75).mean() >= .35 and (inner > 120).sum() >= 35))):
                missing_caps.append(str(idx))
        if missing_caps:
            return f'三选一键帽未完整显示(缺失={",".join(missing_caps)})'
    if label == 'F确认':
        btn_issue = confirm_button_issue(frame, task, expected_title=title)
        if btn_issue is not None:
            return btn_issue
        return '目标卡列高亮状态不唯一或仍在切换动画'
    return '卡片布局或选中状态尚未稳定'
