"""#144 启动阶段的调窗顺序：用窗口替身驱动真实的 src.windows._start_game_device，不连接游戏。

src.windows 依赖 Windows 运行库。这里在隔离的 sys.modules 中用桩模块加载 src.windows 和
src.estate_live 的副本，因此任何系统都能运行，结束后还原，不影响其他用例。
调窗替身的语义（外框 = 客户区 + 边框、返回值、换算）由 test_native_resize_contract 与
ok-script 3.0.26 的真实 HwndWindow / StartController 对照。
"""
import importlib
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

try:
    import cv2  # noqa: F401  先于 patch.dict 导入：扩展模块每个进程只能加载一次
    import numpy as np
except ModuleNotFoundError:
    np = None

import src
from src.config import GAME_CLASS, GAME_EXE

HWND, OTHER = 42, 99
PATH = 'D:/Game/' + GAME_EXE
SMALL, FULL_HD = (960, 540), (1920, 1080)


class Desktop:
    """一块屏幕和其中的游戏窗口，时间由测试推进。"""

    def __init__(self, size, screen=(2560, 1440), scale=1.0):
        self.size, self.screen, self.scale = size, screen, scale
        self.hwnd, self.pid, self.started, self.path = HWND, 7, 1.0, PATH
        self.now = 0.0
        self.iconic = False
        self.resizes = []           # 每次真正改动窗口时的 (hwnd, 客户区)
        self.after_resize = None    # 调窗刚完成时的回调（换窗、最小化等）
        self.resize_works = True
        self.frame_size = None      # 固定为旧尺寸时模拟捕获未更新
        self.reuse_frame = None
        self.events = []            # 按顺序记录调窗、取帧和授权

    @property
    def border(self):
        """窗口边框与标题栏随系统缩放变大；客户区始终是物理像素。"""
        return round(16 * self.scale), round(39 * self.scale)

    def fits(self, size):
        return all(s >= n + b for s, n, b in zip(self.screen, size, self.border))

    def resize(self, size):
        if not self.fits(size):
            return None
        self.resizes.append((self.hwnd, tuple(size)))
        self.events.append(('resize', self.hwnd, tuple(size)))
        if self.resize_works:
            self.size = tuple(size)
        if self.after_resize:
            self.after_resize()
        return True if self.resize_works else None

    def frame(self):
        self.events.append(('frame',))
        if self.reuse_frame is not None:
            return self.reuse_frame
        w, h = self.frame_size or self.size
        return np.zeros((h, w, 3), np.uint8)


class HwndDouble:
    """HwndWindow 中启动流程用到的部分。"""

    def __init__(self, desktop, auto):
        self.desktop, self.auto = desktop, auto
        self.pos_valid = self.exists = True
        self._enforced_size = None
        self.tracked = self.cached = None   # OK 记录的句柄、客户区与实际不同时设置

    hwnd = property(lambda self: self.tracked or self.desktop.hwnd)
    width = property(lambda self: (self.cached or self.desktop.size)[0])
    height = property(lambda self: (self.cached or self.desktop.size)[1])

    def enforce_size(self, size):
        self._enforced_size = tuple(size)

    def try_resize_to(self, sizes, force=False):
        if not force and not self.auto():
            return False
        return next((self.desktop.resize(s) for s in sizes if self.desktop.fits(s)), None)


def module(name, **attrs):
    mod = ModuleType(name)
    mod.__dict__.update(attrs)
    return mod


def stub_modules(desktop, og, communicate, listener):
    class Capture:
        def __init__(self, window):
            self.hwnd_window, self.capture_hwnd = window, 0

        def connected(self):
            return True

        def get_frame(self, busy_wait=0):
            return desktop.frame()

    class Interaction:
        def __init__(self, *args, **kwargs):
            raise AssertionError('启动阶段不得创建输入')

    gui = module(
        'win32gui', IsWindow=lambda h: h == desktop.hwnd, IsWindowVisible=lambda h: h == desktop.hwnd,
        IsIconic=lambda h: desktop.iconic, GetWindowText=lambda h: 'SilverPalace',
        GetClientRect=lambda h: (0, 0, *desktop.size), GetClassName=lambda h: GAME_CLASS,
        GetForegroundWindow=lambda: 0)
    window_api = module(
        'ok.util.win32_window', WINDOWS_BUILD_NUMBER=22631,
        find_all_visible_windows=lambda: [(desktop.hwnd, 'SilverPalace', GAME_EXE, desktop.path)])
    return {
        'psutil': module('psutil', Error=type('PsError', (Exception,), {}), process_iter=lambda fields: [],
                         Process=lambda pid: SimpleNamespace(create_time=lambda: desktop.started,
                                                             exe=lambda: desktop.path)),
        'pywintypes': module('pywintypes', error=type('WinError', (Exception,), {})),
        'win32api': module('win32api', GetAsyncKeyState=lambda key: 0),
        'win32gui': gui,
        'win32process': module('win32process', GetWindowThreadProcessId=lambda h: (1, desktop.pid)),
        'win32security': module('win32security'),
        'pynput': module('pynput', keyboard=SimpleNamespace(Listener=listener)),
        'PySide6': module('PySide6'),
        'PySide6.QtCore': module('PySide6.QtCore', QStandardPaths=Mock(), QLockFile=Mock()),
        'ok': module('ok', og=og, DoNothingInteraction=type('DoNothing', (), {})),
        'ok.util': module('ok.util', win32_window=window_api),
        'ok.util.win32_window': window_api,
        'ok.core': module('ok.core'),
        'ok.core.events': module('ok.core.events', communicate=communicate),
        'ok.device': module('ok.device'),
        'ok.device.capture_methods': module('ok.device.capture_methods'),
        'ok.device.capture_methods.windows_graphics': module(
            'ok.device.capture_methods.windows_graphics', WindowsGraphicsCaptureMethod=Capture),
        'ok.device.interaction_methods': module('ok.device.interaction_methods'),
        'ok.device.interaction_methods.pynput': module(
            'ok.device.interaction_methods.pynput', PynputInteraction=Interaction),
    }


class StartHarness(unittest.TestCase):
    """一次开始点击。只替换平台边界，_start_game_device 与 Window.identify 都是真实代码。"""

    def build(self, size, *, resize=None, auto=False, screen=(2560, 1440), scale=1.0, timeout=60.0):
        self.desktop = desktop = Desktop(size, screen, scale)
        self.auto = auto
        self.window = HwndDouble(desktop, lambda: self.auto)
        self.communicate = Mock()
        self.listener = Mock()
        self.og = SimpleNamespace(
            ok=SimpleNamespace(args={'resize': resize}),
            global_config=SimpleNamespace(get_config=lambda name: {'Auto Resize Game Window': self.auto}))
        stubs = stub_modules(desktop, self.og, self.communicate, self.listener)
        saved = {name: src.__dict__.get(name) for name in ('windows', 'estate_live')}

        def restore():
            for name, value in saved.items():
                if value is None:
                    src.__dict__.pop(name, None)
                else:
                    setattr(src, name, value)
        self.addCleanup(restore)
        self.enterContext(patch.dict(sys.modules, stubs))
        for name in ('src.windows', 'src.estate_live'):
            sys.modules.pop(name, None)
        self.windows = importlib.import_module('src.windows')
        self.live = importlib.import_module('src.estate_live')
        capture = stubs['ok.device.capture_methods.windows_graphics'].WindowsGraphicsCaptureMethod(self.window)
        self.manager = SimpleNamespace(config={}, hwnd_window=self.window, capture_method=capture, do_refresh=Mock())
        self.og.device_manager = self.manager
        self.cancelled = False

        def native_request():
            """StartController.resize_to_requested_size 的替身。"""
            if not resize:
                return None
            self.window.enforce_size(resize)
            if desktop.size == tuple(resize):
                return True
            return bool(self.window.try_resize_to([resize], force=True))

        def cancel():
            self.cancelled = True

        self.ctrl = SimpleNamespace(
            start_timeout=timeout, window_stable_seconds=5, _cancelled=lambda: self.cancelled,
            cancel_start=Mock(side_effect=cancel), check_device_error=Mock(return_value=None),
            resize_to_requested_size=Mock(side_effect=native_request),
            exit_event=SimpleNamespace(is_set=lambda: False, wait=self.advance))
        self.enterContext(patch.object(self.windows.time, 'monotonic', lambda: desktop.now))
        self.f10 = self.enterContext(patch.object(self.windows, '_f10_pressed', return_value=False))
        approve = self.live.approve_start
        self.approved = []

        def record(target):
            self.approved.append(target)
            desktop.events.append(('approve', target.hwnd, target.size))
            approve(target)
        self.enterContext(patch.object(self.live, 'approve_start', record))
        return desktop

    def advance(self, seconds):
        self.desktop.now += max(seconds, .01)

    def start(self):
        return self.windows._start_game_device(self.ctrl)

    def error(self):
        """启动失败时界面收到的文字。"""
        return next((call.args[1] for call in reversed(self.communicate.starting_emulator.emit.call_args_list)
                     if call.args[0] and call.args[1]), '')

    def notices(self):
        return [call.args[0] for call in self.communicate.notification.emit.call_args_list]

    def assert_stopped(self, pattern):
        self.assertEqual(self.approved, [], '未确认尺寸时不得允许输入')
        self.ctrl.cancel_start.assert_called()
        self.assertRegex(self.error(), pattern)
        self.assertIsNone(self.window._enforced_size, '失败后不得让 OK 继续调整未核实的窗口')

    def assert_order(self, size):
        """先调窗，再取至少两张新帧，最后才允许输入。"""
        kinds = [event[0] for event in self.desktop.events]
        self.assertEqual(kinds[0], 'resize')
        self.assertEqual(kinds[-1], 'approve')
        self.assertGreaterEqual(kinds.count('frame'), 2)
        self.assertEqual((self.approved[0].hwnd, self.approved[0].size), (HWND, size))


@unittest.skipIf(np is None, '需要 NumPy 与 OpenCV')
class SmallWindowTest(StartHarness):
    """同一个 960×540 窗口的三种情况。"""

    def test_a_explicit_request_resizes_before_size_check(self):
        for auto in (False, True):
            with self.subTest(auto=auto):
                self.build(SMALL, resize=FULL_HD, auto=auto)
                self.assertTrue(self.start(), self.error())
                self.assertEqual(self.desktop.resizes, [(HWND, FULL_HD)])
                self.assert_order(FULL_HD)
                self.assertEqual(self.window._enforced_size, FULL_HD)  # 成功后保留 OK 的尺寸保持

    def test_a_auto_resize_picks_first_size_that_fits(self):
        for screen, scale, expected in (((2560, 1440), 1, FULL_HD), ((1920, 1080), 1, (1600, 900)),
                                        ((1920, 1080), 1.5, (1600, 900)), ((1536, 864), 1, (1366, 768)),
                                        ((1366, 768), 1, (1280, 720)), ((3840, 2160), 2, FULL_HD)):
            with self.subTest(screen=screen, scale=scale):
                self.build(SMALL, auto=True, screen=screen, scale=scale)
                self.assertTrue(self.start(), self.error())
                self.assertEqual(self.desktop.resizes, [(HWND, expected)])
                self.assert_order(expected)

    def test_b_no_request_keeps_size_and_explains(self):
        self.build(SMALL)
        self.assertFalse(self.start())
        self.assertEqual((self.desktop.size, self.desktop.resizes), (SMALL, []))
        self.assert_stopped('960×540 过小.*未改动')
        shown = [text for text in self.notices() if '960×540' in text]
        self.assertEqual(len(shown), 1, '说明只提示一次')
        self.assertIn('自动调整游戏分辨率', shown[0])
        self.assertNotIn(('frame',), self.desktop.events)

    def test_b_player_fixing_the_size_continues_the_same_start(self):
        desktop = self.build(SMALL)
        wait = self.ctrl.exit_event.wait

        def advance(seconds):
            wait(seconds)
            if desktop.now >= 3:
                desktop.size = (1366, 768)
        self.ctrl.exit_event.wait = advance
        self.assertTrue(self.start(), self.error())
        self.assertEqual(desktop.resizes, [])
        self.assertEqual(self.approved[0].size, (1366, 768))

    def test_c_window_swapped_during_resize_stops(self):
        for auto, resize in ((False, FULL_HD), (True, None)):
            for change in ({'hwnd': OTHER}, {'pid': 8}, {'started': 2.0}, {'path': 'D:/Other/' + GAME_EXE}):
                with self.subTest(change=change, resize=resize):
                    desktop = self.build(SMALL, resize=resize, auto=auto)
                    desktop.after_resize = lambda: desktop.__dict__.update(change)
                    self.assertFalse(self.start())
                    self.assert_stopped('客户端已变化')
                    self.assertEqual(len(desktop.resizes), 1)

    def test_c_window_swapped_while_waiting_for_frames_stops(self):
        desktop = self.build(SMALL, resize=FULL_HD)
        frame = desktop.frame

        def swap():
            result = frame()
            desktop.hwnd = OTHER
            return result
        desktop.frame = swap
        self.assertFalse(self.start())
        self.assert_stopped('客户端已变化')
        self.assertEqual(desktop.resizes, [(HWND, FULL_HD)])

    def test_c_capture_keeps_old_size_stops(self):
        # 起始为受支持的 1280×720 时，原流程会带着旧尺寸的截图开始任务。
        for size, resize in ((SMALL, FULL_HD), (SMALL, None), ((1280, 720), FULL_HD)):
            with self.subTest(size=size, resize=resize):
                self.build(size, resize=resize, auto=resize is None).frame_size = size
                self.assertFalse(self.start())
                self.assert_stopped(rf'调窗后.*截图尺寸 \({size[0]}, {size[1]}\).*\(1920, 1080\)')
                self.ctrl.check_device_error.assert_not_called()
                self.assertLess(self.desktop.now, 30)

    def test_c_same_frame_object_is_not_a_fresh_frame(self):
        self.build(SMALL, resize=FULL_HD).reuse_frame = np.zeros((1080, 1920, 3), np.uint8)
        self.assertFalse(self.start())
        self.assert_stopped('调窗后.*重复画面')

    def test_c_missing_or_failing_capture_stops(self):
        for frame in (Mock(return_value=None), Mock(side_effect=Exception('capture lost'))):
            with self.subTest(frame=frame):
                self.build(SMALL, resize=FULL_HD).frame = frame
                self.assertFalse(self.start())
                self.assert_stopped('调窗后.*未取得画面')

    def test_game_refusing_the_resize_stops(self):
        for size, resize in ((SMALL, FULL_HD), (SMALL, None), ((1280, 720), FULL_HD)):
            with self.subTest(size=size, resize=resize):
                self.build(size, resize=resize, auto=resize is None).resize_works = False
                self.assertFalse(self.start())
                self.assert_stopped(f'调窗失败.*{size[0]}×{size[1]}')
                self.assertEqual(len(self.desktop.resizes), 1, '每次开始只尝试一次')

    def test_screen_too_small_stops_without_input(self):
        self.build(SMALL, resize=FULL_HD, screen=(1920, 1080))
        self.assertFalse(self.start())
        self.assert_stopped('调窗失败')
        self.assertEqual(self.desktop.size, SMALL)

    def test_size_reverting_after_resize_stops(self):
        # 退回受支持的尺寸也不算成功：用户指定的是另一尺寸。
        for size in (SMALL, (1280, 720)):
            with self.subTest(size=size):
                desktop = self.build(size, resize=FULL_HD)
                frame = desktop.frame

                def revert():
                    result = frame()
                    desktop.size = size
                    return result
                desktop.frame = revert
                self.assertFalse(self.start())
                self.assert_stopped(f'调窗后.*{size[0]}×{size[1]}')

    def test_alternating_frame_sizes_are_not_stable(self):
        desktop = self.build(SMALL, resize=FULL_HD)
        frame = desktop.frame

        def flicker():
            desktop.frame_size = SMALL if desktop.frame_size is None else None
            return frame()
        desktop.frame = flicker
        self.assertFalse(self.start())
        self.assert_stopped('调窗后')


@unittest.skipIf(np is None, '需要 NumPy 与 OpenCV')
class ResizeGuardTest(StartHarness):
    def test_never_resizes_a_window_that_is_not_the_confirmed_game(self):
        for change in ('hwnd_window', 'minimized', 'path', 'swapped'):
            with self.subTest(change=change):
                desktop = self.build(SMALL, resize=FULL_HD, auto=True, timeout=5.0)
                if change == 'hwnd_window':  # OK 仍跟着另一个窗口
                    self.window.tracked = OTHER
                elif change == 'minimized':
                    desktop.iconic = True
                elif change == 'path':       # 列举到的路径与进程路径不同
                    self.windows.win32_window.find_all_visible_windows = lambda: [
                        (HWND, 'SilverPalace', GAME_EXE, 'D:/Other/' + GAME_EXE)]
                else:
                    wait = self.ctrl.exit_event.wait
                    self.ctrl.exit_event.wait = lambda s: (wait(s), setattr(desktop, 'pid', 8))
                self.assertFalse(self.start())
                self.assertEqual(desktop.resizes, [])
                self.ctrl.resize_to_requested_size.assert_not_called()
                self.assertEqual(self.approved, [])

    def test_client_replaced_just_before_the_resize_is_not_touched(self):
        desktop = self.build(SMALL, resize=FULL_HD)

        def connected():  # 核实之后、调窗之前换了进程
            desktop.pid = 8
            return True
        self.manager.capture_method.connected = connected
        self.assertFalse(self.start())
        self.assertEqual(desktop.resizes, [])
        self.assert_stopped('客户端已变化')

    def test_non_16_9_client_replaced_during_resize_stops(self):
        desktop = self.build((1024, 768), resize=FULL_HD)
        desktop.after_resize = lambda: setattr(desktop, 'pid', 8)
        self.assertFalse(self.start())
        self.assert_stopped('客户端已变化')

    def test_unreadable_auto_option_counts_as_off(self):
        self.build(SMALL, auto=True, timeout=5.0)
        del self.og.global_config
        self.assertFalse(self.start())
        self.assertEqual(self.desktop.resizes, [])
        self.assert_stopped('过小')

    def test_briefly_small_window_is_not_resized(self):
        desktop = self.build(SMALL, auto=True)
        wait = self.ctrl.exit_event.wait

        def advance(seconds):  # 只停留了 0.5 秒，未满稳定时间
            wait(seconds)
            if desktop.now >= .5:
                desktop.size = FULL_HD
        self.ctrl.exit_event.wait = advance
        self.assertTrue(self.start(), self.error())
        self.assertEqual(desktop.resizes, [])

    def test_unsettled_window_is_not_resized(self):
        desktop = self.build(SMALL, resize=FULL_HD, timeout=5.0)
        wait = self.ctrl.exit_event.wait

        def advance(seconds):
            wait(seconds)
            desktop.size = SMALL if desktop.size != SMALL else (976, 549)
        self.ctrl.exit_event.wait = advance
        self.assertFalse(self.start())
        self.assertEqual(desktop.resizes, [])

    def test_stale_framework_size_is_not_resized(self):
        # OK 缓存的客户区还是旧值时，原生接口会误判「已是目标尺寸」。
        self.build(SMALL, resize=FULL_HD, timeout=5.0)
        self.window.cached = FULL_HD
        self.assertFalse(self.start())
        self.ctrl.resize_to_requested_size.assert_not_called()
        self.assertEqual(self.approved, [])

    def test_unsupported_request_is_refused_before_touching_the_window(self):
        for size in ((1920, 1200), (2560, 1080), SMALL, (5120, 2880)):
            for current in (SMALL, FULL_HD):
                with self.subTest(size=size, current=current):
                    self.build(current, resize=size, screen=(7680, 4320))
                    self.assertFalse(self.start())
                    self.assertEqual(self.desktop.resizes, [])
                    self.assert_stopped(f'{size[0]}×{size[1]}')

    def test_f10_during_resize_or_frame_wait_cancels(self):
        for moment in ('resize', 'frame'):
            with self.subTest(moment=moment):
                desktop = self.build(SMALL, resize=FULL_HD)
                press = lambda: setattr(self.f10, 'return_value', True)
                if moment == 'resize':
                    desktop.after_resize = press
                else:
                    frame = desktop.frame
                    desktop.frame = lambda: (frame(), press())[0]
                self.assertFalse(self.start())
                self.assertEqual(self.approved, [])
                self.ctrl.cancel_start.assert_called_once_with()
                self.ctrl.check_device_error.assert_not_called()
                self.assertIsNone(self.window._enforced_size)

    def test_short_f10_tap_during_resize_is_latched(self):
        desktop = self.build(SMALL, resize=FULL_HD)

        def tap():
            event = self.listener.call_args.kwargs['win32_event_filter']
            event(0x100, SimpleNamespace(vkCode=0x79))
            event(0x101, SimpleNamespace(vkCode=0x79))
        desktop.after_resize = tap
        self.assertFalse(self.start())
        self.assertEqual(self.approved, [])

    def test_total_timeout_covers_the_resize(self):
        desktop = self.build(SMALL, resize=FULL_HD, timeout=8.0)
        desktop.after_resize = lambda: self.advance(8)
        self.assertFalse(self.start())
        self.assert_stopped('超时')

    def test_minimized_after_resize_stops(self):
        desktop = self.build(SMALL, resize=FULL_HD)
        desktop.after_resize = lambda: setattr(desktop, 'iconic', True)
        self.assertFalse(self.start())
        self.assert_stopped('无法确认游戏窗口')

    def test_other_aspects_only_change_on_request(self):
        # 非 16:9 窗口同样先核实身份；没有请求就不改，调好后仍只允许已验证的 16:9。
        for size in ((1920, 1200), (2560, 1080), (1024, 768), (1610, 900)):
            with self.subTest(size=size):
                self.build(size, screen=(3840, 2160), timeout=10.0)
                self.assertFalse(self.start())
                self.assertEqual(self.desktop.resizes, [])
                self.assert_stopped('不是 16:9')
                self.build(size, auto=True, screen=(3840, 2160))
                self.assertTrue(self.start(), self.error())
                self.assert_order(FULL_HD)

    def test_replaced_non_16_9_startup_window_is_still_followed(self):
        # 启动初期的非 16:9 窗口不绑定，正式窗口换了句柄也能继续，与原来相同。
        desktop = self.build((800, 800), timeout=20.0)
        wait = self.ctrl.exit_event.wait

        def advance(seconds):
            wait(seconds)
            if desktop.now >= 2:
                desktop.hwnd, desktop.pid, desktop.size = OTHER, 8, FULL_HD
        self.ctrl.exit_event.wait = advance
        self.assertTrue(self.start(), self.error())
        self.assertEqual(self.approved[0].hwnd, OTHER)


@unittest.skipIf(np is None, '需要 NumPy 与 OpenCV')
class SupportedWindowTest(StartHarness):
    SIZES = ((1280, 720), (1366, 768), (1920, 1080), (2560, 1440), (3840, 2160))

    def test_supported_windows_start_unchanged(self):
        for size in self.SIZES:
            for scale in (1, 1.25, 1.5, 2):
                for auto in (False, True):
                    with self.subTest(size=size, scale=scale, auto=auto):
                        self.build(size, auto=auto, screen=(3840, 2160), scale=scale)
                        self.assertTrue(self.start(), self.error())
                        # 没有调窗也没有额外取帧，与原流程相同。
                        self.assertEqual(self.desktop.events, [('approve', HWND, size)])
                        self.assertEqual(self.notices(), [])

    def test_requested_sizes_resize_client_at_each_dpi_scale(self):
        for size in self.SIZES:
            for scale in (1, 1.25, 1.5, 2):
                with self.subTest(size=size, scale=scale):
                    self.build(SMALL, resize=size, screen=(5120, 2880), scale=scale)
                    self.assertTrue(self.start(), self.error())
                    self.assertEqual(self.desktop.size, size)
                    self.assert_order(size)

    def test_request_equal_to_current_size_does_not_move_the_window(self):
        self.build(FULL_HD, resize=FULL_HD)
        self.assertTrue(self.start(), self.error())
        self.assertEqual(self.desktop.resizes, [])
        self.assertEqual(self.window._enforced_size, FULL_HD)

    def test_old_frames_after_a_no_op_request_still_stop(self):
        self.build(FULL_HD, resize=FULL_HD).frame_size = SMALL
        self.assertFalse(self.start())
        self.assert_stopped('截图尺寸')


if __name__ == '__main__':
    unittest.main()
