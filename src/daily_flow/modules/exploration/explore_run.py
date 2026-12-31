"""#871 单区普通箱串联。仅从当前起点正向走已复核的短线，不跨区、不猜楼层。"""
from contextlib import contextmanager
from inspect import signature
from math import dist
from time import monotonic, time

from src.daily_flow.actions import ActionGateway, acquire_window_lease, task_input
from src.daily_flow.checkpoint_identity import account_mark
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.journal import ActionJournal
from src.daily_flow.key_runtime import check_key_runtime
from src.daily_flow.ocr import uid
from src.daily_flow.player_input import PlayerInput, f10_down, player_idle

from .chest_open import open_once
from .chest_progress import ChestProgress, ProgressError, ReviewNeeded, Status
from .chest_route import next_chest
from .chest_station import StationEyes
from .explore_options import ALL
from .explore_routes import ExploreRoutes, load_routes
from .route import GROUND_FLOOR, MapResourceRef
from .step_scene import read_scene
from .step_walk import RADIUS, StepView, walk_segment

_LABELS = {
    Status.CONFIRMED: '已确认开箱（含历史）',
    Status.PENDING: '待核验',
    Status.ALREADY_OPEN: '原已开',
    Status.BLOCKED: '不可达',
    Status.MISSED: '未到达',
    Status.SKIPPED: '跳过',
    Status.UNSUPPORTED: '未支持',
    Status.UNTRIED: '未尝试',
}


def _foreground() -> int:
    import win32gui
    return win32gui.GetForegroundWindow()


def _profile(journal, frame, task, *, create=False) -> str:
    # 账号标记只在本机使用。转为纯字母，避免摘要中的数字串误触隐私保护。
    if create and not journal.path.with_name('gift.salt').exists() and any(
        journal.path.parent.glob('chest-progress-*.json')
    ):
        raise ProgressError('已有巡宝记录但本机账号校验资料缺失，请核对原存档')
    mark = account_mark(journal, uid(frame, task), create=create)
    if not mark:
        raise ProgressError('未能确认当前账号，未沿用进度')
    return mark.translate(str.maketrans('0123456789', 'ghijklmnop'))


@contextmanager
def _input(task, background: bool):
    if background:
        with task_input(task) as native:
            yield native
        return
    # 现有 task_input() 会用默认的焦点策略。显式前台沿用同一驱动的禁止拉焦点入口。
    native = task.executor.interaction.foreground_input(no_steal_focus=True)
    try:
        yield native
    finally:
        native.on_destroy()


class _Interact:
    """只接受网关已写入记录的一次普通箱 F，走原生短按和松键路径。"""

    def __init__(self, native, guard):
        self.native = native
        self.size = native.size
        self.guard = guard
        self.pending = False

    def send(self, action, boxes):
        if self.pending or action != 'f' or len(boxes) != 1:
            raise ProgressError('开箱按键、目标数量或操作次数不符')
        self.guard()
        self.pending = True
        self.native.activity_keys(('f',), .06, self.guard)
        self.guard()


class _Patrol:
    def __init__(self, task, data, gateway, native, lease, player, region):
        self.task, self.data, self.gateway = task, data, gateway
        self.native, self.lease, self.player = native, lease, player
        self.executor = task.executor
        self.capture = self.executor.method
        self.interaction = self.executor.interaction
        self.background = native.is_background
        self.post = native._post
        self.hwnd = native.target
        self.window = native.hwnd_window
        self.front = _foreground()
        self.gate = FrameGate()
        self.profile = None
        self.resource = None
        self.region = region
        self.leg = None
        self.at_station = False
        self.reasons = {}
        self.rewards = {}
        self.progress = None
        self.driver = None

    def guard(self):
        self.lease.assert_valid()
        check_key_runtime(self.task)
        if (self.gateway.expired() or self.player.acting() or f10_down()
                or getattr(self.player, 'any_input', False)):
            raise ProgressError('超时、F10 或手动接管，已停止巡宝')
        if (not self.front or (self.front == self.hwnd) == self.background or _foreground() != self.front
                or self.native.is_background is not self.background or self.native._post is not self.post
                or (self.background and (self.post is None or self.post.hwnd != self.hwnd))
                or (not self.background and self.post is not None)
                or self.executor is not self.task.executor or self.executor.method is not self.capture
                or self.native.capture is not self.capture or self.native.target != self.hwnd
                or self.capture.hwnd_window is not self.window or self.native.hwnd_window is not self.window
                or self.window.hwnd != self.hwnd or any(item[0] != self.hwnd for item in self.window.hwnds)
                or self.native.size != (1920, 1080)
                or self.executor.interaction is not self.interaction
                or self.interaction.post_enabled() is not self.background):
            raise ProgressError('窗口、焦点、输入方式或分辨率变化，已停止巡宝')
        self.native.check()

    def ready(self) -> bool:
        # 持键期间不读文件、不等待图像。
        self.guard()
        return True

    def note(self, step):
        target = self.leg.stop.stop_id if self.leg else '选站'
        self.task.info_set('探索进度', f'{self.region} · {target} · {step}')

    def scene(self, frame, *, check_profile=False) -> StepView:
        resource = self.data.observe_ground(frame)
        if not isinstance(resource, MapResourceRef) or resource.floor != GROUND_FLOOR:
            raise ProgressError('未确认地面层或地图资源，停止探索')
        if self.resource is not None and resource != self.resource:
            raise ProgressError('区域、楼层或地图版本改变')
        target = self.leg.stop.stop_id if self.leg else None
        with self.data.tracker.matcher.prepare(frame):
            scene = read_scene(frame, self.task, stop_id=target, key='f', resource=resource, floor=resource.floor)
            if not scene.clear:
                raise ProgressError(scene.reason or '未确认大世界现场')
            if check_profile:
                mark = _profile(self.gateway.journal, frame, self.task, create=self.profile is None)
                if self.profile is not None and mark != self.profile:
                    raise ProgressError('当前账号变化，停止使用原进度')
                self.profile = mark
        if target and not scene.target:
            # #844 无提示要隔开至少 0.1 秒再读；只在松键的 inspect 中等待。
            remaining = .11 - (time() - self.executor._last_frame_time)
            if 0 < remaining <= .11:
                self.task.sleep(remaining)
        return scene.to(StepView)

    def locate(self) -> MapResourceRef:
        """重新取帧，不复用走位前的位置。到站后还须保持同一提示和账号。"""
        self.note('到站复核位置和账号' if self.at_station else '复核位置和账号')
        tracker = self.data.tracker
        after = time()
        previous = None
        for _ in range(10):
            self.guard()
            frame = self.gate.accept(self.task.next_frame(), self.executor, client_size=self.native.size)
            stamp = self.executor._last_frame_time
            if stamp <= after:
                raise ProgressError('未取得本次定位的新帧')
            view = self.scene(frame, check_profile=True)
            if self.at_station:
                if view.target != self.leg.stop.stop_id:
                    raise ProgressError('到达后未确认同一开箱提示')
            elif view.target is not None:
                raise ProgressError('尚未出发就有交互提示，停止走位')
            fix = tracker.observe(view.crop, stamp, floor=view.floor)
            self.guard()
            if fix.reason in ('jump', 'stale', 'invalid', 'floor'):
                raise ProgressError('定位冲突或捕获失效，停止巡宝')
            if not fix.confirmed:
                previous = None
                continue
            if not tracker.is_current(fix, time()) or fix.reason != 'ok' or fix.stamp != stamp:
                raise ProgressError('位置已过期，停止巡宝')
            if self.leg:
                point = self.leg.points[-1 if self.at_station else 0]
                if dist(fix.position, point) > RADIUS:
                    raise ProgressError('新定位与短线起止点不符')
            if previous and previous[0] == view.resource and previous[1].epoch == fix.epoch:
                if dist(previous[1].position, fix.position) <= 1.5 and stamp - previous[1].stamp >= .1:
                    self.fix, self.after = fix, after
                    return view.resource
            previous = view.resource, fix
            self.task.sleep(.11)
        raise ProgressError('无法连续确认短线位置')

    def walk(self, route, stop):
        self.note('沿核实短线行走')
        self.gateway.journal.assert_clear()
        left = self.gateway.deadline - self.gateway.clock()
        if left <= 0:
            raise ProgressError('已达探索时限')
        mode = {} if self.background else {'foreground': True}
        arrival = walk_segment(self.task, self.native, self.lease, route, stop.segment_id,
                               self.data.tracker, self.scene, ready=self.ready, timeout=min(45., left), **mode)
        if arrival.segment_id != stop.segment_id or arrival.stop != stop:
            self.reasons[stop.stop_id] = '到达坐标但未确认唯一目标'
            return None
        self.at_station = True
        return arrival.stop

    def open(self, *, target_id, done):
        self.note('复核免费目标和本次奖励')
        self.task.info_set('探索统计', self.summary('已到站，等待同一目标和奖励证据'))
        station = self.data.stations[target_id]
        if not self.at_station or station.target_id != target_id or self.leg.stop.stop_id != target_id:
            raise ProgressError('站点与选中的宝箱不一致')
        eyes = StationEyes(self.task, station, key='f')

        def recognise(frame):
            if (self.data.observe_ground(frame) != self.resource
                    or _profile(self.gateway.journal, frame, self.task) != self.profile):
                raise ProgressError('开箱时账号、地面或区域证据不一致，保留待核验')
            return eyes(frame)

        result = open_once(self.task, self.gateway, self.lease, self.driver,
                           recognise, target_id=target_id, at=eyes.at, key='f', check=self.guard, done=done)
        self.reasons[target_id] = result.reason
        self.rewards[target_id] = result.items
        return result

    def summary(self, reason: str) -> str:
        parts = [reason, f'本轮确认开箱 {len(self.progress.confirmed_this_run)}', '已解谜 0（本期仅普通箱）']
        for status, ids in self.progress.report(self.resource.region_id).items():
            if not ids:
                continue
            rows = []
            for target in ids:
                detail = self.reasons.get(target, '')
                if target in self.progress.confirmed_this_run:
                    items = self.rewards.get(target, ())
                    detail = '、'.join(f'{name}×{count}' for name, count in items) or '本轮到账已核实'
                rows.append(f'{target}（{detail}）' if detail else target)
            parts.append(f'{_LABELS[status]} {len(ids)} · ' + '、'.join(rows))
        return '；'.join(parts)

    def run(self, limit, resume, review) -> str:
        data = self.data
        self.resource = self.locate()
        region = data.loaded.manifest.regions.get(self.resource.region_id)
        if not region or not region.supported or self.region not in (ALL, region.name):
            raise ProgressError('当前区域与选择不符或未核验，本期不自动传送')
        self.region = region.name
        self.guard()
        self.progress = ChestProgress(data.routes, profile=self.profile, map_digest=data.map_digest,
                                      ordinary=set(data.stations), journal=self.gateway.journal, review=review)
        message = self.progress.review_pending(review)
        if message:
            return self.summary(message)
        if review:
            return self.summary('已核对当前范围，请确认版本和进度后重新启动探索' if self.progress.switched
                                else '核对请求已失效，未修改进度，请重新开始')
        report = self.progress.report(self.resource.region_id)
        if not resume and any(ids for state, ids in report.items() if state not in (Status.UNTRIED, Status.UNSUPPORTED)):
            return self.summary('已有记录，请启用继续上次探索，未重置进度')
        while True:
            self.guard()
            filters = self.progress.filters()
            if filters['pending_review']:
                return self.summary('存在待核验操作，停止续跑')
            if len(self.progress.confirmed_this_run) >= limit:
                return self.summary('已达本轮开箱上限')
            if self.leg:
                if not any(
                    (route.route_id, stop.stop_id) not in filters['excluded']
                    for route in data.routes if route.resource == self.resource for stop in route.stops
                ):
                    return self.summary('当前位置没有可接续的已核实短线')
                self.leg, self.at_station = None, False
                self.locate()
            if not data.tracker.is_current(self.fix, time()):
                raise ProgressError('选站时定位已过期')
            # 每条路线只交付到一个箱子的单段，不跳过路段中间的动作。
            choices = tuple(r for r in data.routes if r.resource == self.resource and len(r.segments) == 1
                            and dist(self.fix.position, r.start.xy) <= RADIUS)
            self.leg = next_chest(choices, data.loaded, self.resource, self.fix, epoch=data.tracker.epoch,
                                  after_stamp=self.after, verified=data.verified, **filters)
            if self.leg is None:
                return self.summary('当前位置没有可接续的已核实短线')
            target = self.leg.stop.stop_id
            self.driver = _Interact(self.native, self.guard)
            state = self.progress.visit(self.leg.route_id, target, locate=self.locate, walk=self.walk,
                                        open_once=self.open, check=self.guard, unsent=lambda: not self.driver.pending)
            self.task.info_set('探索统计', self.summary('已记录本站'))
            if state != Status.CONFIRMED:
                return self.summary('本站未确认开箱和到账，停止巡宝')


def _activation_held() -> bool:
    """鼠标切入、Alt+Tab、任务栏和窗口选择的按键可能在获得焦点后才松开。"""
    import win32api

    return any(win32api.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 5, 6, 9, 13, 16, 17, 18, 91, 92))


def _wait_focus(task, interaction, lease, gateway) -> bool:
    """从助手页启动时给玩家切回游戏的时间。只等首次切换，巡宝中失焦直接停止。"""
    capture = task.executor.method
    window = getattr(capture, 'hwnd_window', None)
    hwnd = getattr(window, 'hwnd', None)
    deadline = min(monotonic() + 8, gateway.deadline)
    focused = False
    released = None
    while hwnd and monotonic() < deadline:
        lease.assert_valid()
        check_key_runtime(task)
        if (f10_down() or task.executor.interaction is not interaction or interaction.post_enabled() is not False
                or task.executor.method is not capture or capture.hwnd_window is not window or window.hwnd != hwnd):
            return False
        if _foreground() != hwnd:
            if focused:
                return False
            task.info_set('探索进度', '请在 8 秒内切回游戏，助手不会主动切换窗口')
            task.sleep(.1)
            continue
        focused = True
        # PlayerInput 会把松开事件也算作手动接管。先等切窗动作结束，再开始监听。
        if _activation_held():
            released = None
        elif released is None:
            released = monotonic()
        elif monotonic() - released >= .15 and player_idle() >= .15:
            return monotonic() < deadline and _foreground() == hwnd and not f10_down()
        task.info_set('探索进度', '请松开切窗按键和鼠标，等待游戏焦点稳定')
        task.sleep(.03)
    return False


def run_exploration(task, *, region: str, content: str, limit: int, minutes: int, resume: bool,
                    review: str = '') -> str:
    """从玩家主动启动的任务进入。资料、账号、宿主输入模式未核实前不按键。"""
    task.review_request = None
    if (not isinstance(region, str) or not region or content != '普通宝箱' or type(resume) is not bool
            or not isinstance(review, str)
            or type(limit) is not int or not 1 <= limit <= 20 or type(minutes) is not int or not 1 <= minutes <= 60):
        raise ValueError('自动探索设置不在支持范围')
    interaction = task.executor.interaction
    background = getattr(interaction, 'post_enabled', lambda: None)()
    if type(background) is not bool or getattr(interaction, 'is_child_session', False):
        return '自动探索仅支持宿主窗口，请选择前台键鼠或后台模式'
    # #874 合入前保持 #821 已有的后台调用，不给旧客户端发送前台输入。
    if not background and 'foreground' not in signature(walk_segment).parameters:
        return '此版本的短段行走仅支持后台，请选择后台模式'
    journal = ActionJournal()
    gateway = ActionGateway(task, journal)
    gateway.clock = monotonic
    gateway.deadline = gateway.clock() + minutes * 60
    task.info_set('探索进度', '检查本机地图、站点与通行证据')
    try:
        data: ExploreRoutes = load_routes()
    except ValueError as error:
        return str(error)
    if task.executor.interaction is not interaction or interaction.post_enabled() is not background:
        return '探索输入方式已切换，请重新开始'
    with acquire_window_lease() as lease:
        if not background and not _wait_focus(task, interaction, lease, gateway):
            return '前台等待已停止或未确认游戏焦点，未启动探索'
        return _start(task, background, data, gateway, lease, region, limit, resume, review)


def _start(task, background, data, gateway, lease, region, limit, resume, review):
    with _input(task, background) as native:
        if getattr(native, 'is_child_session', False):
            return '自动探索不支持子会话'
        if native.is_background is not background or native.size != (1920, 1080):
            return '输入模式不一致或客户区不是 1920×1080，未启动探索'
        if not background and getattr(native, '_no_steal_focus', False) is not True:
            return '未确认前台焦点保护，未启动探索'
        with PlayerInput(foreground_target=native.target) as player:
            patrol = _Patrol(task, data, gateway, native, lease, player, region)
            try:
                return patrol.run(limit, resume, review)
            except ReviewNeeded as error:
                task.review_request = (str(error), error.code)
                return f'{error} 请在路线页选择「核对进度」。'
            except ProgressError as error:
                if patrol.progress is None:
                    return str(error)
                return patrol.summary(str(error))
            except RuntimeError:
                # 上站统计可能仍是“已记录本站”。异常时只用本轮内存状态，不重新读可能已失效的存档。
                target = patrol.leg.stop.stop_id if patrol.leg else '选站'
                count = len(patrol.progress.confirmed_this_run) if patrol.progress is not None else 0
                message = f'探索中断 · {target} · 本轮确认开箱 {count}'
                task.info_set('探索统计', message)
                task.info_set('结果', message)
                raise
