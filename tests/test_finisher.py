import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import cv2
    import numpy as np
    from src.daily_flow.modules import combat, finisher
except ModuleNotFoundError as error:
    if error.name not in ('numpy', 'cv2'):
        raise
    cv2 = None


@unittest.skipIf(cv2 is None, '需要 NumPy 与 OpenCV')
class FinisherTest(unittest.TestCase):
    def prompt(self, center=(800, 560), *, base=(50, 60, 190), key=True, ring=270, size=26):
        """敌人身上的提示：红底圆盘、白色倒计时环（角度为剩余部分）和 F 键帽。"""
        frame = np.full((1080, 1920, 3), 60, np.uint8)
        cv2.circle(frame, center, 40, base, -1)
        cv2.ellipse(frame, center, (31, 31), 0, 0, ring, (245, 245, 245), 3)
        if key:
            image = cv2.imdecode(np.fromfile(finisher._KEYCAP, np.uint8), cv2.IMREAD_COLOR)[4:32, 4:32]
            x, y = center[0]-size//2, center[1]-size//2
            frame[y:y+size, x:x+size] = cv2.resize(image, (size, size), interpolation=cv2.INTER_AREA)
        return frame

    def test_found_at_any_position_including_half_pixels_and_sizes(self):
        for center in ((800, 560), (801, 561), (801, 560), (300, 200), (1500, 800)):
            for size in (25, 26, 27):
                with self.subTest(center=center, size=size):
                    spot = finisher.find(self.prompt(center, size=size))
                    self.assertIsNotNone(spot)
                    self.assertLessEqual(max(abs(spot[0]-center[0]), abs(spot[1]-center[1])), 3)

    def test_needs_key_red_base_and_ring_together(self):
        for lacks in (dict(key=False), dict(base=(150, 150, 150)), dict(ring=0), dict(center=(800, 1000))):
            with self.subTest(lacks=lacks):
                self.assertIsNone(finisher.find(self.prompt(**lacks)))


@unittest.skipIf(cv2 is None, '需要 NumPy 与 OpenCV')
class FinishDecisionTest(unittest.TestCase):
    def play(self, flags, config=None, step=.1):
        base = dict(page='combat', label='限时战斗', timed=True, layout=0, lock_hint=False, parry=False, dodge=False,
                    ultimate_ready=False, skill_ready=False, ultimate_dim=False, skill_dim=False)
        decision = combat.Decision()
        config = {combat.ATTACK: True, combat.FINISH: True, combat.OPTIONAL['parry']: True, **(config or {})}
        return [decision.next_action(dict(base, **flag), config, i*step) for i, flag in enumerate(flags)]

    def test_two_frames_then_once_per_second(self):
        on = dict(finish=True)
        self.assertNotIn('finish', self.play([{}, {}, on, {}, {}]))  # 只闪一帧
        actions = self.play([{}, {}] + [on]*16)
        presses = [i for i, action in enumerate(actions) if action == 'finish']
        self.assertEqual(len(presses), 2)
        self.assertGreaterEqual((presses[1]-presses[0])*.1, combat.FINISH_GAP)

    def test_parry_comes_first_and_switch_turns_it_off(self):
        actions = self.play([{}, {}] + [dict(finish=True, parry=True)]*3)
        self.assertIn('parry', actions)
        self.assertNotIn('finish', actions)
        self.assertNotIn('finish', self.play([{}, {}] + [dict(finish=True)]*5, {combat.FINISH: False}))


@unittest.skipIf(cv2 is None, '需要 NumPy 与 OpenCV')
class FinishDispatchTest(unittest.TestCase):
    """走真实的决策、控制器和松键路径，底层设备与画面用假时钟模拟。"""

    def play(self, sequence, *, mode='前台', delay=None):
        from src.daily_flow import key_runtime

        now, index = 10., 0
        info, presses, releases = {}, [], []
        window = SimpleNamespace(hwnd=8)
        executor = SimpleNamespace(feature_set=SimpleNamespace(), method=SimpleNamespace(hwnd_window=window),
                                   check_enabled=Mock(), _last_frame_time=1.)

        def advance(seconds):
            nonlocal now
            now += seconds

        def capture():
            nonlocal index
            index += 1
            advance(.04)
            executor._last_frame_time += 1
            return SimpleNamespace(shape=(1080, 1920, 3))

        def recognize(*_):
            if index > len(sequence):
                return dict(page='settlement', label='结算')
            state = dict(page='combat', timed=True, layout=0, parry=False, dodge=False,
                         ultimate_ready=False, skill_ready=False)
            state[sequence[index-1]] = True
            if index == 2 and delay == '识别':
                advance(.43)
            return state

        def wait(guard):
            if index == 2 and delay == '松键':
                advance(.08)
                guard()
                return True
            return False

        def controller(key):
            if index == 2:
                if delay == '取控制器':
                    advance(.16)  # 总帧龄尚未超限，但取控制器本身已太慢。
                elif delay == '换帧':
                    executor._last_frame_time += .01
                elif delay == '识别':
                    advance(.09)
            return SimpleNamespace(press=lambda code: presses.append((index, code)), release=releases.append), key

        native = SimpleNamespace(hwnd_window=window, target=8, size=(1920, 1080), check=Mock(),
                                 is_child_session=mode == '子会话', is_background=mode == '后台',
                                 _key_controller=controller, clickable=Mock(), manual_keys_pressed=Mock(return_value=set()))
        if not native.is_child_session:
            native._wait_keys_clear = wait
        config = {combat.ATTACK: False, combat.FINISH: True, '技能 E': True, '总超时（秒）': 30,
                  combat.OPTIONAL['dodge']: True}
        task = SimpleNamespace(executor=executor, config=config, next_frame=capture, sleep=advance,
                               info_set=info.__setitem__)
        player = combat.Player()
        player.step = recognize
        gui = SimpleNamespace(GetForegroundWindow=lambda: 9, GetCursorPos=lambda: (50, 50),
                              ScreenToClient=lambda _, point: point, WindowFromPoint=lambda _: 8)
        def key_state(code):
            return 0x8000 if delay == '手动技能' and index == 2 and code == 69 else 0

        fake = {'win32api': SimpleNamespace(GetAsyncKeyState=key_state), 'win32gui': gui}
        if native.is_child_session:
            fake = {'win32api': None, 'win32gui': None}
        person = SimpleNamespace(acting=lambda: False) if delay == '手动技能' else None
        with (patch.dict('sys.modules', fake), patch('time.monotonic', lambda: now), patch('time.sleep', advance),
              patch.object(key_runtime, 'monotonic', lambda: now), patch.object(key_runtime, 'sleep', advance)):
            combat.run_combat(task, native, SimpleNamespace(assert_valid=Mock()),
                              SimpleNamespace(assert_clear=Mock()), player=player, person=person)
        self.assertEqual(releases, [key for _, key in presses])
        return presses, info

    def test_no_finish_after_waiting_for_release_even_if_wait_was_short(self):
        for sequence in (['finish'] * 2, ['finish', 'finish', 'empty', 'empty']):
            with self.subTest(sequence=sequence):
                pressed, info = self.play(sequence, delay='松键')
                self.assertEqual(pressed, [])
                self.assertNotIn('F 追击次数', info)
                self.assertNotIn('上次操作意图', info)

    def test_fresh_finish_and_recovery_require_two_current_frames_in_every_mode(self):
        for mode in ('前台', '后台', '子会话'):
            for delay in (None, '取控制器', '换帧', '识别'):
                with self.subTest(mode=mode, delay=delay):
                    pressed, info = self.play(['finish'] * 4, mode=mode, delay=delay)
                    self.assertEqual(pressed, [(4 if delay else 2, 'f')])
                    self.assertEqual(info.get('F 追击次数'), 1)

    def test_manual_skill_or_release_wait_discards_only_the_old_prompt(self):
        for delay in ('手动技能', '松键'):
            with self.subTest(delay=delay):
                pressed, info = self.play(['finish'] * 4, delay=delay)
                self.assertEqual(pressed, [(4, 'f')])
                self.assertEqual(info.get('F 追击次数'), 1)

    def test_wait_does_not_cancel_other_actions(self):
        for flag, key in [('dodge', 'shift'), ('skill_ready', 'e')]:
            with self.subTest(action=flag):
                pressed, _ = self.play([flag, flag], delay='松键')
                self.assertEqual(pressed, [(2, key)])


if __name__ == '__main__':
    unittest.main()
