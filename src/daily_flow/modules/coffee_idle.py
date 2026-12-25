"""咖啡工坊·速清空闲行程：每轮做满五杯就提前退出、领奖并重开，直到空闲行程不足 20。"""
from time import monotonic

from src.daily_flow.modules import coffee_business
from src.daily_flow.modules.coffee import Player

TARGET_CUPS = 5
MAX_CLAIMS = 15  # 300 点空闲行程最多能领 15 次；具体次数以实际余额为准。
FAST_TAP_SECONDS = .07
FAST_TAP_INTERVAL = .10
MAX_LEAVE_CLICKS = 4
LEAVE_RETRY_SECONDS = .35


class IdlePlayer(Player):
    """复用咖啡制作；只在「开始制作」之后的本轮里计杯，第五杯后走退出结算。"""

    def __init__(self):
        super().__init__()
        self.target_cups = TARGET_CUPS
        self.cups_completed = 0
        self.cup_step = None
        self.ending = None  # None → escape → pause → confirm → reward
        self._next_fast_tap = 0.0
        # 「下一步」也可用空格确认；每页最多两次空白尝试，仍未推进就回退点击。
        self._next_key_page = None
        self._next_key_tries = 0
        self._next_key_at = 0.0
        self.leave_clicks = 0

    def escape_sent(self):
        if self.ending != 'escape':
            raise RuntimeError('咖啡退出状态不一致，未继续')
        self.ending = 'pause'

    def after_click(self, state, task):
        page = state.get('page')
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
            return {'page': 'transition'}
        if self.ending in ('pause', 'confirm'):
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

        state = super().step(frame, task, hit)
        page = state.get('page')
        if page in ('list', 'select'):
            # 速清只刷固定 20 行程奖励的「理论与实践」，不能沿用列表里别的已选关卡。
            wanted = coffee_business.business(frame, task, hit, coffee_business.DAILY)
            if wanted.get('page') in ('list', 'select'):
                state = wanted
                page = state['page']
        if self.ending == 'reward':
            # 确认结束后的加载帧不能又点「开始制作」；只接受真正的结算页。
            return state if page == 'result' else {'page': 'transition'}
        if page in ('beans', 'extras', 'brew', 'foam'):
            # 实机有些订单没有奶泡步骤：beans → extras → brew → 下个 beans 也要计杯。
            # 已经进入过 extras/brew/foam 后再次回到 beans，才是下一杯的开始。
            if page == 'beans' and self.cup_step in ('extras', 'brew', 'foam'):
                self.cups_completed += 1
                if callable(getattr(task, 'info_set', None)):
                    task.info_set('已完成杯数', f'{self.cups_completed}/{self.target_cups}')
                if self.cups_completed >= self.target_cups:
                    self.ending = 'escape'
                    self.cup_step = None
                    return {'page': 'idle_escape', 'label': f'已完成 {self.cups_completed} 杯，退出经营'}
            self.cup_step = page
            if page in ('beans', 'extras') and state.get('label') == '下一步':
                # 实机鼠标点「下一步」要等悬停/动画稳定，容易漏点；改用同一套空格短按。
                key = (page, self.cups_completed)
                if self._next_key_page != key:
                    self._next_key_page, self._next_key_tries = key, 0
                now = monotonic()
                if self._next_key_tries < 2:
                    if now >= self._next_key_at:
                        self._next_key_tries += 1
                        self._next_key_at = now + .55
                        if callable(getattr(task, 'info_set', None)):
                            task.info_set('咖啡速清操作', f'{page}·下一步短按空格 {self._next_key_tries}/2')
                        return {'page': page, 'keys': ('space',), 'seconds': FAST_TAP_SECONDS,
                                'label': '下一步 · 速清短按', 'cards': state.get('cards'),
                                'next_key': True}
                    return {'page': page}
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
        if page in ('beans', 'extras', 'brew', 'foam', 'result') and page != getattr(self, '_reported_page', None):
            self._reported_page = page
            if callable(getattr(task, 'info_set', None)):
                task.info_set('咖啡制作页面', f'{page} · 已计 {self.cups_completed} 杯')
        return state
