"""程序打：一帧一帧决定现在该做轴里的哪一下。只作判断，化解和闪避永远排在前面。"""
from dataclasses import dataclass
import re

from src.daily_flow.axis import KINDS, SWITCH_APART, Track, describe, official
from src.daily_flow.axis_advice import OTHER, USES

TAP = .1            # 经典模式连点左键的间隔
PRESS_GAP = .45     # 技能没反应时隔这么久再按
SWITCH_GAP = .25    # 切人没反应时隔这么久再按；切成的话，轮盘 0.15 秒内就会变
SWITCH_WAIT = 4.    # 一直切不过去，满这么久就跳过这个人。大招演出后还有收势，灰姑娘约 3 秒内切不了人
ABSENT = 20.        # 切不过去的人，这么久以内不再试（多半已倒下）
LANDED = .15        # 刚切上来时图标可能还是上一个人的，等这么久再看、再按
SETTLE = .3         # 按下后先停手这么久，别让普攻把它顶掉
JOINED = .15        # 后面一步是合轴：只停这么久就接着按
TRIES = 2           # 技能按过还亮着，最多按这么多次；放完仍亮、多按会出别的招的只按一次（USES 里的 once）
PAUSE = .25         # 化解和闪避时游戏变慢，也不来问该打什么；两次问之间最多算这么久，免得爆发里的技能还没好就跳过
CUTSCENE = 1.       # 隔这么久才来问：中间是大招演出或玩家在打，不算在这一步的时间里
LIT_WAIT = 12.      # 必须放的技能，最多边打边等这么久
REFILL_RETRY = 4.   # 连点补能后仍没满，再短蓄一次
REFILL_LIMIT = 7.   # 仍未满就转下一位，不冒充奇袭
SKIP_DARK = .25     # 选了「没亮就跳过」的，连续暗这么久就跳过
RECOVER = 1.        # 刚开打，或刚应付完化解、闪避、演出，两个图标可能都还灰着：先打这么久再决定跳过
STRAY = .6          # 在场的一直不是该在场的人，满这么久就重新切一次


@dataclass(frozen=True)
class Event:
    at: float
    key: str
    down: bool
    n: int


@dataclass
class Seen:
    """一帧战斗画面里轴要用到的东西。"""
    slot: int | None = None
    skill: bool = False
    skill_dark: bool = False
    ultimate: bool = False
    ultimate_dark: bool = False
    full: bool = False
    finish: bool | None = None


def wait_limit(note, default):
    """动作备注里的等亮或补能上限，不改变按住时长。"""
    for part in note.split('·'):
        match = re.fullmatch(r'超时([0-9]{1,2}(?:[.][0-9]{1,2})?)秒', part)
        if match and .1 <= float(match[1]) <= 12:
            return float(match[1])
    return default


def needs_energy(step):
    return step.kind == 'ambush' and '满能再切' in step.note.split('·')


class Play:
    """next() 返回 'attack' 普攻、'charge' 按住左键、'hold_skill' 按住技能、'idle' 松手，
    或要按一下的键：'1'～'4'、'e'、'q'、'f'、'shift'。"""

    def __init__(self, axis, track=None):
        self.axis, self.track = axis, track or Track(axis)
        self.absent = {}
        self.notes = []       # 没做成的步骤，供显示和日志
        self.last = self.slot = None
        self.here = 0.        # 现在在场的人已经上场多久
        self.ready_frame = None
        self.tapped = self.switched = -1e9  # 上一次点左键、成功切人时按键的时刻
        self.dark = {'skill': 0., 'ultimate': 0., 'finish': 0.}  # 各自连续暗了多久
        self.calm = 0.        # 上一次被打断后打了多久
        self.timing = None
        self.simple = False
        self.unsettled = None  # 防御松手后，从什么时候起人不对或看不清
        self.counted = any(s.taps for s in axis.steps)
        self.fresh()

    def fresh(self, spent=0.):
        """当前这步重新开始。玩家打过一阵、程序再接手时也调用，spent 是这一步已经打了多久。"""
        self.started = None
        self.spent = spent
        self.pressed = None   # 最近一次为这一步按键的时刻
        self.sent = False
        self.tries = 0
        step = self.track.step
        self.hits = sum(i*step.seconds < spent*step.taps for i in range(step.taps)) if step else 0
        self.down = False     # 普攻已经按下，松开才计数
        self.due = None
        self.unlit = False
        self.stray = 0.
        self.away = False     # 按完后画面消失过一阵
        self.cut = False      # 长按技能按到一半断线了

    @property
    def tapping(self):
        """计次普攻的这一下已经按下，还没松开。"""
        return bool(self.down and self.track.step and self.track.step.taps)

    def reconnected(self):
        """断线时键已松开。按到一半的长按不能接着算，重新看亮没亮、从头按满；其余步骤原样往下走。"""
        self.ready_frame = None
        self.calm, self.dark = 0., dict.fromkeys(self.dark, 0.)
        step = self.track.step
        if step and self.spent < step.seconds and (
                step.kind == 'charge' or step.kind == 'hold_skill' and self.pressed is not None):
            self.fresh()
            self.cut = step.kind == 'hold_skill'

    def _note(self, text):
        self.notes.append(text)
        del self.notes[:-20]

    def _go(self, to):
        self.track.go(to, self.hits+self.down)  # 到点时还没松开的那一下，算在按下的那一格
        self.fresh()

    def _look(self, seen, gap):
        away = gap >= CUTSCENE
        if away:
            gap, self.away = 0., self.pressed is not None
        if self.started is None:
            self.spent += min(gap, PAUSE)
        else:
            self.spent = self.last-self.started
        self.calm = 0. if away or gap > PAUSE else self.calm+gap
        changed = seen.slot is not None and seen.slot != self.slot
        for kind, dark in (('skill', seen.skill_dark), ('ultimate', seen.ultimate_dark),
                           ('finish', seen.finish is False)):
            self.dark[kind] = self.dark[kind]+gap if dark and not away and not changed else 0.
        self.here = 0. if changed else self.here+gap
        self.slot = seen.slot if changed else self.slot
        if self.track.step.switches or seen.slot in (None, self.axis.slot(self.track.n)):
            self.stray = 0.
        else:
            self.stray += gap
            if self.stray >= STRAY:
                self._go(self.axis.entry(self.track.n))

    def next(self, seen, now, lag=0.):
        """lag 是这张画面拍下来以后过了多久。"""
        gap = now - self.last if self.last is not None else 0.
        self.last = now
        if len(self.axis.team) == 1:
            seen.slot = 1
        if self.track.step:
            self._look(seen, gap)
            self._confirm_ready(seen, now, lag)
        for _ in range(len(self.axis.steps)+1):
            step = self.track.step
            if step is None:
                return 'attack'
            if self.due is None:
                self.due = self.started if self.started is not None else now-self.spent
            if step.switches and seen.slot == step.slot and self.sent and self.timing:
                self.timing.late(self.axis, self.track.n, now-self.due-LANDED, '切人确认晚')
            move = self._switch(step, seen, now, now-lag) if step.switches else self._act(step, seen, now)
            if move is not None:
                if (self.timing and not self.sent and move not in ('idle', 'attack')
                        and (move != 'charge' or self.started is None)):
                    self.timing.late(self.axis, self.track.n, now-self.due, '技能没亮' if self.unlit else '画面晚')
                return move
            # 点按后的停手时间从发键算。下一帧来晚了，多停的部分也算进紧接着的等待。
            elapsed = 0.
            after = self.axis.at(self.track.n+1)
            wait = after and after.kind == 'wait'
            if step.switches and self.here == 0. and wait:
                # 人在画面拍下时就上场了，多花的时间从紧接的等待里扣。普攻和长按还没按出去，不能扣，要按满。
                elapsed = lag
                if self.counted and self.sent:
                    # 必须先认到新人。等确认多花的时间，从紧接的等待里扣掉。
                    elapsed = now-self.due-LANDED
            if wait and self.sent and not self.away and step.kind in ('skill', 'ultimate', 'finish', 'dodge'):
                elapsed = max(0., now-self.pressed-(JOINED if self._hurry() else SETTLE))
            self._go(self.track.n+1)
            self.spent = elapsed
        return 'attack'

    def pause(self, now):
        """防御或断帧时停表，下一帧只补剩下的时间。"""
        if self.down:
            # 发送器已经松键，恢复后不重按这一下。
            self.hits += 1
            self.down = False
        if self.started is not None:
            self.spent = now-self.started
        if self.track.step and self.track.step.seconds:
            self.last = None
        if not self.sent:
            self.pressed, self.tries = None, 0
        self.started = self.due = None
        self.ready_frame = None
        self.calm = 0.

    def settled(self, seen, now):
        """防御后场上的人不对或看不清：先不出手，这段不算进这一步。满 STRAY 秒才往下走，人不对就从切人那一步重来。"""
        if self.unsettled is None:
            self.unsettled = now
        if now-self.unsettled+1e-7 < STRAY:
            return False
        if seen.slot is not None:
            self._go(self.axis.entry(self.track.n))
        return True

    def defended(self):
        self.unsettled = None
        to = self.track.restart(self.hits)
        if to is not None:
            self._go(to)
        elif self.track.step and self.track.step.taps:
            # 防御已隔开两次按键，恢复时直接点下一下。
            step = self.track.step
            self.spent = step.seconds*(self.hits/step.taps)

    def reached(self, event):
        """只按已经发出的动作推进进度。空键表示这一格到点了。"""
        if not event.key:
            self._go(event.n)
            self.started = event.at
        elif event.key == 'left':
            if event.down:
                self.tapped = event.at
                step = self.track.step
                # 经典模式的自动连点也逐下计数。简化模式按住时看不出打了几下。
                self.down = bool(step and (step.taps or step.kind == 'attack' and not self.simple))
            elif self.down:
                self.hits += 1
                self.down = False
        elif event.down:
            self.sent = True
            if self.pressed is None:
                self.pressed, self.tries = event.at, 1

    def plan(self, seen, now, simple, lag=0.):
        """每帧重排接下来半秒。换人后等新图，没亮的技能、圆盘和红圈都不预判。"""
        self.simple = simple
        move = self.next(seen, now, lag)
        n = self.track.n
        at, limit = now, now+.5
        events = []

        def add(when, key='', down=False):
            if when <= limit:
                events.append(Event(when, key, down, n))

        def tap(when, key, end=limit):
            if when >= limit:
                return
            add(when, key, True)
            add(min(when+.05, end), key)

        if self.track.step is None:  # 启动打完了：简化模式和自动战斗一样一直按住，每张新画面续一次
            t = now if simple else max(now, self.tapped+TAP)
            if simple:
                add(now, 'left', True)
                add(limit, 'left')
            while not simple and t < limit-1e-7:
                tap(t, 'left')
                t += TAP
            return events
        if self.axis.holding(n) and self.track.step.kind != 'release':
            add(now, 'left', True)
        while at < limit and (step := self.axis.at(n)):
            kind = step.kind
            current = n == self.track.n
            if step.switches:
                if seen.slot == step.slot:
                    n += 1
                    add(at)
                    continue
                if needs_energy(step):
                    # 不用上一格的画面预排奇袭，等实际到达后重新检查。
                    if not current or move != step.key:
                        if current and move == 'attack':
                            # 每帧复核圆盘，满能立即释放并切人。未满时短蓄一次再恢复连点。
                            phase = self.spent
                            if self._refill(step) and phase >= REFILL_RETRY:
                                phase -= REFILL_RETRY
                            if self._refill(step) and seen.slot is not None and phase < .85:
                                add(now, 'left', True)
                                add(min(limit, now+.85-phase), 'left')
                            else:
                                self._filler(events, now, simple)
                        break
                if self.absent.get(step.slot, 0) > at:
                    break
                if not current or move == step.key or self.pressed is None:
                    tap(max(at, self.switched+SWITCH_APART+.02), step.key)
                break
            if kind in ('hold', 'release'):
                add(at, 'left', kind == 'hold')
            elif kind in ('wait', 'charge', 'attack', 'hold_skill'):
                if kind == 'hold_skill' and not (move == kind if current else self._lit(seen, n)):
                    if current and move == 'attack':
                        self._filler(events, now, simple)
                    break
                start = at-self.spent if current else at
                if step.taps:
                    interval = step.seconds/step.taps
                    first = self.hits if current else 0
                    # 新帧抢在迟到的回调前重排时，从欠的那次按下或松开起整段顺延。
                    offset = first*interval
                    if current and self.tapping:
                        offset += min(.05, interval/2)
                        first += 1
                    start = max(start, at-offset)
                if current:
                    self.started = start
                end = start+step.seconds
                if step.taps:
                    for i in range(first, step.taps):
                        t = max(at, start+i*interval)
                        if t >= limit-1e-7:
                            break
                        tap(t, 'left', min(end, t+interval/2))
                elif kind == 'attack' and not simple:
                    t = max(at, self.tapped+TAP)
                    while t < min(end, limit)-1e-7:
                        tap(t, 'left', end)
                        t += TAP
                elif kind != 'wait':
                    key = 'e' if kind == 'hold_skill' else 'left'
                    add(at, key, True)
                    # 简化模式的连续普攻仍只续到下次看画面，最多按 0.1 秒。
                    add(min(at+TAP, end) if simple and key == 'left' else end, key)
                at = end
            else:
                if current:
                    if move == 'attack':
                        self._filler(events, now, simple)
                    elif move != 'idle':
                        tap(at, move)
                elif kind == 'dodge' or kind in ('skill', 'ultimate') and self._lit(seen, n):
                    tap(at, step.key)
                break
            n += 1
            add(at)
        return events

    def _confirm_ready(self, seen, now, lag):
        # 只缩短刚切入后的图标保护期。两张不同的新画面必须同时确认角色和亮键。
        previous = self.ready_frame
        self.ready_frame = None
        if not seen.slot or not 0 <= lag <= .06 or self.here >= LANDED:
            return
        taken = now-lag
        skill = seen.skill and not seen.skill_dark
        ultimate = seen.ultimate and not seen.ultimate_dark
        fast = None
        if previous and previous[0] == seen.slot and .005 <= taken-previous[1] <= .08:
            if self.here-lag >= .10 and self.calm >= .10 and 0 < now-self.switched < .6:
                fast = (skill and previous[2], ultimate and previous[3])
        self.ready_frame = (seen.slot, taken, skill, ultimate, fast)

    def _landed(self, seen, n):
        if self.here >= LANDED:
            return True
        if not self.ready_frame or not self.ready_frame[4] or seen.slot != self.axis.slot(n):
            return False
        skill, ultimate = self.ready_frame[4]
        kind = self.axis.at(n).kind
        return (kind == 'skill' and skill) or (kind == 'ultimate' and ultimate)

    def _lit(self, seen, n):
        step = self.axis.at(n)
        if not self._landed(seen, n) or seen.slot != self.axis.slot(n):
            return False
        if step.kind == 'ultimate':
            return seen.ultimate
        # 同一张图上的 E 亮起只能安排一次。
        return seen.skill and not any(self.axis.at(i).kind == 'hold_skill' for i in range(self.track.n, n))

    def _filler(self, events, now, simple):
        """等技能或圆盘时照旧每帧决定是否普攻。"""
        if simple or now-self.tapped >= TAP:
            events.append(Event(now, 'left', True, self.track.n))
            events.append(Event(now+(TAP if simple else .05), 'left', False, self.track.n))

    @staticmethod
    def _refill(step):
        return '短蓄补能' in step.note.split('·')

    def _switch(self, step, seen, now, taken):
        """返回 None 表示这一步做完了，下同。有没有切成按画面拍下的那一刻算，认画面慢了不能当成没切过去。"""
        if seen.slot == step.slot:
            self.absent.pop(step.slot, None)
            self.switched = self.switched if self.pressed is None else self.pressed
            return None
        if self.away:  # 按完正好进了大招演出：从演出结束重新算
            self.spent, self.away = 0., False
        if self.absent.get(step.slot, 0) > now or self.pressed is not None and self.spent >= SWITCH_WAIT:
            if self.pressed is not None:
                self.absent[step.slot] = now+ABSENT
                self._note(f'没能{describe(step, self.axis.team)}，先跳过')
            # 停在下一次切人的前一步，由 next 接着往后走
            to = next((i for i in self.track.ahead() if self.axis.at(i).switches), len(self.axis.steps))
            self._go(to-1)
            return None
        if self.pressed is not None:
            waited = taken-self.pressed
            if waited < SWITCH_GAP or seen.slot is None:
                return 'idle'
        elif now-self.switched < SWITCH_APART+.02:
            return 'idle'
        if needs_energy(step) and self.pressed is None:
            if not seen.full:
                if self.spent >= wait_limit(step.note, REFILL_LIMIT):
                    self._note(f'奇袭补能 {self.spent:.2f} 秒仍未满，跳过本次切人和该角色动作')
                    # 未切入时不能让上一位代打。仅有一个切人点的循环留到下圈重试。
                    dest = next((i for i in self.track.ahead() if self.axis.at(i).switches), None)
                    self._go((dest if dest is not None else len(self.axis.steps))-1)
                    return None
                return 'attack' if seen.slot is not None else 'idle'
            self.spent, self.started = 0., None
        self.pressed = now
        return step.key

    def _act(self, step, seen, now):
        info = KINDS[step.kind]
        if not info.lit:
            if step.kind in ('hold', 'release'):
                return step.kind
            if step.kind == 'dodge':
                if self.pressed is None:
                    self.pressed = now
                    return 'shift'
                return 'idle' if now-self.pressed+1e-7 < (JOINED if self._hurry() else SETTLE) else None
            if self.hits < step.taps:
                return 'attack'
            if self.spent >= step.seconds or step.kind == 'gauge' and seen.full:
                return None
            return {'wait': 'idle', 'charge': 'charge'}.get(step.kind, 'attack')
        kind = 'skill' if step.kind == 'hold_skill' else step.kind
        lit = getattr(seen, kind)
        once = kind == 'finish' or kind in USES.get(official(self.axis.team[self.axis.slot(self.track.n)-1]), OTHER).once
        if self.pressed is not None:
            waited = now-self.pressed
            if step.kind == 'hold_skill':
                return 'hold_skill' if self.spent < step.seconds else None
            if self.away or waited+1e-7 >= JOINED and self._hurry() or waited+1e-7 >= SETTLE and (once or not lit):
                return None
            if waited < PRESS_GAP:
                return 'idle' if waited < SETTLE else 'attack'
            if self.tries >= TRIES:
                return None
        elif not self._landed(seen, self.track.n):
            return 'idle'
        elif not lit:
            self.unlit = True
            if (step.optional or self.cut) and self.dark[kind] >= SKIP_DARK and self.calm >= RECOVER:
                if self.cut:
                    self._note(f'{describe(step)}断线时没按满，已经用掉了，先往下打')
                return None
            limit = wait_limit(step.note, LIT_WAIT) if step.kind == 'hold_skill' else LIT_WAIT
            if self.spent >= limit:
                if self.timing:
                    self.timing.late(self.axis, self.track.n, now-self.due, '技能没亮')
                self._note(f'{describe(step)}一直没亮，跳过')
                return None
            return 'attack'
        self.pressed, self.tries = now, self.tries+1
        if step.kind == 'hold_skill':
            self.spent = 0.
            return 'hold_skill'
        return info.key

    def _hurry(self):
        after = self.axis.at(self.track.n+1)
        return after and after.joined
