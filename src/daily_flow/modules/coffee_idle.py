"""咖啡工坊·速清空闲行程：按营收计杯，结算后按次数和余额决定是否继续。"""
import re

import numpy as np

from src.daily_flow.reconnect import monotonic, recoveries

from src.daily_flow.modules import coffee_business, coffee_reward
from src.daily_flow.modules.coffee import Player, first_gift, first_skip
from src.daily_flow.ocr import read_region_words
from src.daily_flow.reward_budget import IDLE_MAX_CLAIMS as MAX_CLAIMS

TARGET_CUPS = 5
MAX_CUPS = 8
THEORY_GOAL = 1000  # 「理论与实践」第一项目标
FAST_TAP_SECONDS = .07
FAST_TAP_INTERVAL = .10
MAX_LEAVE_CLICKS = 4
MAX_ESCAPE_ATTEMPTS = 3
BUSINESS_PAGES = frozenset(('beans', 'extras', 'brew', 'foam'))
LEAVE_RETRY_SECONDS = .35
LAST_STAGE_WAIT_SECONDS = 5
FINISH_RECHECK_MISSES = 5
FINISH_WAIT_SECONDS = 6.0
REGEN = 2       # 从领奖前读数到点「跳过」只有几秒，与历练相同，最多容许恢复 2 点


class _FinishRecheckMiss(Exception):
    """收尾无消费按钮悬停复核不符：本次未点击，放弃旧目标重新确认。"""


def _same_balance(now, energy, spare):
    """没有花过行程。spare 时余额够付，核实之后可能又恢复一两点；变少或多出更多都不算。"""
    return (now is not None and now.cap == energy.cap
            and 0 <= now.amount - energy.amount <= (REGEN if spare else 0))


def skip_point(frame, task, hit, energy, *, spare=False):
    """spare：余额够付，但共享额度或预留不够，已决定不领。"""
    if energy is None or energy.amount < 0 or (not spare and energy.amount >= coffee_reward.COST):
        return None
    view = coffee_reward.result_view(frame, task, hit)
    if not view or view['layout'] not in ('two', 'three') or not _same_balance(coffee_reward.balance(frame, task), energy, spare):
        return None
    point = hit('coffee_skip', 520, 945, 795, 1040, .85)
    if point and 520 <= point[0] <= 795 and 956 <= point[1] <= 1022:
        x, y = point
        if ''.join(read_region_words(frame, task, x-110, y-34, x+110, y+34)) == '跳过并退出':
            return point
    return first_skip(frame, task, lambda key, *box: hit('coffee_' + key, *box))


def finish(task, native, journal, read_frame, matcher, guard, *, skip_energy=None, spare=False):
    # 结算后只在营业列表按一次 Esc，只确认咖啡专用对话框。
    def observe(check):
        frame = read_frame()
        return check(frame, task, matcher(frame))

    def stable(check, *, budget=None, deadline=None):
        previous = None
        checks = budget if budget is not None else [24]
        while checks[0] > 0 and (deadline is None or monotonic() < deadline):
            checks[0] -= 1
            before = recoveries()
            current = observe(check)
            if before == recoveries() and current and current == previous:
                return current
            previous = current
            task.sleep(.2)

    def click(action, check, point):
        def verify():
            guard()
            if getattr(native, 'point', None) is not None and observe(check) != point:
                raise _FinishRecheckMiss
            guard()

        journal.assert_clear()
        native.click_client(action, point, verify)

    def confirm_and_click(action, check):
        budget, deadline, misses = [24], monotonic() + FINISH_WAIT_SECONDS, 0
        while misses < FINISH_RECHECK_MISSES and budget[0] > 0 and monotonic() < deadline:
            point = stable(check, budget=budget, deadline=deadline)
            if not point:
                return False
            try:
                click(action, check, point)
                return True
            except _FinishRecheckMiss:
                misses += 1
                task.sleep(.12)
        return False

    if skip_energy is not None:
        def skip(frame, task, hit):
            return skip_point(frame, task, hit, skip_energy, spare=spare)

        if not confirm_and_click('activity_result', skip):
            return '未确认跳过并退出'
        task.info_set('当前操作', '跳过并退出')

    def listing(frame, task, hit):
        return (not hit('coffee_complete', 839, 151, 1080, 244, .90)
                and Player().step(frame, task, hit).get('page') in ('list', 'select'))

    def gift(frame, task, hit):
        return (not coffee_reward.error_dialog(frame)
                and hit('coffee_complete', 839, 151, 1080, 244, .90)
                and first_gift(frame, task, lambda key, *box: hit('coffee_' + key, *box)))

    # 首通的关点过「跳过」还有一页奖励，点「退出」才回列表。领完奖的页面也是这两个按钮，不重复点。
    budget, deadline, misses = [24], monotonic() + FINISH_WAIT_SECONDS, 0
    arrived = None
    while misses < FINISH_RECHECK_MISSES and budget[0] > 0 and monotonic() < deadline:
        arrived = stable(lambda *seen: listing(*seen) or skip_energy is not None and gift(*seen),
                         budget=budget, deadline=deadline)
        if not arrived or arrived is True:
            break
        try:
            click('activity_result', gift, arrived)
            arrived = stable(listing)
            break
        except _FinishRecheckMiss:
            arrived = None
            misses += 1
            task.sleep(.12)
    if not arrived:
        return '未确认营业列表'
    journal.assert_clear()
    guard()
    native.send_reward_esc(lambda: guard(holding=True))
    task.info_set('当前操作', '退出咖啡工坊')

    def workshop_exit(frame, task, hit):
        state = coffee_business.end_step(frame, task, 'workshop')
        if state.get('page') == 'workshop_exit':
            return state['click']

    if not confirm_and_click('activity_workshop_exit', workshop_exit):
        return '未确认退出提示'
    task.info_set('当前操作', '已点击「退出」')
    return '已点击「退出」'


def _income(frame, task):
    # 数字靠右，钞票图标跟着位数移动，两者之间约空 20 像素。「11」中间也会空到 19，所以认宽的那块是图标。
    strip = frame[43:79, 1730:1876, :3]
    columns = np.flatnonzero((strip.min(axis=2) > 188).sum(axis=0) > 1)
    start = 0
    for gap in np.flatnonzero(np.diff(columns) >= 16):
        icon, start = columns[gap] - columns[start] >= 30, gap+1
        if icon:
            words = read_region_words(frame, task, 1721 + int(columns[start]), 35, 1876, 86)
            if len(words) == 1 and re.fullmatch(r'[0-9]{1,4}|[1-9],[0-9]{3}', words[0]):
                return int(words[0].replace(',', ''))
            return None


class IdlePlayer(Player):
    """复用咖啡制作，满五杯后核对营收再决定是否结算。"""

    def __init__(self):
        super().__init__()
        self.failed = False
        self._new_round()

    def _new_round(self):
        self.target_cups = TARGET_CUPS
        self.cups_completed = 0
        self.income = 0
        self.reread = False
        self.bean_cards = None
        self.cup_step = None
        self.ending = None  # None → escape → pause → confirm → reward
        self._next_fast_tap = 0.0
        # 「下一步」也可用空格确认；每页最多两次空白尝试，仍未推进就回退点击。
        self._next_key_page = None
        self._next_key_cards = None
        self._next_key_tries = 0
        self._next_key_at = 0.0
        self.leave_clicks = 0
        self.escape_retries = 0
        self.escape_retry = False
        self._escape_confirm = 0
        self._escape_epoch = None
        self._last_locked_since = None

    def resume_after_pause(self, seconds):
        super().resume_after_pause(seconds)
        if self._last_locked_since is not None:
            self._last_locked_since += seconds
        self._escape_confirm = 0
        self._escape_epoch = None

    def _delivery(self, frame, task):
        income = _income(frame, task)
        if None not in (income, self.income) and income < self.income:
            income = None  # 营收只涨不跌，变少就是头一位被光效盖住了
        if income is None and not self.reread:
            self.reread = True
            return {'page': 'transition'}  # 先不选豆，等下一张新画面再读一次
        self.reread = False
        if income is None or self.income is None:
            delivered = self.cup_step in ('brew', 'foam') and income != 0
        else:
            delivered = income > self.income
        if delivered or self.income is None:
            self.income = income
        if delivered:
            self.cups_completed += 1
        if callable(getattr(task, 'info_set', None)):
            shown = income if income is not None else '未读清'
            task.info_set('已完成杯数', f'{self.cups_completed}/{self.target_cups}（营收 {shown}）')
        reached = income is not None and income >= THEORY_GOAL
        if self.cups_completed >= MAX_CUPS or (self.cups_completed >= self.target_cups and reached):
            self.ending = 'escape'
            self.cup_step = None
            return {'page': 'idle_escape', 'label': f'已完成 {self.cups_completed} 杯，退出经营'}

    def escape_interrupted(self):
        if self.ending == 'escape':
            self.escape_retry = True
            self._escape_confirm = 0
            self._escape_epoch = None

    def escape_sent(self):
        if self.ending != 'escape':
            raise RuntimeError('咖啡退出状态不一致，未继续')
        self.escape_retry = False
        self._escape_confirm = 0
        self._escape_epoch = None
        self.ending = 'pause'

    def confirm_escape_retry(self, frame, task, hit):
        """补按 Esc 前再核对一张新帧：暂停菜单优先，非明确经营页则放弃本次补按。"""
        if self.ending != 'escape':
            return False
        if frame is not None and coffee_reward.error_dialog(frame):
            self.escape_interrupted()
            return False
        if coffee_business.end_step(frame, task, 'pause').get('page') == 'leave':
            self.escape_sent()
            return False
        if super().step(frame, task, hit).get('page') in BUSINESS_PAGES:
            return True
        self.escape_interrupted()
        return False

    def after_click(self, state, task):
        page = state.get('page')
        if page in ('list', 'select', 'campaign_exit'):
            self._last_locked_since = None
        if page == 'campaign_exit':
            self.failed = True
            self.ending = 'failed'
            return
        if page == 'list' and self.ending == 'failed':
            self._new_round()
        if page == 'idle_leave':
            if self.ending != 'pause':
                raise RuntimeError('未发送退出经营，已停止')
            # 暂停菜单有淡入，实机前两次点击都落在动画里被吞了。停留在暂停页时
            # 不把这次点击当成已离开，而是稍等后重试；真出现确认框由 step 先行识别。
            self.leave_clicks += 1
            if self.leave_clicks >= MAX_LEAVE_CLICKS:
                self.ending = 'confirm'
                return
            sleep = getattr(task, 'sleep', None)
            if callable(sleep):
                sleep(LEAVE_RETRY_SECONDS)
            if self.leave_clicks > 1 and callable(getattr(task, 'info_set', None)):
                task.info_set('咖啡退出重试',
                              f'仍停在暂停菜单，重试退出经营 {self.leave_clicks}/{MAX_LEAVE_CLICKS}')
            return
        elif page == 'idle_confirm':
            if self.ending not in ('pause', 'confirm'):
                raise RuntimeError('未确认结束经营，已停止')
            self.ending = 'reward'
            return
        super().after_click(state, task)

    def step(self, frame, task, hit):
        if self.ending == 'escape':
            if not self.escape_retry:
                return {'page': 'transition'}
            if frame is not None and coffee_reward.error_dialog(frame):
                self._escape_confirm = 0
                self._escape_epoch = None
                return {'page': 'transition'}
            # 发 Esc 时失焦：恢复后先看暂停菜单是否已打开，避免再按一次把暂停关掉。
            pause = coffee_business.end_step(frame, task, 'pause')
            if pause.get('page') == 'leave':
                self.escape_sent()
                return {**pause, 'page': 'idle_leave'}
            if self.escape_retries >= MAX_ESCAPE_ATTEMPTS:
                self._escape_confirm = 0
                self._escape_epoch = None
                return {'page': 'transition'}
            # 恢复后需连续两张同代新帧确认仍在明确经营页；遇过场、未知、重连或再次遮挡则清空计数不补按。
            epoch = recoveries()
            if super().step(frame, task, hit).get('page') in BUSINESS_PAGES:
                if self._escape_epoch != epoch:
                    self._escape_confirm = 1
                    self._escape_epoch = epoch
                else:
                    self._escape_confirm += 1
                if self._escape_confirm >= 2:
                    self.escape_retries += 1
                    self.escape_retry = False
                    self._escape_confirm = 0
                    self._escape_epoch = None
                    return {'page': 'idle_escape', 'retry': True,
                            'label': f'已完成 {self.cups_completed} 杯，补按退出经营 {self.escape_retries}/{MAX_ESCAPE_ATTEMPTS}'}
                return {'page': 'transition'}
            self._escape_confirm = 0
            self._escape_epoch = None
            return {'page': 'transition'}
        if self.ending in ('pause', 'confirm'):
            if coffee_reward.error_dialog(frame):
                return {'page': 'transition'}
            # 先认确认框：它出现后暂停菜单仍在下面，不能把菜单的「退出经营」再点一遍。
            if self.leave_clicks:
                action = coffee_business.end_step(frame, task, 'leave')
                if action.get('page') == 'end':
                    return {**action, 'page': 'idle_confirm'}
            if self.ending != 'pause':
                return {'page': 'transition'}
            action = coffee_business.end_step(frame, task, 'pause')
            if action.get('page') == 'leave':
                # 通用执行层按 (page, label, point) 去重；一直返回相同的
                # 「退出经营」会被当成重复建议，连第二次输入都不会派发。
                # 每次仍停在这一页时换尝试编号，使有限重试能实际发出。
                if self.leave_clicks:
                    label = f'退出经营（重试 {self.leave_clicks + 1}/{MAX_LEAVE_CLICKS}）'
                    return {**action, 'page': 'idle_leave', 'label': label}
                return {**action, 'page': 'idle_leave'}
            return {'page': 'transition'}

        seen = monotonic()
        state = super().step(frame, task, hit)
        page = state.get('page')
        if page == 'unknown' and coffee_reward.error_dialog(frame):
            return state
        if self.ending == 'failed' and page not in ('list', 'select'):
            return {'page': 'transition'}  # 已点退出，等列表，不能把同一张结算页算成第二次失败
        if page == 'unknown' and callable(getattr(task, 'ocr', None)):
            leave = hit('coffee_exit', 616, 945, 795, 1040, .85)
            if (leave and ''.join(read_region_words(frame, task, 858, 174, 1065, 231)) == '营业失败'
                    and ''.join(read_region_words(frame, task, 615, 956, 795, 1022)) == '退出'
                    and ''.join(read_region_words(frame, task, 1110, 956, 1310, 1022)) == '重新挑战'):
                if self.failed:
                    return {'page': 'stuck', 'label': '连续两次营业失败，已停止速清'}
                return {'page': 'campaign_exit', 'won': False, 'click': leave, 'label': '营业失败，退出到列表'}
        if self.ending == 'reward':
            # 确认结束后的加载帧不能又点「开始制作」；只接受真正的结算页。
            return state if page == 'result' else {'page': 'transition'}
        if page in ('list', 'select'):
            # 速清只刷固定 20 行程奖励的「理论与实践」，不能沿用列表里别的已选关卡。
            wanted = coffee_business.business(
                frame, task, lambda key, *args: hit('coffee_' + key, *args), coffee_business.DAILY)
            locked_why = '未确认「理论与实践」已解锁'
            last_locked = (
                (wanted.get('page') == 'transition' and wanted.get('why') == locked_why)
                or (wanted.get('page') == 'stuck' and wanted.get('label') == locked_why)
            )
            if last_locked:
                # 父类 super().step() 每次看到列表会重置自身 blocked；独立计时确保淡入等待不被重置，也不因闪烁无限延期。
                if self._last_locked_since is None:
                    self._last_locked_since = seen
                if seen - self._last_locked_since >= LAST_STAGE_WAIT_SECONDS:
                    state = {'page': 'stuck', 'label': locked_why}
                else:
                    state = {'page': 'transition'}
                page = state['page']
            elif wanted.get('page') in ('list', 'select', 'stuck'):
                # 单帧亮起不重置计时，只有真正进入下一步（after_click / 进入制作页）才重置。
                state = wanted
                page = state['page']
            elif (wanted.get('page') == 'transition' or page == 'select'
                  or state.get('level') not in (None, coffee_business.LAST)):
                state = {'page': 'transition'}
                page = 'transition'
        if page in ('unknown', 'transition') and self.cup_step == 'beans':
            self.cup_step = 'transition'
        if page in ('beans', 'extras', 'brew', 'foam'):
            self._last_locked_since = None
            cards = state.get('cards')
            if self._next_key_page and self._next_key_page[0] != page:
                self._next_key_page = None
            if page == 'beans':
                # 过场后换了订单，有时没看到中间的制作步骤，也要核对营收。
                changed = self.cup_step == 'transition' and cards != self.bean_cards
                if self.reread or changed or self.cup_step in ('extras', 'brew', 'foam'):
                    action = self._delivery(frame, task)
                    if action:
                        return action
                self.bean_cards = cards
            self.cup_step = page
            if page in ('beans', 'extras') and state.get('label') == '下一步':
                # 实机鼠标点「下一步」要等悬停/动画稳定，容易漏点；改用同一套空格短按。
                key = (page, self.cups_completed)
                if self._next_key_page != key:
                    self._next_key_page, self._next_key_tries = key, 0
                    self._next_key_cards = cards
                elif cards != self._next_key_cards or seen < self._next_key_at:
                    return {'page': page}
                if self._next_key_tries < 2:
                    self._next_key_tries += 1
                    self._next_key_at = monotonic() + 1.0  # 翻页约需 0.8 秒，只限制原页重试
                    if callable(getattr(task, 'info_set', None)):
                        panel = '咖啡豆与杯型' if page == 'beans' else '配料'
                        task.info_set('咖啡速清操作', f'{panel}·下一步短按空格 {self._next_key_tries}/2')
                    return {'page': page, 'keys': ('space',), 'seconds': FAST_TAP_SECONDS,
                            'label': '下一步 · 速清短按', 'cards': cards, 'next_key': True}
                # 两次空格都没推进：回退到原来的点击。

            if page == 'brew':
                # 速清不追「精确火候」：在温度/布粉段连续短按空格，不等按住到精准区间。
                now = monotonic()
                if now >= self._next_fast_tap:
                    self._next_fast_tap = now + FAST_TAP_INTERVAL
                    if getattr(self, '_reported_fast_tap', None) != page:
                        self._reported_fast_tap = page
                        if callable(getattr(task, 'info_set', None)):
                            task.info_set('咖啡速清操作', '火候段连续短按空格')
                    return {'page': 'brew', 'keys': ('space',), 'seconds': FAST_TAP_SECONDS,
                            'label': '火候控制 · 速清短按'}
                return {'page': 'brew'}
        elif page == 'result':
            # 正常结束或结算后重开都由通用流程处理；不要把它算成下一杯。
            self.cup_step = None
            self._last_locked_since = None
        if page in ('beans', 'extras', 'brew', 'foam', 'result') and page != getattr(self, '_reported_page', None):
            self._reported_page = page
            if callable(getattr(task, 'info_set', None)):
                task.info_set('咖啡制作页面', f'{page} · 已计 {self.cups_completed} 杯')
        return state
