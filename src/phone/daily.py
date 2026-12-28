"""一键日常：清单、先后、最多消耗、历练清单、试算、日常方案和断点进度。规则都用 ok-sp 自己的函数。"""
from pathlib import Path

from src.phone import words
from src.phone.asking import confirm
from src.phone.settings import short
from src.phone.words import ITEMS

TASK = 'DailyUnifiedTask'
RUN = '运行'  # 不属于哪一项的设置
FIGHTING = ('左键长按普攻', '右键格挡', 'Shift 闪避', '红圈 F 追击')


def item_keys(task, item):
    """这一项自己的设置，按先后。跟着某个值出现的子项由 settings.Page 带出来。"""
    types = task.config_type or {}
    subs = (types.get(item) or {}).get('sub_configs') if isinstance(types.get(item), dict) else None
    keys = [key for names in (subs or {}).values() for key in ([names] if isinstance(names, str) else names)]
    more = {'自动历练': ('历练精力消耗', '领取倍率', '本轮精力预算', '预留精力', '体力药上限', *FIGHTING),
            RUN: ('跨任务共享预算', '总超时', '保存执行报告')}.get(item, ())
    found = [key for name in more for key in task.config if short(key) == name]
    return [key for key in dict.fromkeys([*keys, *found]) if key in task.config]


def _extras(task):
    from src.daily_flow import extras
    return {key: extras.task_of(task, key) for key in extras.TASKS}


def items(task):
    """清单上的每一项：开没开、第几个做、一行小结。"""
    from src.daily_flow import daily_order
    others, order = _extras(task), daily_order.arranged(task.config)
    out = []
    for key, (group, name, icon, about) in ITEMS.items():
        other = others.get(key)
        if key not in task.config or key in others and other is None:
            continue
        out.append({'key': key, 'name': name, 'icon': icon, 'group': group, 'on': task.config.get(key) is True, 'place': order.index(key),
                    'about': about or words.daily_item(task, key, other),
                    'page': type(other).__name__ if other is not None else f'{TASK}/{key}' if item_keys(task, key) else None})
    return out


def progress(task):
    from src.daily_flow import daily_order
    return {key: {'state': state, 'text': text, 'seconds': int(seconds)}
            for key, (state, text, seconds) in daily_order.progress(task).items()}


def can_order():
    """先后只在新界面里有效。原版界面一律按默认的做，存了也不算。"""
    from src.daily_flow import daily_order
    return daily_order.shown is True


def spending(task, config=None):
    """按现在的设置，这一轮最多会花什么。ok-sp 的方案提醒里没有重案回顾，这里补上。"""
    from src import daily_preset_dialog as presets
    from src.daily_flow import consumption_plan as cp
    config = task.config if config is None else config
    try:
        lines = [line.split('\n')[0] for line in presets._spending(config, _extras(task))]
    except ValueError as error:
        lines = [str(error)]
    if config.get('自动重案回顾') is True:
        plan = cp.weekly_plan(config)
        lines.append('重案回顾 · ' + plan.title if plan.ok else '重案回顾 · 还没填好，不会消耗')
    hotel = _extras(task).get('希尔伯特旅馆')
    if config.get('希尔伯特旅馆') is True and hotel is not None and hotel.config.get('自动点会员特权') is True:
        lines.append('旅馆 · 会用会员印章点会员特权。')
    return lines


def set_items(task, changes, command):
    """{开关键: 开不开}。返回要写入的内容。"""
    from src.phone.settings import SPENDS
    if not isinstance(changes, dict) or not changes or any(key not in ITEMS or type(on) is not bool for key, on in changes.items()):
        raise ValueError('清单里没有这一项。')
    config = {**task.config, **changes}
    costly = [key for key, on in changes.items() if on and task.config.get(key) is not True and (key in SPENDS or key in _extras(task))]
    before = set(spending(task))
    new = [line for line in spending(task, config) if line not in before]
    if costly and new:
        confirm(command, f'加上「{"、".join(ITEMS[key][1] for key in costly)}」？', ['按现在的设置，会多出这些消耗：', *new], '加上')
    return changes


def set_order(task, order):
    from src.daily_flow import daily_order
    if not can_order():
        raise ValueError('电脑用的是原版界面，先后固定，不能调整。')
    if not isinstance(order, list) or any(key not in ITEMS for key in order) or len(set(order)) != len(order):
        raise ValueError('清单里没有这一项。')
    daily_order.save(task.config, order)


# ---- 历练清单和试算 ----
def training(task):
    from src.daily_flow import consumption_plan as cp
    config = task.config
    counted, everything = cp.training_count_entries_from_config(config), cp.training_all_targets_from_config(config)
    plan = cp.training_plan(config)
    return {'mode': config.get(cp.TRAIN_MODE_KEY), 'goal': config.get(cp.GOAL) is True, 'broken': counted is None or everything is None,
            'counted': [{'target': name, 'energy': energy} for name, energy in counted or ()], 'all': [{'target': name} for name in everything or ()],
            'groups': [{'name': group, 'targets': list(names)} for group, names in cp.TRAINING_GROUPS], 'unit': cp.DAILY_UNIT,
            'most': cp.MAX_DAILY_BUDGET, 'trial': plan.text, 'ok': plan.ok}


def set_training(task, mode, rows, command):
    """整份清单一次保存。返回 (键, 值)。"""
    from src.daily_flow import consumption_plan as cp
    if mode not in (cp.MODE_COUNT, cp.MODE_ALL) or not isinstance(rows, list) or len(rows) > len(cp.TRAIN_TARGETS):
        raise ValueError('这份清单的格式不对。')
    if mode == cp.MODE_ALL:
        targets = tuple(row.get('target') if isinstance(row, dict) else None for row in rows)
        problem = cp.validate_training_all_targets(targets) if targets else None
        value = cp.training_all_to_config(targets) if not problem else ''
        key = cp.TRAIN_ALL_PLAN_KEY
    else:
        entries = tuple((row.get('target'), row.get('energy')) if isinstance(row, dict) else (None, None) for row in rows)
        problem = cp.validate_training_count_entries(entries, task.config.get(cp.RATE_KEY, cp.RATE_AUTO)) if entries else None
        value, key = cp.training_count_to_config(entries) if not problem else '', cp.TRAIN_COUNT_PLAN_KEY
        before = sum(energy for _, energy in cp.training_count_entries_from_config(task.config) or ())
        if not problem and sum(energy for _, energy in entries) > before and task.config.get(cp.ALLOW) is True:
            confirm(command, '保存这份清单？', [f'打开自动历练时，最多消耗 {sum(energy for _, energy in entries)} 精力。', *(f'{name}：{energy}' for name, energy in entries)], '保存')
    if problem:
        raise ValueError(problem)
    return key, value


def trial(task, kind, energy=None):
    from src.daily_flow import consumption_plan as cp
    if kind == 'weekly':
        return cp.weekly_plan(task.config).text
    if energy is not None and (type(energy) is not int or not 0 <= energy <= 480):
        raise ValueError('精力请填 0 到 480。')
    return cp.training_plan(task.config, energy).text


def ledger():
    from src.daily_flow.modules.weekly_review import WeeklyLedger
    return WeeklyLedger().describe()


def clear_ledger(command):
    from src.daily_flow.modules.weekly_review import WeeklyLedger
    book = WeeklyLedger()
    confirm(command, '清除本周的耗尽记录？', [book.describe(), '清除后，下次运行会重新向游戏确认次数。'], '清除')
    removed = book.clear_current_week()
    return f'已清除 {removed} 条。' if removed else '本周没有需要清除的记录。'


# ---- 日常方案 ----
def _store(task):
    from src.daily_flow import daily_presets
    return daily_presets.Store(Path(task.config.config_file).with_name('daily_presets.json'))


def presets(task):
    from src.daily_flow import daily_presets
    try:
        now = daily_presets.capture(task.config)
    except ValueError:
        now = None
    return [{'name': name, 'text': daily_presets.preview(data).split('\n'), 'current': data == now}
            for name, data in _store(task).load().items()]


def current_preset(task):
    """现在的设置正好是哪一套方案；都不是时为空。"""
    try:
        return next((one['name'] for one in presets(task) if one['current']), '')
    except (ValueError, OSError):
        return ''


def edit_preset(task, action, name, command, new=None):
    from src.daily_flow import daily_presets
    store = _store(task)
    if action == 'save':
        return store.save_copy(name, daily_presets.capture(task.config))
    kept = store.load()
    if name not in kept:
        raise ValueError('这套方案已经不在了。')
    if action == 'rename':
        return store.rename(name, new)
    if action == 'overwrite':
        confirm(command, f'用现在的设置覆盖「{name}」？', ['原来存的内容会换掉。'], '覆盖')
        return store.edit(name, data=daily_presets.capture(task.config), expected=kept[name])
    if action == 'delete':
        confirm(command, f'删除「{name}」？', ['只删这套方案，现在的日常设置不变。'], '删除')
        return store.delete(name, expected=kept[name])
    raise ValueError('不认识的操作。')


def apply_preset(task, name, command):
    """先给出和现在有什么不同、会花什么，确认后才切换。写入由 ok-sp 的 apply 完成，写不全就不写。"""
    from src import daily_preset_dialog as dialog
    data = _store(task).load().get(name)
    if data is None:
        raise ValueError('这套方案已经不在了。')
    shown = dialog.review(task, data)
    lines = [f'{label}：{text}' for label, text in shown.lines]
    costs = spending(task, {**task.config, **shown.patch})
    confirm(command, f'换成「{name}」？', [*lines, *(['会消耗：', *costs] if costs else ['不会消耗精力和行程。'])], '换成这套')
    dialog.apply(task, data, shown, True)


# ---- 断点进度 ----
def resume(task, cycle='', account=''):
    from src import daily_resume_dialog as dialog
    from src.daily_flow import daily_resume
    path = dialog.checkpoint_path_for(task)
    order, digest = dialog.current_order_and_digest(task.config, task=task)
    found = dialog.inspect_resume(daily_resume.CheckpointStore(path), current_order=order, current_config_digest=digest, current_config=task.config,
                                  current_cycle_key=cycle, current_account_digest=account, journal=dialog.journal_for(path),
                                  in_progress=dialog_busy(task))
    rows = [('可以接着做', found.runnable_titles), ('已经做完', found.done_titles), ('有待核验记录，不能重做', found.pending_titles),
            ('会消耗，先不做', found.budget_blocked_titles), ('先核清再说', found.recheck_titles), ('还缺依据', found.missing_evidences)]
    return {'has': found.has_checkpoint, 'headline': found.headline, 'savedAt': found.saved_at, 'stopped': found.stop_reason,
            'rows': [{'name': name, 'items': list(items)} for name, items in rows if items]}


def dialog_busy(task):
    from src.daily_preset_dialog import busy
    return busy(task)


def check_identity(task):
    """看两张新画面，核对账号和刷新周期。只读，要游戏窗口可见、UID 清楚。"""
    from src import daily_resume_dialog as dialog
    if dialog_busy(task):
        raise ValueError('请等当前任务结束后再核对。')
    found = task.preview_checkpoint_identity(dialog.checkpoint_path_for(task), lambda: False)
    cycle, account = getattr(found, 'cycle_key', ''), getattr(found, 'account_digest', '')
    return {**resume(task, cycle, account), 'checked': bool(cycle and account)}


def clear_resume(task, command):
    from src import daily_resume_dialog as dialog
    from src.daily_flow import daily_resume
    confirm(command, '清除上轮的进度？', ['清除后，下一轮从头开始。不会自动开跑，待核验记录也不动。'], '清除')
    dialog.clear_checkpoint_only(daily_resume.CheckpointStore(dialog.checkpoint_path_for(task)), task=task)
