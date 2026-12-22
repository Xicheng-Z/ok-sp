"""Offline title acceptance checks. Only a fake client and a virtual clock are used."""
import traceback
import unittest
from types import SimpleNamespace
from unittest.mock import patch

# 按缺失依赖逐类跳过；测试入口按模块名加载，模块级 SkipTest 会被当成失败。
_MISSING = None
try:
    from ok.task.exceptions import FinishedException, TaskDisabledException
except ModuleNotFoundError as exc:
    if exc.name != 'ok' and not (exc.name or '').startswith('ok.'):
        raise
    _MISSING = 'OK runtime unavailable'
from src import child_session_runtime as rt
from src.daily_flow.modules.reward_ui import HOME, MENU, OVERLAY
from tests.test_child_session_runtime import make_adapter
from tests.optional_deps import missing


def title_evidence(**overrides):
    evidence = {'recognized': True, 'state': 'title', 'prompt_ready': True,
                'prompt_target': (960, 760), 'prompt_confidence': 1.0,
                'prompt_box': (760.0, 740.0, 400.0, 40.0), 'prompt_reason': 'ready'}
    evidence.update(overrides)
    return evidence


class Task:
    __module__ = 'src.tasks.ActivityTask'
    executor = SimpleNamespace(feature_set=object())

    def next_frame(self):
        self.executor._last_frame_time = getattr(self.executor, '_last_frame_time', 0) + 1
        return object()


@unittest.skipIf(_MISSING, _MISSING or "")
class TitleAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.adapter, self.client, _ = make_adapter()
        self.task = Task()
        self.task.executor = SimpleNamespace(feature_set=object(), blocked_by_pause=lambda: False)
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.f10 = self.start(patch.object(rt, '_f10_pressed', return_value=False))
        self.title = self.start(patch.object(rt, '_title_screen_evidence',
                                            return_value=dict(recognized=False, state='not_title')))
        self.pc = self.start(patch('src.daily_flow.modules.pc_ui.read_pc',
                                   return_value=SimpleNamespace(page=HOME)))

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def wait(self, timeout=3):
        return rt._wait_after_title_click(self.adapter, self.task, timeout=timeout)

    def test_rpc_ack_is_not_visual_acceptance_and_never_replayed(self):
        self.title.return_value = title_evidence()
        with self.assertRaisesRegex(RuntimeError, 'RPC 成功不等于'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.adapter._ok_title_last_click_receipt['stage'], 'rpc_accepted')
        self.assertEqual(self.adapter._ok_title_last_trace['code'], 'title_persisted')
        self.assertGreaterEqual(self.now, rt.TITLE_STILL_TIMEOUT)
        self.assertLess(self.now, rt.TITLE_LOAD_TIMEOUT)
        self.assertIsNone(self.adapter._ok_title_entered_pid)
        self.pc.assert_not_called()
        self.title.return_value = dict(recognized=False, state='gameplay_guard')
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        self.assertEqual(self.pc.call_count, 2)
        self.assertEqual(self.client.names().count('click'), 1)

    def test_rejected_guard_does_not_dispatch_or_mark_pid(self):
        self.client.state['point_clear'] = False
        self.title.return_value = title_evidence()
        with self.assertRaises(RuntimeError):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertNotIn('click', self.client.names())
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertFalse(self.adapter._ok_title_last_click_receipt['rpc_reply_ok'])

    def test_reply_lost_or_not_acknowledged_blocks_a_second_dispatch(self):
        for mode in ('rpc_failed', 'rpc_not_confirmed'):
            with self.subTest(mode=mode):
                adapter, client, _ = make_adapter()
                original = client.call
                def call(cmd, **kw):
                    response = original(cmd, **kw)
                    if cmd == 'click':
                        if mode == 'rpc_failed':
                            raise OSError('private text')
                        return {}
                    return response
                client.call = call
                self.title.return_value = title_evidence()
                with self.assertRaises(RuntimeError) as error:
                    rt.ensure_title_entered(adapter, self.task)
                self.assertNotIn('private text', str(error.exception))
                stack_text = ''.join(traceback.format_exception(type(error.exception), error.exception, error.exception.__traceback__))
                self.assertNotIn('private text', stack_text)
                if mode == 'rpc_failed':
                    # The full chained traceback must not reveal the private OS/RPC text either.
                    self.assertIn('标题画面点击失败', stack_text)
                    self.assertIsNone(error.exception.__cause__)
                    self.assertTrue(error.exception.__suppress_context__)
                    self.assertIsNotNone(error.exception.__context__)
                self.assertEqual(adapter._ok_title_last_click_receipt['stage'], mode)
                self.assertIsNone(adapter._ok_title_entered_pid)
                self.title.return_value = dict(recognized=False, state='not_title')
                self.assertTrue(rt.ensure_title_entered(adapter, self.task))
                self.assertEqual(client.names().count('click'), 1)

    def test_missing_duplicate_and_error_frames_break_consecutive_start(self):
        first = object()
        samples = iter([first, first, object(), None, object(), OSError(), object(), object()])
        def read():
            frame = next(samples)
            if isinstance(frame, Exception):
                raise frame
            return frame
        self.task.next_frame = read
        self.assertEqual(self.wait(5), HOME)
        counts = self.adapter._ok_title_last_trace['counts']
        self.assertEqual(counts, dict(start_page=5, repeated_frame=1, no_frame=1, frame_error=1))

    def test_loading_and_ocr_error_never_confirm_a_conflicting_home(self):
        for state in ('dark_or_flat', 'ocr_error', 'invalid_frame', 'gameplay_guard_error'):
            with self.subTest(state=state):
                self.title.return_value = dict(recognized=False, state=state)
                with self.assertRaises(RuntimeError):
                    self.wait(1)
                trace = self.adapter._ok_title_last_trace
                self.assertEqual(trace['code'], 'timeout')
                self.assertGreaterEqual(trace['counts']['rejected_start_page'], 2)

    def test_overlay_reader_failure_and_mismatched_pages_reset_confirmation(self):
        self.pc.side_effect = [SimpleNamespace(page=HOME), RuntimeError('private text'),
                               SimpleNamespace(page=HOME), SimpleNamespace(page=OVERLAY),
                               SimpleNamespace(page=HOME), SimpleNamespace(page=MENU),
                               SimpleNamespace(page=MENU)]
        self.assertEqual(self.wait(), MENU)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['counts']['overlay_candidate'], 1)
        self.assertEqual(trace['counts']['read_pc_error'], 1)
        self.assertNotIn('private text', str(trace))
        self.assertEqual(self.pc.call_count, 7)

    def test_start_candidate_then_two_consecutive_title_frames_stop(self):
        title = dict(recognized=True, state='title')
        self.title.side_effect = [dict(recognized=False, state='not_title'), title, title, title]
        frames = iter([object(), object(), None, object(), object()])
        self.task.next_frame = lambda: next(frames)
        with self.assertRaises(RuntimeError):
            self.wait()
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'returned_to_title')
        self.assertEqual(trace['counts']['title'], 3)

    def test_dark_frame_is_not_proof_of_leaving_title(self):
        title = dict(recognized=True, state='title')
        self.title.side_effect = [dict(recognized=False, state='dark_or_flat'), title, title]
        with self.assertRaises(RuntimeError):
            self.wait(1)
        self.assertEqual(self.adapter._ok_title_last_trace['code'], 'timeout')

    def test_window_and_safety_stop_block_confirmation(self):
        self.adapter._ok_title_clicked_pid = 88
        self.adapter._ok_title_clicked_hwnd = 101
        for change in (dict(game_pid=99), dict(hwnd=303), dict(safety_stop=True),
                       dict(down=[rt.F10_VK])):
            with self.subTest(change=change), patch.dict(self.client.state, change):
                with self.assertRaises(RuntimeError):
                    self.wait()
                self.assertIn(self.adapter._ok_title_last_trace['code'], ('window_changed', 'safety_stop'))
        self.f10.return_value = True
        with self.assertRaisesRegex(RuntimeError, "F10"):
            self.wait()
        self.assertNotIn('click', self.client.names())

    def test_disabled_and_finished_exceptions_propagate(self):
        for exc in (TaskDisabledException, FinishedException):
            with self.subTest(exc=exc.__name__):
                self.pc.side_effect = exc
                with self.assertRaises(exc):
                    self.wait()

    def test_late_second_page_cannot_confirm_after_deadline(self):
        def slow(*args):
            self.sleep(.35)
            return SimpleNamespace(page=HOME)
        self.pc.side_effect = slow
        with self.assertRaises(RuntimeError):
            self.wait(1)
        self.assertEqual(self.adapter._ok_title_last_trace['code'], 'timeout')

    def test_two_drivers_on_one_adapter_can_reserve_title_dispatch_only_once(self):
        # Both drivers are created by the same adapter and only one may reserve.
        first = self.adapter.foreground_input()
        second = self.adapter.foreground_input()
        self.assertIsNot(first._lock, second._lock)
        self.assertIs(first.adapter, second.adapter)
        self.assertTrue(first._reserve_title_dispatch('title_entry'))
        with self.assertRaisesRegex(RuntimeError, '已预留'):
            second._reserve_title_dispatch('title_entry')
        self.assertEqual(first.adapter._ok_title_clicked_pid, 88)
        self.assertEqual(first.adapter._ok_title_clicked_hwnd, 101)
        self.assertIsNone(first.adapter._ok_title_entered_pid)
        # Waiting/failure never clears the reservation; a different real pid may reserve once.
        self.client.state['game_pid'] = 99
        third = self.adapter.foreground_input()
        self.assertTrue(third._reserve_title_dispatch('title_entry'))
        self.assertEqual(third.adapter._ok_title_clicked_pid, 99)
        self.assertEqual(third.adapter._ok_title_clicked_hwnd, 101)
        with self.assertRaisesRegex(RuntimeError, '已预留'):
            self.adapter.foreground_input()._reserve_title_dispatch('title_entry')
        self.assertFalse(third._reserve_title_dispatch('other_entry'))

    def test_concurrent_two_driver_reservations_serialize_on_shared_adapter_lock(self):
        import threading, time
        first = self.adapter.foreground_input()
        second = self.adapter.foreground_input()
        adapter = self.adapter
        original_reserve = rt.ChildInput._reserve_title_dispatch
        entered_first = threading.Event()
        release_first = threading.Event()
        results = []
        errors = []
        # Deterministic interleaving: hold the shared adapter lock inside first
        # driver's check+reserve so second must wait rather than see a free slot.
        def wrapped(driver, action):
            if driver is first:
                with adapter._lock:
                    entered_first.set()
                    release_first.wait(2)
                    return original_reserve(driver, action)
            return original_reserve(driver, action)
        rt.ChildInput._reserve_title_dispatch = wrapped
        def call(driver, tag):
            try:
                results.append((tag, driver._reserve_title_dispatch('title_entry')))
            except Exception as exc:
                errors.append((tag, str(exc)))
        t1 = threading.Thread(target=call, args=(first, 'first'))
        t2 = threading.Thread(target=call, args=(second, 'second'))
        t1.start()
        self.assertTrue(entered_first.wait(2))
        t2.start()
        time.sleep(0.03)
        self.assertEqual(results, [])  # second cannot pass reservation while first holds it
        self.assertEqual(errors, [])
        release_first.set()
        t1.join(2); t2.join(2)
        rt.ChildInput._reserve_title_dispatch = original_reserve
        self.assertEqual(results, [('first', True)])
        self.assertEqual(len(errors), 1)
        self.assertIn('已预留', errors[0][1])
        self.assertEqual(adapter._ok_title_clicked_pid, 88)
        self.assertEqual(adapter._ok_title_clicked_hwnd, 101)


class StrictPointerClient:
    """Semantic ok_probe mock: no target gives no cursor/point acceptance."""
    def __init__(self, size=(1920, 1080)):
        self.calls = []
        self.state = {'exists': True, 'visible': True, 'iconic': False, 'hwnd': 101,
            'match_count': 1, 'match_hwnds': [101], 'target_matches_spec': True,
            'title': 'SilverPalace ', 'width': size[0], 'height': size[1],
            'game_pid': 88, 'game_exe': rt.GAME_EXE, 'game_class': rt.GAME_CLASS,
            'foreground': True, 'elevated': True, 'session': 2, 'agent_pid': 12,
            'down': [], 'cursor_client': (500, 400), 'cursor_inside': True,
            'cursor_on_game': True, 'occluded_destination': False, 'drift': 0, 'manual': False}
    def names(self): return [c[0] for c in self.calls]
    def call(self, cmd, **kwargs):
        self.calls.append((cmd, dict(kwargs)))
        st = self.state
        if cmd == 'ok_probe':
            p = dict(st); p['down'] = list(st['down']); p['cursor_client'] = list(st['cursor_client'])
            x, y = kwargs.get('x'), kwargs.get('y')
            p['cursor_at_point'] = False; p['point_clear'] = False
            if x is not None and y is not None:
                want = (int(round(x + st['drift'])), int(round(y + st['drift'])))
                p['cursor_at_point'] = tuple(st['cursor_client']) == want
                p['point_clear'] = not st['occluded_destination']
            return p
        if cmd == 'move':
            if st['manual']: return {'error': 'not sent: manual key/button pressed'}
            st['cursor_client'] = (kwargs['x'], kwargs['y']); return {'ok': True}
        if cmd == 'click':
            if st['manual']: return {'error': 'not sent: manual key/button pressed'}
            return {'ok': True}
        if cmd in ('key_down', 'key_up'): return {'ok': True}
        return {'error': 'unknown command ' + cmd}


@unittest.skipIf(_MISSING, _MISSING or "")
class TitlePointerSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0; self.task = Task(); self.task.executor = SimpleNamespace(feature_set=object(), _last_frame_time=0, blocked_by_pause=lambda: False)
        self.addCleanup(patch.stopall)
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.clock))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.advance))
        self.start(patch.object(rt, '_f10_pressed', return_value=False))
    def start(self, mocker):
        self.addCleanup(mocker.stop); return mocker.start()
    def advance(self, seconds): self.clock += seconds
    def make(self, size=(1920, 1080)):
        client = StrictPointerClient(size); window = SimpleNamespace(hwnd=0, visible_monitors=[], is_child_session=True)
        adapter = rt.ChildSessionAdapter(SimpleNamespace(client=client, hwnd_window=window, capture_hwnd=0), window, client)
        return adapter, client
    def test_probe_without_target_never_claims_point_acceptance(self):
        adapter, client = self.make(); driver = adapter.foreground_input()
        p = driver._probe(); self.assertFalse(p['cursor_at_point']); self.assertFalse(p['point_clear'])
        self.assertEqual([kw for cmd, kw in client.calls if cmd == 'ok_probe'][-1], {})
        p2 = driver._probe(960, 660); self.assertFalse(p2['cursor_at_point']); self.assertTrue(p2['point_clear'])
    def test_no_target_probe_cannot_pass_post_move_clickable(self):
        adapter, client = self.make(); driver = adapter.foreground_input(); driver.point = (960, 660)
        with self.assertRaisesRegex(RuntimeError, '偏移'): driver.clickable()
        self.assertNotIn('click', client.names())
    def test_fallback_uses_scaled_client_point_after_move(self):
        adapter, client = self.make((1280, 720)); driver = adapter.foreground_input()
        driver.click_client('activity_hand', (691, 965), lambda: None)
        probes = [kw for cmd, kw in client.calls if cmd == 'ok_probe']
        self.assertTrue(any((kw.get('x'), kw.get('y')) == (461, 643) for kw in probes))
        self.assertEqual(client.names().count('click'), 1)
    def test_explicit_target_wins_over_stale_self_point(self):
        adapter, client = self.make(); driver = adapter.foreground_input(); driver.point = (111, 222)
        client.state['cursor_client'] = (333, 444); p = driver._probe(333, 444)
        self.assertTrue(p['cursor_at_point']); self.assertTrue(p['point_clear'])
        self.assertEqual([kw for cmd, kw in client.calls if cmd == 'ok_probe'][-1], {'x': 333, 'y': 444})
    def test_occlusion_drift_and_manual_state_never_click(self):
        for label, change in [('occluded', {'occluded_destination': True}), ('drift', {'drift': 3}), ('manual', {'manual': True})]:
            with self.subTest(label=label):
                adapter, client = self.make(); client.state.update(change); driver = adapter.foreground_input()
                with self.assertRaises(RuntimeError): driver.click_client('activity_entry', (960, 660), lambda: None)
                self.assertEqual([c for c in client.names() if c == 'click'], [])
    def test_title_click_uses_semantic_probe_and_reserves_identity_hwnd(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] <= 3:
                return title_evidence()
            return dict(recognized=False, state='not_title')
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch('src.daily_flow.modules.pc_ui.read_pc', return_value=SimpleNamespace(page=HOME)))
        adapter, client = self.make()
        self.assertTrue(rt.ensure_title_entered(adapter, self.task))
        self.assertEqual(client.names().count('click'), 1)
        self.assertEqual(adapter._ok_title_clicked_pid, 88)
        self.assertEqual(adapter._ok_title_clicked_hwnd, 101)
        self.assertEqual(adapter._ok_title_entered_pid, 88)
        self.assertEqual(adapter._ok_title_last_click_receipt['stage'], 'rpc_accepted')
        self.assertEqual(adapter._ok_title_last_trace['code'], 'confirmed')
    def test_slow_loading_past_eight_seconds_then_two_home_frames_confirms(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] <= 3:
                return title_evidence()
            return dict(recognized=False, state='not_title')
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        pages = iter([OVERLAY] * 30 + [HOME, HOME])
        def read_pc(*args):
            self.advance(.4); return SimpleNamespace(page=next(pages))
        self.start(patch('src.daily_flow.modules.pc_ui.read_pc', side_effect=read_pc))
        adapter, client = self.make()
        self.assertTrue(rt.ensure_title_entered(adapter, self.task))
        self.assertGreaterEqual(self.clock, 12.0)
        self.assertEqual(adapter._ok_title_last_trace['code'], 'confirmed')
        self.assertEqual(adapter._ok_title_last_trace['page'], HOME)
        self.assertEqual(client.names().count('click'), 1)


@unittest.skipIf(_MISSING, _MISSING or "")
class TitleFrameTimestampTests(unittest.TestCase):
    """Frame-time continuity on both fresh and pending title waits; fake clock only."""

    def setUp(self):
        self.now = 0.0
        self.adapter, self.client, _ = make_adapter()
        self.task = Task()
        self.task.executor = SimpleNamespace(feature_set=object(), blocked_by_pause=lambda: False)
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.start(patch.object(rt, '_f10_pressed', return_value=False))
        self.title = self.start(patch.object(rt, '_title_screen_evidence',
                                            return_value=dict(recognized=False, state='not_title')))
        self.pc = self.start(patch('src.daily_flow.modules.pc_ui.read_pc',
                                   return_value=SimpleNamespace(page=HOME)))
        self.frames = []

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def feed(self, stamps):
        source = list(stamps)
        index = [0]

        def next_frame():
            i = index[0]
            index[0] += 1
            self.task.executor._last_frame_time = source[i]
            frame = object()
            self.frames.append(frame)
            return frame

        self.task.next_frame = next_frame

    def fresh(self, timeout=3):
        self.assertNotIn('_ok_title_wait_pending', self.adapter.__dict__)
        return rt._wait_after_title_click(self.adapter, self.task, timeout=timeout)

    def pending(self, timeout=3):
        adapter = self.adapter
        adapter._ok_title_clicked_pid = 88
        adapter._ok_title_clicked_hwnd = 101
        adapter._ok_title_entered_pid = None
        return rt._wait_pending_title_click(adapter, self.task, 'pending timeout')

    def test_fresh_distinct_objects_same_timestamp_reset_and_recover_with_two_new_frames(self):
        self.feed([100.0, 100.0, 100.5, 101.0])
        self.assertEqual(self.fresh(), HOME)
        self.assertEqual(len(self.frames), 4)
        self.assertEqual(self.pc.call_count, 3)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'confirmed')
        self.assertEqual(trace['counts']['stale_frame_time'], 1)
        self.assertEqual(trace['counts']['start_page'], 3)

    def test_pending_distinct_objects_same_timestamp_reset_and_recover_with_two_new_frames(self):
        self.feed([200.0, 200.0, 201.0, 202.0])
        self.assertEqual(self.pending(), HOME)
        self.assertEqual(len(self.frames), 4)
        self.assertEqual(self.pc.call_count, 3)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'confirmed')
        self.assertEqual(trace['counts']['stale_frame_time'], 1)
        self.assertEqual(trace['counts']['start_page'], 3)

    def test_fresh_regressed_timestamp_never_confirms_until_two_newer_frames(self):
        self.feed([90.0, 89.0, 89.5, 90.0, 91.0, 92.0])
        self.assertEqual(self.fresh(), HOME)
        self.assertEqual(len(self.frames), 6)
        self.assertEqual(self.pc.call_count, 3)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'confirmed')
        self.assertEqual(trace['counts']['stale_frame_time'], 3)
        self.assertEqual(trace['counts']['start_page'], 3)

    def test_pending_regressed_timestamp_never_confirms_until_two_newer_frames(self):
        self.feed([300.0, 299.0, 299.5, 300.0, 301.0, 302.0])
        self.assertEqual(self.pending(), HOME)
        self.assertEqual(len(self.frames), 6)
        self.assertEqual(self.pc.call_count, 3)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'confirmed')
        self.assertEqual(trace['counts']['stale_frame_time'], 3)

    def test_invalid_timestamps_never_confirm_and_high_water_is_not_lowered(self):
        invalid = [True, False, 0, -1.0, float('nan'), float('inf'), float('-inf'), '10.0', None]
        self.feed([50.0] + invalid + [51.0, 52.0])
        self.assertEqual(self.fresh(timeout=10), HOME)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'confirmed')
        self.assertEqual(trace['counts']['invalid_frame_time'], len(invalid))
        self.assertEqual(trace['counts']['start_page'], 3)
        self.assertEqual(self.pc.call_count, 3)

    def test_only_invalid_or_equal_stamps_timeout_without_any_confirmation(self):
        self.feed([60.0, 60.0, 60.0, float('nan'), 59.0, True])
        with self.assertRaises(RuntimeError):
            self.fresh(timeout=1)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertEqual(self.pc.call_count, 1)

    def test_real_stale_two_page_sequence_does_not_confirm_pending(self):
        self.feed([70.0, 70.0, 70.0])
        with self.assertRaises(RuntimeError):
            self.pending(timeout=1)
        trace = self.adapter._ok_title_last_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertEqual(trace['counts'].get('stale_frame_time'), 2)
        self.assertEqual(self.pc.call_count, 1)


def prompt_box(name, x, y, width, height, confidence=1.0):
    return SimpleNamespace(name=name, x=x, y=y, width=width, height=height, confidence=confidence)


def static_title_boxes():
    # Log line 1219 real title-screen OCR complete copy and layout regions.
    return [
        prompt_box('白银之城', 737, 424, 420, 146, 0.96),
        prompt_box('公告', 1832, 256, 50, 32, 1.0),
        prompt_box('设置', 1832, 357, 50, 30, 1.0),
        prompt_box('登出', 1827, 452, 56, 37, 1.0),
        prompt_box('修复', 1830, 556, 52, 32, 1.0),
        prompt_box('退出', 1830, 981, 52, 30, 1.0),
        prompt_box('批准文号:国新出审(2025)2489号出版物号:ISBN978-7-498-16063-8', 686, 985, 544, 20, 0.99),
        prompt_box('著作权人:上海乐元素世界科技有限公司出版单位上海双盟网络科技有限公司', 656, 1009, 606, 19, 0.99),
        prompt_box('16+', 1716, 90, 50, 30, 0.99),
        prompt_box('适龄提示', 1780, 90, 80, 30, 0.99),
        prompt_box('版本号：1.0.0.36', 1620, 1040, 220, 24, 1.0),
    ]


@unittest.skipIf(_MISSING, _MISSING or "")
class TitlePromptEvidenceTests(unittest.TestCase):
    def test_exact_prompt_normalized_and_single_high_confidence_with_real_geometry(self):
        boxes = static_title_boxes() + [prompt_box('  click to Start ', 760, 745, 400, 36, 0.99)]
        result = rt._title_prompt_evidence(boxes)
        self.assertTrue(result['prompt_ready'])
        self.assertEqual(result['prompt_candidates'], 1)
        self.assertEqual(result['prompt_target'], [960, 763])
        self.assertEqual(result['prompt_reason'], 'ready')
        self.assertAlmostEqual(result['prompt_confidence'], 0.99)
        evidence = rt._title_prompt_evidence(static_title_boxes())
        self.assertFalse(evidence['prompt_ready'])
        self.assertEqual(evidence['prompt_reason'], 'missing')

    def test_prompt_rejects_missing_low_confidence_duplicates_and_bad_geometry(self):
        base = static_title_boxes()
        for name in ('点击开始', 'CLICK TO START NOW', 'CLICKTOSTAR', 'Click'):
            with self.subTest(name=name):
                result = rt._title_prompt_evidence(base + [prompt_box(name, 760, 745, 400, 36, 1.0)])
                self.assertFalse(result['prompt_ready'])
                self.assertEqual(result['prompt_reason'], 'missing')
        result = rt._title_prompt_evidence(base + [prompt_box('CLICKTOSTART', 760, 745, 400, 36, 1.0), prompt_box('ClickToStart', 760, 800, 400, 36, 1.0)])
        self.assertFalse(result['prompt_ready'])
        self.assertEqual(result['prompt_reason'], 'ambiguous')
        for confidence in (0.0, 0.5, 0.89, -1.0, True, None, float('nan'), float('inf'), '1.0'):
            with self.subTest(confidence=confidence):
                result = rt._title_prompt_evidence(base + [prompt_box('CLICKTOSTART', 760, 745, 400, 36, confidence)])
                self.assertFalse(result['prompt_ready'])
                self.assertEqual(result['prompt_reason'], 'low_confidence')
        for geometry in ((-1, 745, 400, 36), (760, 745, 0, 36), (760, 745, 400, 0), (760, 745, -4, 36),
                         (760, 745, float('nan'), 36), (760, 745, 400, float('inf')), (True, 745, 400, 36),
                         (1700, 745, 400, 36), (2000, 745, 400, 36), (760, 300, 400, 36), (10, 745, 400, 36)):
            with self.subTest(geometry=geometry):
                x, y, w, h = geometry
                result = rt._title_prompt_evidence(base + [prompt_box('CLICKTOSTART', x, y, w, h, 1.0)])
                self.assertFalse(result['prompt_ready'])
                self.assertIn(result['prompt_reason'], ('invalid_geometry', 'outside_safe_region', 'center_outside_safe_region'))

    def test_prompt_rejects_edge_menu_bottom_legal_and_overlapping_popup_interference(self):
        base = static_title_boxes()
        for geometry in ((1740, 745, 160, 36), (760, 950, 400, 36), (0, 0, 32, 12)):
            result = rt._title_prompt_evidence(base + [prompt_box('CLICKTOSTART', *geometry, 1.0)])
            self.assertFalse(result['prompt_ready'])
        clean = base + [prompt_box('CLICKTOSTART', 760, 745, 400, 36, 1.0)]
        for interfere in (prompt_box('公告弹窗', 800, 750, 220, 30, 1.0),
                          prompt_box('系统提示', 1150, 745, 60, 36, 1.0),
                          prompt_box('CLICK TO START!', 1000, 900, 200, 30, 1.0)):
            with self.subTest(name=interfere.name):
                result = rt._title_prompt_evidence(clean + [interfere])
                self.assertFalse(result['prompt_ready'])
                self.assertEqual(result['prompt_reason'], 'interference')


@unittest.skipIf(_MISSING, _MISSING or "")
class TitlePromptGateTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.adapter, self.client, _ = make_adapter()
        self.task = Task()
        self.task.executor = SimpleNamespace(feature_set=object(), blocked_by_pause=lambda: False)
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.f10 = self.start(patch.object(rt, '_f10_pressed', return_value=False))
        self.start(patch('src.daily_flow.modules.pc_ui.read_pc', return_value=SimpleNamespace(page=HOME)))

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def clicks(self, client=None):
        return [kw for cmd, kw in (client or self.client).calls if cmd == 'click']

    def stamped(self, stamps):
        source = iter(stamps)
        def read():
            self.task.executor._last_frame_time = next(source)
            return object()
        self.task.next_frame = read

    def test_prompt_late_two_fresh_stable_frames_click_latest_actual_center_once(self):
        self.stamped([10.0, 11.0, 12.0, 13.0, 14.0])
        missing = dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing', prompt_target=None)
        ready_a = title_evidence(prompt_target=(950, 750), prompt_box=(760.0, 730.0, 380.0, 40.0))
        ready_b = title_evidence(prompt_target=(954, 752), prompt_box=(764.0, 732.0, 380.0, 40.0))
        ready_c = title_evidence(prompt_target=(990, 752), prompt_box=(800.0, 732.0, 380.0, 40.0))
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=[missing, missing, ready_a, ready_b, ready_c]))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (954, 752))
        moves = [kw for cmd, kw in self.client.calls if cmd == 'move']
        self.assertEqual((moves[-1]['x'], moves[-1]['y']), (954, 752))
        receipt = self.adapter._ok_title_last_click_receipt
        self.assertEqual(receipt['requested_target'], [954, 752])
        self.assertEqual(receipt['stage'], 'rpc_accepted')
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'ready')
        self.assertEqual(trace['stable_frames'], 2)
        self.assertEqual(trace['target'], [954, 752])
        self.assertEqual(trace['stamps'], [12.0, 13.0])
        self.assertEqual(trace['criteria'], {'static_title': True, 'exact_prompt': True, 'high_confidence': True,
                                             'geometry_ok': True, 'center_stable': True})
        self.assertGreaterEqual(trace['counts']['prompt_not_ready'], 2)
        self.assertNotEqual((954, 752), rt.TITLE_ENTRY_CENTER)

    def test_prompt_missing_times_out_bounded_with_zero_clicks(self):
        self.start(patch.object(rt, '_title_screen_evidence', return_value=dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing', prompt_target=None)))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART.*未发送点击'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.clicks(), [])
        self.assertEqual([c for c in self.client.names() if c in ('move', 'click')], [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertGreaterEqual(self.now, rt.TITLE_PROMPT_WAIT_TIMEOUT)
        self.assertLessEqual(self.now, rt.TITLE_PROMPT_WAIT_TIMEOUT + rt.TITLE_PROMPT_POLL_SECONDS + 0.1)
        self.assertGreater(trace['counts']['prompt_not_ready'], 2)
        self.assertNotIn('click', self.client.names())

    def test_gate_stops_on_f10_or_foreground_loss_with_zero_clicks(self):
        self.f10.stop()
        with patch.object(rt, '_f10_pressed', side_effect=lambda: self.now > 0):
            self.start(patch.object(rt, '_title_screen_evidence', return_value=title_evidence()))
            with self.assertRaisesRegex(RuntimeError, 'F10'):
                rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.clicks(), [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.client.state['foreground'] = False
        with self.assertRaisesRegex(RuntimeError, '前台|遮挡|前臺'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.clicks(), [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))

    def test_gate_stops_when_window_identity_or_size_changes(self):
        self.start(patch.object(rt, '_title_screen_evidence', return_value=title_evidence()))
        for change in ({'width': 1600}, {'hwnd': 303}, {'height': 720}):
            with self.subTest(change=change):
                adapter, client, _ = make_adapter()
                with patch.dict(client.state, change):
                    with self.assertRaises(RuntimeError):
                        rt.ensure_title_entered(adapter, self.task)
                self.assertEqual(self.clicks(client), [])
                self.assertFalse(getattr(adapter, '_ok_title_clicked_pid', None))
        # Same-PID identity must stay stable through the second ready frame; change it between probe and frame OCR.
        adapter, client, _ = make_adapter()
        calls = [0]
        def moved(frame, task):
            calls[0] += 1
            if calls[0] == 2:
                client.state['game_pid'] = 99
            return title_evidence(prompt_target=(950, 760))
        with patch.object(rt, '_title_screen_evidence', side_effect=moved):
            with self.assertRaises(RuntimeError):
                rt.ensure_title_entered(adapter, self.task)
        self.assertEqual(self.clicks(client), [])
        self.assertFalse(getattr(adapter, '_ok_title_clicked_pid', None))
        self.assertEqual(adapter._ok_title_last_prompt_trace['code'], 'safety_stop')

    def test_real_ocr_prompt_late_then_two_fresh_frames_clicks_actual_box_center_once(self):
        import numpy as np
        frames = [np.zeros((1080, 1920, 3), np.uint8) for _ in range(8)]
        for frame in frames:
            frame[..., 0] = np.arange(1920, dtype=np.uint8)[None, :]
        class RealTask:
            __module__ = 'src.tasks.ActivityTask'
            def __init__(self):
                self.executor = SimpleNamespace(feature_set=None, blocked_by_pause=lambda: False)
            def next_frame(self):
                self.executor._last_frame_time = getattr(self.executor, '_last_frame_time', 0) + 1
                return frames.pop(0)
            def ocr(self, **kwargs):
                return next(boxes)
        task = RealTask()
        boxes = iter([static_title_boxes(), static_title_boxes(),
                      static_title_boxes() + [prompt_box('CLICKTOSTART', 760, 745, 400, 36, 1.0)],
                      static_title_boxes() + [prompt_box(' clicktostart ', 764, 747, 400, 36, 0.98)]])
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, task))
        clicks = self.clicks()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (964, 765))
        self.assertEqual(self.adapter._ok_title_last_click_receipt['requested_target'], [964, 765])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'ready')
        self.assertEqual(trace['target'], [964, 765])
        self.assertGreaterEqual(trace['counts']['prompt_not_ready'], 2)
        self.assertNotEqual((clicks[0]['x'], clicks[0]['y']), rt.TITLE_ENTRY_CENTER)
        self.assertIn('ok_probe', self.client.names())
        self.assertNotIn('clickto start', self.adapter._ok_title_last_event or '')
        # Confirm static title evidence itself is unchanged when the prompt is absent.
        ev = rt._title_screen_evidence(frames[-1], type('T', (), {'executor': SimpleNamespace(feature_set=None), 'ocr': lambda self, **kw: static_title_boxes()})())
        self.assertTrue(ev['recognized'])
        self.assertFalse(ev['prompt_ready'])

    def setUp_fresh(self):
        patch.stopall()
        self.setUp()

    def test_frame_error_and_prompt_lost_reset_then_two_fresh_ready_frames_succeed(self):
        for mode in ('frame_error', 'prompt_lost', 'not_title'):
            with self.subTest(mode=mode):
                self.setUp_fresh()
                tokens = iter([object(), OSError('transient read error'), object(), object(), object()]) if mode == 'frame_error' else iter([object() for _ in range(8)])
                def next_frame():
                    self.task.executor._last_frame_time = getattr(self.task.executor, '_last_frame_time', 0) + 1
                    token = next(tokens)
                    if isinstance(token, Exception):
                        raise token
                    return token
                self.task.next_frame = next_frame
                not_title = dict(recognized=False, state='not_title', prompt_ready=False)
                if mode == 'frame_error':
                    seq = [title_evidence(prompt_target=(960, 760)), title_evidence(prompt_target=(963, 761)), title_evidence(prompt_target=(966, 762))]
                elif mode == 'prompt_lost':
                    seq = [title_evidence(prompt_target=(960, 760)), dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing'), title_evidence(prompt_target=(962, 760)), title_evidence(prompt_target=(964, 762))]
                else:
                    seq = [title_evidence(prompt_target=(960, 760)), not_title, title_evidence(prompt_target=(962, 760)), title_evidence(prompt_target=(964, 762))]
                self.start(patch.object(rt, '_title_screen_evidence', side_effect=seq))
                self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
                self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
                clicks = self.clicks()
                self.assertEqual(len(clicks), 1)
                trace = self.adapter._ok_title_last_prompt_trace
                self.assertEqual(trace['code'], 'ready')
                expected_counts = {'frame_error': 'frame_error', 'prompt_lost': 'prompt_not_ready', 'not_title': 'not_title'}[mode]
                self.assertGreaterEqual(trace['counts'][expected_counts], 1)
                self.assertEqual(trace['stamps'], [3.0, 4.0])
                expected_target = [966, 762] if mode == 'frame_error' else [964, 762]
                self.assertEqual(trace['target'], expected_target)
                self.assertEqual((clicks[0]['x'], clicks[0]['y']), tuple(trace['target']))


    def test_duplicate_frame_same_object_or_same_stamp_is_rejected_and_never_counted(self):
        for mode in ('object', 'stamp_only', 'regressed'):
            with self.subTest(mode=mode):
                self.setUp_fresh()
                first_frame = object()
                calls = [0]
                def next_frame():
                    calls[0] += 1
                    if mode == 'object':
                        self.task.executor._last_frame_time = 20.0 if calls[0] <= 2 else 19.0 + calls[0]
                        return first_frame if calls[0] <= 2 else object()
                    if mode == 'stamp_only':
                        self.task.executor._last_frame_time = 20.0 if calls[0] <= 2 else 19.0 + calls[0]
                        return object()
                    self.task.executor._last_frame_time = 20.0 if calls[0] == 1 else 19.0 if calls[0] == 2 else 19.0 + calls[0]
                    return object()
                self.task.next_frame = next_frame
                self.start(patch.object(rt, '_title_screen_evidence', side_effect=[title_evidence(prompt_target=(960, 760)), title_evidence(prompt_target=(962, 761)), title_evidence(prompt_target=(964, 762))]))
                self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
                self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
                clicks = self.clicks()
                self.assertEqual(len(clicks), 1)
                trace = self.adapter._ok_title_last_prompt_trace
                self.assertGreaterEqual(trace['counts']['duplicate_or_stale'], 1)
                self.assertEqual(trace['code'], 'ready')
                self.assertEqual((clicks[0]['x'], clicks[0]['y']), tuple(trace['target']))
                self.assertNotEqual(trace['stamps'][0], trace['stamps'][1])

    def test_no_valid_capture_stamp_times_out_zero_clicks(self):
        class NoStampTask:
            __module__ = 'src.tasks.ActivityTask'
            executor = SimpleNamespace(feature_set=object(), blocked_by_pause=lambda: False)
            def next_frame(self):
                return object()
        task = NoStampTask()
        self.start(patch.object(rt, '_title_screen_evidence', return_value=title_evidence()))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, task)
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertGreater(trace['counts']['invalid_stamp'], 2)
        self.assertEqual(self.clicks(), [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))

    def test_center_drift_resets_old_candidate_and_latest_stable_center_is_used(self):
        self.stamped([30.0, 31.0, 32.0, 33.0])
        seq = [title_evidence(prompt_target=(960, 760)), title_evidence(prompt_target=(960, 760)),
               title_evidence(prompt_target=(1200, 760)), title_evidence(prompt_target=(1204, 760))]
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=seq))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (1204, 760))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'ready')
        self.assertEqual(trace['stamps'], [32.0, 33.0])
        self.assertEqual(trace['target'], [1204, 760])
        self.assertGreaterEqual(trace['counts']['center_moved'], 1)
        self.assertEqual(self.adapter._ok_title_last_click_receipt['requested_target'], [1204, 760])

    def test_already_in_main_menu_needs_no_prompt_and_sends_no_input(self):
        self.start(patch.object(rt, '_title_screen_evidence', return_value=dict(recognized=False, state='gameplay_guard')))
        self.assertFalse(rt.ensure_title_entered(self.adapter, self.task))
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(self.adapter._ok_title_last_prompt_trace)

    def test_already_clicked_pending_same_pid_never_requires_prompt_or_reclicks(self):
        self.adapter._ok_title_clicked_pid = 88
        self.adapter._ok_title_clicked_hwnd = 101
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=AssertionError('pending click must not OCR prompt')))
        pending = self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        pending.assert_called_once()
        self.assertEqual(self.clicks(), [])
        self.assertIsNone(self.adapter._ok_title_last_prompt_trace)

    def test_new_game_pid_after_pending_old_pid_still_needs_fresh_prompt(self):
        self.adapter._ok_title_clicked_pid = 77
        self.adapter._ok_title_clicked_hwnd = 101
        self.start(patch.object(rt, '_title_screen_evidence', return_value=dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing', prompt_target=None)))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.adapter._ok_title_clicked_pid, 77)


@unittest.skipIf(_MISSING, _MISSING or "")
class T38TitleGateHardeningTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.adapter, self.client, _ = make_adapter()
        self.task = Task()
        self.paused = [False]
        self.task.executor = SimpleNamespace(feature_set=object(), blocked_by_pause=lambda: self.paused[0])
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.f10 = self.start(patch.object(rt, '_f10_pressed', return_value=False))
        self.start(patch('src.daily_flow.modules.pc_ui.read_pc', return_value=SimpleNamespace(page=HOME)))

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def stamped(self, fps):
        source = iter(fps)
        def read():
            stamp, frame = next(source)
            if stamp is not None:
                self.task.executor._last_frame_time = stamp
            return frame
        self.task.next_frame = read

    def clicks(self, client=None):
        return [kw for cmd, kw in (client or self.client).calls if cmd == 'click']

    def non_probe(self, client=None):
        return [name for name in (client or self.client).names() if name != 'ok_probe']

    def assert_zero_inputs(self, client=None, adapter=None):
        adapter = adapter or self.adapter
        client = client or self.client
        self.assertEqual(self.clicks(client), [])
        self.assertEqual([c for c in self.non_probe(client) if c in ('move', 'click', 'key_down', 'key_up', 'mouse_down', 'mouse_up', 'scroll', 'swipe')], [])
        self.assertFalse(getattr(adapter, '_ok_title_clicked_pid', None))
        receipt = getattr(adapter, '_ok_title_last_click_receipt', None)
        self.assertFalse(bool(receipt and receipt.get('rpc_reply_ok')))

    def install_slow_or_pause_probe(self, *, action, requires_receipt=False):
        original = self.client.call
        fired = [False]
        def call(cmd, **kw):
            result = original(cmd, **kw)
            if cmd == 'ok_probe' and self.trigger_probe[0] and not fired[0]:
                receipt = getattr(self.adapter, '_ok_title_last_click_receipt', None)
                if not requires_receipt or (isinstance(receipt, dict) and receipt.get('stage') == 'guard_rejected'):
                    fired[0] = True
                    if action == 'slow':
                        self.now += rt.TITLE_PROMPT_WAIT_TIMEOUT + 0.01
                    elif action == 'pause':
                        self.paused[0] = True
            return result
        self.client.call = call
        return fired

    def test_slow_ocr_crossing_deadline_times_out_before_accepting_second_frame(self):
        self.trigger_probe = [False]
        self.stamped([(10.0, object()), (11.0, object()), (12.0, object())])
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 2:
                self.now += rt.TITLE_PROMPT_WAIT_TIMEOUT + 0.01
            return title_evidence(prompt_target=(950, 760) if calls[0] == 1 else (954, 762))
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assert_zero_inputs()
        self.assertEqual(self.non_probe(), [])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertGreaterEqual(self.now, rt.TITLE_PROMPT_WAIT_TIMEOUT)
        self.assertIsNone(trace['target'])
        self.assertEqual(trace['stable_frames'], 0)
        self.assertEqual(calls[0], 2)
        self.assertEqual(self.clicks(), [])

    def test_slow_final_helper_probe_crossing_deadline_zero_input_zero_reservation(self):
        self.trigger_probe = [False]
        self.stamped([(20.0, object()), (21.0, object()), (22.0, object())])
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=self.arm_trigger_on_evidence_call(2)))
        fired = self.install_slow_or_pause_probe(action='slow')
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertTrue(fired[0])
        self.assert_zero_inputs()
        self.assertEqual(self.non_probe(), [])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertIsNone(trace['target'])
        self.assertFalse(trace['criteria']['center_stable'])
        self.assertGreaterEqual(self.now, rt.TITLE_PROMPT_WAIT_TIMEOUT)
        self.assertNotIn('move', self.client.names())

    def test_pause_during_slow_ocr_cancels_without_click_or_move(self):
        self.trigger_probe = [False]
        self.stamped([(30.0, object()), (31.0, object()), (32.0, object())])
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 2:
                self.paused[0] = True
            return title_evidence(prompt_target=(950, 760) if calls[0] == 1 else (954, 762))
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.assertFalse(rt.ensure_title_entered(self.adapter, self.task))
        self.assert_zero_inputs()
        self.assertEqual(self.non_probe(), [])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'cancelled')
        self.assertIsNone(trace['target'])
        self.assertEqual(calls[0], 2)

    def test_pause_during_final_probe_or_after_driver_creation_never_clicks(self):
        for mode in ('during_final_probe', 'after_driver_created'):
            with self.subTest(mode=mode):
                patch.stopall()
                self.setUp()
                self.trigger_probe = [False]
                self.stamped([(40.0, object()), (41.0, object()), (42.0, object())])
                self.start(patch.object(rt, '_title_screen_evidence', side_effect=self.arm_trigger_on_evidence_call(2)))
                if mode == 'during_final_probe':
                    self.install_slow_or_pause_probe(action='pause')
                    self.assertFalse(rt.ensure_title_entered(self.adapter, self.task))
                    self.assertTrue(self.trigger_probe[0])
                    self.assert_zero_inputs()
                    self.assertEqual(self.non_probe(), [])
                    trace = self.adapter._ok_title_last_prompt_trace
                    self.assertEqual(trace['code'], 'cancelled')
                    self.assertIsNone(trace['target'])
                else:
                    original_new = self.adapter._new
                    def paused_new(estate=False):
                        driver = original_new(estate)
                        self.paused[0] = True
                        return driver
                    with patch.object(self.adapter, '_new', side_effect=paused_new):
                        with self.assertRaisesRegex(RuntimeError, '暂停'):
                            rt.ensure_title_entered(self.adapter, self.task)
                    self.assert_zero_inputs()
                    self.assertEqual(self.non_probe(), [])
                    trace = self.adapter._ok_title_last_prompt_trace
                    self.assertEqual(trace['code'], 'cancelled')
                    self.assertEqual(trace.get('aborted_stage'), 'after_driver')

    def test_slow_probe_immediately_before_atomic_reservation_zero_click_zero_reservation(self):
        self.trigger_probe = [False]
        self.stamped([(50.0, object()), (51.0, object()), (52.0, object())])
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=self.arm_trigger_on_evidence_call(2)))
        fired = self.install_slow_or_pause_probe(action='slow', requires_receipt=True)
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertTrue(fired[0])
        self.assertEqual(self.clicks(), [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertEqual(trace.get('aborted_stage'), 'reserve')
        receipt = self.adapter._ok_title_last_click_receipt
        self.assertEqual(receipt['stage'], 'guard_rejected')
        self.assertFalse(receipt['rpc_reply_ok'])
        self.assertLessEqual(self.non_probe().count('move'), 1)
        self.assertNotIn('click', self.client.names())

    def test_pause_immediately_before_atomic_reservation_zero_click_zero_reservation(self):
        self.trigger_probe = [False]
        self.stamped([(60.0, object()), (61.0, object()), (62.0, object())])
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=self.arm_trigger_on_evidence_call(2)))
        fired = self.install_slow_or_pause_probe(action='pause', requires_receipt=True)
        with self.assertRaisesRegex(RuntimeError, '暂停'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertTrue(fired[0])
        self.assertEqual(self.clicks(), [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'cancelled')
        self.assertEqual(trace.get('aborted_stage'), 'reserve')
        receipt = self.adapter._ok_title_last_click_receipt
        self.assertEqual(receipt['stage'], 'guard_rejected')
        self.assertFalse(receipt['rpc_reply_ok'])
        self.assertNotIn('click', self.client.names())

    def test_f10_raised_after_prompt_ready_before_driver_gate_zero_input_zero_reservation(self):
        self.trigger_probe = [False]
        self.stamped([(70.0, object()), (71.0, object()), (72.0, object())])
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=self.arm_trigger_on_evidence_call(2)))
        original_new = self.adapter._new
        def f10_new(estate=False):
            driver = original_new(estate)
            self.f10.return_value = True
            return driver
        with patch.object(self.adapter, '_new', side_effect=f10_new):
            with self.assertRaisesRegex(RuntimeError, 'F10'):
                rt.ensure_title_entered(self.adapter, self.task)
        self.assert_zero_inputs()
        self.assertEqual(self.non_probe(), [])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'safety_stop')
        self.assertEqual(trace.get('aborted_stage'), 'after_driver')

    def test_unknown_or_failed_initial_probe_stops_before_prompt_waiting_zero_inputs(self):
        for mode in ('raise', 'none', 'list', 'error', 'missing_pid', 'zero_pid', 'zero_hwnd', 'bad_pid', 'bool_pid', 'bad_hwnd'):
            with self.subTest(mode=mode):
                patch.stopall()
                self.setUp()
                self.start(patch.object(rt, '_title_screen_evidence', return_value=title_evidence()))
                original = self.client.call
                def bad_probe(cmd, **kw):
                    if cmd == 'ok_probe':
                        if mode == 'raise':
                            raise OSError('private rpc text')
                        if mode == 'none': return None
                        if mode == 'list': return []
                        if mode == 'error': return {'error': 'private error', 'game_pid': 88, 'hwnd': 101}
                        if mode == 'missing_pid': return {'hwnd': 101}
                        if mode == 'zero_pid': return {'game_pid': 0, 'hwnd': 101}
                        if mode == 'zero_hwnd': return {'game_pid': 88, 'hwnd': 0}
                        if mode == 'bad_pid': return {'game_pid': 'bad', 'hwnd': 101}
                        if mode == 'bool_pid': return {'game_pid': True, 'hwnd': 101}
                        if mode == 'bad_hwnd': return {'game_pid': 88, 'hwnd': 'x'}
                    return original(cmd, **kw)
                self.client.call = bad_probe
                with self.assertRaises(RuntimeError) as error:
                    rt.ensure_title_entered(self.adapter, self.task)
                self.assertNotIn('private', str(error.exception))
                self.assert_zero_inputs()
                self.assertEqual(self.non_probe(), [])
                self.assertIsNone(self.adapter._ok_title_last_prompt_trace)
                self.assertNotIn('move', self.client.names())

    def test_window_switch_after_prompt_ready_before_driver_or_at_reservation_zero_click(self):
        for mode in ('before_driver', 'at_reserve'):
            with self.subTest(mode=mode):
                patch.stopall()
                self.setUp()
                self.trigger_probe = [False]
                self.stamped([(80.0, object()), (81.0, object()), (82.0, object())])
                self.start(patch.object(rt, '_title_screen_evidence', side_effect=self.arm_trigger_on_evidence_call(2)))
                if mode == 'before_driver':
                    original_new = self.adapter._new
                    def moved_new(estate=False):
                        self.client.state['game_pid'] = 99
                        self.client.state['hwnd'] = 202
                        self.client.state['match_hwnds'] = [202]
                        return original_new(estate)
                    with patch.object(self.adapter, '_new', side_effect=moved_new):
                        with self.assertRaises(RuntimeError):
                            rt.ensure_title_entered(self.adapter, self.task)
                    self.assert_zero_inputs()
                    self.assertEqual(self.non_probe(), [])
                    trace = self.adapter._ok_title_last_prompt_trace
                    self.assertEqual(trace['code'], 'safety_stop')
                    self.assertIsNone(trace['target'])
                else:
                    original = self.client.call
                    fired = [False]
                    def moved_probe(cmd, **kw):
                        receipt = getattr(self.adapter, '_ok_title_last_click_receipt', None)
                        if cmd == 'ok_probe' and not fired[0] and isinstance(receipt, dict) and receipt.get('stage') == 'guard_rejected':
                            fired[0] = True
                            self.client.state['game_pid'] = 99
                            self.client.state['hwnd'] = 202
                        return original(cmd, **kw)
                    self.client.call = moved_probe
                    with self.assertRaises(RuntimeError):
                        rt.ensure_title_entered(self.adapter, self.task)
                    self.assertTrue(fired[0])
                    self.assertEqual(self.clicks(), [])
                    self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
                    trace = self.adapter._ok_title_last_prompt_trace
                    self.assertEqual(trace['code'], 'safety_stop')
                    self.assertEqual(trace.get('aborted_stage'), 'reserve')
                    receipt = self.adapter._ok_title_last_click_receipt
                    self.assertEqual(receipt['stage'], 'guard_rejected')
                    self.assertNotIn('click', self.client.names())

    def test_repeated_object_with_newer_stamp_advances_high_water_so_stale_B11_C12_never_pass(self):
        # A@10 initial; same object A@20 must advance high-water to 20 before duplicate rejection.
        # Then B@11 and C@12 are stale; zero click/reservation/timeout without two fresh ready frames.
        frames = [object(), object(), object()]
        fps = iter([(10.0, frames[0]), (20.0, frames[0]), (11.0, frames[1]), (12.0, frames[2])])
        def read():
            stamp, frame = next(fps)
            self.task.executor._last_frame_time = stamp
            return frame
        self.task.next_frame = read
        self.trigger_probe = [False]
        ready = title_evidence(prompt_target=(950, 760))
        ev = self.start(patch.object(rt, '_title_screen_evidence', return_value=ready))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assert_zero_inputs()
        self.assertEqual(self.non_probe(), [])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertGreaterEqual(trace['counts']['repeated_frame'], 1)
        self.assertGreaterEqual(trace['counts']['duplicate_or_stale'], 2)
        self.assertEqual(ev.call_count, 1)
        self.assertIsNone(trace['target'])

    def test_after_A10_A20_B11_C12_requires_two_new_ready_frames_above_high_water(self):
        frames = [object() for _ in range(5)]
        fps = iter([(10.0, frames[0]), (20.0, frames[0]), (11.0, frames[1]), (12.0, frames[2]), (21.0, frames[3]), (22.0, frames[4])])
        def read():
            stamp, frame = next(fps)
            self.task.executor._last_frame_time = stamp
            return frame
        self.task.next_frame = read
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            return title_evidence(prompt_target=(950 + calls[0], 760 + calls[0]))
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual(len(clicks), 1)
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'ready')
        self.assertEqual(trace['stamps'], [21.0, 22.0])
        self.assertEqual(trace['target'], [953, 763])
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (953, 763))
        self.assertEqual(calls[0], 3)  # only A initial, then D and E after B/C rejected before OCR
        self.assertGreaterEqual(trace['counts']['repeated_frame'], 1)
        self.assertGreaterEqual(trace['counts']['duplicate_or_stale'], 2)
        self.assertEqual(self.adapter._ok_title_clicked_pid, 88)

    def arm_trigger_on_evidence_call(self, number):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == number:
                self.trigger_probe[0] = True
            return title_evidence(prompt_target=(950, 760) if calls[0] == 1 else (954, 762))
        return evidence

    def test_t39_seed_A_ready_ignored_only_one_B_frame_after_bind_then_disappear_zero_click_zero_reservation(self):
        # Initial A is title+prompt ready and is ignored as a candidate. After binding only one
        # fresh ready frame B is seen; prompt disappears. Timeout with zero move/click/reservation.
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 1:
                return title_evidence(prompt_target=(950, 760))
            if calls[0] == 2:
                return title_evidence(prompt_target=(960, 762))
            return dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing', prompt_target=None)
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assert_zero_inputs()
        self.assertEqual(self.non_probe(), [])
        self.assertEqual(self.clicks(), [])
        self.assertFalse(getattr(self.adapter, '_ok_title_clicked_pid', None))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertIsNone(trace['target'])
        self.assertEqual(trace['stable_frames'], 0)
        self.assertFalse(trace['criteria']['center_stable'])
        self.assertTrue(trace['seed_ignored'])
        self.assertEqual(trace['counts']['seed_prompt_ignored'], 1)
        self.assertNotIn('stamps', trace)
        self.assertGreaterEqual(calls[0], 2)
        self.assertGreaterEqual(self.now, rt.TITLE_PROMPT_WAIT_TIMEOUT)
        self.assertEqual(self.task.executor._last_frame_time, trace['counts']['frames'] + 1)
        self.assertGreaterEqual(trace['counts']['prompt_not_ready'], 2)

    def test_t39_seed_A_plus_two_fresh_ready_frames_after_bind_clicks_latest_only_once(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 1:
                return title_evidence(prompt_target=(950, 760))
            if calls[0] == 2:
                return title_evidence(prompt_target=(960, 762))
            if calls[0] == 3:
                return title_evidence(prompt_target=(964, 765))
            return dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing', prompt_target=None)
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (964, 765))
        self.assertEqual(self.adapter._ok_title_last_click_receipt['requested_target'], [964, 765])
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'ready')
        self.assertEqual(trace['stamps'], [2.0, 3.0])
        self.assertEqual(trace['target'], [964, 765])
        self.assertEqual(trace['frames'], [1, 2])
        self.assertTrue(trace['seed_ignored'])
        self.assertEqual(trace['counts']['seed_prompt_ignored'], 1)
        self.assertEqual(calls[0], 3)
        self.assertEqual(self.adapter._ok_title_clicked_pid, 88)
        self.assertEqual(self.non_probe().count('move'), 1)
        self.assertEqual(self.non_probe().count('click'), 1)


def wake_evidence(**overrides):
    evidence = {'recognized': True, 'state': 'title', 'prompt_ready': False, 'prompt_reason': 'missing',
                'prompt_target': None, 'prompt_candidates': 0, 'right_edge': 5, 'diagnostics': 3,
                'title_hits': 1, 'wake_ready': True, 'wake_reason': 'ready', 'wake_target_clear': True}
    evidence.update(overrides)
    return evidence


@unittest.skipIf(_MISSING, _MISSING or "")
class T46StaticWakeTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.adapter, self.client, _ = make_adapter()
        self.task = Task()
        self.task.executor = SimpleNamespace(feature_set=object(), blocked_by_pause=lambda: False)
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.f10 = self.start(patch.object(rt, '_f10_pressed', return_value=False))
        self.start(patch('src.daily_flow.modules.pc_ui.read_pc', return_value=SimpleNamespace(page=HOME)))

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def clicks(self):
        return [kw for cmd, kw in self.client.calls if cmd == 'click']

    def inputs(self):
        return [name for name in self.client.names() if name in ('move', 'click', 'key_down', 'key_up', 'mouse_down', 'mouse_up', 'scroll', 'swipe')]

    def test_pure_wake_boxes_need_clean_menu_legal_anchors_and_clear_blank_point(self):
        clean = rt._title_wake_from_boxes(static_title_boxes(), {'prompt_ready': False, 'prompt_candidates': 0}, rt.TITLE_ENTRY_CENTER)
        self.assertTrue(clean['wake_ready'])
        self.assertTrue(clean['wake_target_clear'])
        popup = static_title_boxes() + [prompt_box('系统提示：连接已断开', 700, 600, 500, 40, 1.0)]
        self.assertFalse(rt._title_wake_from_boxes(popup, {'prompt_ready': False, 'prompt_candidates': 0}, rt.TITLE_ENTRY_CENTER)['wake_ready'])
        cover = static_title_boxes() + [prompt_box('维护公告', 900, 640, 200, 40, 1.0)]
        self.assertFalse(rt._title_wake_from_boxes(cover, {'prompt_ready': False, 'prompt_candidates': 0}, rt.TITLE_ENTRY_CENTER)['wake_target_clear'])
        prompt_candidate = rt._title_wake_from_boxes(static_title_boxes(), {'prompt_ready': False, 'prompt_candidates': 1}, rt.TITLE_ENTRY_CENTER)
        self.assertFalse(prompt_candidate['wake_ready'])
        self.assertFalse(rt._title_wake_ready(wake_evidence(prompt_candidates=1)))
        self.assertFalse(rt._title_wake_ready(wake_evidence(wake_ready=False)))
        self.assertFalse(rt._title_wake_ready(wake_evidence(popup=True)))
        self.assertFalse(rt._title_wake_ready(title_evidence()))

    def test_real_ocr_static_title_gets_wake_ready_but_direct_prompt_does_not(self):
        import numpy as np
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[..., 0] = np.arange(1920, dtype=np.uint8)[None, :]
        class EvidenceTask:
            executor = SimpleNamespace(feature_set=None)
            def __init__(self, boxes): self.boxes = boxes
            def ocr(self, **kwargs): return self.boxes
        static = rt._title_screen_evidence(frame, EvidenceTask(static_title_boxes()))
        self.assertTrue(static['recognized'])
        self.assertTrue(static['wake_ready'])
        self.assertTrue(static['wake_target_clear'])
        with_prompt = rt._title_screen_evidence(frame, EvidenceTask(static_title_boxes() + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]))
        self.assertTrue(with_prompt['prompt_ready'])
        self.assertFalse(with_prompt['wake_ready'])
        with_popup = rt._title_screen_evidence(frame, EvidenceTask(static_title_boxes() + [prompt_box('错误对话框', 700, 500, 300, 40, 1.0)]))
        self.assertTrue(with_popup['recognized'])
        self.assertFalse(with_popup['wake_ready'])

    def test_unwoken_static_title_wakes_once_then_two_fresh_prompt_frames_confirm_once(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] <= 3:
                return wake_evidence()
            if calls[0] == 4:
                return title_evidence(prompt_target=(960, 763))
            if calls[0] == 5:
                return title_evidence(prompt_target=(964, 765))
            return dict(recognized=False, state='gameplay_guard')
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual([(kw['x'], kw['y']) for kw in clicks], [(960, 660), (964, 765)])
        self.assertEqual(self.inputs(), ['move', 'click', 'move', 'click'])
        wake_receipt = self.adapter._ok_title_last_wake_receipt
        confirm_receipt = self.adapter._ok_title_last_click_receipt
        self.assertEqual((wake_receipt['action'], wake_receipt['requested_target'], wake_receipt['stage']), ('title_wake', [960, 660], 'rpc_accepted'))
        self.assertEqual((confirm_receipt['action'], confirm_receipt['requested_target'], confirm_receipt['stage']), ('title_entry', [964, 765], 'rpc_accepted'))
        self.assertEqual((self.adapter._ok_title_wake_clicked_pid, self.adapter._ok_title_wake_clicked_hwnd), (88, 101))
        self.assertEqual((self.adapter._ok_title_clicked_pid, self.adapter._ok_title_clicked_hwnd), (88, 101))
        self.assertEqual((self.adapter._ok_title_entered_pid, calls[0]), (88, 5))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'ready')
        self.assertTrue(trace['wake']['sent'])
        self.assertEqual(trace['wake']['stamps'], [2.0, 3.0])
        self.assertEqual(trace['stamps'], [4.0, 5.0])
        self.assertEqual(trace['target'], [964, 765])
        self.assertEqual(self.adapter._ok_title_last_wake_trace['target'], [960, 660])

    def test_existing_prompt_confirms_directly_without_wake(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 1:
                return title_evidence(prompt_target=(950, 760))
            if calls[0] == 2:
                return title_evidence(prompt_target=(960, 763))
            if calls[0] == 3:
                return title_evidence(prompt_target=(963, 764))
            return wake_evidence()
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual([(kw['x'], kw['y']) for kw in clicks], [(963, 764)])
        self.assertNotIn('title_wake', [kw.get('action') for kw in clicks])
        self.assertIsNone(self.adapter._ok_title_last_wake_receipt)
        self.assertIsNone(self.adapter._ok_title_wake_clicked_pid)
        self.assertEqual(self.adapter._ok_title_last_click_receipt['action'], 'title_entry')
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['stamps'], [2.0, 3.0])
        self.assertEqual(trace['target'], [963, 764])
        self.assertEqual(trace['wake']['sent'] if 'wake' in trace else False, False)

    def test_after_wake_absent_prompt_repeated_call_never_replays_wake_or_confirms(self):
        self.start(patch.object(rt, '_title_screen_evidence', return_value=wake_evidence()))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        clicks = self.clicks()
        self.assertEqual([(kw['x'], kw['y']) for kw in clicks], [(960, 660)])
        self.assertEqual(self.adapter._ok_title_wake_clicked_pid, 88)
        self.assertEqual(self.adapter._ok_title_wake_clicked_hwnd, 101)
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertEqual(self.adapter._ok_title_last_wake_receipt['action'], 'title_wake')
        first_now = self.now
        self.assertGreaterEqual(first_now, rt.TITLE_PROMPT_WAIT_TIMEOUT)
        # Second call same PID: wake stage already reserved; it may look for prompt
        # but must not send another wake or confirmation click/reservation.
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual([(kw['x'], kw['y']) for kw in self.clicks()], [(960, 660)])
        self.assertEqual(self.adapter._ok_title_wake_clicked_pid, 88)
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertNotIn('title_entry', [kw.get('action') for kw in self.clicks()])

    def test_wake_then_immediate_world_transition_uses_original_verification_no_confirm_click(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] <= 3:
                return wake_evidence()
            return dict(recognized=False, state='gameplay_guard', prompt_ready=False)
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        wait = self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        wait.assert_called_once()
        clicks = self.clicks()
        self.assertEqual([(kw['x'], kw['y']) for kw in clicks], [(960, 660)])
        self.assertEqual(self.adapter._ok_title_last_wake_receipt['action'], 'title_wake')
        self.assertIsNone(self.adapter._ok_title_last_click_receipt)
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertEqual(self.adapter._ok_title_wake_clicked_pid, 88)
        self.assertEqual(self.adapter._ok_title_entered_pid, 88)
        self.assertEqual(self.client.names().count('ok_probe') > 0, True)
        self.assertGreaterEqual(calls[0], 4)
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'wake_transition')
        self.assertTrue(trace['wake']['sent'])
        self.assertEqual(self.adapter._ok_title_last_wake_receipt['stage'], 'rpc_accepted')

    def test_no_prompt_popup_or_occlusion_never_wakes_and_never_clicks(self):
        bad_cases = [
            wake_evidence(prompt_candidates=1, prompt_ready=False, wake_ready=False),
            wake_evidence(popup=True, wake_ready=False, wake_reason='popup'),
            wake_evidence(wake_ready=False, wake_reason='unexpected_ui'),
            wake_evidence(wake_target_clear=False, wake_ready=False, wake_reason='wake_point_over_text'),
            dict(recognized=True, state='title', prompt_ready=False, prompt_reason='missing'),
            dict(recognized=False, state='dark_or_flat', prompt_ready=False),
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                patch.stopall(); self.setUp()
                self.start(patch.object(rt, '_title_screen_evidence', return_value=bad))
                if bad.get('recognized'):
                    with self.assertRaises(RuntimeError):
                        rt.ensure_title_entered(self.adapter, self.task)
                else:
                    self.assertFalse(rt.ensure_title_entered(self.adapter, self.task))
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.inputs(), [])
                self.assertIsNone(getattr(self.adapter, '_ok_title_wake_clicked_pid', None))
                self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))

    def test_wake_occluded_probe_or_popup_after_clean_frame_never_wakes(self):
        for mode in ('occluded_now', 'popup_later', 'window_changed'):
            with self.subTest(mode=mode):
                patch.stopall(); self.setUp()
                calls = [0]
                def evidence(frame, task):
                    calls[0] += 1
                    if calls[0] == 1:
                        return wake_evidence()
                    if calls[0] == 2:
                        return wake_evidence()
                    if mode == 'popup_later':
                        return wake_evidence(popup=True, wake_ready=False, wake_reason='popup')
                    if mode == 'occluded_now':
                        return wake_evidence()
                    self.client.state['hwnd'] = 202
                    return wake_evidence()
                if mode == 'occluded_now':
                    self.client.state['point_clear'] = False
                self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
                with self.assertRaises(RuntimeError):
                    rt.ensure_title_entered(self.adapter, self.task)
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.inputs(), [])
                self.assertIsNone(getattr(self.adapter, '_ok_title_wake_clicked_pid', None))
                self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))

    def test_wake_reservation_is_separate_atomic_same_pid_no_reentry_confirm_still_allowed(self):
        adapter, client, _ = make_adapter()
        first = adapter._new(False)
        first._ok_title_entry_gate = None
        self.assertTrue(first._reserve_title_dispatch('title_wake'))
        self.assertEqual((adapter._ok_title_wake_clicked_pid, adapter._ok_title_wake_clicked_hwnd), (88, 101))
        self.assertIsNone(adapter._ok_title_clicked_pid)
        second = adapter._new(False)
        with self.assertRaisesRegex(RuntimeError, '唤醒点击已预留'):
            second._reserve_title_dispatch('title_wake')
        self.assertEqual(adapter._ok_title_wake_clicked_pid, 88)
        # Confirmation stage has its own same-PID reservation.
        self.assertTrue(first._reserve_title_dispatch('title_entry'))
        self.assertEqual((adapter._ok_title_clicked_pid, adapter._ok_title_clicked_hwnd), (88, 101))
        with self.assertRaisesRegex(RuntimeError, '点击已预留'):
            second._reserve_title_dispatch('title_entry')

    def test_wake_rpc_failure_keeps_wake_reservation_sanitized_and_never_replays(self):
        self.start(patch.object(rt, '_title_screen_evidence', return_value=wake_evidence()))
        original = self.client.call
        attempts = ['private wake rpc detail']
        def call(cmd, **kw):
            if cmd == 'click':
                attempts.append(cmd)
                raise OSError('private wake rpc detail')
            return original(cmd, **kw)
        self.client.call = call
        with self.assertRaises(RuntimeError) as error:
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertNotIn('private', str(error.exception))
        receipt = self.adapter._ok_title_last_wake_receipt
        self.assertEqual((receipt['action'], receipt['stage'], receipt['rpc_reply_ok']), ('title_wake', 'rpc_failed', False))
        self.assertEqual(self.adapter._ok_title_wake_clicked_pid, 88)
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertEqual(attempts, ['private wake rpc detail', 'click'])
        # Even after the RPC failure the same PID wake stage stays reserved; a
        # later call may only wait for a prompt and can never replay the wake.
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(attempts, ['private wake rpc detail', 'click'])
        self.assertEqual(self.adapter._ok_title_wake_clicked_pid, 88)
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertIsNone(self.adapter._ok_title_last_click_receipt)

    def test_already_woke_earlier_pid_then_existing_prompt_confirms_without_any_second_wake(self):
        self.adapter._ok_title_wake_clicked_pid = 88
        self.adapter._ok_title_wake_clicked_hwnd = 101
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 1:
                return title_evidence(prompt_target=(955, 762))
            if calls[0] == 2:
                return title_evidence(prompt_target=(958, 763))
            if calls[0] == 3:
                return title_evidence(prompt_target=(961, 764))
            return wake_evidence()
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual([(kw['x'], kw['y']) for kw in clicks], [(961, 764)])
        self.assertEqual(self.adapter._ok_title_last_click_receipt['action'], 'title_entry')
        self.assertEqual(self.adapter._ok_title_wake_clicked_pid, 88)
        self.assertIsNone(self.adapter._ok_title_last_wake_receipt)
        self.assertEqual(self.adapter._ok_title_last_prompt_trace['stamps'], [2.0, 3.0])

    def test_t49_real_log1219_complete_copy_accepted_and_variants_reject_substrings_or_bad_regions(self):
        real = [
            prompt_box('16+', 1716, 90, 50, 30, 1.0),
            prompt_box('适龄提示', 1780, 90, 80, 30, 0.99),
            prompt_box('公告', 1832, 256, 50, 32, 1.0),
            prompt_box('设置', 1832, 357, 50, 30, 1.0),
            prompt_box('钱之城', 737, 424, 420, 146, 0.81),
            prompt_box('登出', 1827, 452, 56, 37, 1.0),
            prompt_box('修复', 1830, 556, 52, 32, 1.0),
            prompt_box('批准文号:国新出审(2025)2489号出版物号:ISBN978-7-498-16063-8', 686, 985, 544, 20, 1.0),
            prompt_box('退出', 1830, 981, 52, 30, 1.0),
            prompt_box('版本号：1.0.0.36', 1620, 1040, 220, 24, 1.0),
            prompt_box('著作权人:上海乐元素世界科技有限公司出版单位上海双盟网络科技有限公司', 656, 1009, 606, 19, 0.99),
        ]
        prompt = {'prompt_ready': False, 'prompt_candidates': 0}
        ok = rt._title_wake_from_boxes(real, prompt, rt.TITLE_ENTRY_CENTER)
        self.assertTrue(ok['wake_ready'], ok)
        self.assertTrue(ok['wake_target_clear'])
        # Actual logged OCR variants among real complete samples are title-region exact variants.
        for title_variant in ('白银之城', '白钱之城', '银之城', '银城', '钱之城'):
            boxes = [prompt_box(title_variant, 737, 424, 420, 146, .9)] + real[1:]
            self.assertTrue(rt._title_wake_from_boxes(boxes, prompt, rt.TITLE_ENTRY_CENTER)['wake_ready'], title_variant)
        clean = static_title_boxes()
        # Substrings/fake overlay/truncated or extended legal copy never pass as explicit anchors.
        for bad_name in ('是否退出白银之城？', '退出白银之城', '公告栏', '设置按钮', '退出提示', '批准文号', '著作权人',
                         '批准文号:国新出审(2025)2489号出版物号:ISBN978-7-498-16063-8（作废）', '版本号：1.0.0.36测试'):
            with self.subTest(bad_name=bad_name):
                boxes = clean + [prompt_box(bad_name, 1700, 600 if '白银' in bad_name or '退出' in bad_name else 1040, 300, 30, 1.0)]
                self.assertFalse(rt._title_wake_from_boxes(boxes, prompt, rt.TITLE_ENTRY_CENTER)['wake_ready'])
        # Overlay question above right menu while button OCR has no text: only title/legal/age remain, no menu anchors.
        overlay_only = [b for b in real if b.name not in rt.TITLE_WAKE_MENU_TEXTS] + [prompt_box('是否退出白银之城？', 1630, 500, 260, 40, 1.0)]
        overlay_result = rt._title_wake_from_boxes(overlay_only, prompt, rt.TITLE_ENTRY_CENTER)
        self.assertFalse(overlay_result['wake_ready'])
        self.assertEqual(overlay_result['wake_reason'], 'unexpected_ui_or_region')
        # Complete copy in an abnormal region is rejected even though the string itself is known.
        for idx, bad_geometry in ((0, (900, 60, 60, 30)), (1, (900, 100, 120, 30)),
                                  (2, (900, 300, 60, 32)), (4, (100, 100, 420, 146)),
                                  (7, (200, 500, 544, 20)), (9, (900, 300, 220, 24)),
                                  (10, (200, 500, 606, 19))):
            with self.subTest(idx=idx):
                boxes = list(real)
                x, y, w, h = bad_geometry
                boxes[idx] = prompt_box(real[idx].name, x, y, w, h, real[idx].confidence)
                self.assertFalse(rt._title_wake_from_boxes(boxes, prompt, rt.TITLE_ENTRY_CENTER)['wake_ready'])
        # OCR full frame with overlay text: static title can still be recognized, but never wake-ready.
        import numpy as np
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[..., 0] = np.arange(1920, dtype=np.uint8)[None, :]
        class EvidenceTask:
            executor = SimpleNamespace(feature_set=None)
            def ocr(self, **kwargs): return real + [prompt_box('是否退出白银之城？', 1630, 500, 260, 40, 1.0)]
        ev = rt._title_screen_evidence(frame, EvidenceTask())
        self.assertTrue(ev['recognized'])
        self.assertFalse(ev['wake_ready'])
        self.assertEqual(ev['wake_reason'], 'unexpected_ui_or_region')
        overlay_no_menus_task = EvidenceTask()
        overlay_no_menus_task.ocr = lambda **kw: overlay_only
        ev2 = rt._title_screen_evidence(frame, overlay_no_menus_task)
        self.assertFalse(ev2['wake_ready'])

    def test_t49_seen_valid_prompt_single_frame_latches_across_timeout_and_blocks_next_call_static_wake(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 1:
                return wake_evidence()
            if calls[0] == 2:
                return title_evidence(prompt_target=(960, 763))
            return wake_evidence()
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.inputs(), [])
        self.assertIsNone(getattr(self.adapter, '_ok_title_wake_clicked_pid', None))
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertEqual((self.adapter._ok_title_prompt_seen_pid, self.adapter._ok_title_prompt_seen_hwnd), (88, 101))
        self.assertEqual(self.adapter._ok_title_last_prompt_trace['code'], 'timeout')
        self.assertEqual(self.adapter._ok_title_last_prompt_trace['counts']['prompt_seen_latched'], 1)
        self.assertNotIn('move', self.client.names())
        first_calls = calls[0]
        self.assertGreater(first_calls, 2)
        # Second call same PID/HWND: latched valid prompt permanently blocks fallback wake,
        # even though every fresh frame now looks like a clean static unwoken title.
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertGreater(calls[0], first_calls)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.inputs(), [])
        self.assertIsNone(getattr(self.adapter, '_ok_title_wake_clicked_pid', None))
        self.assertIsNone(getattr(self.adapter, '_ok_title_clicked_pid', None))
        self.assertEqual(self.adapter._ok_title_last_prompt_trace['code'], 'timeout')
        self.assertEqual(self.adapter._ok_title_last_prompt_trace['counts'].get('wake_frames', 0), 0)
        self.assertNotIn('title_wake', self.client.names())

    def test_t49_prebinding_other_window_prompt_seed_not_latch_or_clickable_then_new_window_wakes_confirms(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 1:
                # Seed comes from old window A before binding; binding probe will see B.
                self.client.state['game_pid'] = 99
                self.client.state['hwnd'] = 202
                self.client.state['match_hwnds'] = [202]
                return title_evidence(prompt_target=(950, 760))
            if calls[0] in (2, 3):
                return wake_evidence()
            if calls[0] == 4:
                return title_evidence(prompt_target=(964, 765))
            if calls[0] == 5:
                return title_evidence(prompt_target=(966, 766))
            return wake_evidence()
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        self.start(patch.object(rt, '_wait_after_title_click', return_value='home'))
        self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
        clicks = self.clicks()
        self.assertEqual([(kw['x'], kw['y']) for kw in clicks], [(960, 660), (966, 766)])
        self.assertEqual((self.adapter._ok_title_wake_clicked_pid, self.adapter._ok_title_wake_clicked_hwnd), (99, 202))
        self.assertEqual((self.adapter._ok_title_clicked_pid, self.adapter._ok_title_clicked_hwnd), (99, 202))
        self.assertEqual((self.adapter._ok_title_prompt_seen_pid, self.adapter._ok_title_prompt_seen_hwnd), (99, 202))
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['stamps'], [4.0, 5.0])
        self.assertEqual(trace['target'], [966, 766])
        self.assertEqual(calls[0], 5)

    def test_t49_confirm_reservation_race_mid_helper_blocks_wake_with_zero_input(self):
        calls = [0]
        def evidence(frame, task):
            calls[0] += 1
            if calls[0] == 3:
                # Concurrent confirm reservation appears after wake first candidate.
                self.adapter._ok_title_clicked_pid = 88
                self.adapter._ok_title_clicked_hwnd = 101
            return wake_evidence()
        self.start(patch.object(rt, '_title_screen_evidence', side_effect=evidence))
        with self.assertRaisesRegex(RuntimeError, 'CLICKTOSTART'):
            rt.ensure_title_entered(self.adapter, self.task)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.inputs(), [])
        self.assertIsNone(getattr(self.adapter, '_ok_title_wake_clicked_pid', None))
        self.assertIsNone(getattr(self.adapter, '_ok_title_last_wake_receipt', None))
        self.assertIsNone(getattr(self.adapter, '_ok_title_last_click_receipt', None))
        self.assertEqual(self.adapter._ok_title_clicked_pid, 88)
        trace = self.adapter._ok_title_last_prompt_trace
        self.assertEqual(trace['code'], 'timeout')
        self.assertGreaterEqual(trace['counts'].get('wake_blocked_by_seen_prompt_or_confirm', 0), 1)
        self.assertEqual(self.adapter._ok_title_last_wake_trace, None)

    def test_t49_wake_atomic_reservation_lock_rechecks_seen_prompt_confirm_pending_and_entered(self):
        for mode in ('seen_prompt', 'confirm_pending', 'entered'):
            with self.subTest(mode=mode):
                adapter, client, _ = make_adapter()
                if mode == 'seen_prompt':
                    adapter._ok_title_prompt_seen_pid, adapter._ok_title_prompt_seen_hwnd = 88, 101
                elif mode == 'confirm_pending':
                    adapter._ok_title_clicked_pid, adapter._ok_title_clicked_hwnd = 88, 101
                else:
                    adapter._ok_title_entered_pid = 88
                driver = adapter._new(False)
                before = len(client.calls)
                with self.assertRaises(RuntimeError):
                    driver._reserve_title_dispatch(rt.TITLE_WAKE_ACTION)
                self.assertIsNone(getattr(adapter, '_ok_title_wake_clicked_pid', None))
                self.assertIsNone(getattr(adapter, '_ok_title_wake_clicked_hwnd', None))
                self.assertEqual([name for name, _ in client.calls[before:]], [])
                self.assertEqual([name for name in client.names() if name != 'ok_probe'], [])
        adapter, _, _ = make_adapter()
        adapter._ok_title_prompt_seen_pid, adapter._ok_title_prompt_seen_hwnd = 88, 101
        self.assertIsNotNone(rt._title_wake_block_reason(adapter, 88, 101))
        self.assertIsNone(rt._title_wake_block_reason(adapter, 99, 101))
        self.assertIsNone(rt._title_wake_block_reason(adapter, 88, 202))

    def test_t49_existing_confirm_pending_already_entered_never_wakes(self):
        for entered in (None, 88):
            with self.subTest(entered=entered):
                patch.stopall(); self.setUp()
                self.adapter._ok_title_clicked_pid, self.adapter._ok_title_clicked_hwnd = 88, 101
                self.adapter._ok_title_entered_pid = entered
                self.start(patch.object(rt, '_title_screen_evidence', side_effect=AssertionError('pending/entered must not OCR/wake')))
                if entered == 88:
                    self.assertFalse(rt.ensure_title_entered(self.adapter, self.task))
                else:
                    pending = self.start(patch.object(rt, '_wait_pending_title_click', return_value='home'))
                    self.assertTrue(rt.ensure_title_entered(self.adapter, self.task))
                    pending.assert_called_once()
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.inputs(), [])
                self.assertIsNone(getattr(self.adapter, '_ok_title_wake_clicked_pid', None))
                self.assertIsNone(getattr(self.adapter, '_ok_title_last_wake_receipt', None))


@unittest.skipIf(_MISSING, _MISSING or "")
class T57AutoEntryTests(unittest.TestCase):
    def setUp(self):
        self.adapter, self.client, _ = make_adapter()
        self.now = 100.0
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.world_set = set()
        self.world_calls = []
        self.real_world_hud = rt._auto_entry_world_hud
        def hud(frame, features):
            self.world_calls.append(frame)
            return frame in self.world_set
        self.start(patch.object(rt, '_auto_entry_world_hud', side_effect=hud))

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def run_worker(self, frames, boxes, *, session_id=2, **kw):
        self.frames = list(frames)
        self.boxes = boxes if callable(boxes) else list(boxes)
        def reader():
            if not self.frames: return None
            return self.frames.pop(0)
        def ocr(frame):
            if callable(self.boxes): return self.boxes(frame)
            return self.boxes.pop(0) if self.boxes else []
        return rt._run_auto_enter_world(self.adapter, reader, ocr, object(), stop_fn=lambda: False, session_id=session_id, **kw)

    def click_calls(self):
        return [kw for cmd, kw in self.client.calls if cmd == 'click']

    def test_auto_entry_rejects_replaced_frame_ocr_and_hud_identity(self):
        for stage in ('reader', 'ocr', 'world', 'hud'):
            with self.subTest(stage=stage):
                self.adapter, self.client, _ = make_adapter()
                frames = iter([object(), object(), object()])
                def reader():
                    if stage == 'reader':
                        self.client.state['hwnd'] += 1
                    return next(frames, None)
                def ocr(frame):
                    if stage == 'ocr':
                        self.client.state['game_pid'] += 1
                    if stage == 'hud' and not self.click_calls():
                        return static_title_boxes()
                    return []
                def world(frame, features):
                    if stage == 'hud':
                        return False
                    if stage == 'world':
                        self.client.state['hwnd'] += 1
                    return True
                def hud(*args):
                    self.client.state['game_pid'] += 1
                    return {'confirmed': True, 'via': 'template'}
                with patch.object(rt, '_auto_entry_world_hud', side_effect=world), \
                     patch.object(rt, '_auto_entry_world_probe', side_effect=hud):
                    self.assertFalse(rt._run_auto_enter_world(self.adapter, reader, ocr, object(), session_id=2, timeout=3))
                self.assertEqual(self.adapter._ok_auto_entry_last_trace['code'], 'identity_changed')
                self.assertEqual(len(self.click_calls()), int(stage == 'hud'))

    def test_auto_center_lost_reply_reserves_before_rpc_and_task_waits(self):
        for reply in (None, {}):
            with self.subTest(reply=reply):
                self.adapter, self.client, _ = make_adapter()
                original = self.client.call
                seen = []
                def call(cmd, **kwargs):
                    if cmd == 'click':
                        seen.append((self.adapter._ok_title_clicked_pid, self.adapter._ok_title_clicked_hwnd))
                        if reply is None:
                            raise TimeoutError()
                        return reply
                    return original(cmd, **kwargs)
                self.client.call = call
                self.assertFalse(self.run_worker([object()], [static_title_boxes()], timeout=2))
                self.assertIsNone(self.adapter._ok_title_entered_pid)
                with patch.object(rt, '_wait_pending_title_click', return_value=HOME) as wait:
                    self.assertTrue(rt.ensure_title_entered(self.adapter, Task()))
                    wait.assert_called_once()
                self.assertEqual(seen, [(88, 101)])

    def test_hud_budget_never_extends_total_timeout(self):
        start = self.now
        self.assertFalse(self.run_worker([object()], [static_title_boxes()], timeout=1, hud_timeout=300))
        self.assertLess(self.adapter._ok_auto_entry_last_trace['hud_budget_s'], 1)
        self.assertLessEqual(self.now - start, 1.0)

    def test_click_rhythm_center_only_and_stop_when_prompt_disappears_then_hud(self):
        frames = [object() for _ in range(32)]
        self.world_set.add(frames[26])
        title = rt._auto_entry_title_state(static_title_boxes())
        self.assertTrue(title['is_title']); self.assertFalse(title['prompt_ready']); self.assertFalse(title['unknown'])
        prompt_boxes = static_title_boxes() + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        state = rt._auto_entry_title_state(prompt_boxes)
        self.assertTrue(state['is_title']); self.assertTrue(state['prompt_ready']); self.assertFalse(state['unknown'])
        self.assertFalse(rt._auto_entry_title_state(static_title_boxes() + [prompt_box('CLICK', 750, 752, 419, 21, 1.0)])['is_title'])
        self.assertFalse(rt._auto_entry_title_state([prompt_box('公告',1832,256,50,32,1.0), prompt_box('i之城',737,424,420,146,.8), prompt_box('16-',1716,90,50,30,.98), prompt_box('系统弹窗：是否退出',700,500,500,60,1.0)])['is_title'])
        reads = [0]
        def sequence(frame):
            reads[0] += 1
            if reads[0] <= 25:
                return prompt_boxes
            if reads[0] == 26:
                return static_title_boxes()
            return []
        ok = self.run_worker(frames, sequence)
        self.assertTrue(ok)
        clicks = self.click_calls()
        self.assertEqual(len(clicks), 4)
        for c in clicks:
            self.assertEqual((c['x'], c['y']), (960, 540))
        times = [item['at'] for item in self.adapter._ok_auto_entry_last_trace['clicks']]
        self.assertLess(times[0], 0.5)
        self.assertEqual(len(times), 4)
        for a, b in zip(times, times[1:]): self.assertGreaterEqual(b - a, 2.0)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed'); self.assertTrue(trace['prompt_seen'])
        self.assertEqual(trace['target_center'], [960, 540])
        self.assertEqual(len(self.world_calls), 1)

    def test_existing_world_and_shader_wait_zero_input_then_auto_entry(self):
        world = object(); self.world_set.add(world)
        self.assertTrue(self.run_worker([world], [[]]))
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'already_world_zero_input'); self.assertTrue(trace['zero_input_world'])
        self.assertEqual(set(self.client.names()), {'window_info', 'ok_probe'})
        self.adapter, self.client, _ = make_adapter()
        shader = object(); title_frame = object(); prompt_frame = object(); hud = object(); self.world_set.add(hud)
        boxes = [[prompt_box('正在编译着色器,请耐心等待',300,700,600,40,.98), prompt_box('7.40%',900,900,80,20,.99)],
                 [prompt_box('正',300,700,80,40,.9), prompt_box('请耐心等待',400,700,400,40,.99)], static_title_boxes(), static_title_boxes() + [prompt_box('CLICK TO START',750,752,419,21,1.0)], [prompt_box('unknown',0,0,10,10,.5)]]
        ok = self.run_worker([shader, shader, title_frame, prompt_frame, hud], boxes, session_id=2, interval=2.0)
        self.assertTrue(ok)
        self.assertEqual([(c['x'],c['y']) for c in self.click_calls()], [(960,540)])
        self.assertEqual(self.adapter._ok_auto_entry_last_trace['code'], 'world_hud_confirmed')

    def test_dynamic_center_at_1600x900_and_aliases_i_city_16_minus(self):
        self.client.state['width'] = 1600; self.client.state['height'] = 900
        boxes = [prompt_box('公告',1832,256,50,32,1.0), prompt_box('设置',1832,357,50,30,1.0), prompt_box('i之城',737,424,420,146,.8), prompt_box('16-',1716,90,50,30,.93)]
        state = rt._auto_entry_title_state(boxes)
        self.assertTrue(state['is_title']); self.assertFalse(state['unknown'])
        frames = [object(), object(), object()]; self.world_set.add(frames[2])
        prompt_boxes = boxes + [prompt_box('CLICK TO START',750,752,419,21,1.0)]
        ok = self.run_worker(frames, [boxes, prompt_boxes, []])
        self.assertTrue(ok)
        clicks = self.click_calls()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (800, 450))
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['target_center'], [800, 450]); self.assertEqual(trace['code'], 'world_hud_confirmed')

    def test_popup_or_ambiguous_partial_words_never_click_until_timeout(self):
        popup = static_title_boxes() + [prompt_box('系统提示：是否退出白银之城？',650,620,600,50,1.0)]
        partial = [prompt_box('公告',1832,256,50,32,1.0), prompt_box('设置',1832,357,50,30,1.0), prompt_box('CLICK',750,752,419,21,1.0)]
        frames = [object() for _ in range(10)]
        ok = self.run_worker(frames, lambda f: popup, timeout=8.0)
        self.assertFalse(ok)
        self.assertEqual(len(self.click_calls()), 0)
        self.assertEqual(self.adapter._ok_auto_entry_last_trace['code'], 'timeout_waiting_title')
        frames2 = [object(), object(), object()]
        ok = self.run_worker(frames2, lambda f: partial, timeout=1.0)
        self.assertFalse(ok); self.assertEqual(self.click_calls(), [])

    def test_prompt_visible_keeps_clicking_centers_until_disappears_and_hud_unconfirmed_readonly(self):
        prompt = static_title_boxes() + [prompt_box('CLICK TO START',750,752,419,21,1.0)]
        title = static_title_boxes()
        frames = [object() for _ in range(40)]
        reads = [0]
        def boxes_by_read(frame):
            reads[0] += 1
            if reads[0] <= 30:
                return prompt
            if reads[0] == 31:
                return title
            return title
        ok = self.run_worker(frames, boxes_by_read, timeout=17.0, hud_timeout=4.0)
        self.assertFalse(ok)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'hud_unconfirmed_readonly')
        clicks = self.click_calls()
        self.assertGreaterEqual(len(clicks), 4)
        for c in clicks:
            self.assertEqual((c['x'],c['y']),(960,540))
        times = [x['at'] for x in trace['clicks']]
        for a,b in zip(times,times[1:]): self.assertGreaterEqual(b-a, 2.0)
        self.assertTrue(all(x['prompt'] for x in trace['clicks']))
        self.assertGreater(reads[0], 31)
        self.assertEqual(len(clicks), len(trace['clicks']))

    def test_stop_conditions_cancel_probe_fail_identity_change_guard_deny_zero_click(self):
        title = static_title_boxes()
        for mode in ('cancel', 'probe_fail', 'identity_change', 'probe_deny', 'foreground_false'):
            with self.subTest(mode=mode):
                self.adapter, self.client, _ = make_adapter()
                if mode == 'probe_deny': self.client.state['point_clear'] = False
                if mode == 'foreground_false': self.client.state['foreground'] = False
                frames = [object() for _ in range(6)]
                stop = (lambda: True) if mode == 'cancel' else (lambda: False)
                orig_call = self.client.call
                probes = [0]
                def call(cmd, **kw):
                    if cmd == 'ok_probe':
                        probes[0] += 1
                    if mode == 'probe_fail' and cmd == 'ok_probe':
                        raise OSError('private probe failure')
                    if mode == 'identity_change' and cmd == 'ok_probe' and probes[0] == 2:
                        self.client.state['hwnd'] = 303; self.client.state['match_hwnds']=[303]
                    return orig_call(cmd, **kw)
                self.client.call = call
                self.frames = frames
                ok = rt._run_auto_enter_world(self.adapter, lambda: self.frames.pop(0) if self.frames else None, lambda f: title, object(), stop_fn=stop, session_id=2, timeout=3.0)
                self.assertFalse(ok)
                self.assertEqual(self.click_calls(), [], mode)
                self.assertNotIn('private', str(self.adapter._ok_auto_entry_last_trace))

    def test_single_exclusive_worker_blocks_reentry_and_task_title_hook_while_active(self):
        frames = [object(), object(), object()]
        boxes=[static_title_boxes(), static_title_boxes()]
        seen = []
        orig = rt._auto_entry_title_state
        def state(boxes_arg):
            if not seen:
                seen.append(True)
                self.assertTrue(self.adapter._ok_auto_entry_active)
                self.assertFalse(self.adapter._ok_auto_entry_done.is_set())
                self.assertFalse(rt._run_auto_enter_world(self.adapter, lambda: object(), lambda f: [], object(), session_id=2))
            return orig(boxes_arg)
        self.start(patch.object(rt, '_auto_entry_title_state', side_effect=state))
        self.world_set.add(frames[2])
        ok = self.run_worker(frames, boxes, timeout=3.0)
        self.assertTrue(ok)
        self.assertTrue(self.adapter._ok_auto_entry_done.is_set())
        self.assertEqual(len(self.click_calls()), 1)
        self.assertFalse(self.adapter._ok_auto_entry_active)
        self.assertEqual(self.adapter._ok_auto_entry_last_trace['code'], 'world_hud_confirmed')
        with patch.object(rt, 'ensure_title_entered', return_value='ok') as enter:
            self.assertEqual(rt.maybe_enter_title_for_executor(SimpleNamespace(current_task=object(), interaction=self.adapter)), 'ok')
            enter.assert_called_once()

    def test_launch_worker_new_game_runs_launcher_then_auto_entry_and_existing_skips_launcher(self):
        class Tab:
            _disposed=False; _starting=False; _agent_ready=True; settings={}
            _ok_user_connect=True; _ok_consent_generation=None; _launch_generation=None
            def __init__(self):
                self.view = SimpleNamespace(is_connected=True)
                self.device_manager = None
        tab = Tab(); existing_calls=[]
        client_existing = SimpleNamespace(call=lambda cmd, **kw: {'exists': True, 'width': 1920, 'height': 1080})
        with patch.object(rt, 'start_game_via_launcher', side_effect=AssertionError('existing window must not launch')) as launch, \
             patch.object(rt, '_run_auto_entry_for_session', side_effect=lambda t,s,c: existing_calls.append((s,c)) or True):
            rt._run_auto_launch_game(tab, 12, client_existing, {'device':'windows'}, 'D:/Game/SilverPalaceClient-Win64-Shipping.exe')
        self.assertEqual(len(existing_calls), 1); self.assertEqual(existing_calls[0][0], 12)
        tab2 = Tab(); scheduled = {}; new_calls=[]
        def call_info(cmd, **kw):
            if cmd == 'window_info': return {'exists': scheduled.get('launched', False), 'width':1920,'height':1080}
            raise AssertionError('unexpected launcher RPC in launch-worker test')
        def fake_launch(controller, client, device):
            scheduled['launched'] = True
            return True
        with patch.object(rt, '_AutoLaunchController', return_value=SimpleNamespace()), \
             patch.object(rt, 'start_game_via_launcher', side_effect=fake_launch) as launch, \
             patch.object(rt, '_run_auto_entry_for_session', side_effect=lambda t,s,c: new_calls.append(s) or True):
            rt._run_auto_launch_game(tab2, 13, SimpleNamespace(call=call_info), {'device':'windows'}, 'D:/Game/SilverPalaceClient-Win64-Shipping.exe')
        launch.assert_called_once(); self.assertEqual(new_calls, [13])

    def test_maybe_auto_start_accepts_existing_window_once_under_manual_intent(self):
        class FakeThread:
            def __init__(self, target=None, name=None, daemon=None): self.target=target; self.name=name; self.daemon=daemon
            def start(self): pass
        class DM:
            def __init__(self):
                self.client=SimpleNamespace(); self.device={'device':'windows'}
            def get_preferred_device(self): return self.device
            def get_exe_path(self, device): return 'D:/Game/SilverPalaceClient-Win64-Shipping.exe'
            def child_session_client(self): return self.client
        class Tab:
            _disposed=False; _starting=False; _agent_ready=True; settings={}
            _ok_user_connect=True; _ok_consent_generation=None; _launch_generation=None
            def __init__(self):
                self.view=SimpleNamespace(is_connected=True); self.device_manager=DM()
        status={'session':31,'agent':{'exists':True,'elevated':True}}
        tab=Tab(); tab._status=status
        fake_og=SimpleNamespace(app=SimpleNamespace(start_controller=SimpleNamespace(starting=False)), device_manager=tab.device_manager)
        spawned=[]
        class Recorder(FakeThread):
            def start(self): spawned.append(self)
        with patch('ok.og', fake_og), patch.object(rt.threading, 'Thread', Recorder):
            self.assertTrue(rt.maybe_auto_start_child_game(tab, status))
            self.assertFalse(rt.maybe_auto_start_child_game(tab, status))
        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0].name, 'ChildSessionAutoGame-31')
        self.assertTrue(tab._ok_autostart_running)
        # Worker uses existing window path: no early return due to agent.exists True.
        called=[]
        scheduled={'exists': True}
        tab._ok_autostart_running=True
        class Client:
            def call(self, cmd, **kw):
                if cmd=='window_info': return dict(scheduled,width=1920,height=1080)
                raise AssertionError(cmd)
        with patch.object(rt, 'start_game_via_launcher', side_effect=AssertionError('existing game must skip launcher')), \
             patch.object(rt, '_run_auto_entry_for_session', side_effect=lambda t,s,c: called.append(s) or True):
            rt._run_auto_launch_game(tab, 31, Client(), {'device':'windows'}, 'D:/Game/SilverPalaceClient-Win64-Shipping.exe')
        self.assertEqual(called, [31]); self.assertTrue(tab._ok_autostart_running)  # finally only clears when current is recorded worker thread

    def test_auto_entry_ocr_adapter_and_hud_template_verification_real_helpers_stubbed(self):
        now_boxes=[SimpleNamespace(name='公告', x=1832, y=256, width=50, height=32, confidence=1.0), SimpleNamespace(name='设置', x=1832,y=357,width=50,height=30,confidence=1.0)]
        class Engine:
            def ocr(self, frame):
                return [[(((10,20),(60,20),(60,46),(10,46)), ('公告',1.0))]]
        class Executor:
            def ocr_lib(self, name): return Engine()
        parsed = rt._auto_entry_ocr(Executor(), object())
        self.assertEqual(len(parsed), 1); self.assertEqual((parsed[0].name, parsed[0].x, parsed[0].y, parsed[0].width, parsed[0].height), ('公告', 10, 20, 50, 26))
        # World HUD verification uses existing template_match.unique_hit with world anchors only.
        from src.daily_flow import template_match
        frame=object()
        def hit(frame_arg, features, spec, threshold):
            return (1,2) if spec.name in ('sp_auto_hud_h','sp_auto_hud_tab','sp_auto_hud_alt') else None
        with patch.object(template_match, 'unique_hit', side_effect=hit) as find:
            self.assertTrue(self.real_world_hud(frame, object()))
            self.assertGreaterEqual(find.call_count, 3)
        with patch.object(template_match, 'unique_hit', return_value=None):
            self.assertFalse(self.real_world_hud(frame, object()))
        self.assertFalse(rt._auto_entry_world_hud(None, None))

    def test_t58_none_frame_after_click_stops_input_and_never_clicks_later_title_again(self):
        title = static_title_boxes()
        prompt = static_title_boxes() + [prompt_box('CLICK TO START',750,752,419,21,1.0)]
        f_title, f_hud = object(), object()
        self.world_set.add(f_hud)
        events = []
        orig = rt.ChildInput.click_client
        def spy(driver, action, point, guard):
            events.append((type(driver).__name__, action, tuple(point)))
            return orig(driver, action, point, guard)
        with patch.object(rt.ChildInput, 'click_client', new=spy):
            self.frames = [f_title, None, f_title, f_title, f_hud]
            map_boxes = {f_title: title, f_hud: []}
            ok = rt._run_auto_enter_world(self.adapter, lambda: self.frames.pop(0) if self.frames else None,
                                          lambda f: map_boxes.get(f, prompt), object(), stop_fn=lambda: False,
                                          session_id=2, timeout=5.0, hud_timeout=2.0)
        self.assertTrue(ok)
        self.assertEqual(events, [('ChildInput', 'auto_center', (960, 540))])
        self.assertEqual(len(self.click_calls()), 1)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(len(trace['clicks']), 1)
        self.adapter, self.client, _ = make_adapter()
        f_title2, f_hud2 = object(), object(); self.world_set.add(f_hud2)
        self.frames = [None, f_title2, f_hud2]
        ok = self.run_worker([None, f_title2, f_hud2], lambda f: title if f is f_title2 else [], timeout=5.0)
        self.assertTrue(ok); self.assertEqual(len(self.click_calls()), 1)

    def test_t58_invalid_low_confidence_ambiguous_prompts_are_not_static_title_click_evidence(self):
        title = static_title_boxes()
        bad_prompts = [
            title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 0.5)],
            title + [prompt_box('CLICK TO START', 10, 10, 419, 21, 1.0)],
            title + [prompt_box('CLICK TO START', 750, 752, 0, 21, 1.0)],
            title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0), prompt_box('CLICKTOSTART', 760, 752, 419, 21, 1.0)],
            title + [prompt_box('CLICK TO START', 750, 752, 419, 21, float('nan'))],
        ]
        for boxes in bad_prompts:
            state = rt._auto_entry_title_state(boxes)
            self.assertFalse(state['is_title'])
            self.assertTrue(state['invalid_prompt'])
            self.assertTrue(state['unknown'])
            self.assertFalse(state['prompt_ready'])
        ok = self.run_worker([object(),object(),object()], lambda f: bad_prompts[0], timeout=1.0)
        self.assertFalse(ok); self.assertEqual(self.click_calls(), [])
        seq_frames=[object() for _ in range(20)]
        reads=[0]
        def boxes(f):
            reads[0]+=1
            if reads[0]==1: return title
            if reads[0]==2: return bad_prompts[0]
            return []
        self.world_set.add(seq_frames[6])
        ok = self.run_worker(seq_frames, boxes, timeout=4.0, hud_timeout=3.0)
        self.assertTrue(ok)
        self.assertEqual(len(self.click_calls()), 1)

    def test_t58_actual_onnx_list_shape_and_real_feature_set_hud_registration(self):
        import numpy as np
        class Engine:
            def ocr(self, frame):
                return [[[[[10.0,20.0],[60.0,20.0],[60.0,46.0],[10.0,46.0]], (' 公告 ', 0.987)]]]
        class Executor:
            def ocr_lib(self, name): return Engine()
        parsed = rt._auto_entry_ocr(Executor(), object())
        self.assertEqual(len(parsed), 1)
        self.assertEqual((parsed[0].name, parsed[0].x, parsed[0].y, parsed[0].width, parsed[0].height), (' 公告 ', 10, 20, 50, 26))
        self.assertAlmostEqual(parsed[0].confidence, 0.987)
        from pathlib import Path
        from ok.feature.FeatureSet import FeatureSet
        root = Path(rt.__file__).resolve().parents[1]
        fs = FeatureSet(False, str(root / 'assets' / 'features.json'), 0, 0, template_folder=str(root / 'assets' / 'templates'))
        blank = np.zeros((1080, 1920, 3), np.uint8)
        self.assertTrue(fs.check_size(blank))
        for name in ('sp_auto_hud_h','sp_auto_hud_tab','sp_auto_hud_j','sp_auto_hud_esc','sp_auto_hud_alt'):
            self.assertTrue(fs.feature_exists(name), name)
        self.assertFalse(self.real_world_hud(blank, fs))
        def box(name, confidence=1.0):
            return SimpleNamespace(name=name, confidence=confidence, x=10, y=10, width=30, height=20)
        self.assertTrue(rt._auto_entry_world_hud_ocr([box('任务追踪'), box('地图'), box('背包'), box('UID:123')]))
        self.assertFalse(rt._auto_entry_world_hud_ocr([box('任务'), box('地图'), box('背包', .1)]))
        self.assertFalse(rt._auto_entry_world_hud_ocr([box('公告'), box('设置'), box('退出')]))
        with patch.object(rt, '_auto_entry_world_hud', return_value=False):
            self.assertTrue(rt._auto_entry_world_confirmed(blank, fs, lambda f: [box('任务'), box('地图'), box('角色')]))
            self.assertFalse(rt._auto_entry_world_confirmed(blank, fs, lambda f: [box('任务')]))


    def test_t59_tolerates_decorative_bottom_noise_but_rejects_central_popup_and_keeps_prompt_stop(self):
        base = static_title_boxes()[0:3] + static_title_boxes()[4:6]  # title + right menus subset
        # Log-frame-like extra decorative mark near right edge (e.g. '口' at x1450,y544) and bottom legal junk.
        noise = [prompt_box('口', 1450, 544, 18, 20, .89), prompt_box('??##', 680, 985, 550, 24, .6)]
        state = rt._auto_entry_title_state(static_title_boxes() + noise)
        self.assertTrue(state['is_title']); self.assertFalse(state['unknown']); self.assertGreaterEqual(state['ignored_noise'], 2)
        for popup in (prompt_box('系统提示：连接已断开', 700, 500, 400, 40, 1.0),
                      prompt_box('是否退出白银之城？', 800, 700, 300, 40, 1.0)):
            bad = rt._auto_entry_title_state(static_title_boxes() + [popup])
            self.assertFalse(bad['is_title']); self.assertTrue(bad['unknown'])
        prompt_boxes = static_title_boxes() + noise + [prompt_box('CLICK TO START', 742, 741, 430, 39, .9996)]
        title = static_title_boxes() + noise
        class _Frame:
            shape = (1080, 1920, 3)
        frames = [_Frame() for _ in range(8)]
        self.world_set.add(frames[2])
        def ocr(f):
            return prompt_boxes if f is frames[0] else title if f in frames[1:7] else []
        ok = self.run_worker(frames, ocr, timeout=3.5, hud_timeout=1.0)
        self.assertTrue(ok)
        self.assertEqual(len(self.click_calls()), 1)  # first prompt frame immediate center click; then prompt disappears -> read-only HUD, no more clicks
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertTrue(trace['prompt_seen']); self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertGreaterEqual(trace['diag_samples'], 1)
        self.assertEqual(trace['diag']['shape'], [1080, 1920, 3])
        self.assertEqual(trace['diag']['boxes'], len(title))
        self.assertEqual(trace['diag']['reason'], 'title_static')
        self.assertNotIn('CLICKTO', str(trace['diag']))

    def test_t59_task_hook_waits_for_worker_then_runs_normal_preparation_not_skip(self):
        import threading as _threading
        self.adapter._ok_auto_entry_active = True
        self.adapter._ok_auto_entry_done.clear()
        started = _threading.Event()
        results = []
        with patch.object(rt, 'ensure_title_entered', side_effect=lambda adapter, task: started.set() or 'prepared') as enter:
            def run_hook():
                res = rt.maybe_enter_title_for_executor(SimpleNamespace(current_task=object(), interaction=self.adapter))
                results.append(res)
            thread = _threading.Thread(target=run_hook)
            thread.start()
            self.assertFalse(started.wait(.08))
            self.assertEqual(enter.call_count, 0)
            self.assertTrue(thread.is_alive())
            self.adapter._ok_auto_entry_active = False
            self.adapter._ok_auto_entry_done.set()
            thread.join(1.0)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results, ['prepared'])
        enter.assert_called_once()
        self.assertTrue(enter.call_args.args[0] is self.adapter)
        self.adapter._ok_auto_entry_active = True
        self.adapter._ok_auto_entry_done.set()
        with patch.object(rt, 'ensure_title_entered', side_effect=AssertionError('must not skip')) as enter2, \
             patch.object(rt, 'AUTO_ENTRY_TIMEOUT', 0.01):
            with self.assertRaisesRegex(RuntimeError, '尚未完成'):
                rt.maybe_enter_title_for_executor(SimpleNamespace(current_task=object(), interaction=self.adapter))
        enter2.assert_not_called()
        self.adapter._ok_auto_entry_active = False
        self.adapter._ok_auto_entry_done.set()

    def _t63_wired_chain(self, *, foreground=True, safety_stop=False, down=None):
        from tests.test_child_session_runtime import FakeClient
        import threading as _threading
        from ok.device.capture_methods.child_session import ChildSessionCaptureMethod, ChildSessionWindow
        class WiredClient(FakeClient):
            def __init__(self):
                super().__init__()
                self.state['foreground'] = foreground
                self.state['safety_stop'] = safety_stop
                self.state['down'] = list(down or [])
                self.window_info_calls = 0
                self.on_window_info = None
                self.clear_calls = 0
            def call(self, cmd, **kwargs):
                if cmd == 'window_info':
                    self.calls.append((cmd, dict(kwargs)))
                    self.window_info_calls += 1
                    if self.on_window_info:
                        self.on_window_info(self)
                    s = self.state
                    return {'session': s['session'], 'elevated': s['elevated'], 'hwnd': s['hwnd'],
                            'exists': bool(s['exists']), 'title': s.get('title', ''), 'width': s['width'],
                            'height': s['height'], 'foreground': bool(s['foreground'])}
                if cmd == 'ok_probe' and self.state.get('foreground') is not True:
                    self.state['safety_stop'] = True
                    self.calls.append((cmd, dict(kwargs)))
                    return dict(self.state)
                if cmd == 'ok_clear_stop':
                    self.clear_calls += 1
                    self.calls.append((cmd, dict(kwargs)))
                    self.state['safety_stop'] = False
                    return {'ok': True}
                return super().call(cmd, **kwargs)
        client = WiredClient()
        window = ChildSessionWindow(client, _threading.Event())
        window.visible_monitors = []
        capture = ChildSessionCaptureMethod(client, window, _threading.Event())
        adapter = rt.ChildSessionAdapter(capture, window, client)
        self.adapter, self.client = adapter, client
        return adapter, client, window, capture

    def test_t63_real_upstream_capture_window_adapter_driver_chain_clicks_center(self):
        adapter, client, window, capture = self._t63_wired_chain()
        self.assertIsInstance(adapter, rt.ChildSessionAdapter)
        self.assertIs(adapter.capture, capture)
        self.assertIs(capture.hwnd_window, window)
        title_frame, hud_frame = object(), object()
        self.world_set.add(hud_frame)
        boxes = static_title_boxes()
        ok = self.run_worker([title_frame, hud_frame], lambda f: boxes if f is title_frame else [], timeout=3.0)
        self.assertTrue(ok)
        clicks = self.click_calls()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (960, 540))
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(trace['target_center'], [960, 540])
        self.assertEqual(client.clear_calls, 0)

    def test_t63_real_chain_recovers_when_not_ready_before_input_bounded_then_fresh_frame(self):
        adapter, client, window, capture = self._t63_wired_chain(foreground=False)
        def become_foreground(c):
            if c.window_info_calls >= 4:
                c.state['foreground'] = True
        client.on_window_info = become_foreground
        frames = [object() for _ in range(6)] + [object()]
        hud = frames[-1]; self.world_set.add(hud)
        # After a foreground wait, only a fresh frame with the valid prompt authorizes input.
        title = static_title_boxes() + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        ok = self.run_worker(frames, lambda f: title if f is not hud else [], timeout=8.0)
        self.assertTrue(ok)
        clicks = self.click_calls()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (960, 540))
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(trace['target_center'], [960, 540])
        self.assertEqual(trace['recovery_gate'], 'fresh_prompt_ready')
        self.assertEqual(trace['recovered_prompt_ready'], True)
        self.assertEqual(client.clear_calls, 0)
        self.assertFalse(client.state.get('safety_stop'))
        names = [cmd for cmd, _ in client.calls]
        self.assertGreaterEqual(client.window_info_calls, 4)
        self.assertNotIn('ok_clear_stop', names)
        self.assertIn('click', names)

    def test_t63_not_ready_timeout_is_bounded_zero_input_and_never_latches(self):
        adapter, client, window, capture = self._t63_wired_chain(foreground=False)
        with patch.object(rt, 'AUTO_ENTRY_READY_TIMEOUT', 0.6):
            frames = [object() for _ in range(12)]
            ok = self.run_worker(frames, lambda f: static_title_boxes(), timeout=8.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'driver_not_ready_readonly')
        self.assertEqual(trace['detail'], 'foreground_not_ready')
        self.assertEqual(trace['clicks'], [])
        self.assertEqual(trace['frames'], 0)
        self.assertEqual(self.click_calls(), [])
        self.assertEqual([cmd for cmd, _ in client.calls], ['window_info'] * client.window_info_calls)
        self.assertFalse(client.state.get('safety_stop'))
        self.assertEqual(client.clear_calls, 0)

    def test_t63_sticky_stop_f10_manual_claim_lock_not_cleared_and_staged_error(self):
        for label, kw, setup, expected in [
            ('safety', dict(safety_stop=True), None, 'safety_stop_latched'),
            ('f10', dict(down=[rt.F10_VK]), None, 'f10'),
            ('manual', dict(down=[ord('A')]), None, 'manual_input'),
            ('claim', {}, lambda: patch.object(rt, 'LOCK', SimpleNamespace(exists=lambda: True)), 'claim_pending'),
        ]:
            with self.subTest(label=label):
                self.adapter, self.client, _, _ = self._t63_wired_chain(**kw)
                cm = setup() if setup else None
                if cm:
                    cm.start(); self.addCleanup(cm.stop)
                ok = self.run_worker([object() for _ in range(8)], lambda f: static_title_boxes(), timeout=5.0)
                self.assertFalse(ok)
                trace = self.adapter._ok_auto_entry_last_trace
                self.assertEqual(trace['code'], 'stopped')
                self.assertEqual(trace['detail'], expected)
                self.assertEqual(trace['clicks'], [])
                self.assertEqual(self.click_calls(), [])
                self.assertEqual(self.client.clear_calls, 0)
                self.assertIn('fail_stage', trace)
                self.assertIn('error_type', trace)
                if label == 'safety':
                    self.assertTrue(self.client.state['safety_stop'])
        adapter, client, _, _ = self._t63_wired_chain()
        with patch.object(adapter, '_new', side_effect=OSError('C:/private/secret token')):
            ok = self.run_worker([object(), object()], lambda f: static_title_boxes(), timeout=5.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'stopped')
        self.assertEqual(trace['fail_stage'], 'driver_init')
        self.assertEqual(trace['error_type'], 'OSError')
        self.assertEqual(trace['detail'], 'os_or_network_error')
        self.assertNotIn('private', str(trace)); self.assertNotIn('secret', str(trace))
        self.assertEqual(client.clear_calls, 0); self.assertEqual(self.click_calls(), [])

    @unittest.skipIf(missing('ok.child_session.win_api'), '需要 ok.child_session.win_api（导入时依赖 winreg）')
    def test_t63_session_entry_resolves_real_dm_capture_method_and_real_ocr_parser(self):
        adapter, client, window, capture = self._t63_wired_chain()
        rows = []
        for b in static_title_boxes():
            rows.append([[[b.x,b.y],[b.x+b.width,b.y],[b.x+b.width,b.y+b.height],[b.x,b.y+b.height]], (b.name, b.confidence)])
        class Engine:
            def ocr(self, frame): return [rows]
        class Executor:
            feature_set = object()
            def ocr_lib(self, name): return Engine()
        class Tab:
            _disposed = False
            view = SimpleNamespace(is_connected=True)
        dm = SimpleNamespace(capture_method=capture, hwnd_window=window, executor=Executor(),
                             interaction=adapter, uses_child_session=lambda: True)
        parsed = rt._auto_entry_ocr(Executor(), object())
        self.assertTrue(rt._auto_entry_title_state(parsed)['is_title'])
        title_frame, hud_frame = object(), object()
        self.world_set.add(hud_frame)
        self.frames = [title_frame, hud_frame]
        def reader():
            return self.frames.pop(0) if self.frames else None
        seen = []
        orig = rt._run_auto_enter_world
        def wrapped(adp, frame_reader, ocr_fn, features, stop_fn=None, **kw):
            self.assertIs(adp, adapter)
            self.assertEqual(frame_reader, capture.get_frame)
            seen.append((type(adp).__name__, type(adp.capture).__name__, adp.capture is capture, type(adp.hwnd_window).__name__))
            return orig(adp, reader, lambda f: static_title_boxes() if f is title_frame else [], features, stop_fn=stop_fn, session_id=kw.get('session_id'))
        with patch('ok.child_session.win_api.child_session_id', return_value=2), patch.object(rt, '_run_auto_enter_world', side_effect=wrapped):
            for attr, invalid in (("interaction", None), ("capture_method", None),
                                  ("uses_child_session", lambda: False)):
                with patch.object(dm, attr, invalid):
                    self.assertFalse(rt._run_auto_entry_for_session(Tab(), 2, client, device_manager=dm))
            self.assertFalse(rt._run_auto_entry_for_session(Tab(), 2, object(), device_manager=dm))
            self.assertFalse(seen)
            result = rt._run_auto_entry_for_session(Tab(), 2, client, device_manager=dm)
        self.assertTrue(result)
        self.assertEqual(seen[0][0], 'ChildSessionAdapter')
        self.assertEqual(seen[0][1], 'ChildSessionCaptureMethod')
        self.assertTrue(seen[0][2])
        self.assertEqual(seen[0][3], 'ChildSessionWindow')
        self.assertEqual(len(self.click_calls()), 1)

    def test_t65_independent_readonly_hud_budget_and_slow_loading_early_success_after_90s(self):
        self.assertEqual(rt.AUTO_ENTRY_HUD_TIMEOUT, 360.0)
        title = static_title_boxes()
        started=[]
        hud_hits=[]
        def fake_hud(frame, features):
            hud_hits.append((frame, self.now))
            if started and self.now - started[0] >= 90.0:
                return True
            return False
        self.start(patch.object(rt, '_auto_entry_world_hud', side_effect=fake_hud))
        def reader():
            if not started:
                started.append(self.now)
                return 'title'
            return 'loading'
        def ocr(frame):
            return title if frame == 'title' else []
        ok = rt._run_auto_enter_world(self.adapter, reader, ocr, object(), stop_fn=lambda: False,
                                      session_id=2, timeout=600.0)
        self.assertTrue(ok)
        self.assertEqual(len(self.click_calls()), 1)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(trace['hud_confirmed_via'], 'template')
        self.assertEqual(trace['hud_budget_s'], 360.0)
        self.assertGreaterEqual(trace['hud_elapsed_s'], 89.5)
        self.assertLess(trace['hud_elapsed_s'], 360.0)
        self.assertEqual(trace['hud_summary']['outcome'], 'confirmed')
        self.assertLess(len(hud_hits), 420)

    def test_t65_default_hud_timeout_is_360s_zero_extra_input_and_summary(self):
        title = static_title_boxes()
        self.start(patch.object(rt, '_auto_entry_world_hud', return_value=False))
        calls=[0]
        def reader():
            calls[0]+=1
            if calls[0]==1: return 'title'
            if calls[0] % 4 == 0: return None
            return 'other'
        ok = rt._run_auto_enter_world(self.adapter, reader, lambda f: title if f=='title' else [],
                                      object(), stop_fn=lambda: False, session_id=2, timeout=600.0)
        self.assertFalse(ok)
        self.assertEqual(len(self.click_calls()), 1)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'hud_unconfirmed_readonly')
        self.assertEqual(trace['hud_budget_s'], 360.0)
        self.assertGreaterEqual(trace['hud_elapsed_s'], 360.0)
        self.assertLess(trace['hud_elapsed_s'], 361.0)
        self.assertEqual(trace['hud_summary']['outcome'], 'timeout')
        self.assertGreater(trace['hud_summary']['stats']['empty_frames'], 0)
        self.assertGreater(trace['hud_summary']['stats']['evidence_insufficient'], 0)
        self.assertEqual(trace['hud_summary']['last']['reason'], 'evidence_insufficient')

    def test_t65_cancel_during_hud_wait_is_timely_and_no_extra_click(self):
        title = static_title_boxes()
        self.start(patch.object(rt, '_auto_entry_world_hud', return_value=False))
        state={'clicked_at': None}
        orig_click = self.client.call
        def call(cmd, **kw):
            if cmd == 'click':
                state['clicked_at'] = self.now
            return orig_click(cmd, **kw)
        self.client.call = call
        reads=[0]
        def reader():
            reads[0]+=1
            if reads[0]==1: return 'title'
            return 'other'
        ok = rt._run_auto_enter_world(self.adapter, reader, lambda f: title if f=='title' else [], object(),
                                      stop_fn=lambda: state['clicked_at'] is not None and state['clicked_at'] and self.now - state['clicked_at'] >= 5.0,
                                      session_id=2, timeout=600.0)
        self.assertFalse(ok)
        self.assertEqual(len(self.click_calls()), 1)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'cancelled')
        self.assertEqual(trace['hud_summary']['outcome'], 'cancelled')
        self.assertGreaterEqual(trace['hud_elapsed_s'], 4.5)
        self.assertLessEqual(trace['hud_elapsed_s'], 5.6)

    def test_t65_hud_read_frame_errors_are_sanitized_bounded_and_recover(self):
        title = static_title_boxes()
        self.start(patch.object(rt, '_auto_entry_world_hud', return_value=False))
        reads=[0]
        def reader():
            reads[0]+=1
            if reads[0]==1: return 'title'
            if reads[0]==2: return 'transition'
            if reads[0] <= 5: raise OSError('C:/private/secret frame failure')
            return 'world'
        action_rows=[SimpleNamespace(name='抓取',confidence=.99),SimpleNamespace(name='跳跃',confidence=.99),SimpleNamespace(name='冲刺',confidence=.99),SimpleNamespace(name='召唤马匹',confidence=.99)]
        def ocr(f):
            if f == 'title': return title
            if f == 'world': return action_rows
            return []
        ok = rt._run_auto_enter_world(self.adapter, reader, ocr, object(), stop_fn=lambda: False, session_id=2, timeout=10.0)
        self.assertTrue(ok)
        self.assertEqual(len(self.click_calls()), 1)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(trace['hud_confirmed_via'], 'ocr')
        self.assertEqual(trace['hud_summary']['stats']['read_errors'], 3)
        self.assertNotIn('private', str(trace)); self.assertNotIn('secret', str(trace))
        self.adapter, self.client, _ = make_adapter()
        reads[0]=0
        def bad_reader():
            reads[0]+=1
            if reads[0]==1: return 'title'
            if reads[0]==2: return 'transition'
            raise TimeoutError('C:/private/secret timeout')
        ok = rt._run_auto_enter_world(self.adapter, bad_reader, lambda f: title if f=='title' else [], object(),
                                      stop_fn=lambda: False, session_id=2, timeout=5.0, hud_timeout=1.0)
        self.assertFalse(ok)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'hud_unconfirmed_readonly')
        self.assertEqual(trace['hud_summary']['last']['reason'], 'frame_read_error')
        self.assertEqual(trace['hud_summary']['last']['error_type'], 'TimeoutError')
        self.assertEqual(trace['hud_summary']['stats']['read_errors'], 4)
        self.assertNotIn('private', str(trace)); self.assertNotIn('secret', str(trace))

    def test_t65_real_hud_probe_reports_template_statuses_ocr_failure_and_strong_actions(self):
        import numpy as np
        from pathlib import Path
        from ok.feature.FeatureSet import FeatureSet
        from src.daily_flow import template_match
        root = Path(rt.__file__).resolve().parents[1]
        fs = FeatureSet(False, str(root/'assets'/'features.json'), 0, 0, template_folder=str(root/'assets'/'templates'))
        blank = np.zeros((1080,1920,3), np.uint8)
        title = static_title_boxes()
        with patch.object(rt, '_auto_entry_world_hud', rt._AUTO_ENTRY_WORLD_HUD_ORIGINAL):
            p = rt._auto_entry_world_probe(None, fs, lambda f: title)
            self.assertFalse(p['confirmed']); self.assertEqual(p['reason'], 'empty_frame'); self.assertEqual(p['frame_status'], 'empty_frame')
            p = rt._auto_entry_world_probe(blank, None, lambda f: title)
            self.assertFalse(p['confirmed']); self.assertEqual(p['reason'], 'template_unavailable'); self.assertEqual(p['template_status'], 'feature_set_unavailable')
            p = rt._auto_entry_world_probe(blank, fs, lambda f: (_ for _ in ()).throw(PermissionError('secret')))
            self.assertFalse(p['confirmed']); self.assertEqual(p['reason'], 'ocr_failed'); self.assertEqual(p['ocr_status'], 'ocr_failed'); self.assertEqual(p['ocr_error_type'], 'PermissionError')
            self.assertNotIn('secret', str(p))
            detail = rt._auto_entry_world_hud_detail(blank, fs)
            self.assertFalse(detail['confirmed']); self.assertEqual(detail['status'], 'template_no_hit'); self.assertEqual(detail['missing'], [])
            class MissingFS:
                def feature_exists(self, name): return False
            with patch.object(template_match, 'unique_hit', return_value=None):
                detail_missing = rt._auto_entry_world_hud_detail(blank, MissingFS())
                self.assertEqual(detail_missing['status'], 'template_missing'); self.assertEqual(len(detail_missing['missing']), 5)
                with patch.object(template_match, 'unique_hit', side_effect=RuntimeError('ambiguous visual template')):
                    detail_err = rt._auto_entry_world_hud_detail(blank, fs)
                    self.assertEqual(detail_err['status'], 'template_error'); self.assertEqual(detail_err['error_type'], 'RuntimeError')
        def box(name, confidence=.99):
            return SimpleNamespace(name=name, confidence=confidence, x=0,y=0,width=10,height=10)
        for boxes in ([box('抓取'),box('跳跃'),box('冲刺'),box('召唤马匹')],
                      [box('抓取'),box('跳跃'),box('冲刺')],
                      [box('任务追踪'),box('抓取'),box('跳跃')],
                      [box('任务追踪'),box('地图'),box('背包'),box('UID:123')],
                      [box('任务'),box('地图'),box('角色')]):
            self.assertTrue(rt._auto_entry_world_hud_ocr(boxes), [b.name for b in boxes])
        for boxes in ([box('设置'),box('返回'),box('UID:123')],
                      [box('设置'),box('返回'),box('UID:123'),box('HP:100')],
                      [box('抓取'),box('跳跃'),box('设置'),box('返回'),box('UID:123')],
                      [box('任务追踪'),box('设置'),box('返回')],
                      [box('抓取'),box('跳跃'),box('冲刺',.4)]):
            self.assertFalse(rt._auto_entry_world_hud_ocr(boxes), [b.name for b in boxes])
        with patch.object(rt, '_auto_entry_world_hud', rt._AUTO_ENTRY_WORLD_HUD_ORIGINAL):
            p = rt._auto_entry_world_probe(blank, None, lambda f: [box('设置'),box('返回'),box('UID:123')])
            self.assertFalse(p['confirmed']); self.assertEqual(p['ocr_status'], 'ocr_insufficient'); self.assertEqual(p['ocr_terms_count'], 0); self.assertEqual(p['reason'], 'template_unavailable')
            p = rt._auto_entry_world_probe(blank, None, lambda f: [box('抓取'),box('跳跃'),box('冲刺'),box('召唤马匹')])
            self.assertTrue(p['confirmed']); self.assertEqual(p['via'], 'ocr'); self.assertEqual(p['reason'], 'ocr_confirmed'); self.assertEqual(p['ocr_terms_count'], 4)

@unittest.skipIf(_MISSING, _MISSING or "")
class T70AutoEntrySlowForegroundTests(unittest.TestCase):
    """t70: 120s read-only readiness wait, sparse sanitized diagnostics, fresh prompt after recovery."""

    def setUp(self):
        self.now = 100.0
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.events = []
        self.start(patch.object(rt, '_title_event', side_effect=lambda a, event, **kw: self.events.append((event, kw))))
        self.adapter, self.client, _ = make_adapter()
        self.client.state['foreground'] = False
        self.tabs = []

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def click_calls(self):
        return [kw for cmd, kw in self.client.calls if cmd == 'click']

    def names(self):
        return [cmd for cmd, _ in self.client.calls]

    def _events(self, name):
        return [kw for event, kw in self.events if event == name]

    def _run(self, adapter=None, frames=None, ocr=None, **kw):
        adapter = adapter or self.adapter
        pending = list(frames or [])
        def reader():
            return pending.pop(0) if pending else None
        kw.setdefault('stop_fn', lambda: False)
        kw.setdefault('session_id', self.client.state.get('session', 2))
        return rt._run_auto_enter_world(adapter, reader, ocr or (lambda f: []), object(), **kw)

    def test_t70_default_timeout_constants_and_slow_loading_before_title_not_counted(self):
        self.assertEqual(rt.AUTO_ENTRY_READY_TIMEOUT, 360.0)
        self.assertEqual(rt.AUTO_ENTRY_TIMEOUT, 2400.0)
        self.assertEqual(rt.AUTO_ENTRY_HUD_TIMEOUT, 360.0)
        self.assertEqual(rt.AUTO_ENTRY_FOCUS_BACKOFF, (2.0, 5.0, 10.0, 20.0, 30.0, 60.0))
        self.assertEqual(rt.AUTO_ENTRY_FOCUS_MAX_ATTEMPTS, 12)
        self.assertEqual(rt.AUTO_ENTRY_RECOVERY_GRACE, 120.0)
        import numpy as np
        title = static_title_boxes()
        prompt_title = title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        # 130 seconds of non-title loading (poll 0.5 => 260 frames) then title prompt is ready.
        adapter, client = T57AutoEntryTests._t63_wired_chain(self, foreground=True)[:2]
        self.adapter, self.client = adapter, client
        client.state['session'] = 2
        frames = [np.broadcast_to(np.uint8(30), (1080, 1920, 3)) for _ in range(560)]
        # Non-title loading at poll .25 for 530 frames = 132.5s, then title + prompt are ready.
        loads = [0]
        def ocr2(frame):
            loads[0] += 1
            if loads[0] <= 530: return [prompt_box('正在编译着色器,请耐心等待', 300, 700, 600, 40, .98)]
            return prompt_title
        ok = self._run(frames=frames, ocr=ocr2, timeout=600.0, hud_timeout=1.0)
        # After first prompt click prompt stays -> clicks then HUD unconfirmed readonly; that's okay; key is it clicked despite >120s loading.
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'hud_unconfirmed_readonly')
        self.assertGreater(loads[0], 530)
        self.assertGreaterEqual(self.now - 100.0, 132.0)
        self.assertGreaterEqual(len(self.click_calls()), 1)
        self.assertEqual(len(self._events('auto_entry_foreground_wait')), 0)
        self.assertTrue(self._events('auto_entry_brightness_diag'))

    def test_t70_foreground_lost_over_30s_then_recovers_new_prompt_frame_clicks_once(self):
        import numpy as np
        adapter, client = T57AutoEntryTests._t63_wired_chain(self, foreground=False)[:2]

        self.adapter, self.client = adapter, client
        client.state['session'] = 2
        def recover(c):
            if self.now >= 100.0 + 45.0:
                c.state['foreground'] = True
        client.on_window_info = recover
        title = static_title_boxes()
        prompt_title = title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        bright = np.broadcast_to(np.uint8(90), (1080, 1920, 3))
        dim = np.broadcast_to(np.uint8(15), (1080, 1920, 3))
        hud = np.broadcast_to(np.uint8(1), (1080, 1920, 3))
        rec_reads = [0]
        def ocr(frame):
            if self.now < 145.0:
                return title
            rec_reads[0] += 1
            return prompt_title if rec_reads[0] <= 8 else []
        # dark/dim during >30s read-only wait then bright fresh frames, HUD right after prompt disappears.
        def reader():
            if self.now < 145.0:
                return dim
            if rec_reads[0] <= 8:
                return bright
            return hud
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is hud) as hudfn:
            ok = rt._run_auto_enter_world(adapter, reader, ocr, object(), stop_fn=lambda: False, session_id=2, timeout=150.0, hud_timeout=2.0)
        self.assertTrue(ok, adapter._ok_auto_entry_last_trace)
        clicks = self.click_calls()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (960, 540))
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(trace['recovery_gate'], 'fresh_prompt_ready')
        self.assertTrue(trace['recovered_prompt_ready'])
        self.assertGreaterEqual(trace['ready_wait_total_s'], 44.5)
        self.assertLess(trace['ready_wait_total_s'], 360.0)
        self.assertFalse(trace.get('ready_wait_timed_out', False))
        names = [e for e, _ in self.events]
        self.assertIn('auto_entry_foreground_wait', names)
        self.assertIn('auto_entry_brightness_diag', names)
        self.assertIn('auto_entry_foreground_recovered', names)
        self.assertNotIn('auto_entry_not_ready_timeout', names)
        wait = self._events('auto_entry_foreground_wait')[0]
        self.assertEqual(wait['reason'], 'foreground_not_ready')
        self.assertEqual(wait['timeout_s'], 360.0)
        self.assertFalse(wait['foreground_ready'])
        self.assertFalse(wait['prompt_ready'])  # title OCR while occluded/dim is not interactive prompt
        rec = self._events('auto_entry_foreground_recovered')[0]
        # Recovery detection frame is discarded even if its OCR had prompt_ready; only a newly read frame may click.
        self.assertFalse(rec['fresh_frame'], rec); self.assertTrue(rec['prompt_ready'], rec)
        self.assertTrue(rec['foreground_ready']); self.assertFalse(rec['click_allowed'])
        self.assertTrue(rec['discarded'])
        self.assertTrue(trace.get('recovery_frame_discarded'))
        self.assertGreaterEqual(rec['waited_s'], 44.5)
        self.assertLess(len(self.events), 60)
        serialized = str(self.events) + ' ' + str(trace)
        for private in ('CLICK TO START', '白银之城', '公告', 'UID', '正在编译', '12345'):
            self.assertNotIn(private, serialized)

    def test_t70_120s_never_recovers_zero_input_timeout_and_sparse_diag(self):
        import numpy as np
        adapter, client = T57AutoEntryTests._t63_wired_chain(self, foreground=False)[:2]

        self.adapter, self.client = adapter, client
        client.state['session'] = 2
        title = static_title_boxes() + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        dark = np.broadcast_to(np.uint8(8), (1080, 1920, 3))
        self.start(patch.object(rt, 'AUTO_ENTRY_READY_TIMEOUT', 120.0))
        ok = self._run(frames=[dark for _ in range(720)], ocr=lambda f: title, timeout=900.0)
        self.assertFalse(ok)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'driver_not_ready_readonly')
        self.assertEqual(trace['detail'], 'foreground_not_ready')
        self.assertEqual(trace['clicks'], [])
        self.assertTrue(trace.get('ready_wait_timed_out'))
        self.assertGreaterEqual(trace['ready_wait_s'], 120.0)
        self.assertLess(trace['ready_wait_s'], 120.3)
        self.assertEqual(self.click_calls(), [])
        self.assertNotIn('ok_probe', self.names())
        names = [e for e, _ in self.events]
        self.assertIn('auto_entry_foreground_wait', names)
        self.assertIn('auto_entry_foreground_waiting', names)
        self.assertIn('auto_entry_not_ready_timeout', names)
        self.assertNotIn('auto_entry_foreground_recovered', names)
        waits = self._events('auto_entry_foreground_waiting')
        self.assertGreaterEqual(len(waits), 5)
        self.assertLessEqual(len(waits), 10)
        timed = self._events('auto_entry_not_ready_timeout')[0]
        self.assertEqual(timed['reason'], 'foreground_not_ready')
        self.assertEqual(timed['timeout_s'], 120.0)
        self.assertFalse(timed['foreground_ready'])
        self.assertEqual(trace['frames'], 0)
        self.assertEqual(self._events('auto_entry_brightness_diag'), [])
        self.assertNotIn('private', str(self.events) + str(trace))

    def test_t70_recovery_with_static_title_only_never_clicks_or_requests_probe(self):
        import numpy as np
        adapter, client = T57AutoEntryTests._t63_wired_chain(self, foreground=False)[:2]

        self.adapter, self.client = adapter, client
        client.state['session'] = 2
        def recover(c):
            if self.now >= 100.0 + 35.0:
                c.state['foreground'] = True
        client.on_window_info = recover
        title = static_title_boxes()
        bright = np.broadcast_to(np.uint8(200), (1080, 1920, 3))
        frames = [bright] * 500
        with patch.object(rt, '_auto_entry_world_hud', return_value=False):
            ok = self._run(adapter=adapter, frames=frames, ocr=lambda f: title, timeout=100.0, hud_timeout=2.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'timeout_waiting_title')
        self.assertEqual(self.click_calls(), [])
        self.assertEqual(trace['clicks'], [])
        self.assertEqual(trace['recovery_gate'], 'prompt_not_ready')
        self.assertFalse(trace['recovered_prompt_ready'])
        self.assertIn('ok_probe', self.names())
        self.assertNotIn('click', self.names())
        self.assertNotIn('title_wake', self.names())
        self.assertNotIn('ok_clear_stop', self.names())
        rec = self._events('auto_entry_foreground_recovered')[0]
        self.assertFalse(rec['fresh_frame']); self.assertFalse(rec['prompt_ready'])
        self.assertFalse(rec['click_allowed']); self.assertTrue(rec['foreground_ready'])
        self.assertTrue(rec['discarded'])
        # recovery happened around 35s, then ~65s waiting prompt read-only with no clicks; total caller timeout 100s
        self.assertAlmostEqual(self.now, 200.0, delta=0.6)

    def test_t70_recovery_then_prompt_appears_on_new_frame_only_then_one_click(self):
        import numpy as np
        adapter, client = T57AutoEntryTests._t63_wired_chain(self, foreground=False)[:2]

        self.adapter, self.client = adapter, client
        client.state['session'] = 2
        def recover(c):
            if c.window_info_calls >= 4:
                c.state['foreground'] = True
        client.on_window_info = recover
        title = static_title_boxes()
        prompt = title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        rec_reads = [0]
        bright = np.broadcast_to(np.uint8(30), (1080, 1920, 3))
        hud = np.broadcast_to(np.uint8(1), (1080, 1920, 3))
        def ocr(frame):
            if self.now < 102.0:
                return title
            rec_reads[0] += 1
            if rec_reads[0] <= 6: return title
            if rec_reads[0] <= 10: return prompt
            return []
        def reader():
            if self.now < 102.0 or rec_reads[0] <= 10:
                return bright
            return hud
        # Track world confirmation: only hud should count; patch HUD predicate to identity.
        # reader may return the same hud repeatedly after list empty; world lambda true for hud.
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is hud):
            ok = rt._run_auto_enter_world(adapter, reader, ocr, object(), stop_fn=lambda: False, session_id=2, timeout=150.0, hud_timeout=2.0)
        self.assertTrue(ok, adapter._ok_auto_entry_last_trace)
        clicks = self.click_calls()
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (960, 540))
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertEqual(trace['recovery_gate'], 'fresh_prompt_ready')
        rec = self._events('auto_entry_foreground_recovered')[0]
        self.assertFalse(rec['prompt_ready'])
        self.assertFalse(rec['click_allowed'])
        self.assertGreaterEqual(rec_reads[0], 11)

    def test_t70_cancel_and_identity_change_during_long_wait_stop_timely_zero_input(self):
        import numpy as np
        for mode in ('cancel', 'identity'):
            with self.subTest(mode=mode):
                patch.stopall()
                self.setUp()
                adapter, client, _, _ = T57AutoEntryTests._t63_wired_chain(self, foreground=False)
                self.adapter, self.client = adapter, client
                client.state['session'] = 2
                title = static_title_boxes() + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
                dark = np.broadcast_to(np.uint8(8), (1080, 1920, 3))
                state = {'stops': 0}
                def stop():
                    state['stops'] += 1
                    return mode == 'cancel' and state['stops'] >= 4
                def oninfo(c):
                    if mode == 'identity' and c.window_info_calls >= 3:
                        c.state['session'] = 99
                client.on_window_info = oninfo
                ok = self._run(adapter=adapter, frames=[dark] * 80, ocr=lambda f: title, stop_fn=stop, timeout=900.0)
                self.assertFalse(ok)
                trace = adapter._ok_auto_entry_last_trace
                self.assertEqual(trace['code'], 'cancelled' if mode == 'cancel' else 'identity_changed')
                self.assertEqual(trace['clicks'], [])
                self.assertEqual(self.click_calls(), [])
                self.assertNotIn('ok_probe', self.names())
                self.assertNotIn('click', self.names())
                self.assertLess(self.now - 100.0, 5.0)
                if mode == 'identity':
                    detail = self._events('auto_entry_error')[-1]
                    self.assertEqual(detail['detail'], 'identity_changed')
                    self.assertEqual(detail['stage'], 'preflight')

    def test_t70_brightness_diag_sanitized_sparse_changes_and_bounds(self):
        import numpy as np
        self.assertIsNone(rt._auto_entry_frame_brightness(None))
        self.assertIsNone(rt._auto_entry_frame_brightness('not-a-frame'))
        self.assertAlmostEqual(rt._auto_entry_frame_brightness(np.broadcast_to(np.uint8(255), (1080, 1920, 3))), 1.0)
        self.assertAlmostEqual(rt._auto_entry_frame_brightness(np.broadcast_to(np.uint8(51), (1080, 1920, 3))), 0.2)
        adapter, client = T57AutoEntryTests._t63_wired_chain(self, foreground=True)[:2]

        self.adapter, self.client = adapter, client
        client.state['session'] = 2
        title = static_title_boxes() + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        vals = [30, 30, 120, 30, 30, 200, 30, 30, 30, 30, 30, 30]
        frames = [np.broadcast_to(np.uint8(v), (1080, 1920, 3)) for v in vals]
        ok = self._run(frames=frames, ocr=lambda f: title, timeout=3.0, hud_timeout=0.5)
        self.assertFalse(ok)
        self.assertGreaterEqual(len(self.click_calls()), 1)
        bl = self._events('auto_entry_brightness_diag')
        # values: 30 ->120 (change) ->30(change) ->200(change) ->30(change): first 30 + 4 changes =5
        self.assertEqual(len(bl), 5)
        self.assertEqual([item['brightness'] for item in bl], [round(v / 255.0, 3) for v in (30, 120, 30, 200, 30)])
        self.assertTrue(all(0.0 <= item['brightness'] <= 1.0 for item in bl))
        self.assertTrue(all(isinstance(item['brightness'], float) for item in bl))
        self.assertTrue(all('shape' in item and 'prompt_ready' in item and 'is_title' in item for item in bl))
        self.assertTrue(all(item['prompt_ready'] for item in bl))
        serialized = str(self.events)
        for private in ('CLICK TO START', '白银之城', '公告', 'private', 'pixels', 'frame_bytes'):
            self.assertNotIn(private, serialized)

@unittest.skipIf(_MISSING, _MISSING or "")
class T74RecoveryAndDeadlineTests(unittest.TestCase):
    """t74: discard pre-recovery frames; absolute 900/120/120 deadlines and cancellation after every slow step."""

    def setUp(self):
        self.now = 100.0
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.events = []
        self.start(patch.object(rt, '_title_event', side_effect=lambda a, event, **kw: self.events.append((event, kw))))
        import numpy as np
        self.bright = np.broadcast_to(np.uint8(80), (1080, 1920, 3))
        self.hud_frame = np.broadcast_to(np.uint8(1), (1080, 1920, 3))
        self.title = static_title_boxes()
        self.prompt = self.title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def wire(self, foreground=False):
        adapter, client, _, _ = T57AutoEntryTests._t63_wired_chain(self, foreground=foreground)
        client.state['session'] = 2
        return adapter, client

    def click_calls(self):
        return [kw for cmd, kw in self.client.calls if cmd == 'click']

    def events_named(self, name):
        return [kw for event, kw in self.events if event == name]

    def _run(self, adapter, client, reader, ocr, **kw):
        self.client = client
        kw.setdefault('stop_fn', lambda: False)
        kw.setdefault('session_id', 2)
        return rt._run_auto_enter_world(adapter, reader, ocr, object(), **kw)

    def test_t74_r2_old_frame_prompt_discarded_new_static_title_no_prompt_zero_clicks(self):
        adapter, client = self.wire(foreground=False)
        self.adapter, self.client = adapter, client
        def recover(c):
            if self.now >= 101.0:
                c.state['foreground'] = True
        client.on_window_info = recover
        reads = {'n': 0}
        def reader():
            reads['n'] += 1
            return self.bright
        # While not ready, OCR reports a fully valid prompt on every old frame.
        # After the recovery-detection frame is discarded, newly read frames are static title.
        recovery_done = {'flag': False}
        original_on_info = client.on_window_info
        def mark_recovery(c):
            original_on_info(c)
            if c.state['foreground'] is True:
                recovery_done['flag'] = True
        client.on_window_info = mark_recovery
        def ocr(frame):
            if not recovery_done['flag'] or reads['n'] == 1:
                return self.prompt
            return self.title
        with patch.object(rt, '_auto_entry_world_hud', return_value=False):
            ok = self._run(adapter, client, reader, ocr, timeout=6.0, hud_timeout=0.5)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(self.click_calls(), [])
        self.assertEqual(trace['clicks'], [])
        self.assertEqual(trace['code'], 'timeout_waiting_title', trace)
        self.assertIn('ok_probe', client.names())
        self.assertNotIn('click', client.names())
        self.assertTrue(trace['recovery_frame_discarded'])
        self.assertFalse(trace['prompt_seen'])  # old prompt latch rolled back
        self.assertEqual(trace['recovery_gate'], 'prompt_not_ready')
        rec = self.events_named('auto_entry_foreground_recovered')[0]
        self.assertTrue(rec['prompt_ready'], rec)  # old frame really was valid
        self.assertFalse(rec['fresh_frame']); self.assertFalse(rec['click_allowed']); self.assertTrue(rec['discarded'])
        # At least one brand-new frame was read after discard.
        self.assertGreaterEqual(reads['n'], 2)

    def test_t74_r2_old_frame_prompt_discarded_new_world_zero_clicks_confirms_already_world(self):
        adapter, client = self.wire(foreground=False)
        self.client = client
        def recover(c):
            if self.now >= 101.0:
                c.state['foreground'] = True
        client.on_window_info = recover
        reads = {'n': 0}
        def reader():
            reads['n'] += 1
            return self.bright if self.now < 101.0 else self.hud_frame
        def ocr(frame):
            if frame is self.hud_frame:
                return []
            if self.now < 101.0:
                return self.prompt
            return self.title
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is self.hud_frame):
            ok = self._run(adapter, client, reader, ocr, timeout=20.0, hud_timeout=2.0)
        self.assertTrue(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'already_world_zero_input', trace)
        self.assertTrue(trace['zero_input_world'])
        self.assertEqual(self.click_calls(), [])
        self.assertEqual(trace['clicks'], [])
        self.assertIn('ok_probe', client.names())
        self.assertNotIn('click', client.names())
        self.assertNotIn('title_wake', client.names())
        rec = self.events_named('auto_entry_foreground_recovered')[0]
        self.assertFalse(rec['click_allowed']); self.assertFalse(rec['fresh_frame']); self.assertTrue(rec['discarded'])
        self.assertFalse(trace['prompt_seen'])
        self.assertGreaterEqual(reads['n'], 2)

    def test_t74_r2_old_valid_prompt_new_frame_prompt_ready_clicks_from_new_frame_only(self):
        adapter, client = self.wire(foreground=False)
        self.client = client
        def recover(c):
            if self.now >= 101.0:
                c.state['foreground'] = True
        client.on_window_info = recover
        reads = {'n': 0}
        seen_reads = []
        def reader():
            reads['n'] += 1
            return self.bright
        def ocr(frame):
            seen_reads.append(reads['n'])
            return self.prompt
        # New frame prompt after recovery is clickable once, then static -> HUD readonly.
        def ocr2(frame):
            seen_reads.append(reads['n'])
            if self.now < 101.0:
                return self.prompt
            return self.prompt if reads['n'] <= 6 else self.title
        with patch.object(rt, '_auto_entry_world_hud', return_value=False):
            ok = self._run(adapter, client, reader, ocr2, timeout=10.0, hud_timeout=0.5)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(len(self.click_calls()), 1)
        self.assertEqual((self.click_calls()[0]['x'], self.click_calls()[0]['y']), (960, 540))
        self.assertTrue(trace['recovered_prompt_ready'])
        rec = self.events_named('auto_entry_foreground_recovered')[0]
        self.assertFalse(rec['fresh_frame']); self.assertFalse(rec['click_allowed']); self.assertTrue(rec['discarded'])
        self.assertTrue(trace['recovery_frame_discarded'])
        # The clicked prompt came from a later read than the discarded recovery frame.
        self.assertGreaterEqual(seen_reads[-1], 2)

    def test_t74_r3_slow_frame_reader_crossing_900_no_click_no_confirm(self):
        adapter, client = self.wire(foreground=True)
        self.client = client
        reads = {'n': 0}
        def reader():
            reads['n'] += 1
            self.now = deadline[0] + 5.0
            return self.bright
        def ocr(frame):
            return self.prompt
        deadline = [self.now + 900.0]
        ok = self._run(adapter, client, reader, ocr, timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['clicks'], [])
        self.assertEqual(self.click_calls(), [])
        self.assertIn('ok_probe', client.names())
        self.assertEqual(trace['code'], 'timeout_waiting_title')
        self.assertEqual(trace['deadline_stage'], 'frame_reader')

    def test_t74_r3_slow_ocr_crossing_900_no_click(self):
        adapter, client = self.wire(foreground=True)
        self.client = client
        def reader(): return self.bright
        def ocr(frame):
            self.now += 901.0
            return self.prompt
        ok = self._run(adapter, client, reader, ocr, timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['clicks'], []); self.assertEqual(self.click_calls(), [])
        self.assertIn('ok_probe', client.names())
        self.assertEqual(trace['code'], 'timeout_waiting_title')
        self.assertEqual(trace['deadline_stage'], 'ocr')

    def test_t74_r3_slow_window_info_crossing_900_or_ready360_no_click(self):
        # Case A: overall 900 crossed during window_info.
        adapter, client = self.wire(foreground=True)
        self.client = client
        def slow_info(c):
            if c.window_info_calls == 1:
                self.now += 901.0
        client.on_window_info = slow_info
        ok = self._run(adapter, client, lambda: self.bright, lambda f: self.prompt, timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'timeout_waiting_title')
        self.assertEqual(trace['deadline_stage'], 'preflight')
        self.assertEqual(trace['clicks'], []); self.assertNotIn('click', client.names()); self.assertNotIn('ok_probe', client.names())

        # Case B: ready wait 360 crossed during a slow window_info that returns foreground ready.
        self.setUp()
        adapter, client = self.wire(foreground=False)
        self.client = client
        def recover_late(c):
            if self.now < 130.0:
                c.state['foreground'] = False
            elif not getattr(c, '_slow_done', False):
                c._slow_done = True
                c.state['foreground'] = True
                self.now += 355.0  # returns foreground-ready window_info after crossing the 360s readiness cap
        client.on_window_info = recover_late
        ok = self._run(adapter, client, lambda: self.bright, lambda f: self.prompt, timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertTrue(trace.get('ready_wait_timed_out'))
        self.assertEqual(trace['clicks'], []); self.assertNotIn('click', client.names()); self.assertNotIn('ok_probe', client.names())
        self.assertFalse(trace.get('recovery_frame_discarded', False))
        self.assertEqual(trace['deadline_stage'], 'ready_wait_after_preflight')

    def test_t74_r3_slow_probe_crossing_900_no_click_and_cancel_during_probe(self):
        for mode in ('deadline', 'cancel'):
            with self.subTest(mode=mode):
                patch.stopall()
                self.setUp()
                adapter, client = self.wire(foreground=True)
                self.client = client
                stop = {'flag': False}
                def call(cmd, **kw):
                    if cmd == 'ok_probe':
                        if mode == 'deadline':
                            self.now += 901.0
                        else:
                            stop['flag'] = True
                    return orig(cmd, **kw)
                orig = client.call
                client.call = call
                ok = self._run(adapter, client, lambda: self.bright, lambda f: self.prompt,
                               stop_fn=lambda: stop['flag'], timeout=900.0, hud_timeout=120.0)
                self.assertFalse(ok)
                trace = adapter._ok_auto_entry_last_trace
                self.assertEqual(trace['clicks'], []); self.assertNotIn('click', client.names())
                if mode == 'deadline':
                    self.assertEqual(trace['code'], 'timeout_waiting_title')
                    self.assertEqual(trace['deadline_stage'], 'identity_probe')
                else:
                    self.assertEqual(trace['code'], 'cancelled')
                    self.assertEqual(trace['cancelled_stage'], 'identity_probe')

    def test_t74_r3_slow_hud_frame_crossing_120_no_false_confirmation(self):
        adapter, client = self.wire(foreground=True)
        self.client = client
        reads = {'n': 0}
        def reader():
            reads['n'] += 1
            if reads['n'] <= 2:
                return self.bright
            # First HUD read is slow and crosses the independent 120s HUD deadline.
            self.now += 121.0
            return self.hud_frame
        def ocr(frame):
            if reads['n'] == 1:
                return self.prompt
            if reads['n'] == 2:
                return self.title  # prompt disappeared -> enter read-only HUD loop
            return []
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is self.hud_frame):
            ok = self._run(adapter, client, reader, ocr, timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(len(trace['clicks']), 1, trace)  # only initial pre-HUD title click
        self.assertEqual(trace['code'], 'hud_unconfirmed_readonly', trace)
        self.assertEqual(trace['hud_deadline_stage'], 'frame_reader')
        self.assertEqual(trace['hud_summary']['outcome'], 'timeout')
        self.assertNotEqual(trace['hud_summary'].get('via'), 'template')
        self.assertGreaterEqual(trace['hud_elapsed_s'], 120.0)
        self.assertEqual(len(self.click_calls()), 1)  # only initial title prompt click; none after HUD deadline

    def test_t74_r3_slow_hud_probe_crossing_120_no_false_confirmation_and_cancel(self):
        for mode in ('deadline', 'cancel'):
            with self.subTest(mode=mode):
                patch.stopall()
                self.setUp()
                adapter, client = self.wire(foreground=True)
                self.client = client
                reads = {'n': 0}
                stop = {'flag': False}
                def reader():
                    reads['n'] += 1
                    return self.bright if reads['n'] <= 2 else self.hud_frame
                def ocr(frame):
                    if reads['n'] == 1:
                        return self.prompt
                    if reads['n'] == 2:
                        return self.title
                    return []
                def slow_probe(frame, features):
                    if frame is self.hud_frame:
                        if mode == 'deadline':
                            self.now += 121.0
                        else:
                            stop['flag'] = True
                    return frame is self.hud_frame
                with patch.object(rt, '_auto_entry_world_hud', side_effect=slow_probe):
                    ok = self._run(adapter, client, reader, ocr, stop_fn=lambda: stop['flag'], timeout=900.0, hud_timeout=120.0)
                self.assertFalse(ok)
                trace = adapter._ok_auto_entry_last_trace
                self.assertEqual(len(trace['clicks']), 1, trace)  # only pre-HUD title click, none during/after slow HUD probe
                if mode == 'deadline':
                    self.assertEqual(trace['code'], 'hud_unconfirmed_readonly')
                    self.assertEqual(trace['hud_deadline_stage'], 'probe')
                    self.assertEqual(trace['hud_summary']['outcome'], 'timeout')
                    self.assertNotIn('template_confirmed', trace['hud_summary']['stats'].keys() - {'template_confirmed'})
                    self.assertEqual(trace['hud_summary']['stats']['template_confirmed'], 0)
                    self.assertGreaterEqual(trace['hud_elapsed_s'], 120.0)
                else:
                    self.assertEqual(trace['code'], 'cancelled')
                    self.assertEqual(trace['hud_summary']['outcome'], 'cancelled')

    def test_t74_r3_zero_input_world_confirmation_after_deadline_not_true_and_cancel(self):
        # Already-world non-title frame; slow HUD confirmation crosses overall 900 -> no true "already_world".
        adapter, client = self.wire(foreground=True)
        self.client = client
        reads = {'n': 0}
        def reader():
            reads['n'] += 1
            return self.bright
        def ocr(frame):
            return []  # non-title
        calls = {'n': 0}
        def slow_confirm(frame, features):
            calls['n'] += 1
            if calls['n'] == 1:
                self.now += 901.0
            return True
        with patch.object(rt, '_auto_entry_world_hud', side_effect=slow_confirm):
            ok = self._run(adapter, client, reader, ocr, timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(self.click_calls(), [])
        self.assertNotIn('already_world_zero_input', str(trace['code']))
        self.assertEqual(trace['code'], 'timeout_waiting_title')
        self.assertEqual(trace['deadline_stage'], 'already_world_result')

        # Slow zero-input world confirmation with cancellation -> cancelled, never true.
        self.setUp()
        adapter, client = self.wire(foreground=True)
        self.client = client
        stop = {'flag': False}
        def slow_cancel(frame, features):
            stop['flag'] = True
            return True
        with patch.object(rt, '_auto_entry_world_hud', side_effect=slow_cancel):
            ok = self._run(adapter, client, lambda: self.bright, lambda f: [], stop_fn=lambda: stop['flag'], timeout=900.0, hud_timeout=120.0)
        self.assertFalse(ok)
        trace = adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['code'], 'cancelled')
        self.assertEqual(trace['cancelled_stage'], 'already_world_result')
        self.assertEqual(self.click_calls(), [])

@unittest.skipIf(_MISSING, _MISSING or "")
class T80ColdStartFocusAndRecoveryTests(unittest.TestCase):
    """#109: fake clock only; explicitly-started bounded focus, fresh recovery, no infinite retry."""

    def setUp(self):
        self.now = 100.0
        self.start(patch.object(rt.time, 'monotonic', side_effect=lambda: self.now))
        self.start(patch.object(rt.time, 'sleep', side_effect=self.sleep))
        self.events = []
        self.start(patch.object(rt, '_title_event', side_effect=lambda a, event, **kw: self.events.append((event, kw))))
        import numpy as np
        self.bright = np.broadcast_to(np.uint8(90), (1080, 1920, 3))
        self.hud = np.broadcast_to(np.uint8(1), (1080, 1920, 3))
        self.title = static_title_boxes()
        self.prompt = self.title + [prompt_box('CLICK TO START', 750, 752, 419, 21, 1.0)]
        # Wired fake responds to window_info/ok_probe but performs no real I/O or input.
        self.adapter, self.client = T57AutoEntryTests._t63_wired_chain(self, foreground=False)[:2]
        self.client.state['session'] = 2
        self.client.state['elevated'] = True
        self.client.state['safety_stop'] = False
        self.focus_calls = []
        self.focus_replies = []
        original = self.client.call

        self.capabilities_supported = True
        self.capability_calls = []
        self.capabilities_override = None
        self.capabilities = {'ok': True, 'command': 'front', 'focus_policy': rt.AUTO_ENTRY_FOCUS_POLICY, 'session': 2}
        def call(cmd, **kwargs):
            if cmd == 'ok_focus_capabilities':
                self.client.calls.append((cmd, dict(kwargs)))
                self.capability_calls.append((self.now, dict(kwargs)))
                if self.capabilities_override is not None:
                    return dict(self.capabilities_override)
                if not self.capabilities_supported:
                    return {'error': 'unknown command ok_focus_capabilities'}
                return dict(self.capabilities)
            if cmd == 'front':
                self.client.calls.append((cmd, dict(kwargs)))
                self.focus_calls.append((self.now, dict(kwargs)))
                if self.focus_replies:
                    reply = self.focus_replies.pop(0)
                else:
                    reply = {'ok': True, 'focused': False, 'reason': 'native_front_not_confirmed', 'hwnd': 101, 'game_pid': 88}
                return dict(reply)
            return original(cmd, **kwargs)
        self.client.call = call
        self.reads = []

    def start(self, mocker):
        self.addCleanup(mocker.stop)
        return mocker.start()

    def sleep(self, seconds):
        self.now += seconds

    def _events(self, name):
        return [kw for event, kw in self.events if event == name]

    def test_t80_explicit_start_foreground_lost_uses_bounded_backoff_and_recovers_fresh_frame_once(self):
        recover_at = 230.0
        hud_at = 150.0
        self.focus_replies = [
            {'ok': False, 'focused': False, 'reason': 'native_front_not_confirmed', 'hwnd': 101, 'game_pid': 88},
            {'ok': True, 'focused': True, 'hwnd': 101, 'game_pid': 88},
            {'ok': False, 'focused': False, 'reason': 'native_front_not_confirmed', 'hwnd': 101, 'game_pid': 88},
            {'ok': False, 'focused': False, 'reason': 'native_front_not_confirmed', 'hwnd': 101, 'game_pid': 88},
        ]
        def on_info(c):
            if len(self.focus_calls) >= 2:
                c.state['foreground'] = True
        self.client.on_window_info = on_info
        state = {'reads': 0}
        clicked = {'count': 0, 'at': None}
        original_call = self.client.call
        def counted_call(cmd, **kwargs):
            if cmd == 'click':
                clicked['count'] += 1
                if clicked['at'] is None:
                    clicked['at'] = self.now
            return original_call(cmd, **kwargs)
        self.client.call = counted_call
        def reader():
            state['reads'] += 1
            self.reads.append(self.now)
            # Frame reader uses the same virtual clock as the worker; only a post-click
            # slow loading phase of 150s precedes HUD confirmation.
            return self.bright if clicked['at'] is None or self.now - clicked['at'] < hud_at else self.hud
        def ocr(frame):
            if frame is self.hud:
                return []
            # First frames after recovery carry stale prompt OCR; newer frames are static title.
            if clicked['count'] == 0 and len(self.focus_calls) >= 2 and state['reads'] <= 9:
                return self.prompt
            return self.title
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is self.hud):
            ok = rt._run_auto_enter_world(self.adapter, reader, ocr, object(), stop_fn=lambda: False,
                                          session_id=2, timeout=900.0, hud_timeout=230.0, interval=2.0, focus_enabled=True)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertTrue(ok, trace)
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertGreaterEqual(trace['focus_requests'], 2)
        self.assertLessEqual(trace['focus_requests'], rt.AUTO_ENTRY_FOCUS_MAX_ATTEMPTS)
        self.assertIn('auto_entry_focus_request', [e for e, _ in self.events])
        recovered = self._events('auto_entry_foreground_recovered')
        self.assertTrue(recovered)
        self.assertTrue(trace.get('recovery_frame_discarded'))
        self.assertEqual(trace['recovery_gate'], 'fresh_prompt_ready')
        clicks = [kw for cmd, kw in self.client.calls if cmd == 'click']
        self.assertEqual(len(clicks), 1)
        self.assertEqual((clicks[0]['x'], clicks[0]['y']), (960, 540))
        self.assertTrue(all(cmd not in ('send_key', 'key_down', 'mouse_down', 'move_relative', 'scroll', 'swipe', 'input_text')
                            for cmd in [c[0] for c in self.client.calls]))
        self.assertTrue(all(call['hwnd'] == 101 and call['session'] == 2 for call in [kw for _, kw in self.focus_calls]))
        times = [t for t, _ in self.focus_calls]
        for a, b in zip(times, times[1:]):
            self.assertGreaterEqual(b - a, rt.AUTO_ENTRY_FOCUS_BACKOFF[0])
        self.assertGreaterEqual(len(self._events('auto_entry_focus_request')), 2)

    def test_t80_direct_legacy_call_never_requests_focus(self):
        state = {'reads': 0}
        def reader():
            state['reads'] += 1
            return self.bright if state['reads'] == 1 else self.hud
        self.adapter, self.client = T57AutoEntryTests._t63_wired_chain(self, foreground=True)[:2]
        self.client.state['session'] = 2
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is self.hud):
            ok = rt._run_auto_enter_world(self.adapter, reader, lambda f: self.title if f is self.bright else [],
                                           object(), stop_fn=lambda: False, session_id=2, timeout=30.0, hud_timeout=2.0)
        self.assertTrue(ok)
        self.assertEqual([cmd for cmd, _ in self.client.calls if cmd in ('front', 'ok_focus_capabilities', 'ok_focus_game')], [])
        self.assertFalse(self.adapter._ok_auto_entry_last_trace['focus_enabled'])

    def test_t80_slow_loading_beyond_old_120_hud_cap_recovers_and_confirms_later(self):
        self.adapter, self.client = T57AutoEntryTests._t63_wired_chain(self, foreground=True)[:2]
        self.client.state['session'] = 2
        clicks = {'at': None}
        original = self.client.call
        def call(cmd, **kw):
            if cmd == 'click' and clicks['at'] is None:
                clicks['at'] = self.now
            return original(cmd, **kw)
        self.client.call = call
        def reader():
            if clicks['at'] is None:
                return self.bright
            return self.bright if self.now - clicks['at'] < 150.0 else self.hud
        def ocr(frame):
            return self.title if clicks['at'] is None else []
        with patch.object(rt, '_auto_entry_world_hud', side_effect=lambda f, features: f is self.hud):
            ok = rt._run_auto_enter_world(self.adapter, reader, ocr, object(), stop_fn=lambda: False,
                                           session_id=2, timeout=900.0, focus_enabled=False)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertTrue(ok, trace)
        self.assertEqual(trace['code'], 'world_hud_confirmed')
        self.assertGreaterEqual(trace['hud_elapsed_s'], 149.0)
        self.assertLess(trace['hud_elapsed_s'], 360.0)
        self.assertEqual(len([c for c in self.client.names() if c == 'click']), 1)

    def test_t80_focus_requests_stop_at_max_attempts_and_timeout_is_bounded_zero_clicks(self):
        # Keep the setUp fake wrapper so ok_focus_capabilities/native front are observable here.
        ok = rt._run_auto_enter_world(self.adapter, lambda: self.bright, lambda f: self.title, object(),
                                       stop_fn=lambda: False, session_id=2, timeout=800.0, hud_timeout=2.0, focus_enabled=True)
        self.assertFalse(ok)
        trace = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(trace['clicks'], [])
        self.assertEqual([kw for cmd, kw in self.client.calls if cmd == 'click'], [])
        self.assertLessEqual(trace['focus_requests'], rt.AUTO_ENTRY_FOCUS_MAX_ATTEMPTS)
        self.assertGreater(trace['focus_requests'], 0)
        self.assertTrue(trace.get('ready_wait_timed_out'))
        self.assertLessEqual(self.now - 100.0, 480.0)
        self.assertTrue(all(cmd not in ('send_key', 'key_down', 'mouse_down') for cmd in self.client.names()))

    def test_t80_cancel_and_identity_change_during_focus_stop_zero_input(self):
        for mode in ('cancel', 'identity'):
            with self.subTest(mode=mode):
                patch.stopall(); self.setUp()
                state = {'stops': 0}
                def stop():
                    state['stops'] += 1
                    return mode == 'cancel' and len(self.focus_calls) >= 1
                def oninfo(c):
                    if mode == 'identity' and len(self.focus_calls) >= 1:
                        c.state['hwnd'] = 999; c.state['game_pid'] = 888
                self.client.on_window_info = oninfo
                ok = rt._run_auto_enter_world(self.adapter, lambda: self.bright, lambda f: self.prompt, object(),
                                               stop_fn=stop, session_id=2, timeout=800.0, hud_timeout=2.0, focus_enabled=True)
                self.assertFalse(ok)
                tr = self.adapter._ok_auto_entry_last_trace
                self.assertEqual(tr['clicks'], [])
                self.assertEqual([c for c in self.client.names() if c == 'click'], [])
                self.assertEqual(tr['code'], 'cancelled' if mode == 'cancel' else 'identity_changed')
                self.assertLess(self.now - 100.0, 30.0)

    def test_t80_old_or_unsupported_agent_stops_safely_without_native_front(self):
        self.capabilities_supported = False
        ok = rt._run_auto_enter_world(self.adapter, lambda: self.bright, lambda f: self.title, object(),
                                       stop_fn=lambda: False, session_id=2, timeout=900.0, hud_timeout=2.0, focus_enabled=True)
        self.assertFalse(ok)
        tr = self.adapter._ok_auto_entry_last_trace
        self.assertEqual(tr['code'], 'stopped')
        self.assertEqual(tr['deadline_stage'], 'native_front_unsupported')
        self.assertFalse(tr['focus_native_supported'])
        self.assertEqual(self.focus_calls, [])
        self.assertEqual(self.client.names().count('ok_focus_capabilities'), 1)
        self.assertNotIn('front', self.client.names())
        self.assertNotIn('click', self.client.names())
        self.assertLess(self.now - 100.0, 3.0)

    def test_t80_wrong_policy_or_session_capability_stops_before_front(self):
        for override in (
            {'ok': True, 'command': 'front', 'focus_policy': 'legacy_side_effect', 'session': 2},
            {'ok': True, 'command': 'front', 'focus_policy': rt.AUTO_ENTRY_FOCUS_POLICY, 'session': 23},
            {'error': 'unknown command ok_focus_capabilities'},
            {},
        ):
            with self.subTest(override=override):
                patch.stopall(); self.setUp()
                self.capabilities_override = override
                ok = rt._run_auto_enter_world(self.adapter, lambda: self.bright, lambda f: self.title, object(),
                                               stop_fn=lambda: False, session_id=2, timeout=900.0, hud_timeout=2.0, focus_enabled=True)
                self.assertFalse(ok)
                self.assertEqual(self.focus_calls, [])
                self.assertEqual(self.client.names().count('ok_focus_capabilities'), 1)
                self.assertNotIn('front', self.client.names())
                self.assertEqual(self.adapter._ok_auto_entry_last_trace['deadline_stage'], 'native_front_unsupported')

    def test_t80_native_capability_negotiated_once_and_front_uses_exact_identity(self):
        self.focus_replies = [
            {'ok': False, 'focused': False, 'reason': 'native_front_not_confirmed', 'hwnd': 101, 'game_pid': 88},
            {'ok': True, 'focused': True, 'hwnd': 101, 'game_pid': 88},
        ]
        def on_info(c):
            if len(self.focus_calls) >= 2 and self.now >= 105.0:
                c.state['foreground'] = True
        self.client.on_window_info = on_info
        ok = rt._run_auto_enter_world(self.adapter, lambda: self.bright, lambda f: self.title, object(),
                                       stop_fn=lambda: False, session_id=2, timeout=900.0, hud_timeout=2.0, focus_enabled=True)
        tr = self.adapter._ok_auto_entry_last_trace
        self.assertFalse(ok); self.assertEqual(tr['code'], 'timeout_waiting_title')
        self.assertEqual(len(self.capability_calls), 1)
        self.assertTrue(tr['focus_native_supported'])
        self.assertGreaterEqual(len(self.focus_calls), 2)
        self.assertLessEqual(len(self.focus_calls), rt.AUTO_ENTRY_FOCUS_MAX_ATTEMPTS)
        self.assertTrue(all(kw.get('hwnd') == 101 and kw.get('session') == 2 for _, kw in self.focus_calls))
        self.assertTrue(all(cmd not in ('click', 'send_key', 'key_down', 'mouse_down', 'move_relative', 'scroll', 'swipe', 'input_text') for cmd in self.client.names()))
        self.assertTrue(all(cmd != 'ok_focus_game' for cmd in self.client.names()))
