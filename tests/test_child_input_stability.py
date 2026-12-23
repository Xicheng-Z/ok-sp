"""子会话输入驱动的指针核验与释放。替身 agent 按真实 ok_probe 的语义应答，不访问窗口或键鼠。"""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import child_session_runtime as rt
from src.estate_run import BONUS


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


class ChildPointerSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0;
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


class AgentClient(StrictPointerClient):
    """在指针语义之外记录物理按下状态。lost 中的命令生效后丢失回执，refused 中的命令不生效。"""

    def __init__(self):
        super().__init__()
        self.lost, self.refused, self.hooks = {}, {}, {}
        self.landed = []

    def call(self, cmd, **kwargs):
        hook = self.hooks.get(cmd)
        if hook:
            hook()
        if self.refused.get(cmd, 0) > 0:
            self.refused[cmd] -= 1
            self.calls.append((cmd, dict(kwargs)))
            raise OSError(f'refused {cmd}')
        reply = self.apply(cmd, kwargs)
        if self.lost.get(cmd, 0) > 0:
            self.lost[cmd] -= 1
            raise OSError(f'lost reply {cmd}')
        return reply

    def apply(self, cmd, kwargs):
        down = self.state['down']
        if cmd in ('key_down', 'key_up', 'mouse_down', 'mouse_up'):
            self.calls.append((cmd, dict(kwargs)))
            vk = rt._vk(kwargs['key'])
            if cmd.endswith('_down'):
                down.append(vk)
                self.landed.append(cmd)
            elif vk in down:
                down.remove(vk)
            return {'ok': True}
        if cmd in ('scroll', 'swipe', 'move_relative', 'input_text'):
            self.calls.append((cmd, dict(kwargs)))
            self.landed.append(cmd)
            return {'ok': True}
        if cmd == 'click':
            self.landed.append(cmd)
        return super().call(cmd, **kwargs)


class ChildReleaseTests(unittest.TestCase):
    def setUp(self):
        for mocker in (patch.object(rt.time, 'sleep'), patch.object(rt, '_f10_pressed', return_value=False)):
            mocker.start()
            self.addCleanup(mocker.stop)

    def make(self):
        client = AgentClient()
        window = SimpleNamespace(hwnd=0, visible_monitors=[], is_child_session=True)
        capture = SimpleNamespace(client=client, hwnd_window=window, capture_hwnd=0)
        adapter = rt.ChildSessionAdapter(capture, window, client)
        return adapter, client, adapter.foreground_input()

    def assert_released(self, client, driver):
        self.assertEqual((client.state['down'], driver._held_keys, driver._held_buttons, driver.point),
                         ([], set(), set(), None))

    def press(self, driver, key):
        device, code = driver._key_controller(key)
        device.press(code)
        return device, code

    def test_lost_or_refused_press_never_stays_held(self):
        presses = {
            'mouse_down': lambda d: d.mouse_down(100, 200),
            'key_down': lambda d: d.send_key_down('w'),
            'hold': lambda d: d.activity_keys(('w', 'shift'), .12, lambda: None),
            'left': lambda d: self.press(d, 'left'),
            'e': lambda d: self.press(d, 'e'),
        }
        for name, press in presses.items():
            cmd = 'mouse_down' if name in ('mouse_down', 'left') else 'key_down'
            for failure in ('lost', 'refused'):
                with self.subTest(name=name, failure=failure):
                    _, client, driver = self.make()
                    getattr(client, failure)[cmd] = 1
                    with self.assertRaises(RuntimeError):
                        press(driver)
                    self.assert_released(client, driver)
                    press(driver)  # 失败后没有残留的「已按住」状态

    def test_agent_error_inside_one_rpc_press_sends_release(self):
        for cmd, button, act in (
                ('click', 1, lambda d: d.click_client('activity_hand', (600, 460), lambda: None)),
                ('click', 2, lambda d: d._click_at(600, 460, key='right')),
                ('swipe', 1, lambda d: d.swipe(100, 200, 300, 400, 500))):
            with self.subTest(cmd=cmd, button=button):
                _, client, driver = self.make()

                def stuck():
                    client.state['down'].append(button)
                client.hooks[cmd] = stuck
                client.refused[cmd] = 1
                with self.assertRaisesRegex(RuntimeError, cmd):
                    act(driver)
                self.assert_released(client, driver)

    def test_every_failed_check_releases_two_keys_and_a_button(self):
        changes = {
            'focus': {'foreground': False}, 'latched': {'safety_stop': True},
            'window': {'hwnd': 202, 'match_hwnds': [202]}, 'agent': {'agent_pid': 13},
            'gone': {'exists': False}, 'outside': {'cursor_inside': False}, 'covered': {'cursor_on_game': False},
        }
        for name in (*changes, 'takeover', 'f10', 'probe_lost'):
            with self.subTest(name=name):
                _, client, driver = self.make()
                driver.send_key_down('w')
                self.press(driver, 'shift')
                self.press(driver, 'left')
                self.assertEqual(sorted(client.state['down']), [1, 16, 87])
                if name == 'takeover':
                    client.state['down'].append(69)
                elif name == 'f10':
                    client.state['down'].append(rt.F10_VK)
                elif name == 'probe_lost':
                    client.lost['ok_probe'] = 1
                else:
                    client.state.update(changes[name])
                landed = list(client.landed)
                with self.assertRaises(RuntimeError):
                    driver.check()
                left = {'takeover': [69], 'f10': [rt.F10_VK]}.get(name, [])
                self.assertEqual(client.state['down'], left)  # 人工按键不代为松开
                self.assertEqual((driver._held_keys, driver._held_buttons), (set(), set()))
                self.assertEqual(client.landed, landed)

    def test_failed_release_is_retried_by_every_exit(self):
        exits = {
            'mouse_up': lambda a, d: d.mouse_up('left'),
            'destroy': lambda a, d: d.on_destroy(),
            'adapter': lambda a, d: a.on_destroy(),
        }
        for name, leave in exits.items():
            with self.subTest(name=name):
                adapter, client, driver = self.make()
                driver.mouse_down(100, 200)
                client.refused['mouse_up'] = 1
                if name == 'mouse_up':
                    with self.assertRaisesRegex(RuntimeError, 'mouse_up'):
                        leave(adapter, driver)
                else:
                    leave(adapter, driver)
                self.assert_released(client, driver)

    def test_release_twice_and_partial_failure(self):
        _, client, driver = self.make()
        driver.send_key_down('w')
        driver.send_key_down('d')
        driver.mouse_down(100, 200)
        client.refused['key_up'] = 1  # 第一个键失败，其余仍要松开
        with self.assertRaisesRegex(RuntimeError, '释放失败'):
            driver.release_all()
        self.assertEqual((driver._held_keys, client.state['down']), ({'d'}, [68]))
        self.assertTrue(driver.release_all())
        self.assert_released(client, driver)
        before = len(client.calls)
        self.assertTrue(driver.release_all())
        driver.mouse_up()
        driver.send_key_up('w')
        self.assertEqual(len(client.calls), before)

    def test_error_reply_is_not_a_successful_release(self):
        _, client, driver = self.make()
        driver.send_key_down('w')
        original = client.call
        client.call = lambda cmd, **kw: {'error': 'x'} if cmd == 'key_up' else original(cmd, **kw)
        self.assertFalse(driver.release_all(suppress=True))
        self.assertEqual(driver._held_keys, {'w'})
        client.call = original
        driver.release_all()
        self.assert_released(client, driver)

    def test_next_task_releases_keys_the_last_task_could_not(self):
        adapter, client, driver = self.make()
        driver.send_key_down('w')
        client.refused['key_up'] = 2
        with self.assertRaises(RuntimeError):
            driver.send_key_up('w')
        self.assertEqual(client.state['down'], [87])
        adapter.hwnd_window.visible_monitors.remove(driver)  # 任务退出时只移除监视
        second = adapter.foreground_input()
        self.assert_released(client, driver)
        self.assertEqual(adapter._drivers, [second])

    def test_running_driver_is_not_released_by_a_new_one(self):
        adapter, client, driver = self.make()
        driver.send_key_down('w')
        with self.assertRaisesRegex(RuntimeError, '手动'):
            adapter.foreground_input()
        self.assertEqual((driver._held_keys, client.state['down']), ({'w'}, [87]))
        self.assertIn(driver, adapter._drivers)

    def test_ignored_move_sends_nothing(self):
        actions = {
            'click': lambda d: d.click_client('activity_hand', (600, 460), lambda: None),
            'click_at': lambda d: d._click_at(600, 460),
            'mouse_down': lambda d: d.mouse_down(600, 460),
            'scroll': lambda d: d.scroll(600, 460, -1),
            'swipe': lambda d: d.swipe(600, 460, 700, 460, 500),
            'training_scroll': lambda d: d.training_scroll((1160, 672), lambda: None),
        }
        for name, act in actions.items():
            with self.subTest(name=name):
                _, client, driver = self.make()
                original = client.apply
                client.apply = lambda cmd, kw, o=original: {'ok': True} if cmd == 'move' else o(cmd, kw)
                with self.assertRaises(RuntimeError):
                    act(driver)
                self.assertEqual(client.landed, [])
                self.assert_released(client, driver)

    def test_estate_claim_writes_no_pending_record_when_the_move_is_ignored(self):
        adapter, client, _ = self.make()
        driver = adapter.estate_input()
        original = client.apply
        client.apply = lambda cmd, kw: {'ok': True} if cmd == 'move' else original(cmd, kw)
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / 'pending.txt'
            with patch.object(rt, 'LOCK', lock), patch.object(rt, 'button', return_value=(110, 400)):
                with self.assertRaises(RuntimeError):
                    driver.send(BONUS, ())
                self.assertFalse(lock.exists())
                self.assertEqual((client.landed, driver.pending), ([], None))
                client.apply = original
                client.refused['click'] = 1
                with self.assertRaises(RuntimeError):
                    driver.send(BONUS, ())
                self.assertTrue(lock.exists())  # 已进入点击，结果不明，保留待核验记录
                self.assertEqual(driver.pending, BONUS)
        self.assert_released(client, driver)

    def test_window_changes_between_move_and_press(self):
        for change in ({'foreground': False}, {'hwnd': 202, 'match_hwnds': [202]},
                       {'occluded_destination': True}, {'down': [69]}):
            for name, act in {'click': lambda d: d.click_client('activity_hand', (600, 460), lambda: None),
                              'mouse_down': lambda d: d.mouse_down(600, 460),
                              'scroll': lambda d: d.scroll(600, 460, -1),
                              'swipe': lambda d: d.swipe(600, 460, 700, 460, 500)}.items():
                with self.subTest(change=change, name=name):
                    _, client, driver = self.make()
                    client.hooks['move'] = lambda: client.state.update(change)
                    with self.assertRaises(RuntimeError):
                        act(driver)
                    self.assertEqual(client.landed, [])
                    self.assertEqual(driver.point, None)

    def test_drag_stops_and_releases_when_window_is_replaced_or_move_ignored(self):
        for name in ('window', 'ignored', 'move_lost'):
            with self.subTest(name=name):
                _, client, driver = self.make()
                driver.mouse_down(100, 200)
                driver.move(200, 200)
                if name == 'window':
                    client.hooks['move'] = lambda: client.state.update(hwnd=202, match_hwnds=[202])
                elif name == 'ignored':
                    original = client.apply
                    client.apply = lambda cmd, kw: {'ok': True} if cmd == 'move' else original(cmd, kw)
                else:
                    client.lost['move'] = 1
                with self.assertRaises(RuntimeError):
                    driver.move(300, 200)
                self.assert_released(client, driver)

    def test_focus_lost_between_scroll_ticks_stops_the_rest(self):
        _, client, driver = self.make()

        def lose_focus():
            client.state['foreground'] = False
        client.hooks['scroll'] = lose_focus
        with self.assertRaisesRegex(RuntimeError, '前台'):
            driver.hotel_scroll(lambda: None, 3, lambda: True)
        self.assertEqual(client.landed, ['scroll'])
        self.assertIsNone(driver.point)

    def test_second_press_is_refused_while_a_button_is_held(self):
        for act in (lambda d: d.click_client('activity_hand', (600, 460), lambda: None),
                    lambda d: d._click_at(600, 460),
                    lambda d: d.swipe(1, 2, 3, 4, 500)):
            _, client, driver = self.make()
            driver.mouse_down(100, 200)
            with self.assertRaisesRegex(RuntimeError, '已按住'):
                act(driver)
            self.assertEqual(client.landed, ['mouse_down'])

    def test_button_held_by_another_thread_during_the_move_blocks_the_click(self):
        _, client, driver = self.make()
        guards = []

        def guard():
            guards.append(1)
            if len(guards) == 2:  # 移动之后、点击之前
                driver.point = None
                self.press(driver, 'left')
                driver.point = (600, 460)
        with self.assertRaisesRegex(RuntimeError, '已按住'):
            driver.click_client('activity_hand', (600, 460), guard)
        self.assertNotIn('click', client.landed)
        self.assert_released(client, driver)

    def test_press_in_place_needs_the_cursor_on_the_game(self):
        for act in (lambda d: d.mouse_down(), lambda d: self.press(d, 'left')):
            for change in ({'cursor_inside': False}, {'cursor_on_game': False}):
                _, client, driver = self.make()
                client.state.update(change)
                with self.assertRaisesRegex(RuntimeError, '客户区'):
                    act(driver)
                self.assertEqual(client.landed, [])
        _, client, driver = self.make()
        for point in ((-5, 10), (10, -1), (1920, 10)):
            with self.assertRaisesRegex(RuntimeError, '超出'):
                driver.mouse_down(*point)
        self.assertEqual(client.landed, [])

    def test_attack_hold_does_not_pin_the_cursor_to_a_pixel(self):
        _, client, driver = self.make()
        device, code = self.press(driver, 'left')
        client.state['cursor_client'] = (510, 420)
        self.assertTrue(driver.check())
        self.press(driver, 'e')
        device.release(code)
        self.assertEqual(client.state['down'], [69])

    def test_destroy_between_check_and_press_sends_nothing(self):
        for act in (lambda d: d.click_client('activity_hand', (600, 460), lambda: None),
                    lambda d: d._click_at(600, 460),
                    lambda d: d.mouse_down(600, 460),
                    lambda d: d.scroll(600, 460, -1),
                    lambda d: d.swipe(600, 460, 700, 460, 500)):
            _, client, driver = self.make()
            probes = []

            def closing():
                probes.append(client.calls[-1][0])
                if probes[-1] == 'move':  # 移动后的核验应答返回时，驱动已被销毁
                    driver._closed = True
            client.hooks['ok_probe'] = closing
            with self.assertRaisesRegex(RuntimeError, '关闭'):
                act(driver)
            self.assertIn('move', probes)
            self.assertEqual(client.landed, [])
            driver.on_destroy()
            self.assert_released(client, driver)

    def test_destroy_from_another_thread_releases_after_the_press(self):
        _, client, driver = self.make()
        entered, go = threading.Event(), threading.Event()

        def pressing():
            entered.set()
            go.wait(5)
        client.hooks['key_down'] = pressing
        worker = threading.Thread(target=driver.send_key_down, args=('w',))
        worker.start()
        self.assertTrue(entered.wait(5))
        closer = threading.Thread(target=driver.on_destroy)
        closer.start()
        go.set()
        worker.join(5)
        closer.join(5)
        self.assert_released(client, driver)


if __name__ == "__main__":
    unittest.main()
