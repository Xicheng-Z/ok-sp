"""希尔伯特旅馆「选择角色」自动选人排位决策模块（纯视觉零输入）。

职责边界：
- 仅分析 1920×1080 归一化画面并给出下一步单步操作 `(label, (x, y))` 或核验完成的 `TeamState`，
  不直接发送键鼠输入，也不做任何战斗切人操作。
- 把指定或策略选出的 1~4 号位角色准确放进底部 4 个槽位（1 号为主控，2~4 号为协战），
  若发现槽位错位、顺序不符或存在未知占位，优先点击清空按钮后按 1→4 顺序逐槽填入并逐帧核验。
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable

import numpy as np

from src.daily_flow.char_catalog import BY_SLUG, ELEMENT_ZH, resolve_character
from src.daily_flow.char_recog import (
    HOTEL_CLEAR_BUTTON,
    HOTEL_REGISTER_BUTTON,
    HOTEL_SLOT_CENTERS,
    CharacterRecognizer,
    RosterCard,
    SlotState,
    TeamState,
    select_lineup,
)
from src.daily_flow.ocr import read_region_words as _read
from src.resolution import normalize_frame

# 1920×1080 实机标定裁区
ROSTER_HEADER_BOX = (30, 35, 360, 95)        # 左上「选择角色」
LEAD_LABEL_BOX = (675, 920, 780, 960)        # 1 号槽正下方「主控角色」
BOTTOM_HINT_BOX = (680, 775, 1130, 830)      # 「需上阵1名主控角色和至少1名协战角色」
REGISTER_LABEL_BOX = (1615, 955, 1815, 1020) # 右下「登记入住」文字区
REGISTER_WINGS = ((1580, 972, 1645, 1004), (1785, 972, 1848, 1004))

# 配置键名
CFG_AUTO_ROSTER = '旅馆自动选人'
CFG_LINEUP = '旅馆目标阵容'
CFG_ELEMENT = '旅馆偏好属性'
CFG_STYLE = '旅馆流派偏好'
CFG_AUTO_REGISTER = '选人后自动登记'

_ELEMENT_BY_ZH = {zh: slug for slug, zh in ELEMENT_ZH.items()}
_ELEMENT_CHOICES = ['自动', *ELEMENT_ZH.values()]
_STYLE_CHOICES = ['自动', '高频', '低频', '破韧', '持续', '异常', '直伤', '真伤', '协战', '生存']
_SEP_RE = re.compile(r'[,，、/|;\s]+')


@dataclass(frozen=True)
class RosterDecision:
    page_matched: bool
    status: str  # not_roster_page | select_card | focus_slot | clear_slots | register | ready | blocked | unavailable
    action: tuple[str, tuple[int, int]] | None
    cards: tuple[RosterCard, ...] = ()
    slots: tuple[SlotState, ...] = ()
    target: tuple[RosterCard, ...] = ()
    team: TeamState | None = None
    missing: tuple[str, ...] = ()
    reason: str = ''


def configure(task) -> None:
    """为旅馆任务注册可选的选人排位配置项（不影响原有配置键）。"""
    task.default_config.update({
        CFG_AUTO_ROSTER: False,
        CFG_LINEUP: '',
        CFG_ELEMENT: '自动',
        CFG_STYLE: '自动',
        CFG_AUTO_REGISTER: True,
    })
    task.config_type[CFG_ELEMENT] = {'type': 'drop_down', 'options': list(_ELEMENT_CHOICES)}
    task.config_type[CFG_STYLE] = {'type': 'drop_down', 'options': list(_STYLE_CHOICES)}
    if hasattr(task, 'config_description'):
        task.config_description[CFG_AUTO_ROSTER] = '实验功能，默认关闭。若缺少角色头像模板，请手动选人。'
        task.config_description[CFG_LINEUP] = (
            '按 1~4 号位顺序填写角色名（逗号分隔，如：灰姑娘,汀思黎,馨西亚二世,法索）；留空则自动选人。'
        )
        task.config_description[CFG_AUTO_REGISTER] = (
            '关闭后仅完成选人排位并停在「选择角色」页，方便外部脚本接管。'
        )


def parse_lineup_spec(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """解析逗号/顿号/空格分隔的目标阵容名单，去重保序。"""
    if not raw:
        return ()
    tokens = [raw] if isinstance(raw, str) else list(raw)
    out: list[str] = []
    seen: set[str] = set()
    for item in tokens:
        if not isinstance(item, str):
            continue
        for part in _SEP_RE.split(item.strip()):
            part = part.strip()
            if not part:
                continue
            info = resolve_character(part)
            key = info.slug if info else part
            if key not in seen:
                seen.add(key)
                out.append(part)
    return tuple(out)


def parse_element_pref(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    key = raw.strip()
    if not key or key == '自动':
        return None
    if key in _ELEMENT_BY_ZH:
        return _ELEMENT_BY_ZH[key]
    low = key.casefold()
    return low if low in ELEMENT_ZH else None


def parse_style_pref(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    if not raw:
        return ()
    if isinstance(raw, str):
        parts = [p.strip() for p in _SEP_RE.split(raw.strip()) if p.strip() and p.strip() != '自动']
        return tuple(parts)
    return tuple(str(p).strip() for p in raw if str(p).strip() and str(p).strip() != '自动')


def _text(frame: np.ndarray, task, box: tuple[int, int, int, int]) -> str:
    return ''.join(_read(frame, task, *box))


def _norm_frame(frame) -> np.ndarray | None:
    shape = getattr(frame, 'shape', ())
    if len(shape) != 3 or shape[2] < 3 or not hasattr(frame, '__array_interface__'):
        return None
    if shape[:2] == (1080, 1920):
        return frame[:, :, :3]
    try:
        return normalize_frame(frame)[:, :, :3]
    except Exception:
        return None


def is_roster_page(frame, task) -> bool:
    """双锚点核验当前画面为旅馆「选择角色」页面。"""
    img = _norm_frame(frame)
    if img is None or task is None or not callable(getattr(task, 'ocr', None)):
        return False
    header = _text(img, task, ROSTER_HEADER_BOX)
    if '选择角色' not in header:
        return False
    lead_label = _text(img, task, LEAD_LABEL_BOX)
    if '主控' in lead_label:
        return True
    hint = _text(img, task, BOTTOM_HINT_BOX)
    return '主控角色' in hint or '协战角色' in hint


def detect_focused_slot(frame: np.ndarray, *, centers: tuple[tuple[int, int], ...] = HOTEL_SLOT_CENTERS) -> int | None:
    """检测底部 4 槽上方金色向下小箭头 `∨`，返回当前焦点槽位索引 (0..3)。"""
    img = _norm_frame(frame)
    if img is None:
        return None
    scores: list[int] = []
    for cx, cy in centers:
        # 箭头在圆槽上方 46..64px 处（1080p 下 y=828..846, x=cx-14..cx+14）
        patch = img[max(0, cy - 64):max(0, cy - 46), max(0, cx - 14):min(1920, cx + 14)]
        if patch.size == 0:
            scores.append(0)
            continue
        b, g, r = patch[:, :, 0].astype(np.int16), patch[:, :, 1].astype(np.int16), patch[:, :, 2].astype(np.int16)
        # 亮金/奶白色箭头像素：高亮度且偏暖（r >= b - 10, g > 170, r > 180）
        lit = int(((r > 180) & (g > 170) & (r >= b - 10)).sum())
        scores.append(lit)
    best_idx = int(np.argmax(scores))
    best = scores[best_idx]
    others = [v for i, v in enumerate(scores) if i != best_idx]
    second = max(others) if others else 0
    if best >= 18 and best >= second * 2 + 10:
        return best_idx
    return None


def register_button_ready(frame: np.ndarray, task) -> bool:
    """核验右下角「登记入住」按钮已激活（非灰底禁用态）。"""
    img = _norm_frame(frame)
    if img is None or task is None or not callable(getattr(task, 'ocr', None)):
        return False
    if _text(img, task, REGISTER_LABEL_BOX) != '登记入住':
        return False
    for x0, y0, x1, y1 in REGISTER_WINGS:
        wing = img[y0:y1, x0:x1]
        if wing.size == 0:
            return False
        # 禁用灰底平均亮度低（<95）；激活金色/高亮按钮两翼高亮度且偏暖或高亮白
        if float(wing.mean()) < 120.0 or float((wing.max(axis=2) > 155).mean()) < 0.55:
            return False
    return True


def _resolve_missing_desired(desired: Iterable[str], cards: Iterable[RosterCard]) -> tuple[str, ...]:
    present = {c.slug for c in cards}
    missing: list[str] = []
    for raw in desired:
        info = resolve_character(raw)
        if info is None or info.slug not in present:
            missing.append(raw)
    return tuple(missing)


def plan_roster_step(
    frame,
    task,
    *,
    recognizer: CharacterRecognizer | None = None,
    desired: Iterable[str] = (),
    preferred_element: str | None = None,
    preferred_tags: Iterable[str] = (),
    size: int = 4,
    read_levels: bool = False,
    auto_register: bool = True,
    allow_clear: bool = True,
    strict_desired: bool = False,
) -> RosterDecision:
    """分析当前选人页并输出下一步精准动作。

    排位策略：
    1. 校验画面为「选择角色」页；
    2. 识别左侧 4×5 角色网格并调用 `select_lineup()` 确定目标 1~4 号位顺序；
    3. 识别底部 4 个圆槽当前上阵状态；
    4. 若已有任意槽位与目标顺序不符或身份不明 → 先点清空按钮，保证后续按 1→4 精准落位；
    5. 若所有已上阵槽位均在正确位置上且尚未填满 → 核对焦点槽位，焦点偏离则先点目标空槽，
       否则点击下一个待上阵角色卡片；
    6. 若目标槽位全部逐一核验到位 → 返回完整 `TeamState`，按 `auto_register` 决定点击登记入住或返回 ready。
    """
    img = _norm_frame(frame)
    if img is None or not is_roster_page(img, task):
        return RosterDecision(False, 'not_roster_page', None, reason='非选人页面')

    recog = recognizer or CharacterRecognizer()
    if not recog.avatars:
        return RosterDecision(True, 'unavailable', None, reason='缺少角色头像模板，请关闭自动选人并手动选人。')
    cards = tuple(recog.recognize_roster_grid(img, task=task, read_levels=read_levels))
    if len(cards) < 2:
        return RosterDecision(True, 'blocked', None, cards=cards, reason=f'左侧仅识别到 {len(cards)} 名角色，不足 2 人')

    desired_list = parse_lineup_spec(desired)
    missing = _resolve_missing_desired(desired_list, cards)
    if strict_desired and missing:
        return RosterDecision(
            True, 'blocked', None, cards=cards, missing=missing,
            reason=f'指定角色未在当前列表识别到：{"、".join(missing)}',
        )

    target_size = max(2, min(4, int(size), len(cards)))
    target = tuple(select_lineup(
        cards,
        desired=desired_list,
        preferred_element=parse_element_pref(preferred_element),
        preferred_tags=parse_style_pref(preferred_tags),
        size=target_size,
    ))
    if len(target) < 2:
        return RosterDecision(True, 'blocked', None, cards=cards, target=target, reason='未能选出至少 2 名有效角色')

    slots = tuple(recog.recognize_hotel_slots(img))
    n = len(target)
    target_slugs = [c.slug for c in target]

    # 检查是否存在未知占位、多余占位或错位占位
    mismatch_reason = None
    for slot in slots:
        if not slot.occupied:
            continue
        if slot.slug is None:
            mismatch_reason = f'{slot.index + 1}号槽已占用但无法确认角色'
            break
        if slot.index >= n:
            mismatch_reason = f'多余槽位 {slot.index + 1} 存在角色 {slot.zh_name}'
            break
        if slot.slug != target_slugs[slot.index]:
            expected_zh = BY_SLUG[target_slugs[slot.index]].zh_name
            mismatch_reason = f'{slot.index + 1}号槽当前为 {slot.zh_name}，期望 {expected_zh}'
            break

    if mismatch_reason:
        if allow_clear:
            return RosterDecision(
                True, 'clear_slots', ('清空编队', HOTEL_CLEAR_BUTTON),
                cards=cards, slots=slots, target=target, missing=missing,
                reason=mismatch_reason,
            )
        return RosterDecision(
            True, 'blocked', None,
            cards=cards, slots=slots, target=target, missing=missing,
            reason=mismatch_reason,
        )

    # 找第一个尚未上阵的目标槽位
    next_idx = next((i for i in range(n) if not slots[i].occupied), None)
    if next_idx is not None:
        focused = detect_focused_slot(img)
        if focused is None:
            return RosterDecision(True, 'blocked', None, cards=cards, slots=slots, target=target,
                                  reason='无法确认当前焦点槽位，暂停选人。')
        if focused != next_idx:
            return RosterDecision(
                True, 'focus_slot', (f'选中{next_idx + 1}号槽位', HOTEL_SLOT_CENTERS[next_idx]),
                cards=cards, slots=slots, target=target, missing=missing,
                reason=f'当前焦点在 {focused + 1} 号槽，需切回 {next_idx + 1} 号槽',
            )
        card = target[next_idx]
        return RosterDecision(
            True, 'select_card', (f'上阵{next_idx + 1}号位{card.zh_name}', card.center),
            cards=cards, slots=slots, target=target, missing=missing,
            reason=f'准备上阵 {next_idx + 1} 号位：{card.zh_name}',
        )

    # 全部目标槽位均已核验到位！
    members = tuple(target_slugs + [None] * (4 - n))
    confs = [slots[i].score for i in range(n) if slots[i].score > 0]
    team = TeamState(
        active=target_slugs[0],
        members=members,
        source='hotel_slots',
        confidence=min(confs) if confs else 1.0,
    )
    if auto_register:
        if register_button_ready(img, task):
            return RosterDecision(
                True, 'register', ('选人登记入住', HOTEL_REGISTER_BUTTON),
                cards=cards, slots=slots, target=target, team=team, missing=missing,
                reason='目标阵容核验到位，登记入住',
            )
        return RosterDecision(
            True, 'ready', None,
            cards=cards, slots=slots, target=target, team=team, missing=missing,
            reason='目标阵容已到位，等待登记入住按钮激活',
        )
    return RosterDecision(
        True, 'ready', None,
        cards=cards, slots=slots, target=target, team=team, missing=missing,
        reason='目标阵容已核验到位（未启用自动登记）',
    )


def roster_action(
    frame,
    task,
    *,
    recognizer: CharacterRecognizer | None = None,
) -> RosterDecision | None:
    """按 `task.config` 自动执行选人排位决策；若未开启自动选人则返回 None。"""
    cfg = getattr(task, 'config', None) or {}
    if not cfg.get(CFG_AUTO_ROSTER, False):
        return None
    decision = plan_roster_step(
        frame,
        task,
        recognizer=recognizer,
        desired=cfg.get(CFG_LINEUP, ''),
        preferred_element=cfg.get(CFG_ELEMENT, '自动'),
        preferred_tags=cfg.get(CFG_STYLE, '自动'),
        auto_register=bool(cfg.get(CFG_AUTO_REGISTER, True)),
    )
    if not decision.page_matched:
        return None
    return decision
