"""用稳定剂（体力药）补精力。只认整句「消耗1稳定剂补充60精力」，选中其他补充方式（如黄色货币）时一律不确认。"""
from dataclasses import dataclass
import re
from src.daily_flow.reconnect import monotonic, recoveries

from src.daily_flow import reward_budget
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.reward_result import ClaimClick
from src.daily_flow.idle_balance import Balance, parse_balance
from src.daily_flow.ocr import blank_hint, region_text as _text

LIMIT = '体力药上限（每次运行，0不用）'
LIMIT_MAX = 10
GAIN = 60           # 一瓶稳定剂补充的精力
TITLE = '精力补充'
SENTENCE = '消耗1稳定剂补充60精力'


@dataclass(frozen=True)
class Refill:
    page: str = 'unknown'   # choose 选补充方式 / amount 选数量 / obtained 已获得
    owned: int | None = None
    energy: Balance | None = None


def automatic(task):
    if task is None:
        return 0
    own = getattr(task, 'config', None)
    if getattr(task, 'within', None) is not None and isinstance(own, dict) and LIMIT in own:
        return allowed(own)
    owner = getattr(task, 'within', None) or task
    config = getattr(owner, 'energy_config', None)
    if not isinstance(config, dict):
        config = getattr(owner, 'config', None)
    return allowed(config) if isinstance(config, dict) else 0


def counter(task, lease):
    owner = getattr(task, 'within', None) or task
    return owner if type(getattr(owner, '_sp_bottles', None)) is int else lease


def unspent(task, lease):
    """上一瓶确认到账后的精力，还没有核验过领奖扣费时才有值。之后的读数只会更多，变少就是读错了。"""
    value = getattr(counter(task, lease), '_sp_unspent', None)
    return value if type(value) is int else None


def spent(task, lease):
    """领奖扣费已核验，上一瓶补的精力已经用掉。结果不明的领取不能调用。"""
    if unspent(task, lease) is not None:
        counter(task, lease)._sp_unspent = None


def remaining(task, lease):
    cap = automatic(task)
    used = getattr(counter(task, lease), '_sp_bottles', 0)
    return max(0, cap - used) if type(used) is int else 0


def can_cover(task, lease, balance, price, reserve=0, shared=None, *, cap=None):
    if balance is None or not price or balance >= price:
        return False
    need = (price - balance + GAIN - 1) // GAIN
    if need > remaining(task, lease):
        return False
    after = balance + need * GAIN
    if cap is not None and after > cap:
        return False
    return after >= price + reserve and (shared is None or not shared.blocked(
        price, balance=after, authorized=price))


def purple_selected(frame):
    if getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return False
    # 标准客户区第一格瓶身、左右亮框，第二格必须没有选中框。
    def border(x):
        strip = frame[401:512, x-5:x+7, :3]
        return (strip.min(axis=2) > 180).any(axis=1).mean()

    icon = frame[397:482, 849:922, :3].astype('int16')
    b, g, r = (icon[:, :, i] for i in range(3))
    return (border(822) > .85 and border(955) > .85 and border(967) < .15 and border(1097) < .15
            and ((b > 110) & (b-g > 32) & (r-g > 10)).mean() > .07)


def read(frame, task):
    """每个页面都要标题、正文、按钮同时对上。标题栏先看，普通画面只多做一次小块文字识别。"""
    if _text(frame, task, (470, 268, 640, 318)) == TITLE:
        owned = _text(frame, task, (838, 506, 940, 536))
        if (_text(frame, task, (740, 568, 1180, 612)) == SENTENCE and owned.isdigit()
                and _text(frame, task, (1060, 738, 1204, 790)) == '确认'
                and purple_selected(frame)):
            return Refill('choose', int(owned), parse_balance(_text(frame, task, (1644, 36, 1738, 86))))
        return Refill()
    if _text(frame, task, (565, 312, 732, 362)) == TITLE:
        ratio = re.fullmatch(r'1/(\d+)', _text(frame, task, (830, 486, 892, 518)))
        if (ratio and _text(frame, task, (790, 524, 890, 556)) == '稳定剂'
                and re.fullmatch(r'兑换次数:?1', _text(frame, task, (870, 574, 1050, 612)))
                and _text(frame, task, (1060, 694, 1204, 746)) == '确认'):
            return Refill('amount', int(ratio[1]), parse_balance(_text(frame, task, (1788, 36, 1880, 86))))
        return Refill()
    if (_text(frame, task, (890, 208, 1030, 262)) == '已获得'
            and blank_hint(_text(frame, task, (850, 970, 1070, 1012)), '点击空白区域关闭')):
        return Refill('obtained')
    return Refill()


def allowed(config):
    value = config.get(LIMIT, 0)
    return value if type(value) is int and 0 <= value <= LIMIT_MAX else 0


PLUS = {'prep': (1682, 61), 'scroll': (1682, 61), 'list': (1682, 61), 'difficulty': (1739, 61), 'enter': (1739, 61)}


def bottles(balance, cost, runs, reserve, limit):
    return bottles_for_costs(balance, (cost,) * runs, reserve, limit)


def bottles_for_costs(reading, costs, reserve, limit):
    """按顺序尽量多打，返回打完这些场次所需的最少瓶数。"""
    balance, cap = reading
    needed = reserve
    best = 0
    for cost in costs:
        needed += cost
        if needed <= balance:
            continue
        count = (needed - balance + GAIN - 1) // GAIN
        if count > limit or balance + count * GAIN > cap:
            break
        best = count
    return best


def before_training(task, native, journal, sample, guard, policy, used=None, costs=None, *, all_energy=False, shared_reserve=0):
    """历练开始前在列表页或入场页按计划场数补精力。上限 0、余额够用或读不到余额时什么都不做。

    used：本次运行已提交的用药，换副本时沿用同一份，合计不超过上限。
    costs：次数消耗计划逐场扣费序列；给出时按它计算能多打一场的最少瓶数。"""
    used = [] if used is None else used
    limit = allowed(getattr(task, 'energy_config', task.config)) - len(used)
    if limit <= 0 or policy.cost is None or policy.budget is None:
        return
    until, view = monotonic()+4, None
    while monotonic() < until:
        fresh = sample()
        if fresh == view and view.page in PLUS and view.energy is not None:
            break
        view = fresh
        task.sleep(.1)
    else:
        return
    if view.energy_cap is None:
        return
    reading = Balance(view.energy, view.energy_cap)
    if costs is None:
        runs = min(policy.runs, policy.budget // policy.cost)
        count = bottles(reading, policy.cost, runs, policy.reserve, limit)
        if count and shared_reserve > policy.reserve:
            count = bottles(reading, policy.cost, runs, shared_reserve, count)
    else:
        budget = policy.budget
        runs = 0
        for cost in costs[:policy.runs]:
            if cost > budget:
                break
            budget -= cost
            runs += 1
        costs = costs[:runs]
        count = bottles_for_costs(reading, costs, policy.reserve, limit)
        if count and shared_reserve > policy.reserve:
            count = bottles_for_costs(reading, costs, shared_reserve, count)
    if not count:
        return
    frame = reader(task, native, guard)
    plan_text = '按全部可支付精力' if all_energy else f'计划 {runs} 场'
    task.info_set('体力药', f'精力 {view.energy}，{plan_text}，准备用 {count} 瓶')
    refill(task, native, journal, frame, guard, PLUS[view.page], reading, count, used)


def reader(task, native, guard):
    from src.daily_flow.frame_gate import FrameGate, read_frame
    from src.resolution import supported_size
    gate = FrameGate()

    def frame():
        value = read_frame(gate, task, native, guard)
        if (value.shape[:2] != (1080, 1920) or not supported_size(native.size)
                or task.executor.method.hwnd_window is not native.hwnd_window
                or native.hwnd_window.hwnd != native.target):
            raise RuntimeError('补充精力时窗口或客户区变化')
        return value
    return frame


def replenish(task, native, lease, journal, guard, balance, point, *, detail_balance=None, offer_balance=None, price=60):
    """每次只补一瓶。补充页可能直接生效，也可能再要求核对数量。"""
    frame = reader(task, native, guard)
    reward = detail_balance is None
    if (offer_balance is None) == (detail_balance is None):
        raise RuntimeError('体力瓶入口缺少唯一原页面核验，未点击')
    read_back = offer_balance if reward else detail_balance
    budget = automatic(task)
    run = counter(task, lease)
    used = getattr(run, '_sp_bottles', 0)
    floor = unspent(task, lease)
    if balance and floor is not None and balance.amount < floor:
        raise RuntimeError(f'上一瓶已补到 {floor} 精力、还没领奖，现在却读到 {balance.amount}，停止补充')
    if (not balance or not balance.cap or balance.amount >= price or balance.amount + GAIN > balance.cap
            or balance.amount + (budget-used)*GAIN < price):
        raise RuntimeError('精力读数不符合用药条件')

    # 核对整笔奖励需要的最少瓶数；补精力不会增加本轮可花的共享额度。
    need = (price - balance.amount + GAIN - 1) // GAIN
    projected = balance.amount + need * GAIN
    shared = reward_budget.shared_resource(task, 'energy')
    reserved = False

    def check():
        guard()
        if (budget <= used or automatic(task) != budget or counter(task, lease) is not run
                or getattr(run, '_sp_bottles', 0) != used + int(reserved)):
            raise RuntimeError('体力瓶授权或上限变化，停止补充')
        if (reward_budget.shared_resource(task, 'energy') is not shared or projected > balance.cap
                or shared is not None and shared.blocked(price, balance=projected, authorized=price)):
            raise RuntimeError('共享精力预算不足或已变化，停止补充')

    opening = ClaimClick()

    def click(name, where, expected):
        def last_look():
            check()
            if native.point is None:   # 悬停后、真正按下前再次取帧。
                return
            image = frame()
            if expected is None:
                if read_back(image) != balance:
                    raise RuntimeError('点击前原页面或精力变化，未打开补充页')
            elif read(image, task) != expected:
                raise RuntimeError('点击前稳定剂选择或数量变化，停止使用')
            check()  # 取帧和识别期间也可能撤销授权。

        check()
        if expected is None:
            opening.send(native, name, where, last_look)
        else:
            native.click_client(name, where, last_look)
        task.sleep(.3)

    def observe():
        check()
        image = frame()
        state = read(image, task)
        if state.page == 'unknown':
            reading = read_back(image)
            if reading:
                return Refill('back', energy=Balance(*reading))
        return state

    def stable(until, accept):
        previous = None
        while monotonic() < until:
            state = observe()
            stamp = state, recoveries()
            if accept(state) and previous == stamp:
                return state
            previous = stamp
            task.sleep(.1)
        raise RuntimeError('未确认紫色稳定剂或补充结果，停止操作')

    journal.assert_clear()
    check()
    if read_back(frame()) != balance:
        raise RuntimeError('原页面或精力变化，未打开补充页')
    check()
    # 点领奖也可能恰逢自然恢复而直接扣费。先记账，未核实弹窗前不允许第二次点击。
    token = journal.begin(ActionPlan('training', 'energy_potion', 'amount', 'energy_confirm',
                                     f'补充前精力 {balance}，本次费用 {price}，核对领奖及一瓶稳定剂', mutating=True))
    if not token:
        raise RuntimeError('未取得体力药使用记录')
    try:
        click('energy_reward_open' if reward else 'energy_plus', point, None)
        before = stable(monotonic()+6, lambda v: v.page == 'choose')
    except Exception:
        if not opening.withdraw(journal, token):
            journal.mark_uncertain(token, '未确认进入补充页，请核对精力和奖励，不重复点击')
        raise
    if (not before.energy or before.energy.cap != balance.cap
            or not 0 <= before.energy.amount - balance.amount <= 1):
        journal.mark_uncertain(token, '进入补充页后精力读数异常，未确认用药')
        raise RuntimeError('补充前精力变化，未使用稳定剂')
    if (not before.owned or before.energy.amount + min(before.owned, budget-used) * GAIN < price
            or before.energy.amount >= price or before.energy.amount + GAIN > balance.cap):
        journal.confirm(token, '已核实进入稳定剂选择页且精力未扣减，未点击使用')
        raise RuntimeError('紫色稳定剂库存或精力不符合要求，未使用')
    try:
        if observe() != before:
            raise RuntimeError('稳定剂选中状态或余额变化，未确认')
        check()
        run._sp_bottles = used + 1
        reserved = True
        click('energy_choose', (1131, 763), before)
        deadline = monotonic()+15
        submitted = False
        dismissed = False
        while monotonic() < deadline:
            state = stable(deadline, lambda v: v.page != 'unknown' and v != before)
            if state.page == 'amount' and not submitted:
                if state.owned != before.owned or state.energy != before.energy or observe() != state:
                    raise RuntimeError('未确认只使用一瓶稳定剂')
                submitted = True
                click('energy_confirm', (1131, 719), state)
            elif state.page == 'obtained' and not dismissed:
                dismissed = True
                click('energy_obtained', (960, 900), state)
            elif (state.page in ('choose', 'back') and state.energy and state.energy.cap == balance.cap
                  and GAIN <= state.energy.amount - before.energy.amount <= GAIN+1
                  and (state.page == 'back' or state.owned == before.owned-1)):
                break
        else:
            raise RuntimeError('未核实体力瓶到账')
        journal.confirm(token, f'精力 {before.energy} → {state.energy}，已核对稳定剂补充')
        run._sp_unspent = state.energy.amount
    except Exception:
        journal.mark_uncertain(token, '体力药使用结果未明，不重试')
        raise
    task.info_set('体力瓶', f'本轮已用 {used+1}/{budget} 瓶，精力 {state.energy}')
    if state.page == 'choose':
        if observe() != state:
            raise RuntimeError('补充页面变化，未点击关闭')
        click('energy_close', (1449, 294), state)
        until = monotonic()+10
        while monotonic() < until:
            image = frame()
            screen = read(image, task)
            if screen.page == 'obtained' and not dismissed:
                dismissed = True
                click('energy_obtained', (960, 900), screen)
                continue
            back = read_back(image) if screen.page == 'unknown' else None
            if back and back.cap == state.energy.cap and 0 <= back.amount - state.energy.amount <= 1:
                return back.amount  # 关闭弹窗时可能恰好自然恢复 1 点
            task.sleep(.15)
        raise RuntimeError('用药后未确认返回，停止')
    return state.energy.amount


def refill(task, native, journal, frame, guard, plus, balance, count, used=None):
    """从带「+」的页面补 count 瓶，返回补充后的精力。frame() 返回一张新画面。

    每瓶都写操作回执，并核对药数减 1、精力加 60（容许自然恢复 1 点）；对不上就停，不重试。"""
    def wait(*pages, timeout=6):
        until, last = monotonic()+timeout, None
        while monotonic() < until:
            guard()
            view = read(frame(), task)
            now = view, recoveries()     # 断线前后的画面不算连续两帧
            # 弹窗刚淡入时精力可能还读不出，接着等，不拿空读数去核对。
            if view.page in pages and now == last and (view.page == 'obtained' or view.energy):
                return view
            last = now
            task.sleep(.1)
        raise RuntimeError('未确认体力药页面，停止补充')

    def click(name, point):
        guard()
        native.click_client(name, point, guard)
        task.sleep(.3)

    def can_add(current, previous):
        return (current and current.cap == previous.cap and 0 <= current.amount - previous.amount <= 1
                and current.amount + GAIN <= current.cap)

    journal.assert_clear()
    click('energy_plus', plus)
    view = wait('choose')
    for index in range(count):
        if not view.owned or not can_add(view.energy, balance):
            raise RuntimeError(f'体力药页精力或药数对不上（应为 {balance}，读到 {view.energy}），未使用')
        before = view
        click('energy_choose', (1131, 763))
        amount = wait('amount')
        if not can_add(amount.energy, before.energy):
            raise RuntimeError('体力药页精力变化，未使用')
        if amount.owned != before.owned:
            raise RuntimeError('体力药数量前后不一致，未使用')
        token = journal.begin(ActionPlan('training', 'energy_potion', 'amount', 'energy_confirm',
                                         f'使用 1 瓶稳定剂，使用前 {before.owned} 瓶、精力 {before.energy}', mutating=True))
        if not token:
            raise RuntimeError('未取得体力药使用记录')
        if used is not None:
            used.append(token)  # 按下前就记，结果不明也算用过
        try:
            click('energy_confirm', (1131, 719))
            until = monotonic()+10
            while True:
                view = wait('choose', 'obtained', timeout=max(.1, until-monotonic()))
                if view.page == 'obtained':
                    click('energy_obtained', (960, 900))
                elif view.energy and view.energy.cap != balance.cap:
                    raise RuntimeError('用药后精力上限变化，停止补充')
                elif (view.owned == before.owned-1 and view.energy
                      and 0 <= view.energy.amount - before.energy.amount - GAIN <= 1):
                    break
            journal.confirm(token, f'药数 {before.owned}→{view.owned}，精力 {before.energy}→{view.energy}')
        except Exception:
            journal.mark_uncertain(token, '体力药使用结果未明，不重试')
            raise
        balance = view.energy
        task.info_set('体力药', f'已用 {index+1} 瓶，剩 {view.owned} 瓶，精力 {balance}')
    click('energy_close', (1449, 294))
    # 「已获得」会在关掉补充页后才弹出。等到带「+」的页面重新露出且精力读数一致才算完。
    x = plus[0]-111
    began, previous, online = monotonic(), None, recoveries()
    while monotonic()-began < 10:
        guard()
        now = frame()
        if online != recoveries():      # 断线前后的读数不算连续
            previous, online = None, recoveries()
        if read(now, task).page == 'obtained':
            click('energy_obtained', (960, 900))
            previous = None
            continue
        energy = parse_balance(_text(now, task, (x, 34, x+92, 83)))
        if (energy and energy == previous and energy.cap == balance.cap
                and 0 <= energy.amount - balance.amount <= 1 and monotonic()-began > 1.5):
            return energy.amount
        previous = energy
        task.sleep(.1)
    raise RuntimeError('用药后未确认回到原页面，停止')
