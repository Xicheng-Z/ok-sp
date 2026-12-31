"""编轴时的几种改法。普攻只分普通和蓄力；「按着换人」自动配好按住和松开。文件格式不变，旧的轴照样能改。"""
from dataclasses import replace

from src.daily_flow import axis_moves as moves
from src.daily_flow.axis import KINDS, make, official

# 同一个键有几种打法，摆在一起选
WAYS = {'lmb': (('attack', '普通'), ('charge', '蓄力')),
        'e': (('skill', '点一下'), ('hold_skill', '长按')),
        'slot': (('switch', '普通换人'), ('ambush', '奇袭技'))}
CARRY = 'hold', 'release'      # 按着换人时的前一半和后一半
TAP = .4                       # 刚改成按次数打时，按多少秒点一下来估


def ways(step):
    if step.kind == 'gauge':  # 旧轴保留原打法和时间上限
        return ()
    return WAYS.get(KINDS[step.kind].key, ())


def display(step):
    """录制的普攻按时间显示，原来的点击次数仍留在轴里。"""
    return replace(step, taps=0) if step.kind == 'attack' and step.seconds and step.taps else step


def way(step):
    """这一步算哪种打法。按住和松开都算蓄力。"""
    return 'charge' if step.kind in CARRY else step.kind


def pair(steps, i):
    """第 i 步属于「按着换人」时，返回 (按住在哪, 松开在哪)；没配成对返回 None。"""
    step = 1 if steps[i].kind == 'hold' else -1
    if steps[i].kind not in CARRY:
        return None
    other, j = CARRY[steps[i].kind == 'hold'], i + step
    while 0 <= j < len(steps):
        if steps[j].kind == other:
            return min(i, j), max(i, j)
        if not steps[j].switches and steps[j].kind != 'wait':
            return None
        j += step
    return None


def can_carry(steps, i):
    """蓄力后面紧接着换人，才能按着换。"""
    return steps[i].kind in CARRY or steps[i].kind == 'charge' and i + 1 < len(steps) and steps[i + 1].switches


def carry(steps, i, on):
    """打开或关掉「按着换人」。返回新的步骤和停在第几步。"""
    steps, step = list(steps), steps[i]
    if on:
        if step.kind != 'charge' or not can_carry(steps, i):
            return steps, i
        end = i + 1
        while end < len(steps) and steps[end].switches:
            end += 1
        held = replace(make('hold'), joined=step.joined, note=step.note)
        return steps[:i] + [held] + steps[i + 1:end] + [replace(make('wait'), seconds=step.seconds), make('release')] + steps[end:], i
    found = pair(steps, i)
    if found is None:
        if step.kind in CARRY:
            steps[i] = replace(make('charge'), joined=step.joined, note=step.note)
        return steps, i
    first, end = found
    inner, held = steps[first + 1:end], steps[first]
    time = inner.pop().seconds if inner and inner[-1].kind == 'wait' else 0
    charge = replace(make('charge'), joined=held.joined, note=held.note)
    if time:
        charge = replace(charge, seconds=min(time, KINDS['charge'].longest))
    return steps[:first] + [charge] + inner + steps[end + 1:], first


def seconds(steps, i):
    """按多久。按着换人时，是换完以后再按多久。"""
    found = pair(steps, i)
    if found is None:
        return steps[i].seconds
    last = steps[found[1] - 1]
    return last.seconds if last.kind == 'wait' else 0.


def retime(steps, i, value):
    steps, found = list(steps), pair(steps, i)
    if found is None:
        steps[i] = replace(steps[i], seconds=value, taps=0)
        return steps, i
    end = found[1]
    has = steps[end - 1].kind == 'wait'
    steps[end - has:end] = [replace(steps[end - 1] if has else make('wait'), seconds=value)] if value else []
    return steps, i if i != end else end + (1 if value else 0) - has


def turn(steps, i, kind):
    """换一种打法，合轴、备注和「没亮就跳过」留着。"""
    if way(steps[i]) == kind:
        return list(steps), i
    if steps[i].kind in CARRY:
        steps, i = carry(steps, i, False)
    steps, old = list(steps), steps[i]
    steps[i] = replace(make(kind, old.slot), joined=old.joined, note=old.note, optional=old.optional and KINDS[kind].lit)
    return steps, i


def by_count(step, on, who=None):
    """改成按次数打，或者改回照时间一直点。"""
    lengths = moves.NORMAL.get(official(who or ''), moves.DEFAULT)
    if not on:
        seconds = step.seconds or sum(lengths[i % len(lengths)] for i in range(step.taps))
        return replace(step, taps=0, counts=step.counts if who is not None else 0, seconds=min(90., round(seconds, 2)))
    if who is not None:
        if step.staged:
            return step
        n, elapsed = 0, 0.
        while elapsed+lengths[n % len(lengths)] <= step.seconds+1e-7:
            elapsed += lengths[n % len(lengths)]
            n += 1
        return replace(step, taps=max(1, n), seconds=0)
    return replace(step, taps=step.taps or max(1, round(step.seconds / TAP)))


def drop(steps, i):
    """删掉一步。按着换人的两半一起删，中间换的人留着。"""
    steps, found = list(steps), pair(steps, i)
    if found is None:
        del steps[i]
        return steps, min(i, len(steps) - 1)
    first, end = found
    inner = steps[first + 1:end]
    if inner and inner[-1].kind == 'wait':
        inner.pop()
    steps[first:end + 1] = inner
    return steps, min(first, len(steps) - 1)
