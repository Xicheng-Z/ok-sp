"""一键日常历练：星芒只在自动倍率战后采样，并接入既有领奖流程。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.daily_flow.journal import ActionJournal

try:
    from src.daily_flow.modules import training_run as tr
except ModuleNotFoundError as exc:
    if exc.name != "numpy":
        raise
    tr = None


@unittest.skipIf(tr is None, "需要 NumPy")
class StarSessionSamplingTests(unittest.TestCase):
    """只替换取帧/识别，保留 open_session 的窗口、守卫与采样逻辑。"""
    def setUp(self):
        window = SimpleNamespace(hwnd=42)
        self.page = "reward_world"
        self.frame = SimpleNamespace(shape=(1080, 1920, 3))
        self.task = SimpleNamespace(
            config={tr.ALLOW: True, tr.RATE: tr.DOUBLE, "总超时（秒）": 120},
            info_set=Mock(), sleep=Mock(),
            executor=SimpleNamespace(feature_set=Mock(), method=SimpleNamespace(hwnd_window=window),
                                     check_enabled=lambda **_: None),
            check_exit_policy=lambda: None,
            next_frame=lambda: self.frame,
        )
        self.native = SimpleNamespace(size=(1920, 1080), hwnd_window=window, target=42,
                                      check=lambda: None, view_turn=lambda units, guard: (guard(), None))
        self.enterContext(patch.object(tr.FrameGate, "accept", lambda _, frame, *a, **kw: frame))
        self.enterContext(patch.object(tr, "recognize", lambda *a, **kw: tr.Scene(self.page)))
        self.enterContext(patch.object(tr, "_turn_tiles", lambda frame: ()))
        self.enterContext(patch.object(tr.turn_rate, "TURN", tr.turn_rate.TurnRate()))
        self.lease = SimpleNamespace(assert_valid=lambda: None)

    def make_session(self, *, auto_rate):
        return tr.open_session(self.task, self.native, self.lease, target=tr.EXERCISE,
                               settings=lambda: None, auto_rate=auto_rate)

    def test_background_native_is_refused_before_opening_a_session(self):
        self.native.is_background = True
        with self.assertRaisesRegex(RuntimeError, "后台输入模式不支持自动历练，未发送输入"):
            self.make_session(auto_rate=True)

    def test_walking_probe_keeps_fast_recognition_without_star_scan(self):
        from src.daily_flow.modules import training_reward_star

        with (patch.object(tr, "recognize", return_value=tr.Scene("reward_world")) as recognize,
              patch.object(training_reward_star, "daily_star_point") as detect):
            view = self.make_session(auto_rate=True).sample(reward=True, walking=True)
        self.assertTrue(recognize.call_args.kwargs["walking"])
        self.assertFalse(view.reward_star_checked)
        detect.assert_not_called()

    def test_star_is_sampled_only_for_auto_rate_reward_frames(self):
        from src.daily_flow.modules import training_reward_star

        cases = (
            ("reward_world", True, True, True),
            ("reward_prompt", True, True, False),
            ("reward_walk", True, True, True),
            ("reward_world", False, True, False),
            ("reward_world", True, False, False),
            ("single", True, True, False),
            ("double", True, True, False),
            ("result", True, True, False),
        )
        for page, auto_rate, reward, expected in cases:
            with self.subTest(page=page, auto_rate=auto_rate, reward=reward):
                self.page = page
                with patch.object(training_reward_star, "daily_star_point", return_value=(1010, 488)) as detect:
                    view = self.make_session(auto_rate=auto_rate).sample(reward=reward)
                self.assertEqual(view.page, page)
                self.assertIs(view.reward_star_checked, expected)
                if expected:
                    detect.assert_called_once_with(self.frame)
                    self.assertEqual(view.reward_star, (1010, 488))
                else:
                    detect.assert_not_called()
                    self.assertIsNone(view.reward_star)

    def test_checked_is_kept_even_when_star_is_not_visible(self):
        from src.daily_flow.modules import training_reward_star

        self.page = "reward_world"
        with patch.object(training_reward_star, "daily_star_point", return_value=None) as detect:
            view = self.make_session(auto_rate=True).sample(reward=True)
        detect.assert_called_once_with(self.frame)
        self.assertIs(view.reward_star_checked, True)
        self.assertIsNone(view.reward_star)

    def test_daily_walk_probe_requires_world_hud_for_star_candidate(self):
        from src.daily_flow.modules import training_reward_star

        session = tr.open_session(self.task, self.native, self.lease, target=tr.EXERCISE,
                                  settings=lambda: None, navigable=True, auto_rate=True)
        with patch.object(tr, 'recognize', side_effect=AssertionError('unexpected full recognition')), \
                patch.object(tr, '_walk_reward_ui', return_value=None) as ui, \
                patch.object(tr, '_walk_world_hud', return_value=True) as hud, \
                patch.object(training_reward_star, 'daily_star_point',
                             return_value=(986, 402)) as detect:
            self.assertEqual(session.walk_probe(), (None, (986, 402)))
        ui.assert_called_once_with(self.frame, self.task.executor.feature_set)
        hud.assert_called_once_with(self.frame, self.task.executor.feature_set)
        detect.assert_called_once_with(self.frame)

        with patch.object(tr, '_walk_reward_ui', return_value='reward_panel') as ui, \
                patch.object(tr, '_walk_world_hud') as hud, \
                patch.object(training_reward_star, 'daily_star_point',
                             side_effect=AssertionError('已看到面板时不再找星芒')):
            self.assertEqual(session.walk_probe(), ('reward_panel', None))
        ui.assert_called_once_with(self.frame, self.task.executor.feature_set)
        hud.assert_not_called()

        # HUD 在领奖界面出现的前一帧消失是正常过渡。即使画面里仍有居中的星芒
        # 候选，也不得继续按 F；按无星芒提前松键，再由松键后的有限新帧完整识别。
        # StarRewardFlowTests 的 lost-star 回归同时断言 taps == []。
        with patch.object(tr, '_walk_reward_ui', return_value=None), \
                patch.object(tr, '_walk_world_hud', return_value=False) as hud, \
                patch.object(training_reward_star, 'daily_star_point',
                             return_value=(986, 402)) as detect:
            self.assertEqual(session.walk_probe(), (None, None))
        hud.assert_called_once_with(self.frame, self.task.executor.feature_set)
        detect.assert_not_called()

    def test_walk_probe_uses_lightweight_frame_check_without_full_recognition(self):
        from src.daily_flow.modules import training_reward_star

        session = self.make_session(auto_rate=True)
        with patch.object(tr, "recognize", side_effect=AssertionError("轻量探测不得走整帧识别")):
            with patch.object(tr, "_walk_reward_ui", return_value=None) as ui, \
                    patch.object(tr, "_walk_world_hud", return_value=True):
                with patch.object(training_reward_star, "daily_star_point",
                                  return_value=(955, 400)) as detect:
                    self.assertEqual(session.walk_probe(), (None, (955, 400)))
        ui.assert_called_once_with(self.frame, self.task.executor.feature_set)
        detect.assert_called_once_with(self.frame)

        with patch.object(tr, "recognize", side_effect=AssertionError("轻量探测不得走整帧识别")):
            with patch.object(tr, "_walk_reward_ui", return_value="reward_panel") as ui:
                with patch.object(training_reward_star, "daily_star_point",
                                  side_effect=AssertionError("已看到面板时不再找星芒")):
                    self.assertEqual(session.walk_probe(), ("reward_panel", None))
        ui.assert_called_once_with(self.frame, self.task.executor.feature_set)


@unittest.skipIf(tr is None, "需要 NumPy")
class StarRewardFlowTests(unittest.TestCase):
    """用替身走完一次自动倍率战后领奖：对中→长按冲刺/连点 F→原有领取提交。"""
    def setUp(self):
        from src.daily_flow.window_retry import INTERRUPTIONS
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.journal = ActionJournal(root / "pending.json", root / "legacy.txt")
        self.task = SimpleNamespace(config={tr.ALLOW: True, tr.RATE: tr.DOUBLE},
                                    info_set=Mock(), sleep=Mock())
        self.first = tr.Scene("enter", (1675, 987), 240, 4)

    def test_background_native_is_refused_before_any_training_input(self):
        native = SimpleNamespace(
            is_background=True, check=Mock(), click_client=Mock(), activity_keys=Mock(),
            activity_tap_during_hold=Mock(), training_aim_sweep=Mock(), training_turn=Mock())
        sample = Mock(side_effect=AssertionError("拒绝后台驱动前不得取画面或执行流程"))
        with self.assertRaisesRegex(RuntimeError, "后台输入模式不支持自动历练，未发送输入"):
            tr.execute(self.task, native, Mock(), self.journal, sample, lambda: None, auto_rate=True)
        for action in (native.check, native.click_client, native.activity_keys,
                       native.activity_tap_during_hold, native.training_aim_sweep, native.training_turn):
            action.assert_not_called()
        sample.assert_not_called()
        self.assertFalse(self.journal.has_pending())

    def test_auto_rate_star_aims_then_uses_one_hold_with_taps_before_existing_reward(self):
        self.run_star_approach(delay=False)

    def test_delayed_star_appears_during_stationary_wait_before_return(self):
        self.run_star_approach(delay=True)

    def test_sweep_discovers_star_before_return(self):
        self.run_star_approach(True, search=True)

    def run_star_approach(self, delay, search=False):
        searched = []
        state = [self.first]
        clicks, sweeps, walks, taps = [], [], [], []

        def single():
            return tr.Scene("single", (1132, 762), 240, alternate=(1314, 611))

        def double():
            return tr.Scene("double", (1132, 762), 240, alternate=(1314, 477))

        def click(name, point, guard):
            guard()
            clicks.append(name)
            if name == "training_enter":
                state[0] = tr.Scene("battle")
            elif name == "training_single":
                self.assertTrue(self.journal.has_pending() is False)
                state[0] = double()
            elif name == "training_confirm":
                self.assertTrue(self.journal.has_pending())
                state[0] = tr.Scene("result", (708, 988), double_badge=True)
            elif name == "training_result":
                state[0] = tr.Scene("open_prompt")
            else:
                self.fail(f"星芒流程不应点击 {name}")

        def keys(buttons, seconds, guard, release_when=None):
            guard()
            if buttons == ("w", "shift"):
                self.assertEqual(seconds, 6.0)
                self.assertTrue(callable(release_when))
                walks.append((buttons, seconds, release_when))
                # 外层守卫与连点回调都走真实 check_budget/guard 路径；一次只按一下 F。
                self.assertIs(release_when(), False)
                state[0] = tr.Scene("reward_prompt")
            elif buttons == ("f",):
                self.assertEqual(seconds, .06)
                state[0] = single()
            else:
                self.fail(f"星芒流程不应走官方找奖励按键 {buttons}")

        def tap(key, guard):
            guard()
            self.assertEqual(key, "f")
            taps.append(key)

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            if search and not searched:
                searched.append(direction)
                return observe()
            current = state[0]
            self.assertEqual((current.page, current.reward_star), ("reward_world", (1000, 400)))
            self.assertTrue(current.reward_star_checked)
            sweeps.append((direction, max_seconds, speed))
            state[0] = tr.replace(current, reward_star=(955, 400))
            seen = observe()
            self.assertIsNotNone(seen)
            return seen

        native = SimpleNamespace(click_client=click, activity_keys=keys,
                                 activity_tap_during_hold=tap, training_aim_sweep=sweep)

        def combat(*args, wait_reason, resume_wait, watch):
            self.assertIs(wait_reason, tr.wait_for_clock)
            self.assertEqual(resume_wait, 12)
            state[0] = tr.Scene("reward_world", reward_star=(1000, 400), reward_star_checked=True)
            return "模拟战斗结束"

        def sample(reward):
            if delay and reward and state[0].page == 'reward_world' and ((search and not searched) or not any(
                    c.args == (.35,) for c in pause.call_args_list)):
                return tr.replace(state[0], reward_star=None)
            return state[0]

        with patch.object(tr.combat, "run_combat", side_effect=combat), patch.object(self.task, 'sleep', wraps=self.task.sleep) as pause:
            message = tr.execute(self.task, native, Mock(), self.journal, sample,
                                 lambda: None, auto_rate=True, prepare=Mock(side_effect=AssertionError("星芒路线不能回传")))

        self.assertEqual(sum(c.args == (.35,) for c in pause.call_args_list), int(delay))
        self.assertEqual(len(searched), int(search))
        self.assertIn("已显示双倍奖励", message)
        self.assertEqual(sweeps, [("right", tr.AIM_FINE_SECONDS, tr.AIM_FINE_SPEED)])
        self.assertEqual([(b, s) for b, s, _ in walks], [(("w", "shift"), 6.0)])
        self.assertEqual(taps, ["f"])
        self.assertEqual(clicks, ["training_enter", "training_single", "training_confirm", "training_result"])
        self.assertFalse(self.journal.has_pending())
        self.assertTrue(any(call.args and "历练星芒" in str(call.args[0])
                            for call in self.task.info_set.call_args_list))

    def test_walk_probe_stops_on_reward_panel_without_extra_f_and_keeps_reward(self):
        # 首拍前、第一拍刚结束、两拍之间、第二拍刚结束分别出现面板。
        for at, taps in ((1, 0), (2, 1), (3, 1), (4, 2)):
            with self.subTest(panel_at=at):
                self._panel_during_walk(at, taps)

    def test_daily_direct_only_uses_the_same_walk_release_guard(self):
        for at, taps in ((2, 1), (4, 2)):
            with self.subTest(panel_at=at):
                self._panel_during_walk(at, taps, direct_only=True)
        self._panel_during_walk(2, 1, drift=(1021, 1021), delay=3, direct_only=True)

    def test_drift_then_delayed_panel_does_not_restart_or_repeat_f(self):
        self._panel_during_walk(2, 1, drift=(1021, 1021), delay=3)

    def test_one_frame_of_drift_is_rechecked_before_any_new_tap(self):
        self._panel_during_walk(2, 1, drift=(1021, 975))

    def test_panel_still_fading_in_is_read_again_before_choosing(self):
        """#926：窗口淡入时双倍那行还没认出，先看清再选，不能当成目标变了而停在领奖页。"""
        half = tr.Scene("single", (1132, 762), 240, detail="未确认双倍消耗60精力")
        dim = tr.Scene("single", (1132, 762), 240)
        for fading in ([half], [half, half], [dim, dim, half, half], [tr.Scene(detail="未确认领奖倍率选中状态"), half]):
            for direct_only in (False, True):
                with self.subTest(fading=len(fading), direct_only=direct_only):
                    self.setUp()
                    self._panel_during_walk(2, 1, fading=fading, direct_only=direct_only)

    def test_slow_panel_is_still_seen_within_the_time_limit(self):
        """#926 的日志里第 12 帧才认出窗口，正好是原来的最后一帧。"""
        self._panel_during_walk(2, 1, drift=(1021, 1021), delay=15, ticks=.05)

    def test_panel_that_never_shows_the_double_row_is_not_clicked(self):
        half = tr.Scene("single", (1132, 762), 240, detail="未确认双倍消耗60精力")
        self.clicks = []
        with self.assertRaisesRegex(RuntimeError, "未确认双倍消耗60精力"):
            self._panel_during_walk(2, 1, fading=[half]*500)
        self.assertEqual(self.clicks, ["training_enter"])
        self.assertFalse(self.journal.has_pending())

    def _panel_during_walk(self, panel_at, expected_taps, drift=(), delay=0, direct_only=False, fading=(), ticks=1):
        offsets = iter(drift)
        delayed = iter(['reward_walk'] * delay)
        faded = iter(fading)

        def single():
            return tr.Scene("single", (1132, 762), 240, alternate=(1314, 611))

        def double():
            return tr.Scene("double", (1132, 762), 240, alternate=(1314, 477))

        state = [self.first]
        clicks, walks, taps, probes = [], [], [], []
        self.clicks = clicks

        def click(name, point, guard):
            guard()
            clicks.append(name)
            if name == "training_enter":
                state[0] = tr.Scene("battle")
            elif name == "training_single":
                self.assertIs(self.journal.has_pending(), False)
                state[0] = double()
            elif name == "training_confirm":
                self.assertTrue(self.journal.has_pending())
                state[0] = tr.Scene("result", (708, 988), energy=240, double_badge=True)
            elif name == "training_result":
                state[0] = tr.Scene("open_prompt", energy=240)
            else:
                self.fail(f"星芒流程不应点击 {name}")

        def keys(buttons, seconds, guard, release_when=None):
            guard()
            self.assertEqual(buttons, ("w", "shift"))
            self.assertEqual(seconds, 6.0)
            self.assertTrue(callable(release_when))
            walks.append((buttons, seconds))
            # 发现面板后必须立即结束本次长按。
            for _ in range(10):
                if release_when():
                    return
            self.fail("领奖面板出现后仍未停止冲刺与连点 F")

        def tap(key, guard):
            guard()
            self.assertEqual(key, "f")
            taps.append(key)

        def probe():
            probes.append(1)
            if len(probes) < panel_at:
                return None, (966, 400)
            offset = next(offsets, None)
            if offset is not None:
                if delay:
                    state[0] = single()
                return None, (offset, 400)
            state[0] = single()
            return "reward_panel", None

        native = SimpleNamespace(click_client=click, activity_keys=keys,
                                 activity_tap_during_hold=tap, walk_probe=probe)

        def combat(*args, wait_reason, resume_wait, watch):
            self.assertIs(wait_reason, tr.wait_for_clock)
            state[0] = tr.Scene("reward_world", reward_star=(960, 400),
                                reward_star_checked=True, energy=240)
            return "模拟战斗结束"

        def sample(_reward):
            if state[0].page == 'single':
                page = next(delayed, None)
                if page:
                    return tr.Scene(page)
                return next(faded, state[0])
            return state[0]

        clock = iter(range(1, 10000))
        with patch.object(time, "monotonic", side_effect=lambda: next(clock)*ticks):
            with patch.object(tr.combat, "run_combat", side_effect=combat):
                message = tr.execute(self.task, native, Mock(), self.journal,
                                     sample, lambda: None, auto_rate=True,
                                     direct_only=direct_only, walk_probe=probe,
                                     expected_energy=240 if direct_only else None)

        self.assertIn("已显示双倍奖励", message)
        self.assertEqual(walks, [(("w", "shift"), 6.0)])
        self.assertEqual(taps, ["f"] * expected_taps)
        self.assertEqual(len(probes), panel_at + len(drift) - int(bool(delay)))
        self.assertEqual(clicks, ["training_enter", "training_single",
                                  "training_confirm", "training_result"])
        self.assertFalse(self.journal.has_pending())
        logs = " ".join(str(call.args) for call in self.task.info_set.call_args_list)
        if delay:
            self.assertIn(f"松键后第 {delay+1} 帧 single", logs)
            self.assertIn("星芒已偏离中线", logs)
        else:
            self.assertIn("提前松开：新帧确认单倍/双倍面板已出现", logs)
        self.assertIn(f"连点 F {expected_taps} 次", logs)

    def test_walk_probe_lost_star_releases_hold_and_does_not_tap_again(self):
        self._unconfirmed_walk(None)

    def test_daily_direct_only_lost_star_releases_hold_and_does_not_tap_again(self):
        self._unconfirmed_walk(None, direct_only=True)

    def test_daily_direct_only_checks_walk_deadline_after_probe(self):
        self._unconfirmed_walk((960, 400), direct_only=True, deadline_after_probe=True)

    def test_daily_hud_missing_centered_star_candidate_taps_zero_f(self):
        self._unconfirmed_walk(None, direct_only=True, hud_missing=True)

    def test_persistent_drift_and_walk_page_give_up_only_this_training(self):
        self._unconfirmed_walk((1021, 400))

    def _unconfirmed_walk(self, point, *, direct_only=False, deadline_after_probe=False,
                          hud_missing=False):
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        state = [self.first]
        clicks, walks, taps, probes = [], [], [], []
        original_monotonic = tr.monotonic
        walk_offset = [0.0]
        last_monotonic = [0.0]

        def fake_monotonic():
            last_monotonic[0] = original_monotonic() + walk_offset[0]
            return last_monotonic[0]

        def click(name, point, guard):
            guard()
            clicks.append(name)
            if name == "training_enter":
                state[0] = tr.Scene("battle")
            else:
                self.fail(f"提前松手后不应继续点击 {name}")

        def keys(buttons, seconds, guard, release_when=None):
            guard()
            walks.append((buttons, seconds))
            if deadline_after_probe:
                # 首拍从 5.95 秒开始；probe 再耗时 0.20 秒，刚好越过 6 秒上限。
                walk_offset[0] = last_monotonic[0] + 5.95 - original_monotonic()
                self.assertIs(release_when(), False)
                return
            for _ in range(10):
                if release_when():
                    return
            self.fail("轻量观察失败后仍未停止冲刺与连点 F")

        def tap(key, guard):
            guard()
            taps.append(key)

        def probe():
            probes.append(1)
            if hud_missing:
                from src.daily_flow.modules import training_reward_star
                with patch.object(tr, '_walk_reward_ui', return_value=None), \
                        patch.object(tr, '_walk_world_hud', return_value=False), \
                        patch.object(training_reward_star, 'daily_star_point',
                                     return_value=(960, 400)) as detect:
                    result = tr._walk_probe_result(None, None)
                detect.assert_not_called()
                return result
            if deadline_after_probe:
                self.assertEqual(len(probes), 1)
                walk_offset[0] += .2
            if point:
                state[0] = tr.Scene('reward_walk')
            return None, point

        native = SimpleNamespace(click_client=click, activity_keys=keys,
                                 activity_tap_during_hold=tap, walk_probe=probe)

        def combat(*args, wait_reason, resume_wait, watch):
            state[0] = tr.Scene("reward_world", reward_star=(960, 400),
                                reward_star_checked=True, energy=240)
            return "模拟战斗结束"

        ticks = iter(range(1, 10000))
        with patch.object(time, "monotonic", side_effect=lambda: next(ticks)), \
                patch.object(tr, "monotonic", side_effect=fake_monotonic), \
                patch.object(tr.combat, "run_combat", side_effect=combat):
            with self.assertRaises(RuntimeError) as caught:
                tr.execute(self.task, native, Mock(), self.journal,
                           lambda _reward: state[0], lambda: None, auto_rate=True,
                           direct_only=direct_only, walk_probe=probe,
                           expected_energy=240 if direct_only else None)
        self.assertIn("仍在战后移动页" if point else "提前松手原因：新帧未见领奖星芒", str(caught.exception))
        self.assertIsNone(INTERRUPTIONS.hard_stop)      # 没领到奖只放弃历练，不当成玩家接手
        self.assertEqual(taps, [])
        if deadline_after_probe:
            self.assertEqual(probes, [1])
        else:
            self.assertEqual(probes, [1, 1] if point else [1])
        self.assertEqual(clicks, ["training_enter"])
        self.assertEqual(walks, [(("w", "shift"), 6.0)])
        self.assertFalse(self.journal.has_pending())

    def test_walk_probe_error_releases_hold_and_does_not_tap_again(self):
        state = [self.first]
        clicks, walks, taps, probes = [], [], [], []

        def click(name, point, guard):
            guard()
            clicks.append(name)
            if name == "training_enter":
                state[0] = tr.Scene("battle")
            else:
                self.fail(f"提前松手后不应继续点击 {name}")

        def keys(buttons, seconds, guard, release_when=None):
            guard()
            walks.append((buttons, seconds))
            for _ in range(10):
                if release_when():
                    return
            self.fail("轻量观察失败后仍未停止冲刺与连点 F")

        def tap(key, guard):
            guard()
            taps.append(key)

        def probe():
            probes.append(1)
            raise RuntimeError("窗口或前台校验失败")

        native = SimpleNamespace(click_client=click, activity_keys=keys,
                                 activity_tap_during_hold=tap, walk_probe=probe)

        def combat(*args, wait_reason, resume_wait, watch):
            state[0] = tr.Scene("reward_world", reward_star=(960, 400),
                                reward_star_checked=True, energy=240)
            return "模拟战斗结束"

        ticks = iter(range(1, 10000))
        with patch.object(time, "monotonic", side_effect=lambda: next(ticks)):
            with patch.object(tr.combat, "run_combat", side_effect=combat):
                with self.assertRaises(RuntimeError) as caught:
                    tr.execute(self.task, native, Mock(), self.journal,
                               lambda _reward: state[0], lambda: None, auto_rate=True,
                               walk_probe=probe)
        self.assertIn("窗口或前台校验失败", str(caught.exception))
        self.assertEqual(taps, [])
        self.assertEqual(probes, [1])
        self.assertEqual(clicks, ["training_enter"])
        self.assertEqual(walks, [(("w", "shift"), 6.0)])
        self.assertFalse(self.journal.has_pending())


class StarGuidanceAndCapabilityTests(unittest.TestCase):
    """引路/粗中细/停稳复核/超时停手/无平滑能力退化，均走真实 execute+star_reward 分支。"""

    def setUp(self):
        from src.daily_flow.window_retry import INTERRUPTIONS
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.journal = ActionJournal(root / "pending.json", root / "legacy.txt")
        self.task = SimpleNamespace(config={tr.ALLOW: True, tr.RATE: tr.DOUBLE},
                                    info_set=Mock(), sleep=Mock())
        self.first = tr.Scene("enter", (1675, 987), 240, 4)

    def _star(self, x, y=400):
        return tr.Scene("reward_world", reward_star=(x, y),
                        reward_star_checked=True, energy=240)

    def _flow(self, *, reward_world, sweep=None, turn=None, available=None,
              state=None, sweeps=None, record=None, walk_probe=None, watch=None, prepare=None, sprint=None):
        state = state if state is not None else {"current": None, "settle": []}
        if state["current"] is None:
            state["current"] = self.first
        sweeps = sweeps if sweeps is not None else []
        record = record if record is not None else {}
        clicks = record.setdefault("clicks", [])
        walks = record.setdefault("walks", [])
        taps = record.setdefault("taps", [])

        def single():
            return tr.Scene("single", (1132, 762), 240, alternate=(1314, 611))

        def double():
            return tr.Scene("double", (1132, 762), 240, alternate=(1314, 477))

        def sample(_reward=False):
            if state["settle"]:
                state["current"] = state["settle"].pop(0)
            return state["current"]

        def click(name, point, guard):
            guard()
            clicks.append(name)
            if name == "training_enter":
                state["current"] = tr.Scene("battle")
            elif name == "training_single":
                self.assertIs(self.journal.has_pending(), False)
                state["current"] = double()
            elif name == "training_confirm":
                self.assertTrue(self.journal.has_pending())
                state["current"] = tr.Scene("result", (708, 988), energy=240, double_badge=True)
            elif name == "training_result":
                state["current"] = tr.Scene("open_prompt", energy=240)
            else:
                self.fail(f"星芒流程不应点击 {name}")

        def keys(buttons, seconds, guard, release_when=None):
            guard()
            if buttons == ("a",):
                self.assertEqual(seconds, .12)
                record.setdefault("sidesteps", []).append(buttons)
                state["current"] = state["after_left"]
            elif buttons == ("w", "shift"):
                self.assertTrue(callable(release_when))
                walks.append((buttons, seconds, release_when))
                if sprint is None:
                    self.assertEqual(seconds, 6.0)
                else:
                    return sprint(buttons, seconds, guard, release_when)
                try:
                    self.assertIs(release_when(), False)
                    state["current"] = tr.Scene("reward_prompt", energy=240)
                finally:
                    record["released"] = True
            elif buttons == ("f",):
                self.assertEqual(seconds, .06)
                state["current"] = single()
            else:
                self.fail(f"星芒流程不应走官方找奖励按键 {buttons}")

        def tap(key, guard):
            guard()
            self.assertEqual(key, "f")
            taps.append(key)

        native = SimpleNamespace(click_client=click, activity_keys=keys,
                                 activity_tap_during_hold=tap)
        if watch is not None:
            native.watch_player = watch
        if sweep is not None:
            native.training_aim_sweep = sweep
        if turn is not None:
            native.training_turn = turn
        if available is not None:
            native.training_aim_sweep_available = available

        def combat(*args, wait_reason, resume_wait, watch):
            self.assertIs(wait_reason, tr.wait_for_clock)
            self.assertEqual(resume_wait, 12)
            state["current"] = reward_world
            state["settle"].extend(state.get("after_combat", []))
            return "模拟战斗结束"

        with patch.object(tr.combat, "run_combat", side_effect=combat):
            message = tr.execute(self.task, native, Mock(), self.journal, sample,
                                 lambda: None, auto_rate=True, walk_probe=walk_probe, prepare=prepare)
        self.assertFalse(self.journal.has_pending())
        return SimpleNamespace(message=message, clicks=clicks, walks=walks,
                               taps=taps, sweeps=sweeps)

    def _crossings(self, after_left, record, *, before_left=None, watch=None):
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        state = {"current": None, "settle": [], "after_left": after_left}
        # 停稳读数来自实机，纵坐标为模拟值。两次越线后原地复读。
        trajectory = iter(((845, 829), (1031, 1046), (857, 850), (978, 948)))

        def sweep(direction, guard, observe, **kw):
            guard()
            x, steady = next(trajectory)
            state["current"] = self._star(x)
            observed = observe()
            self.assertIsNotNone(observed)
            state["settle"].append(self._star(steady))
            if steady == 1046 and before_left is not None:
                state["settle"].append(before_left)
            return observed

        return self._flow(reward_world=self._star(1120), state=state, sweep=sweep,
                          record=record, watch=watch)

    def test_repeated_crossings_shift_once_and_aim_again_before_sprint(self):
        record = {}
        result = self._crossings(self._star(1074), record)
        self.assertEqual(record['sidesteps'], [('a',)])
        self.assertEqual(len(result.walks), 1)
        self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_prompt_before_or_after_sidestep_avoids_sprint(self):
        for before in (True, False):
            prompt = tr.Scene("reward_prompt", energy=240)
            record = {}
            result = self._crossings(prompt, record, before_left=prompt if before else None)
            self.assertEqual(len(record.get('sidesteps', [])), int(not before))
            self.assertFalse(result.walks)
            self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_clear_view_unknown_recovers_or_stops_and_moving_target_is_aimed_again(self):
        """两次越线后的停稳复核：持续认不出停下且不左移/前进/按 F；单帧认不出复看清后作废旧帧继续对准并领奖一次；晃动也继续对准。"""
        with self.subTest(case='persistent_unknown'):
            record = {}
            with self.assertRaisesRegex(RuntimeError, "未确认领奖场景"):
                self._crossings(self._star(960), record, before_left=tr.Scene("unknown"))
            self.assertNotIn("sidesteps", record)
            self.assertEqual(record["clicks"], ["training_enter"])
            self.assertFalse(record["walks"] or record["taps"])

        with self.subTest(case='single_unknown_recovers_and_discards_old_frames'):
            state = {"current": None, "settle": [], "after_left": self._star(960)}
            record, sweeps = {}, []
            # 两次越线落到 987（±48px 内），停稳复核第 2 帧认不出，复看连续两帧看清 987 后必须作废旧帧，
            # 不能直接前进，回到对准流程再转到 960 后前进并领奖一次。
            plan = [
                (845, [self._star(829)]),
                (980, [self._star(987), tr.Scene("unknown"), self._star(987), self._star(987)]),
                (960, [self._star(960)] * 4),
            ]

            def sweep(direction, guard, observe, **kw):
                guard()
                sweeps.append(direction)
                x, settles = plan.pop(0)
                state["current"] = self._star(x)
                seen = observe()
                self.assertIsNotNone(seen)
                state["settle"].extend(settles)
                return seen

            result = self._flow(reward_world=self._star(1120), state=state, sweep=sweep,
                                sweeps=sweeps, record=record)
            self.assertEqual(plan, [])
            self.assertEqual(len(sweeps), 3)  # 复看清后重新对准，没有拿旧帧直接前进
            self.assertNotIn("sidesteps", record)
            self.assertEqual(len(result.walks), 1)
            self.assertEqual(result.clicks.count("training_confirm"), 1)

        for before in (self._star(1090), self._star(1046, 470)):
            with self.subTest(before=before.reward_star):
                record = {}     # 晃一下不停整轮，也不左移；重新对准后才前进一次
                result = self._crossings(self._star(960), record, before_left=before)
                self.assertNotIn("sidesteps", record)
                self.assertEqual(len(result.walks), 1)
                self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_no_blind_walk_if_target_is_lost_after_sidestep(self):
        """左移后若一直没看到星芒：先复读 3 次再回到搜索，绝不盲目冲刺或按 F，直到总时限停止。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        missing = tr.Scene("reward_world", reward_star_checked=True, energy=240)
        state = {"current": None, "settle": [], "after_left": missing}
        record = {}
        sweeps = []
        trajectory = iter(((845, 829), (1031, 1046)))

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            sweeps.append((direction, max_seconds, speed))
            step = next(trajectory, None)
            if step is not None:
                x, steady = step
                state["current"] = self._star(x)
                observed = observe()
                self.assertIsNotNone(observed)
                state["settle"].append(self._star(steady))
                return observed
            state["current"] = missing
            self.assertIsNone(observe())
            return None

        ticks = iter(range(1, 10000))
        with patch.object(time, "monotonic", side_effect=lambda: next(ticks)):
            with self.assertRaisesRegex(RuntimeError, "已连续寻找 120 秒仍未观察到蓝白星芒"):
                self._flow(reward_world=self._star(1120), state=state, sweep=sweep,
                           sweeps=sweeps, record=record)
        self.assertEqual(record['sidesteps'], [('a',)])
        # 左移后复读 3 次仍未见星芒，退回 15 秒平滑搜索段而非立刻 hard_stop。
        self.assertTrue(any(sec == 15.0 and spd is None for _, sec, spd in sweeps))
        self.assertFalse(record['walks'] or record['taps'])
        self.assertFalse(self.journal.has_pending())
        logs = " ".join(str(call.args) for call in self.task.info_set.call_args_list)
        self.assertIn("左移后复读 3/3", logs)
        self.assertIn("回到现有搜索", logs)

    def test_last_settle_frame_after_the_deadline_never_sprints(self):
        """连续越过中线后停稳复核，最后一张到手时已过总时限：不冲刺、不按 F。"""
        state, record, sweeps = {"current": None, "settle": []}, {}, []
        missing = tr.Scene("reward_walk", reward_star_checked=True, energy=240)

        def star(x):
            return tr.Scene("reward_walk" if abs(x - 960) <= 180 else "reward_right_small",
                            reward_star=(x, 400), reward_star_checked=True, energy=240)

        # 和下面玩家日志的走法相同，只有最后三张复核用掉了剩下的时间。
        plan = [(913, [star(869)]), (971, [missing]*3), (922, [star(1162)]), (965, [star(934)]),
                (1026, [star(1059)]), (960, [star(930), star(932), star(933)])]
        settling = []

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            x, settle_frames = plan.pop(0)
            sweeps.append(direction)
            state["current"] = star(x)
            seen = observe()
            state["settle"].extend(settle_frames)
            settling.extend(settle_frames if not plan else ())
            return seen

        def clock():
            return 120.1 if settling and not state["settle"] else 0.

        with patch.object(time, "monotonic", side_effect=clock), \
                self.assertRaisesRegex(RuntimeError, "超过 120 秒仍未对准"):
            self._flow(reward_world=star(1079), state=state, sweep=sweep, sweeps=sweeps, record=record)
        self.assertEqual(plan, [])
        self.assertFalse(record["walks"] or record["taps"])
        self.assertFalse(self.journal.has_pending())

    def test_log_replay_near_center_after_two_crossings_advances_without_sidestep(self):
        """重放玩家日志 x = 1079->869->(丢失)->1162->934->1059->930->933：直接前进，不左移、不停整轮。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        missing = tr.Scene("reward_walk", reward_star_checked=True, energy=240)

        def scene_at(x):
            # 与 training_reward_vision.marker_direction 一致：|dx|<=180 为 reward_walk，1162(+202) 为 reward_right_small。
            page = "reward_walk" if abs(x - 960) <= 180 else "reward_right_small"
            return tr.Scene(page, reward_star=(x, 400), reward_star_checked=True, energy=240)

        state = {"current": None, "settle": []}
        record = {}
        sweeps = []
        # 对应 ok-sp-log-star.txt 的 5 次对中转向与 1 次丢标回找。
        plan = [
            ("aim", 913, [scene_at(869)]),
            ("aim", 971, [missing, missing, missing]),
            ("guide", 922, [scene_at(1162)]),
            ("aim", 965, [scene_at(934)]),
            ("aim", 1026, [scene_at(1059)]),
            # 第 5 次对中停稳在 930，连续 3 帧复核 930 -> 932 -> 933（均在 ±48px 内）。
            ("aim", 960, [scene_at(930), scene_at(932), scene_at(933)]),
        ]

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            self.assertTrue(plan)
            kind, x, settle_frames = plan.pop(0)
            sweeps.append((kind, direction, max_seconds, speed))
            if kind == "guide":
                self.assertEqual(max_seconds, 15.0)
                self.assertIsNone(speed)
            else:
                self.assertEqual(max_seconds, tr.AIM_FINE_SECONDS)
            state["current"] = scene_at(x)
            seen = observe()
            self.assertIsNotNone(seen)
            state["settle"].extend(settle_frames)
            return seen

        result = self._flow(reward_world=scene_at(1079), state=state, sweep=sweep,
                            sweeps=sweeps, record=record)
        self.assertEqual(plan, [])
        self.assertNotIn("sidesteps", record)
        self.assertIsNone(INTERRUPTIONS.hard_stop)
        self.assertEqual(len(result.walks), 1)
        self.assertEqual(result.clicks.count("training_confirm"), 1)
        self.assertIn("已显示双倍奖励", result.message)
        logs = " ".join(str(call.args) for call in self.task.info_set.call_args_list)
        self.assertIn("直接前进，不再左移", logs)

    def test_ordinary_centering_keeps_24px_tolerance_without_two_crossings(self):
        """未连续越过中线 2 次时，x=933（dx=-27）不会直接前进，仍按 ±24px 普通对中。"""
        state = {"current": None, "settle": []}
        sweeps = []

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            sweeps.append(direction)
            state["current"] = self._star(958)
            seen = observe()
            self.assertIsNotNone(seen)
            state["settle"].append(self._star(958))
            return seen

        result = self._flow(reward_world=self._star(933), state=state, sweep=sweep, sweeps=sweeps)
        self.assertEqual(sweeps, ["left"])
        self.assertEqual(len(result.walks), 1)

    def test_sidestep_reread_recovers_after_1_to_3_missing_frames(self):
        """左移后 1～3 帧没看到星芒再出现，不报错也不回搜索，继续对中并完成领奖。"""
        missing = tr.Scene("reward_walk", reward_star_checked=True, energy=240)
        for missing_count in (1, 2, 3):
            with self.subTest(missing_frames=missing_count):
                state = {"current": None, "settle": [], "after_left": missing}
                record = {}
                sweeps = []
                trajectory = iter(((845, 829), (1031, 1046), (955, 958)))

                def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
                    guard()
                    sweeps.append((direction, max_seconds, speed))
                    x, steady = next(trajectory)
                    state["current"] = self._star(x)
                    observed = observe()
                    self.assertIsNotNone(observed)
                    state["settle"].append(self._star(steady))
                    if steady == 1046:
                        # 2 帧停稳确认 (1046) + 左移后 (missing_count - 1) 帧额外丢星 + 重现 (1074)。
                        # 首帧丢星由 after_left 提供。
                        state["settle"].extend(
                            [self._star(1046), self._star(1046)]
                            + [missing] * (missing_count - 1)
                            + [self._star(1074)]
                        )
                    return observed

                result = self._flow(reward_world=self._star(1120), state=state, sweep=sweep,
                                    sweeps=sweeps, record=record)
                self.assertEqual(record["sidesteps"], [("a",)])
                self.assertFalse(any(sec == 15.0 for _, sec, _ in sweeps))
                self.assertEqual(len(result.walks), 1)
                self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_sidestep_persistent_loss_falls_back_to_search_and_recovers(self):
        """左移后复读 3 次仍没看到，回到现有搜索找回星芒后继续对中领奖，不立刻停整轮。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        missing = tr.Scene("reward_walk", reward_star_checked=True, energy=240)
        state = {"current": None, "settle": [], "after_left": missing}
        record = {}
        sweeps = []
        plan = [
            ("aim", 845, [self._star(829)]),
            ("aim", 1031, [self._star(1046)]),
            ("guide", 1074, [self._star(1074)]),
            ("aim", 955, [self._star(958)]),
        ]

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            kind, x, settle_frames = plan.pop(0)
            sweeps.append((kind, direction, max_seconds, speed))
            if kind == "guide":
                self.assertEqual(max_seconds, 15.0)
                self.assertIsNone(speed)
            state["current"] = self._star(x)
            observed = observe()
            self.assertIsNotNone(observed)
            state["settle"].extend(settle_frames)
            return observed

        result = self._flow(reward_world=self._star(1120), state=state, sweep=sweep,
                            sweeps=sweeps, record=record)
        self.assertEqual(plan, [])
        self.assertEqual(record["sidesteps"], [("a",)])
        self.assertIsNone(INTERRUPTIONS.hard_stop)
        self.assertEqual(len(result.walks), 1)
        self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_sidestep_unknown_frame_recovers_without_extra_sidestep_or_stops(self):
        """左移后复核/复读遇认不出画面：持续认不出停下且不前进/按 F；单帧认不出复看清后继续对准领奖一次且不再次左移。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        with self.subTest(case='persistent_unknown'):
            INTERRUPTIONS.clear()
            record = {}
            with self.assertRaisesRegex(RuntimeError, "未确认领奖场景"):
                self._crossings(tr.Scene("unknown", reward_star_checked=True), record)
            self.assertEqual(record["sidesteps"], [("a",)])
            self.assertIsNone(INTERRUPTIONS.hard_stop)
            self.assertFalse(record["walks"] or record["taps"])

        with self.subTest(case='single_unknown_recovers_without_second_sidestep'):
            INTERRUPTIONS.clear()
            unknown = tr.Scene("unknown", reward_star_checked=True)
            state = {"current": None, "settle": [], "after_left": unknown}
            record = {}
            # 前两次越线触发左移；左移后首帧认不出，复看连续两帧看清 1074；后续再越线两次也不得再次左移，最终对准并领奖一次。
            plan = [
                (845, [self._star(829)]),
                (1031, [self._star(1046), self._star(1046), self._star(1046),
                        unknown, self._star(1074), self._star(1074)]),
                (857, [self._star(850)]),
                (1031, [self._star(1046)]),
                (960, [self._star(960)] * 4),
            ]

            def sweep(direction, guard, observe, **kw):
                guard()
                x, settles = plan.pop(0)
                state["current"] = self._star(x)
                seen = observe()
                self.assertIsNotNone(seen)
                state["settle"].extend(settles)
                return seen

            result = self._flow(reward_world=self._star(1120), state=state, sweep=sweep, record=record)
            self.assertEqual(plan, [])
            self.assertEqual(record["sidesteps"], [("a",)])
            self.assertIsNone(INTERRUPTIONS.hard_stop)
            self.assertEqual(len(result.walks), 1)
            self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_search_and_centering_share_one_deadline_without_renewal(self):
        """搜索与对中共用同一个 STAR_SECONDS 总截止时间（默认 120 秒，本用例缩为 60 秒验证），来回切换（含左移丢星回搜索）不会续期。"""
        now = [0.0]
        missing = tr.Scene("reward_world", reward_star_checked=True, energy=240)
        state = {"current": None, "settle": [], "after_left": missing}
        record = {}
        sweeps = []
        # 0s 起步：先搜索 25s 找到 -> 2 次越线耗时 15s (40s) -> 左移丢星回搜索 12s (52s) ->
        # 再找到对中 10s (62s >= 60s) -> 立刻停手，而不是从 40s 或 52s 重新给 60s。
        plan = [
            ("guide", 25.0, 1120, [self._star(1120)]),
            ("aim", 7.5, 845, [self._star(829)]),
            ("aim", 7.5, 1031, [self._star(1046)]),
            ("guide", 12.0, 1120, [self._star(1120)]),
            ("aim", 10.0, 1050, [self._star(1050)]),
        ]

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            kind, elapsed, x, settle_frames = plan.pop(0)
            sweeps.append((kind, now[0]))
            now[0] += elapsed
            state["current"] = self._star(x)
            observed = observe()
            state["settle"].extend(settle_frames)
            return observed

        with patch.object(time, "monotonic", side_effect=lambda: now[0]), patch.object(tr, "STAR_SECONDS", 60.):
            with self.assertRaisesRegex(RuntimeError, "超过 60 秒仍未对准"):
                self._flow(reward_world=missing, state=state, sweep=sweep,
                           sweeps=sweeps, record=record)
        self.assertEqual(plan, [])
        self.assertEqual(record["sidesteps"], [("a",)])
        # 最后一次转向在 t=52 发起，t=62 触达最初 t=0 设下的 60s 总限即停，绝不续期到 112s。
        self.assertLess(now[0], 65.0)
        self.assertFalse(record["walks"] or record["taps"])
        self.assertFalse(self.journal.has_pending())

    def _short_sprints(self, after, *, record, prepare=None, ended=None, second=.05, clock=None,
                       released=lambda: None, swept=lambda: None):
        """#1013：冲刺途中漏看一次星芒就松键。after 是每次松键后看到的画面，最后一张一直保持。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        after, state = [list(frames) for frames in after], {'current': None, 'settle': []}
        seen = [0]

        def probe():
            seen[0] += 1
            if seen[0] % 2:
                return None, (960, 400)
            state['settle'] = after.pop(0)
            released()
            return ended, None

        def sweep(direction, guard, observe, **kw):
            guard()
            record.setdefault('sweeps', []).append(direction)
            state['settle'] = []
            swept()
            state['current'] = self._star(960)
            return observe()

        def keys(buttons, seconds, guard, release_when=None):
            record.setdefault('sprints', []).append(seconds)
            for _ in range(5):
                if release_when():
                    return
            self.fail('漏看星芒后没有松键')

        ticks = iter(range(1, 100000))
        with patch.object(time, 'monotonic', clock or Mock(side_effect=lambda: next(ticks)*second)):
            return self._flow(reward_world=self._star(960), state=state, sweep=sweep, record=record,
                              walk_probe=probe, prepare=prepare, sprint=keys)

    def test_star_missed_once_while_sprinting_aims_and_sprints_again(self):
        panel = tr.Scene('single', (1132, 762), 240, alternate=(1314, 611))
        walking = tr.replace(self._star(1100), page='reward_walk', reward_distance=4)
        record = {}
        result = self._short_sprints([[walking] * 12, [panel]], record=record)
        self.assertIn('已显示双倍奖励', result.message)
        self.assertEqual((len(record['sprints']), record['sweeps']), (2, ['right']))
        self.assertEqual(result.clicks.count('training_confirm'), 1)

    def test_sprinting_again_is_limited(self):
        walking, record = tr.replace(self._star(1100), page='reward_walk', reward_distance=4), {}
        with self.assertRaisesRegex(RuntimeError, '仍在战后移动页'):
            self._short_sprints([[walking] * 30] * 9, record=record)
        self.assertEqual(len(record['sprints']), 3)
        self.assertEqual(record['clicks'], ['training_enter'])

    def test_no_second_sprint_when_the_press_may_have_worked(self):
        """松键后画面不明、页面变过、没核对过星芒，或只稳了几张，都不能补走。"""
        walking = tr.replace(self._star(1100), page='reward_walk', reward_distance=4)
        unknown, unchecked = tr.Scene('unknown', reward_star_checked=True), tr.Scene('reward_walk', energy=240)
        for name, frames in (('unknown', [unknown] * 30), ('unchecked', [unchecked] * 30),
                             ('flicker', [walking, walking, unknown] * 10), ('ends unknown', [walking] * 9 + [unknown] * 21),
                             ('unknown first', [unknown] + [walking] * 29),
                             ('star not back', [tr.replace(walking, reward_star=None)] * 30),
                             ('in reach', [tr.replace(walking, reward_distance=3)] * 30),
                             ('distance unread', [tr.replace(walking, reward_distance=None)] * 30)):
            with self.subTest(name=name):
                self.setUp()
                record = {}
                with self.assertRaises(RuntimeError):
                    self._short_sprints([frames], record=record)
                self.assertEqual(len(record['sprints']), 1)
                self.assertNotIn('sweeps', record)
                self.assertEqual(record['clicks'], ['training_enter'])

    def test_no_second_sprint_after_the_prompt_or_panel_was_seen(self):
        walking = tr.replace(self._star(1100), page='reward_walk', reward_distance=4)
        for ended in ('reward_prompt', 'reward_panel'):
            with self.subTest(ended=ended):
                self.setUp()
                record = {}
                with self.assertRaises(RuntimeError):
                    self._short_sprints([[walking] * 30], record=record, ended=ended)
                self.assertEqual(len(record['sprints']), 1)

    def test_second_sprint_never_returns_to_the_entrance(self):
        """再次对中时星芒又不见了，只能找或停下，不能当成没找到过而按 Esc 回传。"""
        walking, record = tr.replace(self._star(1100), page='reward_walk', reward_distance=4), {}
        prepare = Mock(side_effect=AssertionError('不应回传'))
        gone = tr.replace(walking, reward_star=None)
        with self.assertRaises(RuntimeError):
            self._short_sprints([[walking] * 10 + [gone] * 200, [gone] * 200, [gone] * 200], record=record, prepare=prepare)
        prepare.assert_not_called()

    def test_reconnect_between_the_press_and_the_release_blocks_a_second_sprint(self):
        """F 已经发出、还没松键时断线又恢复：说不准 F 有没有生效，不再补冲。"""
        walking = tr.replace(self._star(1100), page='reward_walk', reward_distance=4)
        record, outages = {}, []
        with patch.object(tr, 'recoveries', lambda: len(outages)), self.assertRaises(RuntimeError):
            self._short_sprints([[walking] * 30], record=record, released=lambda: outages.append(1))
        self.assertEqual((len(record['sprints']), record['taps']), (1, ['f']))

    def test_time_running_out_while_aiming_again_stops_before_any_key(self):
        """截止点是绝对的：补走时转完视角已经超时，或只剩不到 1 秒，就不再冲刺和按 F。只放弃这一场，不停整轮。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        walking = tr.replace(self._star(1100), page='reward_walk', reward_distance=4)
        for now, reason in ((61., '仍未对准'), (59.3, '重新接近奖励超过')):
            with self.subTest(now=now):
                self.setUp()
                record, late, ticks = {}, [0.], iter(range(1, 100000))
                with self.assertRaisesRegex(RuntimeError, reason):
                    self._short_sprints([[walking] * 30] * 3, record=record,
                                        swept=lambda: late.__setitem__(0, now - next(ticks)*.05),
                                        clock=Mock(side_effect=lambda: next(ticks)*.05 + late[0]))
                self.assertEqual((len(record['sprints']), record['taps']), (1, ['f']))
                self.assertIsNone(INTERRUPTIONS.hard_stop)

    def test_second_sprint_is_cut_to_the_time_left(self):
        walking, record = tr.replace(self._star(1100), page='reward_walk', reward_distance=4), {}
        with patch.object(tr, 'APPROACH_SECONDS', 5.), self.assertRaises(RuntimeError):
            self._short_sprints([[walking] * 30] * 3, record=record)
        self.assertEqual(record['sprints'][0], 6.)
        self.assertLess(record['sprints'][1], 5.)

    def test_all_sprints_share_one_time_limit(self):
        walking, record = tr.replace(self._star(1100), page='reward_walk', reward_distance=4), {}
        with patch.object(tr, 'APPROACH_SECONDS', 10.), self.assertRaisesRegex(RuntimeError, '仍在战后移动页'):
            self._short_sprints([[walking] * 30] * 9, record=record, second=.7)
        self.assertLess(len(record['sprints']), 3)

    def test_late_panel_after_walk_pages_is_used_without_sprinting(self):
        panel = tr.Scene('single', (1132, 762), 240, alternate=(1314, 611))
        walking, record = tr.replace(self._star(1100), page='reward_walk', reward_distance=4), {}
        result = self._short_sprints([[walking] * 9 + [panel]], record=record)
        self.assertIn('已显示双倍奖励', result.message)
        self.assertEqual(len(record['sprints']), 1)

    def test_short_physical_movement_is_retained_but_synthetic_input_is_ignored(self):
        from contextlib import nullcontext
        from src.daily_flow.player_input import PlayerInput
        player = PlayerInput()
        item = SimpleNamespace(header=SimpleNamespace(device=0, type=1),
                               data=SimpleNamespace(keyboard=SimpleNamespace(key=65, flags=0)))
        player.feed(item, 1.)
        self.assertFalse(player.movement_pressed)
        item.header.device = 1
        player.feed(item, 2.)
        item.data.keyboard.flags = 1
        player.feed(item, 2.08)
        self.assertFalse(player.acting(2.10))
        record = {}
        with self.assertRaisesRegex(RuntimeError, "手动方向键"):
            self._crossings(self._star(960), record, watch=lambda: nullcontext(player))
        self.assertFalse(record['walks'] or record['taps'] or record.get('sidesteps'))
        self.assertEqual(record['clicks'], ['training_enter'])

    def test_sweep_allows_recognized_off_center_directions(self):
        state = {'current': None, 'settle': []}

        def sweep(direction, guard, observe, **kw):
            for page in ('reward_right_small', 'reward_right_far', 'reward_search_world'):
                state['current'] = tr.replace(self._star(1200), page=page)
                self.assertIsNone(observe())
            raise RuntimeError('directions checked')

        with self.assertRaisesRegex(RuntimeError, 'directions checked'):
            self._flow(reward_world=self._star(1200), state=state, sweep=sweep)

    def test_sweep_stops_on_unknown_page_even_without_a_star(self):
        state = {'current': None, 'settle': []}
        sweeps = []

        def sweep(direction, guard, observe, **kw):
            state['current'] = tr.Scene('unknown', reward_star_checked=True)
            sweeps.append(direction)
            seen = observe()
            self.assertIsNotNone(seen, '画面不明时必须让驱动停转')
            return seen

        with self.assertRaisesRegex(RuntimeError, '画面不明'):
            self._flow(reward_world=self._star(1200), state=state, sweep=sweep)
        self.assertEqual(len(sweeps), 1)  # 一直看不清，没有再转

    def _blurred_search(self, blurs, *, aiming=False, clear_after=1, record=None):
        """#975：找星芒或对中的转动途中，每次转动先遇到 blurs 里的一帧，停转后隔 clear_after 张看清。"""
        unknown = tr.Scene('unknown', reward_star_checked=True)
        edge = tr.Scene('reward_left_edge', reward_star_checked=True, energy=240)
        start = self._star(1200) if aiming else edge
        state, sweeps, looks = {'current': None, 'settle': []}, [], iter(blurs)

        def sweep(direction, guard, observe, **kw):
            guard()
            sweeps.append(direction)
            self.assertFalse(state['settle'])
            if (blurred := next(looks, None)) is not None:
                state['current'] = blurred
                seen = observe()
                self.assertIs(seen, blurred, '画面不明时必须让驱动停转')
                state['settle'].extend([unknown] * (clear_after - 1) + [start] * 2)
                return seen
            state['current'] = self._star(960)
            seen = observe()
            self.assertIsNotNone(seen)
            return seen

        return self._flow(reward_world=start, state=state, sweep=sweep, sweeps=sweeps,
                          record=record, prepare=Mock(side_effect=AssertionError('不应回传')))

    def test_one_blurred_frame_stops_turning_then_goes_on_when_clear(self):
        unknown = tr.Scene('unknown', reward_star_checked=True)
        unchecked = tr.Scene('reward_world')
        battle = tr.Scene('battle')     # 误认成别的画面一帧，也先停转再看
        for aiming in (False, True):
            for blurs in ([unknown], [unchecked], [battle], [unknown, unknown], [unknown] * 3):
                with self.subTest(aiming=aiming, blurs=len(blurs)):
                    self.setUp()
                    result = self._blurred_search(blurs, aiming=aiming, clear_after=3)
                    self.assertIn('已显示双倍奖励', result.message)
                    self.assertEqual(result.sweeps, ['right' if aiming else 'left'] * (len(blurs) + 1))
                    self.assertEqual(len(result.walks), 1)

    def test_looks_again_only_after_the_camera_stops_gliding(self):
        """停转后镜头还会滑约半秒。滑动中的位置不能拿去判断对中，否则换个原因照样停下。"""
        unknown = tr.Scene('unknown', reward_star_checked=True)
        for aiming in (False, True):
            with self.subTest(aiming=aiming):
                self.setUp()
                waited, state = [0.], {'current': None, 'settle': []}
                self.task.sleep = lambda seconds: waited.__setitem__(0, waited[0] + seconds)
                edge = tr.Scene('reward_left_edge', reward_star_checked=True, energy=240)
                calls = []

                class Gliding(list):
                    """按停转后过了多久给出星芒位置：0.3 秒时正好滑过中线，0.5 秒后停在 905。"""
                    def __bool__(inner):
                        return len(calls) == 1 and state['current'] is not None

                    def pop(inner, _):
                        return self._star(905 + 275*max(0., .5 - (waited[0] - calls[0])))

                def sweep(direction, guard, observe, **kw):
                    guard()
                    if not calls:
                        state['current'] = unknown
                        seen = observe()
                        calls.append(waited[0])
                        state['settle'] = Gliding()
                        return seen
                    calls.append(waited[0])
                    state['settle'] = []
                    state['current'] = self._star(960)
                    return observe()

                result = self._flow(reward_world=self._star(1200) if aiming else edge, state=state, sweep=sweep,
                                    prepare=Mock(side_effect=AssertionError('不应回传')))
                self.assertIn('已显示双倍奖励', result.message)

    def test_unreadable_after_stopping_is_looked_at_again_before_the_next_turn(self):
        unknown, sweeps = tr.Scene('unknown', reward_star_checked=True), []
        state = {'current': None, 'settle': []}

        def sweep(direction, guard, observe, **kw):
            guard()
            self.assertEqual(state['current'].page, 'reward_world', '看不清时不能再转')
            sweeps.append(direction)
            state['current'] = self._star(1100 if len(sweeps) == 1 else 960)
            seen = observe()
            if len(sweeps) == 1:
                state['settle'].extend([unknown] * 4 + [self._star(1100)] * 2)
            return seen

        result = self._flow(reward_world=self._star(1200), state=state, sweep=sweep,
                            prepare=Mock(side_effect=AssertionError('不应回传')))
        self.assertIn('已显示双倍奖励', result.message)
        self.assertEqual(sweeps, ['right'] * 2)

    def test_blurring_again_and_again_still_stops(self):
        unknown = tr.Scene('unknown', reward_star_checked=True)
        for aiming in (False, True):
            with self.subTest(aiming=aiming):
                self.setUp()
                record = {}
                with self.assertRaisesRegex(RuntimeError, '画面不明'):
                    self._blurred_search([unknown] * 9, aiming=aiming, record=record)
                self.assertEqual(record['clicks'], ['training_enter'])
                self.assertFalse(record['walks'] or record['taps'])

    def _missed(self, seen, *, sprint=False, outage=False, touched=False, **limits):
        """转动停下（或冲刺松键）后一直是 seen 这张画面。看最后一眼时可以断线，或玩家动了键鼠。"""
        from contextlib import nullcontext
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.setUp()
        player, outages = SimpleNamespace(movement_pressed=False, touched=False), []
        state, record = {'current': None, 'settle': []}, {}

        class LastLook(list):
            def pop(inner, _):
                outages.extend([1] * outage)
                player.touched = touched
                return list.pop(inner)

        def sweep(direction, guard, observe, **kw):
            state['current'] = seen
            view = observe()
            state['settle'] = LastLook([seen])
            return view

        def keys(*args, **kw):
            state['settle'] = LastLook([seen])

        with patch.multiple(tr, recoveries=lambda: len(outages), **limits), \
                self.assertRaises(RuntimeError) as caught:
            self._flow(reward_world=self._star(960 if sprint else 1200), state=state, sweep=sweep, record=record,
                       watch=lambda: nullcontext(player), sprint=keys)
        self.assertEqual(record['clicks'], ['training_enter'])
        self.assertFalse(self.journal.has_pending())
        return str(caught.exception), INTERRUPTIONS.hard_stop

    def test_missing_the_reward_is_not_a_takeover(self):
        """看不清、断线、冲刺后没见到窗口，都只放弃这一场。放弃前玩家动了键鼠，仍停整轮。"""
        unknown = tr.Scene('unknown', reward_star_checked=True)
        for text, way in (('画面不明', dict(seen=unknown, UNCLEAR_LOOKS=1)),
                          ('画面不明', dict(seen=unknown, outage=True)),
                          ('画面不明', dict(seen=tr.Scene('battle'))),
                          ('仍在战后移动页', dict(seen=tr.Scene('reward_walk'), sprint=True, PANEL_FRAMES=1)),
                          ('未确认领奖页', dict(seen=unknown, sprint=True, PANEL_FRAMES=1))):
            with self.subTest(**way):
                reason, stop = self._missed(**way)
                self.assertIn(text, reason)
                self.assertIsNone(stop)
                self.assertEqual(self._missed(**way, touched=True), ('检测到手动操作键盘或鼠标',) * 2)

    def test_reconnect_while_settling_never_walks_and_is_not_a_takeover(self):
        from src.daily_flow.window_retry import INTERRUPTIONS
        for name in ('停稳复核', '左移后复核'):
            with self.subTest(name=name):
                self.setUp()
                record, pause = {}, self.task.sleep
                outages = ((lambda: len(record.get('sidesteps', ()))) if name == '左移后复核' else
                           lambda: sum(call.args == (.12,) for call in pause.call_args_list))
                with patch.object(tr, 'recoveries', outages), self.assertRaisesRegex(RuntimeError, '对中复核期间发生重连'):
                    self._crossings(self._star(960), record)
                self.assertEqual(len(record.get('sidesteps', ())), int(name == '左移后复核'))
                self.assertFalse(record['walks'] or record['taps'])
                self.assertIsNone(INTERRUPTIONS.hard_stop)

    def test_never_clear_again_stops_without_turning(self):
        unknown, record = tr.Scene('unknown', reward_star_checked=True), {}
        with self.assertRaisesRegex(RuntimeError, '画面不明'):
            self._blurred_search([unknown], clear_after=50, record=record)
        self.assertFalse(record['walks'] or record['taps'])

    def test_look_again_stops_at_120s_total_deadline_without_renewal(self):
        """停转复看期间到达 120 秒总时限立即停下，且复看成功后也不续期。"""
        unknown = tr.Scene('unknown', reward_star_checked=True)
        edge = tr.Scene('reward_left_edge', reward_star_checked=True, energy=240)
        for aiming, pattern in ((False, '已连续寻找 120 秒'), (True, '超过 120 秒仍未对准')):
            with self.subTest(phase='during_look_again', aiming=aiming):
                self.setUp()
                now = [0.0]
                self.task.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
                start = self._star(1200) if aiming else edge
                state, sweeps, record = {'current': None, 'settle': []}, [], {}

                def sweep(direction, guard, observe, **kw):
                    guard()
                    self.assertFalse(sweeps, '停转复看已到 120 秒总时限，不应再次转向')
                    sweeps.append(direction)
                    start_t = now[0]
                    now[0] = start_t + 119.2
                    state['current'] = unknown
                    seen = observe()
                    self.assertIs(seen, unknown)
                    # 队列后面放了清晰帧，但停稳 0.5s + 复看第 2 次即达 120.0s，必须按总时限停下。
                    state['settle'].extend([unknown] * 3 + [start] * 2)
                    return seen

                with patch.object(time, 'monotonic', side_effect=lambda: now[0]):
                    with self.assertRaisesRegex(RuntimeError, pattern):
                        self._flow(reward_world=start, state=state, sweep=sweep, sweeps=sweeps,
                                   record=record, prepare=Mock(side_effect=AssertionError('不应回传')))
                self.assertEqual(len(sweeps), 1)
                self.assertGreaterEqual(now[0], 120.0)
                self.assertLess(now[0], 121.0)
                self.assertEqual(len(state['settle']), 4)  # 最多只读了第 1 帧，到达总时限后立即停下，不读后续清晰帧
                self.assertEqual(record['clicks'], ['training_enter'])
                self.assertFalse(record['walks'] or record['taps'])
                self.assertFalse(self.journal.has_pending())

        with self.subTest(phase='after_look_again_no_renewal'):
            self.setUp()
            now = [0.0]
            self.task.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
            state, sweeps, record = {'current': None, 'settle': []}, [], {}

            def sweep(direction, guard, observe, **kw):
                guard()
                sweeps.append((direction, now[0]))
                if len(sweeps) == 1:
                    now[0] += 100.0
                    state['current'] = unknown
                    seen = observe()
                    self.assertIs(seen, unknown)
                    state['settle'].extend([self._star(1100)] * 2)
                    return seen
                now[0] += 20.0
                state['current'] = self._star(1050)
                return observe()

            with patch.object(time, 'monotonic', side_effect=lambda: now[0]):
                with self.assertRaisesRegex(RuntimeError, '超过 120 秒仍未对准'):
                    self._flow(reward_world=self._star(1200), state=state, sweep=sweep,
                               sweeps=sweeps, record=record,
                               prepare=Mock(side_effect=AssertionError('不应回传')))
            self.assertEqual(len(sweeps), 2)
            self.assertLess(now[0], 125.0)
            self.assertEqual(record['clicks'], ['training_enter'])
            self.assertFalse(record['walks'] or record['taps'])
            self.assertFalse(self.journal.has_pending())

    def test_aiming_one_unreadable_frame_recovers_after_look_again_and_claims_reward(self):
        """对准途中一帧认不出时先停转、不前进不按 F；原地复看清楚后继续对准并完成领奖。"""
        unknown = tr.Scene('unknown', reward_star_checked=True)
        state, sweeps, record = {'current': None, 'settle': []}, [], {}

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            sweeps.append((direction, speed))
            if len(sweeps) == 1:
                state['current'] = self._star(1240)
                self.assertIsNone(observe())
                state['current'] = unknown
                seen = observe()
                self.assertIs(seen, unknown, '对准途中画面认不出时必须先停转')
                state['settle'].extend([tr.Scene('unknown'), self._star(1100), self._star(1100)])
                return seen
            self.assertFalse(record['walks'] or record['taps'], '复看清楚并重新对中前不得前进或按 F')
            state['current'] = self._star(970)
            seen = observe()
            self.assertIsNotNone(seen)
            state['settle'].extend([self._star(960)] * 4)
            return seen

        result = self._flow(reward_world=self._star(1300), state=state, sweep=sweep,
                            sweeps=sweeps, record=record,
                            prepare=Mock(side_effect=AssertionError('不应回传')))
        self.assertIn('已显示双倍奖励', result.message)
        self.assertEqual(sweeps, [('right', tr.AIM_COARSE_SPEED), ('right', tr.AIM_MID_SPEED)])
        self.assertEqual(len(result.walks), 1)
        self.assertEqual(result.clicks.count('training_confirm'), 1)
        logs = ' '.join(str(call.args) for call in self.task.info_set.call_args_list)
        self.assertIn('停转后已看清', logs)

    def test_physical_mouse_motion_stops_star_navigation(self):
        from contextlib import nullcontext
        from src.daily_flow.player_input import PlayerInput
        player = PlayerInput()
        item = SimpleNamespace(header=SimpleNamespace(device=1, type=0),
                               data=SimpleNamespace(mouse=SimpleNamespace(buttons=0, x=60, y=0)))
        for now in (1., 1.1, 1.2, 1.3):
            player.feed(item, now)
        self.assertTrue(player.touched)
        self.assertFalse(player.movement_pressed)
        record = {}
        with self.assertRaisesRegex(RuntimeError, '手动操作键盘或鼠标'):
            self._crossings(self._star(960), record, watch=lambda: nullcontext(player))
        self.assertFalse(record['walks'] or record['taps'] or record.get('sidesteps'))

    def test_centered_verification_recovers_one_bad_frame_but_stops_on_lasting_battle_or_unknown(self):
        """居中 4 帧复核：连续两次都是 battle 就停；持续 unknown 复看失败停下；只有一帧不对时看清后重新数满，再前进领奖一次。"""
        for page, looks in (('battle', 1), ('unknown', 8)):
            with self.subTest(case='stops', page=page):
                self.setUp()
                sleeps = []
                self.task.sleep = sleeps.append
                initial = self._star(960)
                record = {}
                state = {'current': None, 'settle': [],
                         'after_combat': [initial] * 2 + [tr.replace(initial, page=page)] * 12}
                with self.assertRaisesRegex(RuntimeError, '领奖场景'):
                    self._flow(reward_world=initial, state=state, record=record)
                self.assertEqual(sleeps[sleeps.index(.50) + 1:], [.15] * looks)
                self.assertFalse(record['walks'] or record['taps'])

        for page in ('unknown', 'battle'):
            with self.subTest(case='single_frame_recovers_and_recounts', page=page):
                self.setUp()
                sleeps = []
                self.task.sleep = sleeps.append
                initial = self._star(960)
                odd = tr.Scene(page, reward_star_checked=True)
                record = {}
                # 前 2 帧供 wait 确认战后场景，复核第 1 帧通过、第 2 帧不对 -> 复看两帧看清 -> 重新数满 3 帧稳定才前进。
                state = {'current': None, 'settle': [],
                         'after_combat': [initial, initial, initial, odd, initial, initial, initial, initial, initial]}
                result = self._flow(reward_world=initial, state=state, record=record)
                self.assertIn(.50, sleeps)
                after_look = sleeps[sleeps.index(.50) + 1:]
                self.assertEqual(after_look[:5], [.15, .15, .12, .12, .12])
                self.assertEqual(len(result.walks), 1)
                self.assertEqual(result.clicks.count('training_confirm'), 1)

    def test_centered_glare_disappears_or_jumps_before_sprint(self):
        for repeats, second in ((2, None), (2, (836, 400)), (3, (960, 520))):
            with self.subTest(repeats=repeats, second=second):
                record, initial = {}, self._star(939)
                state = {"current": None, "settle": [],
                         "after_combat": [initial] * repeats + [tr.replace(initial, reward_star=second)]}

                def turn(direction, guard, **kw):
                    guard()
                    self.assertEqual(record["walks"], [])   # 没重新对稳之前不前进
                    state["current"] = self._star(960)
                    return "turned"

                result = self._flow(reward_world=initial, state=state, record=record, turn=turn)
                self.assertEqual(len(result.walks), 1)
                self.assertEqual(result.clicks.count("training_confirm"), 1)

    def test_reconnect_after_f_releases_before_wait_and_never_retries_or_submits(self):
        from src.daily_flow import reconnect
        from src.daily_flow.window_retry import INTERRUPTIONS
        state = {"current": None, "settle": []}
        record = {}
        self.addCleanup(reconnect._spent.reset, reconnect._spent.set(0.))
        self.addCleanup(reconnect._recoveries.reset, reconnect._recoveries.set(0))

        def resume():
            self.assertTrue(record.get("released"))
            state["current"] = tr.Scene("single", energy=240)
            return state["current"]

        def probe():
            if record["taps"]:
                reconnect.wait(self.task, resume, lambda: None)
            return None, (960, 400)

        with self.assertRaisesRegex(RuntimeError, "重连.*single.*未补按"):
            self._flow(reward_world=self._star(960), state=state, record=record, walk_probe=probe)
        self.assertIsNone(INTERRUPTIONS.hard_stop)
        self.assertEqual(record["taps"], ["f"])
        self.assertEqual(len(record["walks"]), 1)
        self.assertEqual(record["clicks"], ["training_enter"])
        self.assertFalse(self.journal.has_pending())

    def test_guide_then_coarse_mid_fine_and_settle_recheck_before_reward(self):
        state = {"current": None, "settle": []}
        sweeps = []
        missing = tr.Scene("reward_world", reward_star_checked=True, energy=240)
        plan = [
            # 引路：屏边宝箱只定一次方向；引路结束后必须等停稳再取坐标。
            dict(direction="right", max_seconds=15.0, speed=None,
                 move_to=1480, settle=[self._star(1480)]),
            # 粗调 500/s 后停稳时画面继续滑到 1100，须由下一次中调 180/s 接上。
            dict(direction="right", max_seconds=tr.AIM_FINE_SECONDS, speed=tr.AIM_COARSE_SPEED,
                 move_to=1020, settle=[self._star(1100)]),
            dict(direction="right", max_seconds=tr.AIM_FINE_SECONDS, speed=tr.AIM_MID_SPEED,
                 move_to=985, settle=[self._star(1040)]),
            # 微调后先读到一帧没有星芒，须等待并重读；停稳在 966 才允许前进。
            dict(direction="right", max_seconds=tr.AIM_FINE_SECONDS, speed=tr.AIM_FINE_SPEED,
                 move_to=975, settle=[missing, self._star(966)]),
        ]

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            self.assertTrue(plan, "训练流程不应多调一次 aim sweep")
            step = plan.pop(0)
            sweeps.append((direction, max_seconds, speed))
            self.assertEqual((direction, max_seconds, speed),
                             (step["direction"], step["max_seconds"], step["speed"]))
            x = step["move_to"]
            state["current"] = tr.replace(state["current"], page="reward_world",
                                          reward_star=(x, 400), reward_star_checked=True,
                                          reward_edge=None)
            seen = observe()
            self.assertIsNotNone(seen, "假驱动在训练流程判定应停的位置仍未停")
            state["settle"].extend(step["settle"])
            return seen

        result = self._flow(reward_world=tr.Scene(
            "reward_right", reward_edge=(1800, 500), reward_star_checked=True, energy=240),
            sweep=sweep, state=state, sweeps=sweeps)

        self.assertEqual(plan, [])
        self.assertEqual(sweeps, [
            ("right", 15.0, None),
            ("right", tr.AIM_FINE_SECONDS, tr.AIM_COARSE_SPEED),
            ("right", tr.AIM_FINE_SECONDS, tr.AIM_MID_SPEED),
            ("right", tr.AIM_FINE_SECONDS, tr.AIM_FINE_SPEED),
        ])
        self.assertIn("已显示双倍奖励", result.message)
        self.assertEqual(result.clicks, ["training_enter", "training_single",
                                         "training_confirm", "training_result"])
        self.assertEqual([(buttons, seconds) for buttons, seconds, _ in result.walks],
                         [(("w", "shift"), 6.0)])
        self.assertEqual(result.taps, ["f"])
        logs = " ".join(str(call.args) for call in self.task.info_set.call_args_list)
        self.assertIn("引路停稳复核", logs)
        self.assertIn("停止时 x=1480，停稳后 x=1480", logs)
        self.assertIn("停止时 x=1020，停稳后 x=1100", logs)
        self.assertIn("停止时 x=975，停稳后 x=966", logs)
        self.assertIn("用 500/秒", logs)
        self.assertIn("用 180/秒", logs)

    def test_guide_without_star_times_out_without_walking_or_pressing_f(self):
        state = {"current": None, "settle": []}
        sweeps = []
        records = {}
        edge = tr.Scene("reward_right", reward_edge=(1800, 500),
                        reward_star_checked=True, energy=240)

        def sweep(direction, guard, observe, *, max_seconds=10.0, speed=None):
            guard()
            sweeps.append((direction, max_seconds, speed))
            state["current"] = edge
            self.assertIsNone(observe())
            return None

        ticks = iter(range(1, 10000))
        with patch.object(time, "monotonic", side_effect=lambda: next(ticks)):
            with self.assertRaisesRegex(RuntimeError, "已连续寻找 120 秒仍未观察到蓝白星芒；未前进、未按 F"):
                self._flow(reward_world=edge, sweep=sweep, state=state,
                           sweeps=sweeps, record=records)
        self.assertTrue(sweeps)
        self.assertTrue(all(direction == "right" and seconds == 15.0 and speed is None
                            for direction, seconds, speed in sweeps))
        # 未前进、未按 F、未发生任何领奖点击；只保留入场点击。
        self.assertEqual(records["clicks"], ["training_enter"])
        self.assertEqual(records["walks"], [])
        self.assertEqual(records["taps"], [])
        self.assertEqual(state["settle"], [])

    def test_unavailable_sweep_capability_falls_back_to_right_small_turn(self):
        state = {"current": None, "settle": []}
        turns = []

        def sweep(*args, **kwargs):
            self.fail("后台等不可用能力不得调用 training_aim_sweep")

        def turn(direction, guard):
            guard()
            turns.append(direction)
            self.assertEqual(direction, "right_small")
            state["current"] = tr.replace(state["current"], reward_star=(968, 400))
            return "turned"

        result = self._flow(reward_world=self._star(1000), sweep=sweep, turn=turn,
                            available=lambda: False, state=state)
        self.assertEqual(turns, ["right_small"])
        self.assertEqual(result.sweeps, [])
        self.assertIn("已显示双倍奖励", result.message)
        self.assertEqual(result.clicks, ["training_enter", "training_single",
                                         "training_confirm", "training_result"])
        logs = " ".join(str(call.args) for call in self.task.info_set.call_args_list)
        self.assertIn("无右键 right_small 尝试1", logs)
        self.assertIn("已对中：领奖点 x=968", logs)

    def test_native_without_sweep_uses_left_small_turn_and_defined_direction_log(self):
        state = {"current": None, "settle": []}
        turns = []

        def turn(direction, guard):
            guard()
            turns.append(direction)
            self.assertEqual(direction, "left_small")
            state["current"] = tr.replace(state["current"], reward_star=(952, 400))
            return "turned"

        result = self._flow(reward_world=self._star(920), turn=turn, state=state)
        self.assertEqual(turns, ["left_small"])
        self.assertIn("已显示双倍奖励", result.message)
        logs = " ".join(str(call.args) for call in self.task.info_set.call_args_list)
        self.assertIn("无右键 left_small 尝试1", logs)
        self.assertIn("已对中：领奖点 x=952", logs)

    def test_capability_query_controls_sweep_even_if_method_exists(self):
        def sweep():
            return None

        self.assertTrue(tr._can_aim_sweep(SimpleNamespace(training_aim_sweep=sweep)))
        self.assertFalse(tr._can_aim_sweep(SimpleNamespace(
            training_aim_sweep=sweep, training_aim_sweep_available=lambda: False)))
        self.assertTrue(tr._can_aim_sweep(SimpleNamespace(
            training_aim_sweep=sweep, training_aim_sweep_available=lambda: True)))
        self.assertFalse(tr._can_aim_sweep(SimpleNamespace(training_turn=lambda *_: "turned")))


@unittest.skipIf(tr is None, "需要 NumPy")
class WalkRewardUiTests(unittest.TestCase):
    """冲刺途中只用既有模板/键帽内芯粗判提示或面板，阈值与真实模板名保持同源。"""

    def setUp(self):
        names = ("sp_auto_training_reward_f", "sp_auto_training_take",
                 "sp_auto_training_interact", "sp_auto_training_reward_f",
                 "sp_auto_training_payout")
        marks = {name: SimpleNamespace(mat=name) for name in names}
        self.features = SimpleNamespace(get_feature_by_name=lambda frame, name: marks.get(name))
        self.frame = object()

    def test_plain_key_with_take_text_fallback_returns_prompt(self):
        with patch.object(tr, "prompt_key", return_value=True) as prompt, \
                patch.object(tr, "unique_hit", return_value=None) as hit, \
                patch.object(tr, "take_label", return_value=(1112, 567)) as label:
            self.assertEqual(tr._walk_reward_ui(self.frame, self.features), "reward_prompt")
        prompt.assert_called_once_with(self.frame, "sp_auto_training_reward_f")
        label.assert_called_once_with(self.frame, "sp_auto_training_take")
        self.assertEqual([call.args[2].name for call in hit.call_args_list],
                         ["sp_auto_training_take"])
        spec, threshold = hit.call_args.args[2:]
        self.assertEqual(spec.region, (1021/1920, 505/1080, 1223/1920, 630/1080))
        self.assertEqual(threshold, .84)

    def test_interact_and_take_templates_return_prompt_without_text_ocr(self):
        def hit(_frame, _features, spec, threshold):
            return {"sp_auto_training_interact": (940, 560),
                    "sp_auto_training_take": (1110, 566)}.get(spec.name)

        with patch.object(tr, "prompt_key", return_value=False), \
                patch.object(tr, "unique_hit", side_effect=hit) as unique, \
                patch.object(tr, "take_label", side_effect=AssertionError("已有模板命中无需平滑文字")) as label:
            self.assertEqual(tr._walk_reward_ui(self.frame, self.features), "reward_prompt")
        label.assert_not_called()
        self.assertEqual([(call.args[2].name, call.args[3]) for call in unique.call_args_list],
                         [("sp_auto_training_interact", .81), ("sp_auto_training_take", .84)])

    def test_payout_title_alone_releases_for_panel(self):
        def hit(_frame, _features, spec, threshold):
            return (570, 300) if spec.name == "sp_auto_training_payout" else None

        with patch.object(tr, "prompt_key", return_value=False), \
                patch.object(tr, "unique_hit", side_effect=hit) as unique, \
                patch.object(tr, "take_label", side_effect=AssertionError("未确认 F 键不得读领取文字")) as label:
            self.assertEqual(tr._walk_reward_ui(self.frame, self.features), "reward_panel")
        label.assert_not_called()
        self.assertEqual([call.args[2].name for call in unique.call_args_list],
                         ["sp_auto_training_interact", "sp_auto_training_reward_f",
                          "sp_auto_training_payout"])
        self.assertEqual(unique.call_args.args[3], .90)

    def test_no_prompt_and_no_panel_keeps_walking(self):
        with patch.object(tr, "prompt_key", return_value=False), \
                patch.object(tr, "unique_hit", return_value=None) as unique, \
                patch.object(tr, "take_label", side_effect=AssertionError("未确认 F 键不得读领取文字")) as label:
            self.assertIsNone(tr._walk_reward_ui(self.frame, self.features))
        label.assert_not_called()
        self.assertEqual([call.args[2].name for call in unique.call_args_list],
                         ["sp_auto_training_interact", "sp_auto_training_reward_f",
                          "sp_auto_training_payout"])


if __name__ == "__main__":
    unittest.main()
