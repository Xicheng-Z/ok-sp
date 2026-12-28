"""日常每一项叫什么，每个任务现在设成了什么、最多花多少。用词和电脑任务页一致。"""
from src.phone.settings import short

EVERY, SPENDING, AFTER = '每日领取', '消耗精力', '日常做完接着跑'
# 开关键 → (组, 显示的名字, 图标, 一句说明)。先后和电脑任务页一致，由 tests/test_phone_daily.py 对照。
ITEMS = {
    '城市地产': (EVERY, '城市地产', 'home', '收取地产收益'), '地产协助': (EVERY, '地产协助', 'pin', '到期领取，再次协助'),
    '邮件': (EVERY, '邮件', 'mail', '领取全部附件'), '声望奖励': (EVERY, '声望奖励', 'star', '领取已达到的等级奖励'),
    '成就奖励': (EVERY, '成就奖励', 'trophy', '一键领取成就奖励'), '城中漫游/足迹': (EVERY, '足迹', 'foot', '领取足迹奖励'),
    '侦探行令': (EVERY, '侦探行令', 'star', '领取行令奖励'), '每日送礼': (EVERY, '每日送礼', 'gift', ''),
    '自动历练': (SPENDING, '自动历练', 'sword', ''), '自动重案回顾': (SPENDING, '重案回顾', 'star', ''),
    '希尔伯特旅馆': (AFTER, '希尔伯特旅馆', 'key', ''), '咖啡工坊': (AFTER, '咖啡工坊', 'cup', ''),
    '速清空闲行程': (AFTER, '速清空闲行程', 'fast', ''), '红藤秘弈': (AFTER, '红藤秘弈', 'cards', ''),
    '自动刷狼人': (AFTER, '自动刷狼人', 'wolf', ''), '自动悬赏': (AFTER, '自动悬赏', 'poster', '')}


def _get(task, name, default=None):
    return next((value for key, value in task.config.items() if short(key) == name), default)


def _times(task, unit='领'):
    count = _get(task, '领取次数', 0)
    return f'{unit} {count} 次' if count else '不领奖'


def _training(task):
    from src.daily_flow.modules import training_run
    if _get(task, '启用历练队列') is True:
        return f'按队列，{len(_get(task, "历练队列") or ())} 项'
    options = training_run.training_options
    goal = task.config.get(options.GOAL) is True
    target = '按培养目标' if goal else options.selected(task.config) or '还没选副本'
    runs, allowed = _get(task, '连续挑战上限', 1), task.config.get(training_run.ALLOW) is True
    return ' · '.join((str(target), str(_get(task, '领取倍率', '')).split('（')[0], f'最多 {runs} 场' if allowed else '没有允许消耗精力'))


def _weekly(task):
    from src.daily_flow import consumption_plan as cp
    if task.config.get(cp.WEEK_MODE_KEY) in (None, cp.MODE_NONE):
        return '还没选消耗方式'
    plan = cp.weekly_plan(task.config)
    return plan.title if plan.ok else plan.error.split('。')[0]


def _hotel(task):
    return ' · '.join((str(_get(task, '旅馆层级')), str(_get(task, '旅馆难度')), f'刷 {_get(task, "刷取次数")} 次'))


def _idle(task):
    return '用完全部行程' if _get(task, '消耗模式') == '全部' else f'领 {_get(task, "部分领取次数")} 次'


def _hunt(task):
    count = _get(task, '抓几个就停')
    return f'抓 {count} 个就停' if count else '走完全部巡逻点'


def _bounty(task):
    count = _get(task, '最多做几个悬赏')
    return f'最多 {count} 个' if count else '做完告示板上的'


def _gather(task):
    if _get(task, '录一条新路线') is True:
        return '下次运行会录一条新路线'
    roads = _get(task, '采集路线') or ()
    return f'{len(roads)} 条路线，{_get(task, "轮数", 1)} 轮' if roads else '还没选路线'


def _axis(task):
    from src import axis_local
    from src.daily_flow.axis import Store
    return f'{_get(task, "谁来打")} · {axis_local.selected(Store()) or "还没有轴"}'


def _daily(task):
    return f'选了 {sum(task.config.get(key) is True for key in ITEMS)} 项'


BRIEF = {'DailyUnifiedTask': _daily, 'TrainingTask': _training, 'WeeklyReviewTask': _weekly, 'HotelTask': _hotel, 'CoffeeTask': _times,
         'CoffeeIdleTask': _idle, 'VineTask': _times, 'StreetHuntTask': _hunt, 'BountyTask': _bounty, 'GatherTask': _gather, 'AxisTask': _axis,
         'CombatTask': lambda task: '打完这一场就停', 'StoryAssist': lambda task: str(_get(task, '模式')),
         'CombatAssist': lambda task: '进入战斗自动接管，你一操作就让开', 'TravelAssist': lambda task: '点地图图标后自动快速移动'}


def brief(task):
    make = BRIEF.get(type(task).__name__)
    try:
        return make(task) if make else ''
    except Exception:  # 一行小结写不出来，不能影响整个状态
        return ''


def daily_item(task, key, other):
    if other is not None:
        return brief(other)
    from src import daily_extended_ui
    if key == '每日送礼':
        return f'{_get(task, "每天送几个人")} 人 · 每人 {_get(task, "每人送几件")} 件'
    return daily_extended_ui.training_summary(task) if key == '自动历练' else daily_extended_ui.weekly_summary(task)


def costs(task):
    """单独运行这个任务最多会花什么。一键日常见 daily.spending。"""
    from src.daily_flow import reward_budget
    from src.daily_flow.modules import training_run
    name, count = type(task).__name__, _get(task, '领取次数', 0)
    if name == 'TrainingTask' and task.config.get(training_run.ALLOW) is True:
        lines = [training_run.estimate(task.config).text().split('\n')[0]] if _get(task, '启用历练队列') is not True else [
            '按队列打，每场消耗 30 或 60 精力：', *map(str, _get(task, '历练队列') or ())]
        potions = _get(task, '体力药上限', 0)
        return lines + ([f'最多用 {potions} 个体力药。'] if potions else [])
    if name == 'WeeklyReviewTask':
        from src.daily_flow import consumption_plan as cp
        plan = cp.weekly_plan(task.config)
        return [plan.title] if plan.ok else []
    if name == 'CoffeeIdleTask':
        return [f'最多消耗 {reward_budget.idle_limit(task.config) * 20} 点空闲行程，每次 20 点。']
    if name == 'CoffeeTask' and count:
        return [f'领取 {count} 次，每次 4 到 20 点空闲行程。']
    if name == 'VineTask' and count:
        return [f'领取 {count} 份，每份 5 点空闲行程。']
    if name == 'StreetHuntTask' and count:
        return [f'领取 {count} 次，每次 10 或 20 点空闲行程。']
    if name == 'HotelTask':
        lines = []
        if _get(task, '自动领取宝箱奖励') is True:
            fee = 120 if str(_get(task, '领奖倍率')).startswith('双倍') else 60
            lines.append(f'每轮最多领 2 个宝箱，每个 {fee} 精力，共 {_get(task, "刷取次数", 1)} 轮。')
        return lines + (['会用会员印章点会员特权。'] if _get(task, '自动点会员特权') is True else [])
    return []
