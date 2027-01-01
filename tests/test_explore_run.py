"""#871 合成两站。保留选站、逐段走位、网关、落盘、开箱核验和续跑，替换游戏设备及视觉。"""
from contextlib import nullcontext
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules.exploration import chest_open, explore_run as run, step_walk
from src.daily_flow.modules.exploration.locate import Fix
from src.daily_flow.modules.exploration.resources import verify_resource_dir, write_synthetic_resource_pack
from src.daily_flow.modules.exploration.route import MapResourceRef, Route, RoutePoint, RouteSegment, RouteStop
from src.daily_flow.modules.exploration.step_scene import StepScene
from src.daily_flow.window_lease import WindowLeaseManager

BOX = (700, 600, 100, 80)
ITEMS = (('物品甲', 10), ('物品乙', 100))


class PatrolTests(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.journal = ActionJournal(folder / 'pending.json', folder / 'estate.txt')
        self.leases = WindowLeaseManager()
        self.now, self.x, self.front = 100., 80, 222
        self.opened, self.events = set(), []
        self.number = 'synthetic'
        self.takeover = self.unknown = self.conflict = False
        self.ref = MapResourceRef('synth:linhe_ground_v1', region_id='linhe', units_per_px=39.0625)
        loaded = verify_resource_dir(write_synthetic_resource_pack(folder / 'source'))
        self.locations = {88: 'a', 96: 'b'}
        routes = []
        for x, target in self.locations.items():
            segment = RouteSegment('one', (RoutePoint(x-8, 80), RoutePoint(x, 80)))
            stop = RouteStop(target, '普通箱', 'chest_interact', x, 80, 'one', 1)
            routes.append(Route(target, self.ref, segment.points[0], (segment,), (stop,), route_id=target))
        tracker = NS(observe=self.observe, epoch=0, lose=Mock(),
                     is_current=lambda fix, now: fix is self.fix and 0 <= now-fix.stamp <= .5,
                     matcher=NS(spec=NS(rotation_means='camera'), prepare=lambda frame: nullcontext()))
        self.data = NS(routes=tuple(routes), loaded=loaded, map_digest='a'*64, tracker=tracker,
                       verified={(r.route_id, 'one') for r in routes},
                       stations={t: NS(target_id=t) for t in self.locations.values()},
                       observe_ground=lambda frame: self.ref)
        window = NS(hwnd=111, hwnds=[(111,)])
        capture = NS(hwnd_window=window)
        self.native = NS(is_background=True, target=111, size=(1920, 1080), capture=capture, hwnd_window=window,
                         _post=NS(hwnd=111), run=self.move, activity_keys=self.press, check=Mock())
        executor = NS(method=capture, interaction=NS(post_enabled=lambda: True), next_frame=self.frame,
                      check_enabled=Mock())
        self.task = NS(executor=executor, info_set=Mock(), next_frame=self.frame, sleep=self.wait)
        self.enterContext(patch.object(step_walk, 'sleep', self.wait))
        for name, value in {
            'time': lambda: self.now, 'monotonic': lambda: self.now, '_foreground': lambda: self.front,
            '_activation_held': lambda: False, 'player_idle': lambda: 1.,
            'uid': lambda *_: self.number, 'f10_down': lambda: False, 'load_routes': lambda: self.data,
            'StationEyes': self.eyes, 'read_scene': self.read, 'ActionJournal': lambda: self.journal,
            'task_input': lambda task: nullcontext(self.native), 'acquire_window_lease': self.leases.acquire,
            'PlayerInput': lambda **kw: nullcontext(NS(acting=lambda: self.takeover)),
        }.items():
            self.enterContext(patch.object(run, name, value))
            if name in ('time', 'monotonic', '_foreground'):
                self.enterContext(patch.object(step_walk, name, value))

    def frame(self, time_out=None):
        self.wait(.05)
        self.task.executor._last_frame_time = self.now
        return NS(shape=(1080, 1920, 3))

    def observe(self, crop, stamp, floor):
        self.assertEqual(floor, 'ground')
        self.fix = Fix(True, 'ok', stamp, 0, (self.x, 80.), camera_heading=0.)
        return self.fix

    def wait(self, amount):
        self.now += amount

    def read(self, frame, task, **kwargs):
        target = self.locations.get(self.x)
        if target in self.opened:
            target = None
        return StepScene(self.x, self.ref, 'ground', target is None or target == kwargs['stop_id'], target)

    def move(self, keys, seconds, guard, release_when):
        guard()
        self.assertEqual(keys, ('d',))
        self.events.append('d')
        self.x += 8
        self.wait(seconds)
        guard()

    def press(self, keys, seconds, guard):
        guard()
        self.assertEqual((keys, seconds), (('f',), .06))
        self.assertTrue(self.journal.for_module('exploration').has_pending())
        name = self.locations[self.x]
        self.assertNotIn(name, self.opened)
        self.events.append('f-' + name)
        self.opened.add(name)
        guard()

    def eyes(self, task, station, key):
        def see(frame):
            self.assertEqual(station.target_id, self.locations[self.x])
            if station.target_id in self.opened:
                return chest_open.View('world', still=True, empty=(BOX,), no_prompt=True,
                                       reward='none' if self.unknown else 'shown', reward_owner=None if self.unknown
                                       else 'listed', items=() if self.unknown else ITEMS)
            return chest_open.View('world', (chest_open.Chest(BOX, chest_open.State.UNOPENED),),
                                   chest_open.Prompt(0, True, key, not self.conflict), 'none', still=True)
        see.at = (710, 610)
        return see

    def start(self, limit=2, resume=True, region=run.ALL, review=''):
        return run.run_exploration(self.task, region=region, content='普通宝箱', limit=limit, minutes=1,
                                   resume=resume, review=review)

    def test_chest_headings_do_not_enable_observation_turns(self):
        self.data.routes = tuple(
            replace(route, stops=(replace(route.stops[0], heading=90.),))
            for route in self.data.routes
        )
        with patch.object(step_walk.step_turn, 'align') as align:
            self.assertIn('本轮确认开箱 2', self.start())
        align.assert_not_called()
        self.assertEqual(self.events, ['d', 'f-a', 'd', 'f-b'])

    def test_two_independent_chests(self):
        result = self.start()
        self.assertIn('本轮确认开箱 2', result)
        self.assertEqual(self.events, ['d', 'f-a', 'd', 'f-b'])
        self.assertEqual(result.count('物品甲×10'), 2)
        self.assertNotIn(self.number, result)

    @skipUnless(all(find_spec(name) for name in ('ok', 'PySide6')), '需要 OK 和 Qt')
    def test_registered_task_runs_both_stations(self):
        from src.tasks.ExploreTask import ExploreTask
        executor = self.task.executor
        executor.scene = None
        executor.sleep = self.wait
        self.task = ExploreTask(executor=executor, app=None)
        self.task.config = dict(self.task.default_config)
        self.task.run()
        self.assertIn('本轮确认开箱 2', self.task.info['结果'])
        self.assertEqual(self.events, ['d', 'f-a', 'd', 'f-b'])

    def test_failed_second_walk_replaces_previous_summary_and_propagates_error(self):
        def move(*args, **kwargs):
            if self.x == 88:
                raise RuntimeError('连续两步未接近路标，可能受阻')
            return self.move(*args, **kwargs)

        self.native.run = move
        with self.assertRaisesRegex(RuntimeError, '可能受阻'):
            self.start()
        info = dict(call.args for call in self.task.info_set.call_args_list)
        self.assertIn('探索中断 · b', info['结果'])
        self.assertIn('本轮确认开箱 1', info['结果'])
        self.assertEqual(info['结果'], info['探索统计'])
        self.assertEqual(self.events, ['d', 'f-a'])

    def test_no_route_or_read_only_session_never_binds_input(self):
        with patch.object(run, 'task_input') as driver, patch.object(run, 'load_routes', side_effect=ValueError('缺资料')):
            self.assertIn('缺资料', self.start())
            self.task.executor.interaction = NS()
            self.assertIn('宿主', self.start())
        driver.assert_not_called()

    def test_last_frame_rejection_releases_only_provably_unsent(self):
        with patch.object(run.ActionGateway, 'dispatch', side_effect=run.ProgressError('最后一帧拒绝')):
            self.assertIn('最后一帧拒绝', self.start())
        self.assertEqual(self.events, ['d'])
        self.assertFalse(self.journal.for_module('exploration').has_pending())
        self.x = 80
        self.assertIn('本轮确认开箱 2', self.start())
        self.assertEqual(self.events.count('f-a'), 1)

    def test_review_code_only_switches_scope(self):
        self.task.config = {}
        self.start(limit=1)
        self.data.map_digest = 'b'*64
        message = self.start(resume=False)
        self.assertIn('核对进度', message)
        text, code = self.task.review_request
        self.assertNotIn(code, text)
        self.assertNotIn(code, message)
        self.assertIn('已核对当前范围', self.start(resume=False, review=code))
        self.assertIsNone(self.task.review_request)
        self.assertIn('已失效', self.start(review=code))
        self.assertFalse(self.task.config)
        self.assertEqual(self.events, ['d', 'f-a'])

    def test_old_approval_does_not_apply_to_a_new_scope_or_start_walking(self):
        self.start(limit=1)
        self.data.map_digest = 'b'*64
        self.assertIn('核对进度', self.start())
        _, old = self.task.review_request
        self.data.map_digest = 'c'*64
        self.assertIn('核对进度', self.start(review=old))
        self.assertNotEqual(self.task.review_request[1], old)
        self.assertEqual(self.events, ['d', 'f-a'])

    def test_resume_at_previous_stop(self):
        self.assertIn('本轮确认开箱 1', self.start(limit=1))
        self.assertIn('未重置进度', self.start(resume=False))
        self.assertEqual(self.events, ['d', 'f-a'])
        self.assertIn('本轮确认开箱 1', self.start())
        self.assertEqual(self.events, ['d', 'f-a', 'd', 'f-b'])
        self.assertIn('没有可接续', self.start())
        self.assertEqual(len(self.events), 4)

    def test_progress_only_pending_takes_review_without_new_input_or_credit(self):
        with patch.object(run, 'open_once', return_value=NS(reason='未确认', items=())):
            self.assertIn('未确认', self.start())
        self.assertEqual(self.events, ['d'])
        self.x = 80
        self.assertIn('核对进度', self.start())
        prompt, code = self.task.review_request
        self.assertIn('宝箱 a', prompt)
        self.assertNotIn(code, prompt)
        result = self.start(review=code)
        self.assertIn('已人工核对并跳过 a', result)
        self.assertIn('本轮确认开箱 0', result)
        self.assertIsNone(self.task.review_request)
        self.assertEqual(self.events, ['d'])

    def test_no_retry_when_unconfirmed(self):
        self.unknown = True
        self.assertIn('未确认', self.start())
        self.assertIn('未确认', self.start())
        self.assertEqual(self.events, ['d', 'f-a'])

    def test_reject_other_region_and_unconfirmed_floor(self):
        self.assertIn('区域', self.start(region='别区'))
        self.data.observe_ground = lambda frame: None
        self.assertIn('地面层', self.start())
        self.assertEqual(self.events, [])

    def test_unproven_free_is_not_opened(self):
        self.conflict = True
        self.assertIn('本轮确认开箱 0', self.start())
        self.assertEqual(self.events, ['d'])

    def test_interrupted_without_press(self):
        self.takeover = True
        self.assertIn('接管', self.start())
        self.takeover = False
        with patch.object(run, 'f10_down', return_value=True):
            self.assertIn('F10', self.start())
        self.number = None
        self.assertIn('账号', self.start())
        self.assertFalse(self.events)

    def test_other_account_and_map_change(self):
        self.start(limit=1)
        self.data.map_digest = 'b'*64
        self.assertIn('版本不一致', self.start())
        self.assertEqual(self.events, ['d', 'f-a'])
        self.number = 'another'
        self.x = 80
        self.opened.clear()
        self.start(limit=1)
        self.assertEqual(self.events, ['d', 'f-a'] * 2)

    def test_child_rejected_before_background_driver(self):
        self.native = NS(is_child_session=True)
        self.assertIn('子会话', self.start())
        self.assertFalse(self.events)

    def test_foreground_wait_expires_without_driver_or_input(self):
        desk = self.task.executor.interaction
        desk.post_enabled = lambda: False
        desk.foreground_input = Mock()
        with patch.object(run, 'walk_segment', lambda foreground=False: None):
            self.assertIn('前台等待', self.start())
            self.assertAlmostEqual(self.now, 108, delta=.11)
            with patch.object(run, 'f10_down', return_value=True):
                self.assertIn('前台等待', self.start())
            self.assertAlmostEqual(self.now, 108, delta=.11)
        desk.foreground_input.assert_not_called()
        self.assertFalse(self.events)

    def test_activation_release_and_idle_precede_takeover_monitor(self):
        desk = self.task.executor.interaction
        desk.post_enabled = lambda: False
        self.native.is_background = False
        self.native._no_steal_focus = True
        self.native._post = None
        self.native.on_destroy = Mock()
        desk.foreground_input = Mock(return_value=self.native)
        self.front = self.native.target
        armed = []

        def monitor(**kwargs):
            armed.append(self.now)
            # 新接管仍立即生效，不能清除 PlayerInput 已经记录的输入。
            return nullcontext(NS(acting=lambda: False, any_input=True))

        with (patch.object(run, '_activation_held', lambda: self.now < 100.34),
              patch.object(run, 'player_idle', lambda: self.now - 100.42),
              patch.object(run, 'PlayerInput', monitor)):
            self.assertIn('手动接管', self.start())
        self.assertEqual(len(armed), 1)
        self.assertGreaterEqual(armed[0], 100.57)
        self.assertLess(armed[0], 100.62)
        self.assertFalse(self.events)

    def test_focus_settling_keeps_original_deadline_window_and_stop_checks(self):
        desk = self.task.executor.interaction
        desk.post_enabled = lambda: False
        desk.foreground_input = Mock()
        for cause in ('held', 'lost', 'rebound', 'f10'):
            with self.subTest(cause=cause):
                self.now = 100.
                self.front = self.native.target
                self.native.hwnd_window.hwnd = self.native.target

                def wait(amount):
                    self.wait(amount)
                    if cause == 'lost':
                        self.front = 222
                    if cause == 'rebound':
                        self.native.hwnd_window.hwnd = 999

                self.task.sleep = wait
                with (patch.object(run, '_activation_held', return_value=cause == 'held'),
                      patch.object(run, 'f10_down', lambda: cause == 'f10' and self.now > 100.)):
                    self.assertIn('前台等待', self.start())
                self.assertAlmostEqual(self.now, 108 if cause == 'held' else 100.03, delta=.031)
        desk.foreground_input.assert_not_called()
        self.assertFalse(self.events)

    def test_foreground_never_falls_back(self):
        from inspect import signature
        desk = self.task.executor.interaction
        desk.post_enabled = lambda: False
        def switch(amount):
            self.wait(amount)
            self.front = self.native.target
        self.task.sleep = switch
        self.native.is_background = False
        self.native._no_steal_focus = True
        self.native._post = None
        self.native.on_destroy = Mock()
        desk.foreground_input = Mock(return_value=self.native)
        with patch.object(run, 'walk_segment', lambda: None):
            self.assertIn('仅支持后台', self.start())
        desk.foreground_input.assert_not_called()
        self.assertFalse(self.events)
        if 'foreground' in signature(run.walk_segment).parameters:
            self.assertIn('本轮确认开箱 2', self.start())
            desk.foreground_input.assert_called_once_with(no_steal_focus=True)
            self.assertEqual(self.events, ['d', 'f-a', 'd', 'f-b'])
            self.native.on_destroy.assert_called_once_with()

    def test_sender_replaced_before_open(self):
        move = self.native.run

        def change(*args):
            move(*args)
            self.native._post = NS(hwnd=111)

        self.native.run = change
        with self.assertRaisesRegex(RuntimeError, '绑定|输入方式'):
            self.start()
        self.assertEqual(self.events, ['d'])
