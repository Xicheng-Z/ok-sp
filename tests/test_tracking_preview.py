"""采集定位抢先计算，场景结论和时钟仍由任务线程掌握。"""
from threading import Event as Signal, get_ident
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.daily_flow.modules import harvest_run
from src.daily_flow.modules.world_recovery import Event
from src.daily_flow.modules.world_tracking import Tracking


class Capture:
    capture_hwnd = 11

    def get_frame_for_probe(self, timeout):
        return [1]


class Local(harvest_run.harvest_locate.Locator):
    def __init__(self):
        self._locked = True
        self.started = Signal()
        self.previous = 0

    def sample(self, frame):
        self.thread = get_ident()
        self.started.set()
        self.previous += frame[0]
        return self.previous


class PreviewTests(TestCase):
    def setUp(self):
        session = self.session = object.__new__(harvest_run.Run)
        session.locator = self.original = Local()
        session.native = SimpleNamespace(target=11)
        session.check = Mock()
        session.size = (1920, 1080)
        session.task = SimpleNamespace(executor=SimpleNamespace(method=Capture(), can_capture=lambda: True))
        session.gate = SimpleNamespace(accept=lambda raw, client_size: raw)
        session._publish = Mock(side_effect=lambda frame, pose: pose)
        session.world = Mock(return_value=True)
        self.now = 1.
        self.run = self.enterContext(session._tracking())
        self.run.clock = lambda: self.now

    def test_scene_and_candidate_overlap_but_only_owner_publishes(self):
        owner = get_ident()

        def scene(frame):
            self.assertEqual(get_ident(), owner)
            self.assertTrue(self.original.started.wait(1))
            self.session._publish.assert_not_called()
            self.assertIs(self.session.locator, self.original)
            self.now += .02
            return True

        self.session.world = scene
        self.assertEqual(self.run.read(lambda: None, True), 1)
        self.assertNotEqual(self.session.locator.thread, owner)
        self.session._publish.assert_called_once_with([1], 1)
        self.assertEqual(self.run.stamp, 1.)

    def test_no_speculation_before_gate_or_on_unlocked_locator(self):
        self.session.task.executor.method.capture_hwnd = 12
        with self.assertRaisesRegex(RuntimeError, '截图窗口'):
            self.run.read(lambda: None, True)
        self.assertFalse(self.original.started.is_set())
        self.session.task.executor.method.capture_hwnd = 11
        self.original._locked = False
        with self.session._tracking() as run:
            self.session.world = lambda frame: not self.original.started.is_set()
            self.assertEqual(run.read(lambda: None, True), 1)

    def test_combat_refuses_completed_preview_and_restores_after_release(self):
        def scene(frame):
            self.assertTrue(self.original.started.wait(1))
            return False

        self.session.world = scene
        with patch.object(harvest_run.fight_icon, 'visible', return_value=True):
            self.assertIsNone(self.run.read(lambda: None, True))
        self.assertIs(self.run.event, Event.COMBAT)
        self.assertIs(self.session.locator, self.original)
        self.session._publish.assert_not_called()
        self.session.world = lambda frame: True
        self.assertIsNone(self.run.read(lambda: None, True))
        self.assertEqual(self.run.read(lambda: None, False), 1)
        self.assertEqual(self.session.locator.previous, 1)

    def test_takeover_or_replaced_locator_rejects_preview_before_publish(self):
        for reason in ('F10', '定位器已被替换'):
            with self.subTest(reason=reason), self.session._tracking() as run:
                def scene(frame):
                    if reason != 'F10':
                        self.session.locator = Local()
                    return True

                def guard():
                    if reason == 'F10' and self.session.world.called:
                        raise RuntimeError(reason)

                self.session.world = Mock(side_effect=scene)
                with self.assertRaisesRegex(RuntimeError, reason):
                    run.read(guard, True)
                self.session._publish.assert_not_called()
                self.assertFalse(run.fresh())

    def test_slow_display_cannot_advance_next_search_center(self):
        def display(frame, pose):
            self.now += .33
            return pose

        self.session._publish.side_effect = display
        self.assertIsNone(self.run.read(lambda: None, True))
        self.assertIs(self.session.locator, self.original)
        self.session._publish.side_effect = lambda frame, pose: pose
        self.assertEqual(self.run.read(lambda: None, False), 1)

    def test_late_scene_requires_probe_even_if_the_worker_is_done(self):
        def preview(submit):
            frame = [1]
            submit(frame)
            run.pending.result(timeout=1)
            self.now += .08
            return frame

        publish = Mock()
        with Tracking(lambda: Event.MENU, tuple, publish, clock=lambda: self.now, preview=preview) as run:
            self.assertIsNone(run.read(lambda: None, True))
            self.assertIs(run.event, Event.MENU)
        publish.assert_not_called()

    def test_verified_frame_must_be_the_submitted_frame(self):
        def preview(submit):
            submit([1])
            return [2]

        publish = Mock()
        with Tracking(lambda: None, tuple, publish, preview=preview) as run:
            with self.assertRaisesRegex(RuntimeError, '同一帧'):
                run.read(lambda: None, True)
        publish.assert_not_called()
