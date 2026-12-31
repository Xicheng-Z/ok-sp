"""战斗区缩图搭在框架的截图回调上：没人要就什么都不变，出错就退回原来的截图。"""
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from src import wgc_glance


class Pool:
    def __init__(self):
        self.frame = object()

    def TryGetNextFrame(self):
        return self.frame


def framework():
    class Capture:
        """和框架一样：先看会话还在不在，再取画面，状态记在自己身上。"""
        def __init__(self):
            self.lock = threading.RLock()
            self.frame_pool, self.hwnd_window = Pool(), NS(width=1920, height=1080)
            self.closed = self.resets = 0

        def frame_arrived_callback(self, *_):
            if self.frame_pool is not None:
                self.last = self.frame_pool.TryGetNextFrame()

        def close(self):
            self.closed += 1

        def reset_framepool(self, *_):
            self.resets += 1
    return Capture


class GlanceTests(unittest.TestCase):
    def setUp(self):
        self.kind = framework()
        wgc_glance.install(self.kind)
        self.cap = self.kind()

    def look(self):
        self.cap.last = None
        self.cap.frame_arrived_callback()
        self.assertIs(self.cap.last, self.cap.frame_pool.frame)

    def test_nothing_changes_until_someone_asks(self):
        hooked = self.kind.frame_arrived_callback
        wgc_glance.install(self.kind)
        self.assertIs(self.kind.frame_arrived_callback, hooked)
        with patch.object(wgc_glance.Glance, 'arrive') as arrive:
            self.look()
            arrive.assert_not_called()
            self.assertIsNotNone(wgc_glance.subscribe(self.cap))
            self.assertIsNone(wgc_glance.subscribe(self.cap))       # 同时只给一个人看
            self.look()
            arrive.assert_called_once_with(self.cap.last)

    def test_a_failure_keeps_the_normal_capture(self):
        sub = wgc_glance.subscribe(self.cap)
        with (patch.object(wgc_glance.Glance, 'arrive', side_effect=ValueError),
              self.assertLogs('src.wgc_glance', 'ERROR')):
            self.look()
        self.assertTrue(sub.closed and sub.ready.is_set())
        self.assertIsNone(wgc_glance.subscribe(self.cap))           # 这个会话不再试
        self.cap.frame_pool = Pool()
        self.assertIsNotNone(wgc_glance.subscribe(self.cap))

    def test_closing_or_rebuilding_the_session_ends_the_glance(self):
        for method in ('close', 'reset_framepool'):
            with self.subTest(method):
                sub = wgc_glance.subscribe(self.cap)
                getattr(self.cap, method)()
                self.assertTrue(sub.closed)
                self.look()
        self.assertEqual((self.cap.closed, self.cap.resets), (1, 1))

    def test_other_frameworks_are_left_alone(self):
        class Other:
            def close(self):
                pass
        close = Other.close
        wgc_glance.install(Other)
        self.assertIs(Other.close, close)
        self.assertIsNone(wgc_glance.subscribe(Other()))


if __name__ == '__main__':
    unittest.main()
