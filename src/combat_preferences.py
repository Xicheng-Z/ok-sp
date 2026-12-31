"""Shared automatic-combat preferences. No task, UI or game imports."""

ATTACK = '左键长按普攻'
PARRY = '右键格挡（时缓中央化解提示）'
DODGE = 'Shift 闪避（时缓中央闪避提示）'
ULTIMATE = '大招 Q'
SKILL = '技能 E'
FINISH = '红圈 F 追击'
LOCK_ONCE = '开场按一次中键锁敌（请从未锁定开始）'
RESTORE = '任务结束后改回经典模式'
SINGLE = '允许无计时单目标（0/1）'
HOTEL_DODGE = 'Shift 闪避（时缓中央提示）'
OLD_DODGE = 'Shift 闪避（需本地预警模板）'
ALIASES = {OLD_DODGE: DODGE, HOTEL_DODGE: DODGE}

DEFAULTS = {
    ATTACK: True, PARRY: True, DODGE: True, ULTIMATE: True, SKILL: True,
    FINISH: False, LOCK_ONCE: False, SINGLE: True, RESTORE: False,
}
_OLD_DEFAULTS = {**DEFAULTS, ULTIMATE: False, SKILL: False, SINGLE: False}

TASKS = (
    'CombatAssist', 'CombatTask', 'DailyUnifiedTask', 'TrainingTask', 'WeeklyReviewTask',
    'BountyTask', 'StreetHuntTask', 'HotelTask', 'GatherTask', 'HerdTask',
)


def migrate(saved: dict, legacy: dict[str, dict]) -> dict[str, bool]:
    """Prefer shared choices, then departures from the old auto-saved defaults."""
    values = DEFAULTS.copy()
    for name in TASKS:
        raw = legacy.get(name)
        if not isinstance(raw, dict):
            continue
        for key, old in _OLD_DEFAULTS.items():
            value = raw.get(key)
            if key == DODGE and key not in raw:
                value = raw.get(HOTEL_DODGE, raw.get(OLD_DODGE))
            if isinstance(value, bool) and value != old:
                values[key] = value
    values.update((key, saved[key]) for key in DEFAULTS if isinstance(saved.get(key), bool))
    return values


def for_task(name: str, shared: dict) -> dict[str, bool]:
    """Project only applicable preferences. In particular, custom axes stay independent."""
    if name not in TASKS:
        return {}
    values = {key: shared.get(key, default) for key, default in DEFAULTS.items()}
    if name not in ('CombatAssist', 'CombatTask'):
        del values[SINGLE]
    if name in ('CombatAssist', 'GatherTask', 'HerdTask'):
        del values[RESTORE]
    if name == 'HotelTask':
        del values[FINISH]
        values[HOTEL_DODGE] = values.pop(DODGE)
    return values


def effective(task) -> dict:
    """Read the current global choices without writing them into local task or plan data."""
    config = getattr(task, 'config', None) or {}
    shared = getattr(task, 'shared_preferences', None)
    if not isinstance(shared, dict):
        return config
    return {**config, **for_task(type(task).__name__, shared)}
