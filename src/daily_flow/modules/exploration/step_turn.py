"""观察时反向让出空间，松开观察再横移，让镜头跟随。只用于已核实的平地，会改变位置。"""
from collections.abc import Callable
from dataclasses import dataclass
from math import atan2, degrees, dist, floor
from time import monotonic, sleep

from src.daily_flow.modules.exploration.geo import angle_diff, minimap_to_map


CLEAR_RADIUS_PX = 40.
MIN_RADIUS_PX = 14.  # 站点误差 2、松键余量 3、最短横移 0.4 × 21 像素
COAST_PX = 3.
STRAFE_PX_S = 21.
OBSERVE_PX_S = 7.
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
    radius_px: float = CLEAR_RADIUS_PX

    def __post_init__(self):
        if type(self.radius_px) not in (float, int) or not MIN_RADIUS_PX <= self.radius_px <= CLEAR_RADIUS_PX:
            raise ValueError('校正镜头的平地半径应在 14 至 40 个地图像素之间')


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


def align(pair, center, heading, *, radius, clear_radius, directions, guard, current, locate, run, right):
    """在原有窗口租约和路段预算内调水平朝向。返回松键后的两帧，交由调用方再次检查终点。"""
    def settled(before, *, observing=False, key=None, seconds=0.):
        # 观察横移比常规跑动慢。先按最远位移留出松键余量，再逐帧核对，不能只看最后一帧。
        limit = COAST_PX if not key else travel(seconds, observing)

        def check(fix):
            moved = dist(before.position, fix.position)
            if moved > limit or dist(center, fix.position) > clear_radius:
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
        return (OBSERVE_PX_S if observing else STRAFE_PX_S) * seconds + COAST_PX

    def move(fix, key, seconds, observing):
        # 用上一次确认的停步位置计算最坏余量，不假设角色必然朝圆心走或镜头会跟随。
        distance = dist(center, fix.position)
        speed = OBSERVE_PX_S if observing else STRAFE_PX_S
        available = floor(1000 * (clear_radius - distance - COAST_PX) / speed) / 1000
        seconds = min(seconds, available)
        if seconds < (.12 if observing else .4) or distance + travel(seconds, observing) > clear_radius:
            raise RuntimeError('横移和松键余量不足')
        run(fix, key, seconds)
        # 在实机上松键 0.59 秒后小地图仍会滑动，尤其是镜头刚开始跟随的短横移。
        _wait(.52 if observing else .90, guard)
        return settled(fix, key=key, seconds=seconds, observing=observing), seconds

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
                observed, _ = move(fix, key, seconds, True)
                fix = observed[-1]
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
        # 先为本轮横移留出空间。小场地从中心试转，仍须先验证能进入和退出观察。
        cap = .9 if not attempt or misses else 1.35
        offset = min(6., abs(delta) * .55, max(0., clear_radius - travel(cap, False) - radius))
        if offset <= radius:
            offset = 0.
        goal = minimap_to_map(-sign * offset, 0, center, 1., fix.camera_heading)
        if dist(fix.position, goal) > radius or (attempt == 0 and not offset):
            pair = drift(fix, goal)
            fix = pair[-1]
        delta = (heading - fix.camera_heading + 180) % 360 - 180
        if abs(delta) <= TOLERANCE_DEG:
            continue
        if delta * sign <= 0 or dist(fix.position, goal) > radius:
            raise RuntimeError('退出观察后位置或朝向改变')
        # 初次或上次未跟随时先试短步；只用实际转角调节下一次时长，不按时长认定成功。
        seconds = min(cap, max(.4, (abs(delta) - 1.5) / rate))
        pair, seconds = move(fix, 'd' if sign > 0 else 'a', seconds, False)
        gain = abs(delta) - angle_diff(heading, pair[-1].camera_heading)
        # 小场地短横移的镜头跟随启动较晚，单步实测可能只有 2°。仍要求两帧都有效。
        progress = min(2., max(1., seconds * 2.5))
        if gain >= progress:
            rate = min(20., max(8., angle_diff(fix.camera_heading, pair[-1].camera_heading) / seconds))
        misses = misses + 1 if gain < progress else 0
