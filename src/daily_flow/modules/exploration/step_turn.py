"""观察时反向让出空间，松开观察再横移，让镜头跟随。只用于已核实的平地，会改变位置。"""
from collections.abc import Callable
from dataclasses import dataclass
from math import atan2, degrees, dist
from time import monotonic, sleep

from src.daily_flow.modules.exploration.geo import angle_diff, minimap_to_map


CLEAR_RADIUS_PX = 40.
TOLERANCE_DEG = 6.
MAX_TURNS = 18


@dataclass(frozen=True)
class BackgroundTurn:
    """必须由宿主显式提供，路线里的 heading 本身不能授权移动。

    clear(地图资源, 轨迹终点, 半径像素) 非阻塞复核整个圆盘同层可走、有余量且没有新障碍。
    inspect(frame) 只在右键观察中用，须用现场资源、楼层和未锁定的观察画面生成 StepView。
    """
    clear: Callable
    inspect: Callable


def _wait(seconds, guard):
    until = monotonic() + seconds
    while True:
        guard()
        left = until - monotonic()
        if left <= 0:
            return
        sleep(min(left, .025))


def _bearing(origin, goal):
    return degrees(atan2(goal[0] - origin[0], origin[1] - goal[1]))


def align(pair, center, heading, *, radius, directions, guard, current, locate, run, right):
    """在原有窗口租约和路段预算内调水平朝向。返回松键后的两帧，交由调用方再次检查终点。"""
    def settled(before, *, observing=False, key=None, seconds=0.):
        # 观察横移比常规跑动慢。先按最远位移留出松键余量，再逐帧核对，不能只看最后一帧。
        limit = 3. if not key else travel(seconds, observing)

        def check(fix):
            moved = dist(before.position, fix.position)
            if moved > limit or dist(center, fix.position) > CLEAR_RADIUS_PX:
                raise RuntimeError('校正镜头时位移异常或超出平地')
            change = (fix.camera_heading - before.camera_heading + 180) % 360 - 180
            if abs(change) > (32. if key and not observing else 4.):
                raise RuntimeError('校正镜头时朝向突变')
            if key and not observing and (change if key == 'd' else -change) < -4.:
                raise RuntimeError('镜头反向移动，停止校正')
            if key and moved >= 1.:
                expected = before.camera_heading + directions[key]
                if angle_diff(_bearing(before.position, fix.position), expected) > 55.:
                    raise RuntimeError('校正镜头时位移方向不符')

        return locate(check, observing=observing)[0]

    def travel(seconds, observing):
        return (7. if observing else 21.) * seconds + 3.

    def move(fix, key, seconds, observing):
        if dist(center, fix.position) + travel(seconds, observing) > CLEAR_RADIUS_PX:
            raise RuntimeError('横移和松键余量不足')
        run(fix, key, seconds)
        _wait(.31 if observing else .59, guard)
        return settled(fix, key=key, seconds=seconds, observing=observing)

    def drift(fix, goal):
        # 用原窗口的右键设备。获取设备后即固定释放对象，异常时不能改发到新窗口。
        device, code = right(fix)
        try:
            device.press(code)
            _wait(.75, guard)
            fix = settled(fix, observing=True)[-1]
            for _ in range(6):
                distance = dist(fix.position, goal)
                if distance <= radius:
                    break
                relative = _bearing(fix.position, goal) - fix.camera_heading
                key = min(directions, key=lambda k: angle_diff(relative, directions[k]))
                seconds = min(1. if key == 's' else 1.35, max(.12, (distance - .95) / 3.85))
                fix = move(fix, key, seconds, True)[-1]
                left = dist(fix.position, goal)
                if left > radius and distance - left < .5:
                    raise RuntimeError('观察移动受阻，停止校正镜头')
            if dist(fix.position, goal) > radius:
                raise RuntimeError('观察移动未到位，停止校正镜头')
        finally:
            device.release(code)
        _wait(.72, guard)
        return settled(fix)

    misses = 0
    rate = 10.
    for attempt in range(MAX_TURNS + 1):
        guard()
        fix = pair[-1]
        current(fix)
        delta = (heading - fix.camera_heading + 180) % 360 - 180
        if abs(delta) <= TOLERANCE_DEG or misses >= 2 or attempt == MAX_TURNS:
            if dist(fix.position, center) > radius:
                pair = drift(fix, center)
            if not all(angle_diff(f.camera_heading, heading) <= TOLERANCE_DEG for f in pair):
                raise RuntimeError('镜头没有稳定跟随，停止校正')
            return pair

        sign = 1 if delta > 0 else -1
        offset = min(6., abs(delta) * .55)
        goal = minimap_to_map(-sign * offset, 0, center, 1., fix.camera_heading)
        if dist(fix.position, goal) > radius:
            pair = drift(fix, goal)
            fix = pair[-1]
        delta = (heading - fix.camera_heading + 180) % 360 - 180
        if abs(delta) <= TOLERANCE_DEG:
            continue
        if delta * sign <= 0 or dist(fix.position, goal) > radius:
            raise RuntimeError('退出观察后位置或朝向改变')
        # 初次或上次未跟随时先试短步；只用实际转角调节下一次时长，不按时长认定成功。
        cap = .9 if not attempt or misses else 1.35
        seconds = min(cap, max(.4, (abs(delta) - 1.5) / rate))
        pair = move(fix, 'd' if sign > 0 else 'a', seconds, False)
        gain = abs(delta) - angle_diff(heading, pair[-1].camera_heading)
        if gain >= 2.:
            rate = min(20., max(8., angle_diff(fix.camera_heading, pair[-1].camera_heading) / seconds))
        misses = misses + 1 if gain < 2. else 0
