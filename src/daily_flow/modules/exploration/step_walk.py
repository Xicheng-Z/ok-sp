"""沿一段已核实的探索轨迹短步跟随（#190）。默认只向已绑定的后台驱动请求方向键。

每步走向哪里由公共导航 world_nav 给出（#878），这里负责取帧、定位、按键和全部停止检查。
地图像素、角度沿用 route 和 locate。半径、时长和反馈容差是合成测试初值。
每步先交还全部方向键再取帧。显式校正镜头时可在持观察键期间取帧。到达不表示已交互。
"""
from dataclasses import dataclass
from math import atan2, degrees, dist, isfinite
from time import monotonic, sleep, time

from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.key_runtime import check_key_runtime
from src.daily_flow.modules.exploration import step_turn
from src.daily_flow.modules.exploration.geo import angle_diff
from src.daily_flow.modules.exploration.route import (
    DEFAULT_MAX_STEP_PX, GROUND_FLOOR, MapResourceRef, Route, RouteStop, is_traversable,
)
from src.daily_flow.modules.world_nav import ARRIVED, BLOCKED, LOOK, Fix, Nav, Result

# 仅使用 LiveInput.run 支持的方向组合。背向斜线依照当前相对方向选后退或侧移。
DIRECTIONS = {'w': 0, 'wd': 45, 'd': 90, 's': 180, 'a': -90, 'wa': -45}
RADIUS = 2.
MAX_DRIFT = 3.
# 导航换到下一段前，离那段路不能超过 drift 的一半。取两倍半径，起点偏 RADIUS 以内都能出发。
# 只用于选方向，偏离超过 MAX_DRIFT 仍立即停下。
NAV_DRIFT = 2*RADIUS
LONG_STEP = 3.  # 导航给的步长至少这么多像素才按长步，靠近路边时只短按
MAX_STEP = 10.


@dataclass(frozen=True)
class StepView:
    """同一帧的现场证据。resource 和 floor 从现场独立核实，不能抄路线的期望值。"""
    crop: object                       # #188 所需的小地图灰度裁图
    resource: MapResourceRef | None = None
    floor: str | None = None
    clear: bool = False                # 大世界正常更新，无战斗、加载、弹层或非目标交互
    target: str | None = None          # 唯一已核实的终点交互提示。一旦出现便不能继续走


@dataclass(frozen=True)
class Arrival:
    segment_id: str
    position: tuple
    stamp: float
    steps: int
    stop: RouteStop | None             # 仅报告到达，#189 仍须独立取帧确认位置、目标和回执


def _checked_segment(route, segment_id):
    if not isinstance(route, Route) or not is_traversable(route):
        raise ValueError('路线不连续或不支持，未移动')
    segment = route.segments[route.segment_index(segment_id)]
    points = segment.points
    if any(a.epoch != b.epoch or dist(a.xy, b.xy) > DEFAULT_MAX_STEP_PX
           for a, b in zip(points, points[1:])):
        raise ValueError('轨迹段存在定位断点，不能跨越')
    # 不以最近坐标猜测楼层或停靠顺序，不越过需要停手的动作。
    stops = [s for s in route.stops if s.action != 'waypoint' and s.segment_id in (None, segment_id)]
    if len(stops) > 1:
        raise ValueError('请沿停靠点拆分轨迹段')
    stop = stops[0] if stops else None
    if stop and (stop.segment_id != segment_id or stop.point_index != len(points)-1
                 or dist(points[-1].xy, (stop.u, stop.v)) > RADIUS):
        raise ValueError('停靠点没有唯一绑定到段末')
    return points, stop


def _bearing(origin, dest):
    return degrees(atan2(dest[0]-origin[0], origin[1]-dest[1]))


def _deviation(a, b, here):
    # 到本段当前路标边的距离。不能切到交叉路口的另一条近路。
    x, y = b[0]-a[0], b[1]-a[1]
    if not (x or y):
        return dist(here, a)
    progress = ((here[0]-a[0])*x + (here[1]-a[1])*y) / (x*x + y*y)
    t = min(1., max(0., progress))
    return dist(here, (a[0]+t*x, a[1]+t*y))


def _foreground():
    import win32gui
    return win32gui.GetForegroundWindow()


def walk_segment(task, native, lease, route, segment_id, tracker, inspect, *,
                 ready, timeout=45., max_steps=80, foreground: bool = False,
                 turn: step_turn.BackgroundTurn | None = None) -> Arrival:
    """跟随显式选中的已核实路段。须在原任务持有的窗口租约内调用。

    inspect(frame) 对归一化新帧返回 StepView。tracker 为 #188 Tracker，须已完成镜头标定。
    ready() 须为非阻塞检查，仅在本段可通行、授权有效、无人接管、没有待核验操作时返回 True。
    foreground=True 仅供明确选择前台、禁止拉焦点的宿主驱动。模式全程固定，禁止降级。
    turn 只用于后台、标明目标方向的观察点。允许先在终点附近移动，再返回终点验收，默认关闭。
    每次持键前和持键中都复核。返回 Arrival 或停下抛出异常，不补发、不自动切换路线。
    """
    # 子会话没有宿主 WGC 和后台消息绑定。先拒绝，不能触碰该驱动的窗口或取帧接口。
    if getattr(native, 'is_child_session', False):
        raise RuntimeError('探索短步只支持宿主后台窗口，不支持子会话')
    if (type(foreground) is not bool or type(max_steps) is not int or not 1 <= max_steps <= 200
            or type(timeout) not in (int, float) or not 0 < timeout <= 120):
        raise ValueError('探索步数或时间上限无效')
    deadline = monotonic() + timeout
    points, stop = _checked_segment(route, segment_id)
    if tracker.matcher.spec.rotation_means != 'camera':
        raise ValueError('没有标定小地图与镜头朝向的关系')
    if turn is not None:
        if (foreground or not isinstance(turn, step_turn.BackgroundTurn) or not callable(turn.clear)
                or not callable(turn.inspect) or not stop or stop.action != 'observe' or stop.heading is None
                or native.size != (1920, 1080) or tracker.matcher.spec.scale != 1.368
                or tracker.matcher.spec.rotates is not True):
            raise ValueError('只允许在已标定的后台观察点校正镜头')
    # 定位时间用 time()，导航跟它走。真正的时限仍由 guard 按 monotonic() 检查。
    nav = Nav(points[-1].xy, route.resource, RADIUS, time()+timeout, route=[p.xy for p in points],
              drift=NAV_DRIFT, max_step=MAX_STEP)
    front = _foreground()
    gate = FrameGate()
    executor = task.executor
    capture, window, hwnd = native.capture, native.hwnd_window, native.target
    post = getattr(native, '_post', None)
    target_seen = False
    last_frame = None
    turning = False

    def bound():
        if foreground:
            return (native.is_background is False and getattr(native, '_no_steal_focus', False) is True
                    and post is None and native._post is None)
        return (native.is_background is True and post is not None
                and native._post is post and post.hwnd == hwnd)

    def guard():
        lease.assert_valid()
        check_key_runtime(task)
        if (getattr(native, 'is_child_session', False) or not bound() or task.executor is not executor
                or executor.method is not capture or native.capture is not capture
                or capture.hwnd_window is not window or native.hwnd_window is not window
                or native.target != hwnd or window.hwnd != hwnd
                or any(item[0] != hwnd for item in window.hwnds)):
            if foreground:
                raise RuntimeError('探索需要原前台窗口和输入绑定')
            raise RuntimeError('探索需要原后台窗口和输入绑定')
        if not front or (front == hwnd) != foreground or _foreground() != front or ready() is not True:
            raise RuntimeError('窗口焦点变化、接管或路段条件未核实，已停止探索')
        if turning and (target_seen or getattr(window, 'top_hwnd', None) not in (None, 0, hwnd)
                        or turn.clear(route.resource, points[-1].xy, turn.radius_px) is not True):
            raise RuntimeError('转向区域未核实或出现交互，停止校正镜头')
        native.check()
        if monotonic() >= deadline:
            raise RuntimeError('探索路段超时，已停止')

    def current(fix):
        if not tracker.is_current(fix, time()):
            raise RuntimeError('探索定位已失效')

    def locate(check_motion=None, *, observing=False):
        # 松开方向键后再开启新的时间窗。观察中只保留右键，不沿旧方向盲走。
        nonlocal target_seen, last_frame
        after = time()
        until = min(deadline, monotonic()+5.)
        previous = previous_target = None
        slow_anchor = None
        slow_frames = 0
        for _ in range(60):
            guard()
            left = until-monotonic()
            if left <= 0:
                break
            raw = executor.next_frame(time_out=min(.4, left))
            guard()
            frame = gate.accept(raw, executor, client_size=native.size)
            stamp = executor._last_frame_time
            if stamp <= after:
                raise RuntimeError('未取得停步后的新画面')
            # FrameGate 检查来源及时间。复制冻结缓冲区会得到新对象，仍不能据此继续移动。
            if last_frame is not None and hasattr(frame, '__array_interface__'):
                from numpy import array_equal
                if array_equal(frame, last_frame):
                    raise RuntimeError('探索画面冻结，停止移动')
            last_frame = frame
            view = turn.inspect(frame) if observing else inspect(frame)
            guard()
            if (not isinstance(view, StepView) or view.clear is not True
                    or view.resource != route.resource or view.floor != GROUND_FLOOR):
                raise RuntimeError('探索场景、区域或楼层未核实')
            if view.target is not None:
                if turn is not None:
                    raise RuntimeError('出现交互提示，停止校正镜头')
                if not stop or view.target != stop.stop_id:
                    raise RuntimeError('出现非目标交互，已停止探索')
                target_seen = True
            fix = tracker.observe(view.crop, stamp, floor=view.floor)
            guard()
            if monotonic() >= until:
                break
            if fix.reason in ('stale', 'invalid', 'floor', 'jump'):
                raise RuntimeError('探索定位画面异常或位置突变')
            if fix.confirmed is not True:
                previous = None
                continue
            current(fix)
            if (fix.reason != 'ok' or fix.stamp != stamp or not fix.position or len(fix.position) != 2
                    or not all(type(n) in (float, int) and isfinite(n)
                               for n in (*fix.position, fix.camera_heading))):
                raise RuntimeError('未确认当前位置或镜头方向')
            # 稳定双帧只决定何时结束等待，不能掩盖此前任一已确认的位置或朝向异常。
            if check_motion is not None:
                check_motion(fix)
            if slow_anchor is not None and (
                    fix.epoch != slow_anchor.epoch or dist(fix.position, slow_anchor.position) > 1.5
                    or angle_diff(fix.camera_heading, slow_anchor.camera_heading) > 8.):
                raise RuntimeError('等待新定位时位置或方向变化，已停止探索')
            if view.target is not None and dist(fix.position, points[-1].xy) > RADIUS:
                raise RuntimeError('目标提示与轨迹终点不符')
            if (previous is not None and previous.epoch == fix.epoch and previous_target == view.target
                    and dist(previous.position, fix.position) <= 1.5
                    and angle_diff(previous.camera_heading, fix.camera_heading) <= 8.):
                # 识别偶发慢帧时只在原地等。沿用同一时限，不延长定位寿命或重发按键。
                if (dist(fix.position, points[-1].xy) <= RADIUS or target_seen
                        or tracker.is_current(fix, time() + .10)):
                    return (previous, fix), view.target
                if slow_frames >= 3:
                    raise RuntimeError('定位剩余时间不足，未移动')
                slow_anchor = slow_anchor or fix
                slow_frames += 1
            previous, previous_target = fix, view.target
        raise RuntimeError('未能重新确认位置与方向，已停止探索')

    def follow():
        nonlocal turning
        pair, target = locate()
        fix = pair[-1]
        if any(dist(f.position, points[0].xy) > RADIUS for f in pair):
            raise RuntimeError('未在已确认的路段起点')
        steps = 0
        index = stalled = 0
        before = last_direction = pressed = None
        while True:
            # 起步和重新锁定后要两张画面对得上。locate 已取到稳定的一对，不再另等。前一张按拍下的时刻算新旧。
            for f in pair if before is None or fix.epoch != before.epoch else (fix,):
                step = nav.decide(time() if f is fix else f.stamp,
                                  Fix(f.stamp, f.position, f.camera_heading, route.resource, f.epoch), pressed=pressed)
                pressed = None
            if isinstance(step, Result) and step.status != ARRIVED:
                raise RuntimeError(f'{"路段受阻" if step.status == BLOCKED else "导航中止"}，已停止探索：{step.reason}')
            if step == LOOK and nav.index < len(points)-1:
                raise RuntimeError('导航未能确认位置，已停止探索')
            if isinstance(step, Result) or step == LOOK:
                break       # 是否真的到了，由下方双帧终点校验决定
            if nav.index != index:
                index, stalled, last_direction = nav.index, 0, None
            a, goal = points[index-1].xy, points[index].xy
            distance = dist(fix.position, goal)
            if target_seen:
                raise RuntimeError('已出现交互提示，不再移动')
            if steps >= max_steps:
                raise RuntimeError('已达探索步数上限')
            relative = step.heading - fix.camera_heading
            key = min(DIRECTIONS, key=lambda k: angle_diff(relative, DIRECTIONS[k]))
            direction = fix.camera_heading + DIRECTIONS[key]
            if last_direction is not None and angle_diff(last_direction, direction) >= 135:
                raise RuntimeError('同一路标出现往返，已停止探索')

            def check_step():
                guard()
                current(fix)

            check_step()
            duration = .12 if distance > 6. and step.distance >= LONG_STEP else .07
            # 预留短按全程和驱动检查时间。不能等到按下之后才发现这帧快过期了。
            now = time()
            if duration > .07 and not tracker.is_current(fix, now + duration + .02):
                duration = .07
            if not tracker.is_current(fix, now + duration + .02):
                raise RuntimeError('定位剩余时间不足，未移动')
            if deadline-monotonic() < duration:
                raise RuntimeError('探索剩余时间不足，未移动')
            # 原驱动 run -> hold_keys 按键前注册独立松键，异常时也先释放。
            # 持键期间只做非阻塞检查，不在 release_when 取帧或做识别。
            native.run(tuple(key), duration, check_step, lambda: False)
            steps += 1
            pressed = direction, duration
            before = fix

            def check_motion(observed):
                moved = dist(before.position, observed.position)
                if moved > MAX_STEP or _deviation(a, goal, observed.position) > MAX_DRIFT:
                    raise RuntimeError('探索位置跳变或偏离路段')
                if angle_diff(before.camera_heading, observed.camera_heading) > 20.:
                    raise RuntimeError('探索时镜头方向变化过大')
                if moved >= 1. and angle_diff(_bearing(before.position, observed.position), direction) > 55.:
                    raise RuntimeError('实际位移与按键方向不符')

            # 教堂北区实测松键后约 0.1 秒仍像原地，随后才显示大部分位移。
            # 先在松键状态下等惯性减弱，再开始取新帧。等待期间保持接管、失焦与 F10 检查。
            for _ in range(28):
                guard()
                sleep(.025)
            pair, target = locate(check_motion)
            fix = pair[-1]
            left = dist(fix.position, goal)
            stalled = stalled + 1 if distance-left < .5 else 0
            # 末步可能只前进零点几像素就进圈。先交给下方双帧终点校验，不补走一步。
            if stalled >= 2 and (index < len(points)-1 or left > RADIUS):
                raise RuntimeError('连续两步未接近路标，可能受阻')
            last_direction = direction
        guard()
        current(fix)

        def at_end():
            if any(dist(f.position, points[-1].xy) > RADIUS for f in pair):
                raise RuntimeError('终点位置未稳定')
            if stop and any(dist(f.position, (stop.u, stop.v)) > RADIUS for f in pair):
                raise RuntimeError('未到达所选停靠点')

        at_end()
        if turn is not None:
            turning = True

            def reserve(before, seconds):
                guard()
                current(before)
                if steps >= max_steps or deadline - monotonic() < seconds:
                    raise RuntimeError('校正镜头剩余步数或时间不足')

            def right(before):
                nonlocal steps
                reserve(before, .75)
                device, code = native._key_controller('right')
                if (code != 'right' or getattr(device, '_post', None) is not post
                        or getattr(device, '_is_mouse', False) is not True or getattr(native, 'point', None) is not None
                        or getattr(post, '_held_buttons', None)):
                    raise RuntimeError('需要空闲的原后台观察键设备')
                reserve(before, .75)
                steps += 1
                return device, code

            def run(before, key, seconds):
                nonlocal steps
                reserve(before, seconds)
                native.run(tuple(key), seconds, guard, lambda: False)
                steps += 1

            pair = step_turn.align(pair, points[-1].xy, stop.heading, radius=RADIUS, clear_radius=turn.radius_px,
                                   directions=DIRECTIONS, guard=guard, current=current, locate=locate,
                                   run=run, right=right)
            fix = pair[-1]
            guard()
            current(fix)
            at_end()
        # 只到达坐标时不把交互点交给开箱模块。唯一提示也要在最后两帧再次确认。
        reached = stop
        if stop and stop.action == 'chest_interact' and target != stop.stop_id:
            reached = None
        return Arrival(segment_id, fix.position, fix.stamp, steps, reached)

    try:
        return follow()
    except BaseException:
        tracker.lose()
        raise
