"""子会话输入驱动的指针核验与释放。替身 agent 按真实 ok_probe 的语义应答，不访问窗口或键鼠。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src import child_session_runtime as rt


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


if __name__ == "__main__":
    unittest.main()
