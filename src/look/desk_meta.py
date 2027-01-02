"""任务页的纯配置元信息与分组规则：不依赖 Qt、OK 或 Windows，可离线直接单测。"""
from typing import NamedTuple

from src import combat_preferences as prefs, task_registry as registry
from src.daily_flow import extras, roam_topup
from src.task_registry import ADVANCED, MAP_ACCESS

TIME = '总超时（秒）'
ADVANCED_NAMES = {
    prefs.SINGLE: '接手无计时的单目标战斗', prefs.LOCK_ONCE: '开场锁敌',
    '优先后台输入（PostMessage，实验）': '后台战斗（实验）',
    '没开简化模式时自动打开': '战后自动开启简化模式',
    'E_s 自动出售知情者换卡': '自动出售知情者换卡',
    'WindowPos 鼠标增量跟随': '移窗时跟随鼠标移动',
    '前台点击使用 PostMessage（实验）': '前台使用消息点击（实验）',
    '自动刷新三选一': '自动刷新选牌（每次 20 招待券）',
    '自动点会员特权': '用会员印章升级特权',
    '通关后进入下一关': '不领奖时继续下一关',
    '胜利领奖后继续下一关': '领奖后继续下一关',
    '仅显示当前危情等级所需材料': '只找当前危情等级需要的材料',
    MAP_ACCESS: '允许自动锁定小地图视角',
}


def short(key):
    """设置名去掉括号里的说明。"""
    return str(key).split('（')[0].strip()


def spec(task, key):
    found = (task.config_type or {}).get(key)
    return found if isinstance(found, dict) else {}


def _button(task, key):
    """配置里只有按钮定义、没有保存值的项（如「周本耗尽记录」）。"""
    found = spec(task, key)
    return found.get('type') == 'button' or (
        'type' not in found and ('buttons' in found or 'callback' in found))


def shown(task, keys):
    """按当前的值，把跟着出现的子项排在各自的上一级后面。"""
    out = []
    for key in keys:
        if key == ADVANCED or key in out or (key not in task.config and not _button(task, key)):
            continue
        out.append(key)
        subs = spec(task, key).get('sub_configs') or {}
        try:
            more = subs.get(task.config.get(key)) or ()
        except TypeError:
            more = ()
        out += [k for k in shown(task, [more] if isinstance(more, str) else more) if k not in out and k not in keys]
    return out


def common(task):
    """放在第一屏的设置：不在高级里，也不是跟着别的设置出现的子项。"""
    advanced = getattr(task, 'advanced_keys', ())
    nested = {k for s in (task.config_type or {}).values() if isinstance(s, dict)
              for keys in (s.get('sub_configs') or {}).values() for k in ([keys] if isinstance(keys, str) else keys or ())}
    return [k for k in task.default_config if k not in advanced and k not in nested and k != ADVANCED
            and not str(k).startswith('_') and not spec(task, k).get('hidden')]


def symbol_of(task):
    item = registry.definition(task)
    return item.icon if item and item.icon else 'dots'


# A handful of frequently changed choices are used by both the card and its full page.
def minutes(task, keys):
    seconds = next((task.config.get(k) for k in keys if short(k) == '总超时'), None)
    return f'最长 {seconds / 60:g} 分钟' if seconds else f'{len(keys)} 项'


def summary(task, translate=None):
    item = registry.definition(task)
    if item and item.name == 'HotelTask':
        return hotel_summary(task)
    if item and item.name == 'WeeklyReviewTask':
        from src import daily_extended_ui
        return daily_extended_ui.weekly_summary(task)
    if item and item.summary:
        return item.summary
    text = getattr(task, 'description', '') or ''
    return translate(text) if translate is not None else text


def supply_summary(config: dict) -> str:
    """只列一键日常当前生效的共享限制和历练每轮用药上限。"""
    from src.daily_flow import reward_budget as budget
    from src.daily_flow.modules import energy_refill

    shared = config.get(budget.ENABLED) is True
    energy = (f'本次最多花 {config.get(budget.ENERGY_LIMIT, 0)} 精力 · 至少留 {config.get(budget.ENERGY_RESERVE, 0)}'
              if shared else '各玩法按自己设置花精力')
    text = f'精力与补给 · {energy} · 历练体力药 {energy_refill.allowed(config)} 瓶'
    limit, reserve = config.get(budget.TRIP_LIMIT, 0), config.get(budget.TRIP_RESERVE, 0)
    if shared and (limit or reserve):
        text += f' · 空闲行程最多花 {limit}，至少留 {reserve}'
    return text


SYMBOL = {
    '重案回顾精力消耗': 'bolt', '重案回顾阶段': 'bars',
    '按培养目标选副本': 'star', '历练目标': 'sword', '允许消耗精力领奖': 'bolt', '领取倍率': 'coins', '领奖倍率': 'coins',
    '精力不足双倍时改领单倍': 'coins',
    '体力药上限': 'plus', '旅馆层级': 'key', '旅馆难度': 'bars', '旅馆自动选人': 'star', '主 C': 'sword', '旅馆选牌策略': 'cards',
    '领取次数': 'coins', '通关后进入下一关': 'fast', '失败重挑战次数': 'cards', '消耗模式': 'fast', '部分领取次数': 'coins',
    '抓几个就停': 'wolf', '去哪些巡逻点': 'pin', '最多做几个悬赏': 'poster', '等告示板补新悬赏': 'clock',
    '刷哪种材料': 'star', '打几处就停': 'pin',
    '跳过这些悬赏': 'cards', '左键长按普攻': 'sword', '右键格挡': 'shield', 'Shift 闪避': 'fast', '红圈 F 追击': 'star',
    '谁来打': 'bars', '总超时': 'clock', '每天送几个人': 'gift', '每人送几件': 'bars', '只送给这些人': 'star',
    '不送这些人': 'minus', '不喜欢的也送': 'gift', '礼物不够就去买': 'coins', '先买哪种': 'cards', '古董币至少留多少': 'coins',
    '最多花多少古董币': 'coins', '本轮精力预算': 'bolt', '预留精力': 'bolt', '保存执行报告': 'log', '模式': 'chat'}


def regular(task):
    item = registry.definition(task)
    if item is None:
        return [*common(task), *getattr(task, 'advanced_keys', ())]
    for title, name in extras.TASKS.items():
        if name == item.name:
            return setting_keys(task, AFTER[title][1], task.default_config)
    if item.name in ('CombatAssist', 'CombatTask'):
        return []
    if item.name == 'AxisTask':
        return common(task)
    if item.name == 'TrainingTask':
        from src.daily_flow.modules import training_run as run, training_queue
        return [*common(task), run.RUNS, run.BUDGET, run.RESERVE, training_queue.ENABLE, training_queue.QUEUE]
    return [key for key in common(task) if short(key) != '总超时']


def setting_keys(task, names, keys):
    """按展示简称找到任务自己的完整设置键，不能漏项或把两项当成一项。"""
    out = []
    for name in names:
        matches = [key for key in keys if short(key) == name]
        if len(matches) != 1 or matches[0] in out:
            raise ValueError(f'{type(task).__name__} 的设置「{name}」不存在或重复')
        out.append(matches[0])
    return out


def times(task, keys, unit='领'):
    count = task.config.get(keys[0]) if keys else 0
    return f'{unit} {count} 次' if count else '不领奖'


def hotel_summary(task, keys=()):
    from src.daily_flow import plain
    return plain.summary(task, '希尔伯特旅馆')


# 接着跑的任务：一行小结、小窗里先放哪几样。与独立任务共用一份配置。
AFTER = {
    '希尔伯特旅馆': (hotel_summary, ('自动领取宝箱奖励', '领奖倍率', '精力不足双倍时改领单倍', '刷取次数', '旅馆层级', '旅馆难度', '主 C', '旅馆选牌策略')),
    '咖啡工坊': (times, ('领取次数', '通关后进入下一关')),
    '速清空闲行程': (lambda t, k: '用完全部行程' if t.config[k[0]] == '全部' else times(t, ['部分领取次数']), ('消耗模式',)),
    '红藤秘弈': (times, ('领取次数', '红藤出牌策略')),
    '自动刷狼人': (lambda t, k: f'抓 {t.config[k[0]]} 个就停' if t.config[k[0]] else '走完全部巡逻点', ('抓几个就停', '领取次数')),
    '自动悬赏': (lambda t, k: f'最多 {t.config[k[0]]} 个' if t.config[k[0]] else '做完告示板上的', ('最多做几个悬赏', '等告示板补新悬赏'))}


def after_items(task):
    """能排进一键日常的单独任务，设置就是它们自己的。"""
    out = []
    for key in extras.TASKS:
        text, _ = AFTER[key]
        other = extras.task_of(task, key)
        if other is not None:
            keys = regular(other)
            out.append((key, key, symbol_of(other), text, keys, keys, other))
    return out


def adopt_training(daily, training, touched=None):
    """把旧独立入口的场数转成清单预算。原来的精力上限不放大，预留取两边较多的；
    不同倍率、重复副本或旧清单冲突时不覆盖。"""
    from src.daily_flow import consumption_plan as cp
    from src.daily_flow.modules import training_options, training_queue as queue, training_run as run
    old, config = training.config, daily.config
    items = queue.read(old)
    if items:
        visits = [(item.target, item.rounds) for item in items]
    elif old.get(run.RUNS, 1) == 1:
        return
    else:
        visits = [(training_options.selected(old), old[run.RUNS])]
    rate = old.get(run.RATE)
    unit = {run.SINGLE: 30, run.DOUBLE: 60}.get(rate)
    if not unit or any(type(n) is not int or not 1 <= n <= queue.MAX_ROUNDS for _, n in visits):
        raise ValueError('旧历练倍率或场数无效，已保留原设置')
    budget, reserve, kept = (old.get(run.BUDGET, 0), old.get(run.RESERVE, 0), config.get(run.RESERVE, 0))
    if type(budget) is not int or any(type(n) is not int or not 0 <= n <= run.RESERVE_MAX for n in (reserve, kept)):
        raise ValueError('旧历练的预算或预留无效，已保留原设置')
    # 旧入口按顺序打，打到预算用完为止；预算是 0 时只许打一场
    left, visits, planned = budget or (unit if sum(n for _, n in visits) == 1 else 0), [], visits
    for target, n in planned:
        n = min(n, left // unit)
        left -= n * unit
        if n:
            visits.append((target, n))
    if not visits:
        raise ValueError('旧历练的精力预算不够打一场，已保留原设置')
    if len(planned) > 1 and visits != planned:
        # 旧队列里前面的副本打不了时，省下的预算会留给后面的；拆成各打几场就没有这一层了
        raise ValueError('旧历练队列的预算不够打完每个副本，已保留原设置')
    entries = tuple((target, unit * n) for target, n in visits)
    reason = cp.validate_training_count_entries(entries, rate)
    if reason:
        raise ValueError('已保留旧历练队列：' + reason)
    present = cp.training_count_entries_from_config(config)
    if present is None or present and present != entries:
        raise ValueError('已有不同的副本清单，旧历练队列也已保留')
    # 已在使用的日常不能因为迁移而改变副本或提高消费额度。
    if config.get(cp.AUTO) or config.get(cp.ALLOW) or config.get(cp.TRAIN_MODE_KEY) == cp.MODE_LEGACY:
        raise ValueError('日常已有历练设置，旧历练队列已保留')
    patch = {cp.TRAIN_COUNT_PLAN_KEY: cp.training_count_to_config(entries), cp.RATE_KEY: rate,
             cp.GOAL: False, cp.TRAIN_MODE_KEY: cp.MODE_COUNT}
    if reserve > kept:
        patch[run.RESERVE] = reserve
    # 校验写入后可读回的原场数。共享余额只约束本轮预览与执行。
    saved = cp.training_count_entries_from_config({**config, **patch})
    if not saved or [(target, amount // unit) for target, amount in saved] != visits or any(
            amount % unit for _, amount in saved):
        raise ValueError('无法按原场数转换，旧历练队列已保留')
    for key, value in patch.items():
        config[key] = value
    if any(config.get(k) != v for k, v in patch.items()):
        raise ValueError('未能保存副本清单，旧历练队列已保留')
    # OK 写入失败时只记日志。实际读回清单后才允许移除旧值。
    if getattr(config, 'config_file', None):
        from pathlib import Path
        from src.daily_flow import daily_presets
        try:
            daily_presets.check_current_file(Path(config.config_file), {k: v for k, v in config.items() if k != ADVANCED})
        except (OSError, ValueError) as error:
            raise ValueError('副本清单未能核实，旧历练队列已保留') from error
    if touched:
        touched()
    if items:
        old[queue.ENABLE] = False
        old[queue.QUEUE] = []
    old[run.RUNS] = 1
    return True


def daily_items(task):
    """一键日常的清单：(组, [(开关键, 名字, 图标, 一行小结, 小窗里的几样, 全部设置, 设置在哪个任务上)])。

    没有开关键的只放设置；最后一样不写就是一键日常自己。"""
    from src.daily_flow.modules import energy_refill, estate_assist, gift_plan as gift, training_run as run
    auto = run.training_options.AUTO
    config = task.config

    def giving(t, _):
        return f'{config[gift.PEOPLE]} 人 · 每人 {config[gift.EACH]} 件'

    from src import daily_extended_ui as extended

    def training(t, _):
        return extended.training_summary(t)

    from src.daily_flow import consumption_plan as cp
    from src.daily_flow.modules import weekly_review_runner
    weekly_keys = (*cp.WEEK_COUNT_KEYS.values(), weekly_review_runner.STAGE_KEY)
    training_keys = (cp.TRAIN_MODE_KEY, cp.GOAL, cp.EDIT_TRAIN_PLAN_KEY, cp.RATE_KEY, run.ALLOW,
                     energy_refill.LIMIT, run.BUDGET, run.RESERVE)
    return [
        ('每日领取', [
            ('城市地产', '城市地产', 'home', '收取地产收益', (), ()),
            (estate_assist.ENABLED, '地产协助', 'pin', '到期领取，再次协助', (), ()),
            ('邮件', '邮件', 'mail', '领取全部附件', (), ()),
            ('声望奖励', '声望奖励', 'medal', '领取已达到的等级奖励', (), ()),
            ('成就奖励', '成就奖励', 'trophy', '一键领取成就奖励', (), ()),
            ('城中漫游/足迹', '足迹', 'foot', '领取足迹奖励',
             (roam_topup.ENABLED_KEY,), (roam_topup.ENABLED_KEY,)),
            ('侦探行令', '侦探行令', 'search', '领取行令奖励', (), ()),
            (gift.ENABLED, '每日送礼', 'gift', giving, (gift.PEOPLE, gift.EACH, gift.BUY),
             (gift.PEOPLE, gift.EACH, gift.ONLY, gift.BUY, gift.LIMIT))]),
        ('消耗精力', [
            (auto, '自动历练', 'sword', training, training_keys, training_keys),
            ('自动重案回顾', '重案回顾', 'case', extended.weekly_summary,
             weekly_keys, weekly_keys)]),
        *([('其他玩法', after)] if (after := after_items(task)) else [])]


def task_advanced_label(key):
    """高级设置字段的展示名，与全局偏好页保持一致。"""
    return '最长运行时间' if key == TIME else ADVANCED_NAMES.get(key, short(key))


class Rule(NamedTuple):
    text: str
    compact: str
    spending: bool = False


def active_rules(config, keys) -> list[Rule]:
    """只概括当前折叠栏里的规则。部分子开关在父项关闭时仍保留勾选值。"""
    def enabled(key):
        return key in keys and config.get(key) is True

    rules = []
    if enabled('自动刷新三选一') and config.get('旅馆智能选卡') is True:
        rules.append(Rule('自动刷牌（花 20 招待券）', '自动刷牌', True))
    if enabled('使用秘密线索升级牌型'):
        from src.daily_flow.modules.vine_plan import ES_POLICY, HIGHSCORE_POLICY, POLICY_OPTION, PRECISION_POLICY
        if enabled('E_s 自动出售知情者换卡') and config.get(POLICY_OPTION) in (ES_POLICY, HIGHSCORE_POLICY, PRECISION_POLICY):
            rules.append(Rule('自动出售知情者换卡', '自动卖卡', True))
        if enabled('自动更换商品'):
            rules.append(Rule('花线索换商品', '自动换货', True))
        else:
            rules.append(Rule('花线索升级牌型', '升级牌型', True))
    if enabled('四层速刷'):
        rules.append(Rule('四层速刷', '四层速刷'))
    if enabled('当前关为末关'):
        rules.append(Rule('当前关为末关', '当前末关'))
    if enabled('一二号位都力竭时停止'):
        rules.append(Rule('一二号位都力竭时停止', '两人力竭就停'))
    if enabled('自动点会员特权'):
        rules.append(Rule('用会员印章升级特权', '升级特权', True))
    if enabled('不喜欢的也送'):
        rules.append(Rule('不喜欢的也送', '不挑喜好'))
    return rules[:2]


def task_advanced_sections(task, key=None):
    """单任务私有高级设置的分组列表：[(分组标题, (配置键, ...)), ...]。"""
    item = registry.definition(task)
    name = item.name if item is not None else type(task).__name__
    if name == 'DailyUnifiedTask':
        from src.daily_flow.modules import gift_plan, weekly_review
        if key == '每日送礼':
            return [('送礼细节', (gift_plan.SKIP, gift_plan.ANY, gift_plan.ORDER, gift_plan.RESERVE))]
        if key == '自动历练':
            return [('历练高级选项', ('仅显示当前危情等级所需材料', '查看历练试算'))]
        if key == '自动重案回顾':
            return [('重案回顾缓存', (weekly_review.LEDGER_UI_KEY,))]
        return []
    if name == 'HotelTask':
        return [
            ('选人和登记', ('旅馆自动选人', '旅馆目标阵容', '配队推荐', '选人后自动登记')),
            ('选牌和支援', ('旅馆智能选卡', '自动刷新三选一', '伤害类型偏向', '优先牌名', '自动放支援技', '支援技顺序')),
            ('通关和奖励', ('四层速刷', '自动点会员特权', '领取旅馆免费奖励', TIME)),
        ]
    if name == 'VineTask':
        return [
            ('出牌和商店', ('两倍速出牌', '使用秘密线索升级牌型', '自动更换商品', 'E_s 自动出售知情者换卡')),
            ('换关和换人', ('通关后进入下一关', '胜利领奖后继续下一关', '通关后切换下一位已解锁角色',
                            '失败重挑战次数', '当前关为末关', TIME)),
        ]
    if name == 'CoffeeTask':
        return [('更多设置', ('当前关为末关', TIME))]
    if name == 'CoffeeIdleTask':
        return [('更多设置', (TIME,))]
    if name == 'BountyTask':
        return [('更多设置', ('跳过这些悬赏', TIME))]
    if name == 'StreetHuntTask':
        return [('更多设置', ('去哪些巡逻点', TIME))]
    if name == 'TrainingTask':
        return [('更多设置', (TIME,))]
    if name == 'WeeklyReviewTask':
        return [('更多设置', ('保存执行报告', TIME))]
    if name == 'HerdTask':
        return [('更多设置', ('一二号位都力竭时停止', TIME))]
    if name == 'GatherTask':
        return [('更多设置', (TIME,))]
    if name == 'CombatAssist':
        return [('更多设置', ('没开简化模式时自动打开', '优先后台输入（PostMessage，实验）', TIME))]
    if name == 'CombatTask':
        return [('更多设置', (TIME,))]
    if name == 'AxisTask':
        return [('更多设置', ('经典预警方式', prefs.PARRY, prefs.DODGE, prefs.FINISH, TIME))]
    return []


def task_advanced_keys(task, key=None):
    """展开单任务私有高级设置的全部当前可见键，按分组顺序去重。"""
    out = []
    for _, keys in task_advanced_sections(task, key):
        for field_key in shown(task, keys):
            if field_key not in out:
                out.append(field_key)
    return out


BRIEF = ('已跳过（无可领）', '没有可领的'), ('已跳过（冷却中）', '还在冷却')
