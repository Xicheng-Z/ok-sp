"""住宿激励宝箱的单次领取。弹窗、倍率、费用和精力都核实后只点一次；连续两帧读到「已获得」才算领到。

奖励页会盖住精力，读不到余额不要紧；同一个对不上的余额读到两次，就算有「已获得」也留未确认。"""
from dataclasses import dataclass, replace
import re

import numpy as np

from src.daily_flow.reconnect import monotonic, recoveries
from src.daily_flow import reward_budget
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.idle_balance import parse_balance
from src.daily_flow.modules import energy_refill, hotel_special as special
from src.daily_flow.ocr import read_region_words as _read

CLAIM = ('核对住宿激励', 'reward_claim')
TRIES = 3   # 按下前画面变了可以重新核对几次；按下以后不重发
LOOKS = 14  # 每次核对最多看几张，隔 0.18 秒一张，约 2.5 秒。漏读的不算，接着看
CLOSE_LOOKS = 40    # 关弹窗最多看几张，约 7 秒。点三次后还留着余量等旅馆画面
# 一直没认清、没有点击就放弃宝箱的原因。只放弃这一个，旅馆接着走
UNREAD = ('宝箱的倍率、费用或精力没有核对上，未领取住宿激励', '点领取前弹窗、费用或精力一直在变，没有点击，未领取住宿激励')
BODY, GIVE_UP, RECEIVED = (760, 520, 1160, 575), (560, 730, 680, 790), (890, 208, 1030, 262)
# 倍率（即按钮文字）→ 费用、费用文字的位置、按钮文字的位置
BUTTONS = {special.REWARD_MULT_SINGLE: (60, (825, 730, 910, 790), (930, 730, 1085, 790)),
           special.REWARD_MULT_DOUBLE: (120, (1165, 730, 1262, 790), (1275, 730, 1435, 790))}


@dataclass(frozen=True)
class Offer:
    energy: int
    cap: int
    cost: int
    point: tuple[int, int]


class _Changed(Exception):
    """按下之前弹窗、倍率、费用或精力变了，这一下没有按。"""


def _text(frame, task, box):
    return ''.join(_read(frame, task, *box))


def popup(frame, task):
    """住宿激励的付费弹窗，不核对费用。"""
    return (getattr(frame, 'shape', ())[:2] == (1080, 1920)
            and _text(frame, task, special.MODAL_TITLE) == '住宿激励')


def energy(frame, task):
    """弹窗右上角的精力。扣减后的数字只显示约 0.2 秒，跳过文字检测，直接读这一行。

    数字靠右排，位数越多越往左伸，和左边图标之间空着 12 像素以上，字与字之间不到 8 像素：从空隙处截。"""
    line = frame[34:83, 1690:1841, :3]
    bright = line[12:38].max(axis=(0, 2)).astype(int)
    lit = np.flatnonzero(bright*2 >= max(60, bright.max()))
    if not len(lit):
        return None
    gaps = np.flatnonzero(np.diff(lit) >= 11)
    start = lit[gaps[-1]+1] if len(gaps) else lit[0]
    answers = task.executor.ocr_lib('default').ocr(line[:, max(0, start-6):], det=False)[0]
    if not answers or len(answers) != 1:
        return None
    text, score = answers[0]
    return parse_balance(text, digits=4) if score >= .90 else None


def read_offer(frame, task, multiple):
    """所选倍率的费用、按钮和当前精力。任何一处与已知弹窗不符都返回 None，不用其他按钮代替。"""
    if multiple not in BUTTONS or not popup(frame, task):
        return None
    cost, price, button = BUTTONS[multiple]
    if (_text(frame, task, BODY) != '消耗精力获得住宿激励' or _text(frame, task, GIVE_UP) != '放弃'
            or not re.fullmatch(f'[xX×]{cost}', _text(frame, task, price)) or _text(frame, task, button) != multiple):
        return None
    left = energy(frame, task)
    return None if left is None else Offer(*left, cost, ((button[0]+button[2])//2, (button[1]+button[3])//2))


def _ours(frame, task):
    """确实是住宿激励弹窗，「放弃」也还在：标题、正文和按钮三处都对上。"""
    return popup(frame, task) and _text(frame, task, BODY) == '消耗精力获得住宿激励' and _text(frame, task, GIVE_UP) == '放弃'


def decline(task, native, read, guard, back):
    """领不了时点「放弃」关掉弹窗。没反应就再点，最多三次；连着两张都看到 back 认得的旅馆房间才算关掉，返回 True。
    只点核对过的住宿激励弹窗，换成别的页面或认不清就只看不点，到头返回 False。"""
    x, y, r, b = GIVE_UP

    def still():
        """光标落稳后、按下前换新画面再核对一遍。"""
        guard()
        if getattr(native, 'point', None) is not None:
            if not _ours(read(), task):
                raise _Changed
            guard()

    sent = gone = wait = 0
    online = recoveries()
    for _ in range(CLOSE_LOOKS):
        frame = read()
        if online != recoveries():      # 断线前后的画面不算连续
            gone, online = 0, recoveries()
        wait -= 1
        if _ours(frame, task):
            gone = 0
            if wait <= 0 and sent < 3:
                try:
                    native.click_client('hotel_放弃', ((x+r)//2, (y+b)//2), still)
                    sent, wait = sent+1, 8
                except _Changed:    # 没有按下，接着看
                    pass
        else:
            # 标题、正文、按钮都不在，还要读到旅馆的房号，才不会把漏读或别的页面当成已经关掉。
            away = not (popup(frame, task) or _text(frame, task, BODY) == '消耗精力获得住宿激励'
                        or _text(frame, task, GIVE_UP) == '放弃')
            gone = gone+1 if away and back(frame) else 0
            if gone == 2:
                return True
        task.sleep(.18)
    return False


def claim_once(task, native, journal, read, guard, *, receipt=None, lease=None):
    """返回 (扣掉的精力, '')。没有点击、只放弃这个宝箱时返回 (None, 原因)：精力不够，或一直没认清（原因在 UNREAD 里）。
    还有没确认的消费时返回 (0, 原因)，停在这里。点击后核验不全则保留记录并抛错，不重发。"""
    configured = task.config.get(special.CFG_REWARD_MULT, special.REWARD_MULT_SINGLE)
    fallback = task.config.get(special.CFG_SINGLE_FALLBACK, False) is True

    shared = reward_budget.shared_resource(task, 'energy')

    def check():
        guard()
        if shared is not None and reward_budget.shared_resource(task, 'energy') is not shared:
            raise RuntimeError('共享预算设置已变更，已停止本轮')
        if (task.config.get(special.CFG_CLAIM_REWARD) is not True
                or (task.config.get(special.CFG_SINGLE_FALLBACK, False) is True) != fallback
                or task.config.get(special.CFG_REWARD_MULT, special.REWARD_MULT_SINGLE) != configured):
            raise RuntimeError('领奖设置已变化，未领取住宿激励')

    def quote():
        """跨过弹窗淡入，漏读就接着看，隔开的两张完全一致才算核实。点击前还要再核对一张，见 last_look。"""
        last, online = None, recoveries()
        for _ in range(LOOKS):
            check()
            seen = read_offer(read(), task, multiple)
            if online != recoveries():      # 断线前后的画面不算连续
                last, online = None, recoveries()
            if seen and seen == last:
                return seen
            last = seen
            task.sleep(.18)

    def last_look():
        """点击前可能要等玩家松手、等光标落稳。落稳后、按下前换新画面再核对一遍，有变化就不按。"""
        check()
        if getattr(native, 'point', None) is not None:
            current = read_offer(read(), task, multiple)
            if current not in (offer, replace(offer, energy=offer.energy+1)):
                raise _Changed
            if multiple != configured and current.energy >= BUTTONS[configured][0]:
                raise _Changed

    def refill_offer(current):
        # 双倍最多需要两瓶。先确认本轮额度、精力上限和共享预算足以付完整一箱。
        used_potion = False
        while lease is not None and current.energy < current.cost:
            need = (current.cost - current.energy + energy_refill.GAIN - 1) // energy_refill.GAIN
            after = current.energy + need * energy_refill.GAIN
            if (need > energy_refill.remaining(task, lease) or after > current.cap
                    or shared is not None and shared.blocked(current.cost, balance=after, authorized=current.cost)):
                break

            def balance(frame):
                seen = read_offer(frame, task, multiple)
                if seen and replace(seen, energy=current.energy) == current:
                    return energy_refill.Balance(seen.energy, seen.cap)

            check()
            updated = energy_refill.replenish(
                task, native, lease, journal.for_module('training'), check,
                energy_refill.Balance(current.energy, current.cap), current.point,
                price=current.cost, offer_balance=balance)
            used_potion = True
            fresh = quote()
            # 打开、补充、关闭三步各自最多容许恢复 1 点，复读再容许 1 点。
            if (not fresh or not energy_refill.GAIN <= updated-current.energy <= energy_refill.GAIN+3
                    or fresh not in (replace(current, energy=updated), replace(current, energy=updated+1))):
                raise RuntimeError('用药后未确认原住宿激励、费用和精力，停止领取')
            current = fresh
        return current, used_potion

    journal.assert_clear()
    refilled = None
    for _ in range(TRIES):
        multiple = configured  # 提交前画面变化时，重新核对原倍率，不能沿用上次降档。
        offer = quote()
        if offer is None:
            if refilled is not None:
                raise RuntimeError('用药后未确认原住宿激励、费用和精力，停止领取')
            return None, UNREAD[0]
        if refilled is not None:
            if offer not in (refilled, replace(refilled, energy=refilled.energy + 1)):
                raise RuntimeError('用药后未确认原住宿激励、费用和精力，停止领取')
        else:
            # 允许喝药时先按原倍率补足；瓶数、上限或结果不允许时才按设置改领单倍，同一次领奖只走一种。
            offer, used_potion = refill_offer(offer)
            if used_potion:
                refilled = offer
        # 双倍的费用和余额须已连续核实。另外核实单倍，绝不因识别失败换按钮。
        if (refilled is None and fallback and multiple == special.REWARD_MULT_DOUBLE
                and BUTTONS[special.REWARD_MULT_SINGLE][0] <= offer.energy < offer.cost):
            previous = offer
            multiple = special.REWARD_MULT_SINGLE
            offer = quote()
            if offer is None:
                return None, UNREAD[0]
            if (offer.cap != previous.cap or offer.energy not in (previous.energy, previous.energy + 1)
                    or offer.energy >= previous.cost):
                continue  # 两次读数矛盾，或精力刚恢复到足够双倍：还没有点击，从头复核。
        left = offer.energy-offer.cost
        if left < 0:
            return None, f'精力 {offer.energy} 不够{multiple}的 {offer.cost}，未领取住宿激励'
        if shared is not None and shared.available(balance=offer.energy, authorized=offer.cost) < offer.cost:
            reason = shared.blocked(offer.cost, balance=offer.energy, authorized=offer.cost)
            # 额度或预留确实不够才放弃这一箱往下走；有待核记录等情况照旧停下。
            return (None if shared.exhausted(offer.cost, offer.energy) else 0), f'{reason}，未领取住宿激励'
        plan = ActionPlan('hotel', 'hotel_reward', 'result', multiple,
                          f'精力 {offer.energy} → {left}，住宿激励{multiple}', mutating=True)
        token, clicked = journal.begin(plan), False   # 停止说明从这两个变量看有没有一笔没核对、点没点过
        if not token:
            raise RuntimeError('住宿激励领奖记录缺失，未提交')
        try:
            if shared is not None and not shared.begin(token, offer.cost, balance=offer.energy, authorized=offer.cost):
                raise _Changed
            native.click_client('hotel_'+multiple, offer.point, last_look)
            clicked = True  # noqa: F841 - stop_outcome.hotel_result 从异常栈读取是否已点击
            deadline = monotonic()+10
            deducted = cap_odd = got_pair = recheck = False
            got = wrong = deducted_frames = 0
            online = recoveries()
            odd = None                                   # 对不上的余额；同一个数读到几次记在 wrong 里
            while monotonic() < deadline:
                frame = read()
                if online != recoveries():
                    got = wrong = deducted_frames = 0
                    got_pair = deducted = False
                    odd = None
                    online = recoveries()
                reading = energy(frame, task)
                if reading and reading.cap != offer.cap:
                    cap_odd, recheck, deducted, deducted_frames, now = True, True, False, 0, None
                else:
                    now = reading.amount if reading else None
                got = got+1 if _text(frame, task, RECEIVED) == '已获得' else 0
                got_pair = got_pair or got >= 2
                if now in (left, left+1):                # 期间可能自然恢复 1 点
                    wrong, cap_odd = 0, False
                    deducted_frames += 1
                    if not recheck or deducted_frames >= 2:
                        deducted, recheck = True, False
                elif now in (offer.energy, offer.energy+1):
                    if deducted or deducted_frames:
                        recheck = True
                    deducted, deducted_frames, wrong, cap_odd = False, 0, 0, False
                elif now is not None:
                    if deducted or deducted_frames:
                        recheck = True
                    deducted, deducted_frames = False, 0
                    wrong, odd = wrong+1 if now == odd else 1, now
                else:
                    deducted_frames = 0
                if wrong == 3 or wrong == 2 and got >= 2:
                    raise RuntimeError(f'精力变为 {odd}，与费用不符')
                if ((got >= 2 or got_pair and deducted_frames >= 2)
                        and not cap_odd and not recheck and (now is None or not wrong)):
                    # 获得弹窗会盖住精力。沿用两帧回执与报价，不把预计余额当实读。
                    if shared is not None and not shared.confirm_charge(token, offer.cost, verified=True):
                        raise RuntimeError('住宿激励领奖结果不明，已保留记录，不重试')
                    journal.confirm(token, plan.expected_effect)
                    energy_refill.spent(task, lease)
                    if receipt is not None and (receipt.until_empty or receipt.stop_next is not None):
                        # 已获得可能挡住余额。只据此减少后续开局，下一次领取仍须重新读报价。
                        remaining = now if now in (left, left + 1) else left
                        single_cost = BUTTONS[special.REWARD_MULT_SINGLE][0]
                        double_cost = BUTTONS[special.REWARD_MULT_DOUBLE][0]
                        configured_cost = BUTTONS[configured][0]
                        if lease is not None and energy_refill.can_cover(
                                task, lease, remaining, configured_cost, shared=shared, cap=offer.cap):
                            receipt.next_short = ''
                        else:
                            next_cost = (single_cost if fallback and configured == special.REWARD_MULT_DOUBLE
                                         and single_cost <= remaining < double_cost
                                         else configured_cost)
                            receipt.next_short = shared.exhausted(next_cost, remaining) if shared is not None else ''
                            if remaining < next_cost:
                                receipt.next_short = f'预计还剩 {remaining} 精力，不够下一箱的 {next_cost}'
                    return offer.cost, ''
            if cap_odd:
                raise RuntimeError('精力上限前后不一致')
            if not deducted:
                raise RuntimeError('未读到精力扣减')
            raise RuntimeError('未读到连续两帧「已获得」')
        except _Changed:    # 只在按下前抛出：没有提交，撤回这条记录再重新核对
            if not journal.withdraw_unsent(token):
                raise RuntimeError('住宿激励没有点击，但领奖记录未能撤回，请人工核对') from None
            if shared is not None:
                shared.withdraw_unsent(token)
            token = None
        except Exception as error:
            journal.mark_uncertain(token, '住宿激励领奖未核验：'+type(error).__name__)
            if str(error) == special.MODALS['客房寻珍']:
                raise
            raise RuntimeError('住宿激励领奖结果不明，已保留记录，不重试') from error
    if refilled is not None:
        raise RuntimeError('用药后未确认原住宿激励、费用和精力，停止领取')
    return None, UNREAD[1]
