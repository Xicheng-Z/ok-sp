"""采集路线跟随。坐标以录制起点为原点，单位米，右、前为正，朝向顺时针。

按当前镜头换算方向键，不依赖玩家镜头灵敏度。只沿录制顺序走，遇到障碍停下，
不搜索下一段捷径。实际持键、异常释放交给前台驱动的 run / hold_keys。
"""
from math import atan2, degrees, dist, isfinite
from time import monotonic, sleep

from src.daily_flow.key_runtime import check_key_runtime
from src.daily_flow.player_input import PlayerInput
from src.daily_flow.reconnect import recoveries
from src.daily_flow.walk_intent import wrap
from src.resolution import supported_size

# 与 camera_turn.RUN_LIMITS 的方向组合一致。背向斜线由横移和后退交替走。
DIRECTIONS = {'w': 0, 'wd': 45, 'd': 90, 's': 180, 'a': -90, 'wa': -45}
RADIUS = .85
LOOK_AHEAD = 2.8
SLOW_SECONDS = .55      # 按着键时一次取位最多等多久。驱动超过 .6 秒会报错，这里先一步松键
BLIND_METRES = 8.       # 慢帧里键还按着，人会多走一段。按最快每秒 7 米算，这么远以内不当成跳变
MAX_TRIPS = 3           # 松键重看后，一起步又出错，连着这么多次就不再试


class TooSlow(RuntimeError):
    """松键重看后，取位仍然过慢。"""


class Doubt:
    """走路时单次取位跳变或过慢，先松键原地重看，不马上停。重看多久由调用方计时，到时抛出 error。"""

    def __init__(self, slack, reach):
        self.slack, self.reach = slack, reach   # 正常情况下，离上次可信位置最多几米
        self.error = self.room = None
        self.trips = 0

    def sift(self, pose, previous, since, took, held, strict=True):
        """这次取位可用就原样返回，不可用返回 None，按着键时要马上松开。

        since 是离上次可信取位几秒，took 是这次取位花了几秒。strict 为假时，慢帧只要位移合理就照用。"""
        waiting = isinstance(self.error, TooSlow)
        # 跳变后按出错那一刻的范围核对，不随重看的时间放宽。
        room = self.room or min(BLIND_METRES if waiting else self.reach, self.slack+10*since)
        far = pose is not None and previous is not None and dist(pose[:2], previous) > room
        if took > SLOW_SECONDS and (waiting or held and (strict or far)):
            self.error = TooSlow('移动动作取位过慢，已停止')
        elif far:
            self.error, self.room = RuntimeError('采集定位跳变，已停下'), room
        else:
            return pose
        if held:
            self.trips += 1
            if self.trips >= MAX_TRIPS:
                raise self.error
        return None

    def settle(self, held):
        """位置重新可信。按着键也认得出，才算真的恢复。"""
        self.error = self.room = None
        if held:
            self.trips = 0


def _gap(a, b, point):
    """点到线段的距离。避免采样间隔刚好越过目标时反复折返。"""
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = dx*dx+dy*dy
    if not length:
        return dist(point, a)
    t = ((point[0]-a[0])*dx+(point[1]-a[1])*dy)/length
    t = max(0., min(1., t))
    return dist(point, (a[0]+t*dx, a[1]+t*dy))


def _aim(points, index, here):
    """仅在中间各点都贴近直线时往前看几步。折返和交叉都保留。"""
    goal = points[index]
    for i in range(index+1, min(index+6, len(points))):
        candidate = points[i]
        if not dist(here, goal) < dist(here, candidate) <= LOOK_AHEAD:
            break
        if any(_gap(here, candidate, p) > .4 for p in points[index:i]):
            break
        goal = candidate
    return goal


def _direction(bearing, held):
    def error(key):
        return abs(wrap(bearing-DIRECTIONS[key]))
    nearest = min(DIRECTIONS, key=error)
    # 靠近两个方向的分界线，少量抖动不换键。
    if held and error(held) <= error(nearest)+10:
        return held
    return nearest


def walk(task, points, sample, note, native, lease, actions=None):
    """回放一条徒步轨迹。sample 每次读新帧，非大世界或定位不确定返回 None。"""
    if getattr(native, 'is_child_session', False) or getattr(native, 'is_background', False):
        raise RuntimeError('采集回放只支持前台游戏窗口')
    if (len(points) < 2 or any(len(p) != 2 or not all(map(isfinite, p)) for p in points)
            or dist(points[0], (0, 0)) > 3 or any(dist(a, b) > 6 for a, b in zip(points, points[1:]))):
        raise RuntimeError('采集路线坐标无效或有断点，请重新录制')

    index = 0
    previous = lost = seen = None
    epoch = recoveries()
    doubt = Doubt(1.4, 4.)
    started = last_hit = last_sample = monotonic()
    deadline = started + min(3600, 30 + 3*len(points))

    def guard():
        lease.assert_valid()
        check_key_runtime(task)
        native.check()  # 前台驱动同时核对 F10、进程、窗口焦点和截图绑定
        window = task.executor.method.hwnd_window
        if (window is not native.hwnd_window or window.hwnd != native.target
                or not supported_size(native.size)):
            raise RuntimeError('采集回放时游戏窗口或尺寸已变化')
        if person.acting():
            raise RuntimeError('检测到手动操作，已停止采集回放')
        if monotonic() >= deadline:
            raise RuntimeError('采集回放超时，已停下')

    extra = ()
    terminal_idle_until = None

    def read(held=None, strict=False):
        nonlocal extra, terminal_idle_until
        nonlocal index, previous, lost, last_hit, last_sample, seen, epoch
        guard()
        before = monotonic()
        pose = sample()
        guard()
        now = monotonic()
        if pose is not None and (len(pose) != 3 or not all(map(isfinite, pose))):
            raise RuntimeError('采集定位坐标无效')
        pose = doubt.sift(pose, previous, now-last_sample, now-before, held is not None, strict)
        if epoch != recoveries():
            epoch, seen, pose = recoveries(), None, None    # 断线前后的位置不能算连着两张
        elif pose is None:
            seen = None
        elif lost is not None and (seen is None or dist(seen, pose[:2]) > RADIUS):
            # 没认出、跳变或过慢都一样，松键后连着两张对得上才接着走。
            seen, pose = pose[:2], None
        if pose is None:
            extra = ()
            if actions:
                actions.until.pop('jump', None)     # 空格已经按出去了，恢复后不补按
            if lost is None:
                lost = now
            if now-lost >= 2:
                raise doubt.error or RuntimeError(f'第 {index+1} 点附近小地图定位丢失，已停下')
            return None
        seen = None
        doubt.settle(held is not None)
        here = pose[:2]
        if previous is None:
            if dist(here, (0, 0)) > 3:
                raise RuntimeError('不在录制起点附近，请重新传送')
            previous = here
        last_sample = now
        if lost is not None:
            previous, lost = here, None  # 不推断失去定位时经过了哪些点
        while index < len(points) and _gap(previous, here, points[index]) <= RADIUS:
            last_hit = now
            index += 1
        previous = here
        if index == len(points):
            if not actions or not (actions.queue or actions.down):
                return None
            if dist(points[-1], here) > 1.2 or (terminal_idle_until is not None and now >= terminal_idle_until):
                raise RuntimeError('终点仍有未触发的录制动作，请核对路线')
            # 到站即松方向键；位置核对通过才原地执行剩余的录制动作。
            extra = actions.update(index-1, here, now)
            if not extra and actions.queue:
                if terminal_idle_until is None:
                    terminal_idle_until = now + .5
            else:
                terminal_idle_until = None
            return '' if extra else None
        if now-last_hit >= 6 or dist(here, points[index]) > 8:
            raise RuntimeError(f'第 {index+1} 点附近受阻或偏离路线，已停下')
        if actions:
            extra = actions.update(index,here,now)
        x, y = _aim(points, index, here)
        bearing = degrees(atan2(x-here[0], y-here[1])) - pose[2]
        return _direction(bearing, held)

    with PlayerInput() as person:
        reported = -1
        while index < len(points) or (actions and (actions.queue or actions.down)):
            if terminal_idle_until is not None and lost is None:
                # No native key is held here; separate consecutive presses on fresh frames.
                sleep(.06)
            direction = read()
            if lost is not None:
                sleep(.06)
                continue
            if index != reported:
                note(f'采集路线已走过 {index}/{len(points)} 个点')
                reported = index
            if direction is None:
                if terminal_idle_until is not None:
                    continue
                break
            if direction or extra:
                guard()
                if actions and (extra or actions.queue):
                    started_step = monotonic()
                    def next_keys(current):
                        step = read(current, strict=True)
                        if step is None or (not extra and monotonic()-started_step >= 1.):
                            return None
                        return step,extra
                    native.run_route_action(direction,extra,guard,next_keys)
                else:
                    native.run(tuple(direction), 1., guard, lambda: read(direction) != direction)
        if actions and actions.queue:
            raise RuntimeError('终点仍有未触发的录制动作，请核对路线')
        if reported != index:
            note(f'采集路线已走过 {index}/{len(points)} 个点')
