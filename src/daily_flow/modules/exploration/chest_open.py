"""单个宝箱的目标跟踪、一次操作和结果核验（#189）。未接入任何任务。

只处理已经识别好的结果，不含识别规则、模板、坐标或文字。凡是游戏事实（箱子状态、提示属于
哪个箱子、按哪个键、奖励属于谁）都由调用方给出，默认未知；未知时不操作，也不判成功。
"""
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
from math import dist

from src.daily_flow.actions import check_task_runtime
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.journal_parse import ID, LONG_DIGITS

WORLD = 'world'
UNKNOWN, NONE, SHOWN, RECEIVED = 'unknown', 'none', 'shown', 'received'  # 奖励证据
CONFIRM_FRAMES = 2  # 连续新帧数；发送前网关另取一张
CONFIRM_BUDGET, VERIFY_BUDGET, INTERVAL = 12, 40, .15  # 初值，待录像校准


class State(Enum):
    UNKNOWN = 'unknown'
    UNOPENED = 'unopened'
    OPENED = 'opened'
    RESTRICTED = 'restricted'


@dataclass(frozen=True)
class Chest:
    box: tuple  # (x, y, 宽, 高)
    state: State = State.UNKNOWN


@dataclass(frozen=True)
class Prompt:
    owner: int | None = None  # 同一帧 View.chests 的序号；不能用距离推断
    opens_chest: bool = False  # 内容已确认是开普通宝箱，不是通用交互
    key: str = ''
    free: bool = False  # 已确认不消耗任何东西


@dataclass(frozen=True)
class View:
    page: str = 'unknown'
    chests: tuple = ()
    prompt: Prompt | None = None
    reward: str = UNKNOWN  # NONE 表示确认此刻没有奖励反馈
    reward_owner: int | None = None


@dataclass(frozen=True)
class Outcome:
    target_id: str
    pressed: bool
    opened: bool = False  # 只在同一目标由未开变为已开时为真；为假不代表没有打开
    reward: str = UNKNOWN
    pending: bool = False
    reason: str = ''


def follow(old, new):
    """把上一帧的每个框对应到新一帧，返回新序号；有任何歧义返回 None。

    数量须相同，每个框在自身短边一半的范围内恰有一个新框，且一一对应。画面在两帧之间恰好
    平移整个间距、同时一出一进时，仅凭位置无法发现，所以跟踪期间不得转动镜头或移动。
    """
    if not old or len(old) != len(new):
        return None

    def centre(box):
        return box[0] + box[2] / 2, box[1] + box[3] / 2
    matched = []
    for box in old:
        near = [i for i, other in enumerate(new) if dist(centre(box), centre(other)) < min(box[2:]) / 2]
        if len(near) != 1:
            return None
        matched.append(near[0])
    return tuple(matched) if len(set(matched)) == len(matched) else None


class _Track:
    """跟住开始时选定的那一个。跟丢后不再找回，避免换成旁边的。"""

    def __init__(self, view, at):
        self.boxes = tuple(chest.box for chest in view.chests)
        inside = [i for i, (x, y, w, h) in enumerate(self.boxes) if x <= at[0] < x + w and y <= at[1] < y + h]
        self.index = inside[0] if len(inside) == 1 else None

    def move(self, view):
        boxes = tuple(chest.box for chest in view.chests)
        matched = None if self.index is None else follow(self.boxes, boxes)
        self.index = None if matched is None else matched[self.index]
        self.boxes = boxes
        return self.index is not None


def _verdict(view, index, key):
    """这一帧对目标的判断；证据不全时为 None。"""
    if view.page != WORLD:
        return None
    state, prompt = view.chests[index].state, view.prompt
    if state in (State.OPENED, State.RESTRICTED):
        return state
    if (state is State.UNOPENED and prompt is not None and prompt.owner == index and prompt.opens_chest
            and prompt.free and prompt.key == key and view.reward == NONE):
        return 'ready'
    return None


def open_once(task, gateway, lease, driver, recognise, *, target_id, at, key, check):
    """对 at 处的箱子最多操作一次。recognise(画面) 返回 View；check 在每次读取前后检查急停、失焦和接管。

    异常原样抛出：操作前没有记录，操作后保留记录。只有开箱和到账都确认才清除记录。
    """
    action_id = f'open-{target_id}'
    if not target_id or not ID.fullmatch(action_id) or LONG_DIGITS.search(action_id):
        raise ValueError('目标编号无法写入待核验记录')
    gateway.journal.assert_clear()
    gate = FrameGate()

    def look():
        lease.assert_valid()
        check_task_runtime(task)
        if gateway.expired():
            raise RuntimeError('超过总超时，停止开箱')
        check()
        view = recognise(gate.accept(task.next_frame(), task.executor))
        check()
        return view

    view = look()
    track = _Track(view, at)
    if track.index is None:
        return Outcome(target_id, False, reason='指定位置没有唯一的宝箱，未操作')
    last, count = None, 0
    for attempt in range(CONFIRM_BUDGET):
        if attempt:
            task.sleep(INTERVAL)
            view = look()
            if not track.move(view):
                return Outcome(target_id, False, reason='目标跟丢，未操作')
        verdict = _verdict(view, track.index, key)
        count = count + 1 if verdict == last else 1
        last = verdict
        if verdict is not None and count >= CONFIRM_FRAMES:
            break
    else:
        return Outcome(target_id, False, reason='目标、提示或按键未连续确认，未操作')
    if last != 'ready':
        return Outcome(target_id, False, reason='目标已开，未操作' if last is State.OPENED else '目标受限，未操作')

    def fresh():
        seen = look()
        return seen, (seen.chests[track.index].box,) if track.move(seen) else ()

    plan = ActionPlan('exploration', action_id, WORLD, key, '同一宝箱由未开变为已开，奖励到账', mutating=True)
    token = gateway.dispatch(plan, lease, driver=driver, observe_fresh=fresh,
                             target_ok=lambda seen, boxes: bool(boxes)
                             and _verdict(seen, track.index, key) == 'ready').token

    opened, reward, hits = False, UNKNOWN, {}
    try:
        for _ in range(VERIFY_BUDGET):
            task.sleep(INTERVAL)
            view = look()
            if not track.move(view):
                break
            state = view.chests[track.index].state if view.page == WORLD else State.UNKNOWN
            if state is State.UNOPENED and opened:
                opened = False  # 读数前后矛盾，不采信
                break
            gained = view.reward if view.page == WORLD and view.reward_owner == track.index else UNKNOWN
            hits = {fact: hits.get(fact, 0) + 1 for fact in (state, gained)}
            opened = opened or hits.get(State.OPENED, 0) >= CONFIRM_FRAMES
            for level in (SHOWN, RECEIVED):
                if hits.get(level, 0) >= CONFIRM_FRAMES and reward != RECEIVED:
                    reward = level
            if opened and reward == RECEIVED:
                gateway.journal.confirm(token, '同一目标连续新帧由未开变为已开，且奖励到账')
                return Outcome(target_id, True, True, reward, reason='已开，奖励已到账')
    except Exception as error:
        with suppress(Exception):  # 记录仍在，不覆盖原异常
            gateway.journal.mark_uncertain(token, f'核验中断：{type(error).__name__}')
        raise
    reason = '已开，奖励未确认到账' if opened else '奖励已到账，开箱状态未确认' if reward == RECEIVED else '开箱结果不明'
    gateway.journal.mark_uncertain(token, reason)
    return Outcome(target_id, True, opened, reward, True, f'{reason}，保留待核验记录，不重试')
