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
# 一次性修正 #904 合并配置后错误关闭的格挡、闪避、追击；下划线开头由 OK 保留落盘且不在界面显示。
DEFENSE_CHECKED = '_默认防御和追击已检查'
DEFENSE_KEYS = (PARRY, DODGE, FINISH)

DEFAULTS = {
    ATTACK: True, PARRY: True, DODGE: True, ULTIMATE: True, SKILL: True,
    FINISH: True, LOCK_ONCE: False, SINGLE: True, RESTORE: False,
}

TASKS = (
    'CombatAssist', 'CombatTask', 'DailyUnifiedTask', 'TrainingTask', 'WeeklyReviewTask',
    'BountyTask', 'StreetHuntTask', 'HotelTask', 'GatherTask', 'HerdTask',
)


def migrate(saved: dict, legacy: dict[str, dict]) -> dict[str, bool]:
    """已有全局选择优先。升级时不把单个任务的设置扩展到别的任务。"""
    choices = {key: [] for key in DEFAULTS}
    for name in TASKS:
        raw = legacy.get(name)
        if not isinstance(raw, dict):
            raw = {}
        for local in for_task(name, DEFAULTS):
            key = ALIASES.get(local, local)
            value = raw.get(key)
            if key == DODGE and key not in raw:
                value = raw.get(HOTEL_DODGE, raw.get(OLD_DODGE))
            choices[key].append(value)
    values = DEFAULTS.copy()
    for key, previous in choices.items():
        if isinstance(saved.get(key), bool):
            values[key] = saved[key]
        elif key in (SKILL, ULTIMATE, SINGLE, FINISH):
            # 旧任务自动保存的关闭与手动关闭无法区分。首次迁移用新默认，此后以全局选择为准。
            continue
        elif key in (PARRY, DODGE):
            # 仅在所有适用任务都明确关闭时沿用关闭，避免单个任务的关闭影响全局。
            values[key] = not (previous and all(v is False for v in previous))
        elif DEFAULTS[key]:
            # 普攻原本默认开启，关闭是可识别的自选。
            values[key] = not any(v is False for v in previous)
        elif previous:
            # 锁敌和战后切回经典模式要求所有适用入口都曾明确开启。
            values[key] = all(v is True for v in previous)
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
