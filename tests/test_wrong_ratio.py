"""分辨率不对（典型是 1920×1200）时自动改成 16:9：选尺寸、开始流程、实时辅助等待时。不连接游戏。

开始流程和实时辅助都用 test_startup_resize 的窗口替身驱动真实的 src.windows；提醒画在哪里、什么时候显示见 test_log_overlay。
"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.connection_check import _client_item
from src.daily_flow.failure import KNOWN
from src.startup_resize import AGAIN, SWITCH, WHERE, Room
from tests.test_startup_resize import FULL_HD, HWND, OTHER, PATH, StartHarness, np

WUXGA, QHD = (1920, 1200), (2560, 1440)
# 屏幕、无边框（游戏里的「全屏」）和有标题栏时应改成的尺寸；None 表示放不下。任务栏 48 像素，标题栏 31 像素
CASES = ((WUXGA, FULL_HD, FULL_HD), ((2560, 1600), QHD, QHD), ((2880, 1800), QHD, QHD), ((3440, 1440), QHD, FULL_HD),
         ((3840, 2400), (3840, 2160), (3840, 2160)), ((1280, 800), (1280, 720), (1280, 720)), ((1024, 768), None, None))
WRONG = '分辨率不对：现在是 1920×1200，只认 16:9'
WINDOW = '「显示模式」选「窗口」，「分辨率」选 1920×1080'
STEPS = WRONG, WHERE, f'{WINDOW}，改好会自动继续'
OFFER = f'想让助手帮你改，打开「高级」里的「{SWITCH}」'  # 只在开关关着时出现


def room(screen, titled=False, scale=1., origin=(0, 0)):
    (x, y), (w, h) = origin, screen
    edges = tuple(round(n*scale) for n in (8, 31, 8, 8)) if titled else (0, 0, 0, 0)
    return Room(edges, (x, y, x+w, y+h), (x, y, x+w, y+h-round(48*scale)))


class RoomTest(unittest.TestCase):
    def test_largest_standard_size_that_fits(self):
        for screen, borderless, titled in CASES:
            for bar, expected in ((False, borderless), (True, titled)):
                with self.subTest(screen=screen, titled=bar):
                    fit = room(screen, bar).fit()
                    self.assertEqual(fit and fit[0], expected)

    def test_display_scaling_makes_borders_and_taskbar_bigger(self):
        for screen, scale, expected in ((WUXGA, 1.25, FULL_HD), (WUXGA, 1.5, FULL_HD), ((2880, 1800), 2, QHD),
                                        ((3840, 2400), 2.5, (3840, 2160)), ((1280, 800), 1.25, None)):
            with self.subTest(screen=screen, scale=scale):
                fit = room(screen, True, scale).fit()
                self.assertEqual(fit and fit[0], expected)

    def test_client_area_stays_visible_on_the_same_screen(self):
        for screen, *_ in CASES[:-1]:
            for origin in ((0, 0), (-1920, 120)):
                for titled in (False, True):
                    with self.subTest(screen=screen, origin=origin, titled=titled):
                        place = room(screen, titled, origin=origin)
                        (w, h), (x, y, outer_w, outer_h) = place.fit()
                        left, top, right, bottom = place.edges
                        self.assertEqual((outer_w-left-right, outer_h-top-bottom), (w, h))
                        area = place.work if titled else place.monitor
                        self.assertTrue(area[0] <= x+left and x+left+w <= area[2])
                        self.assertTrue(area[1] <= y and y+top+h <= area[3])

    def test_steps_name_a_choice_that_really_works(self):
        for screen, titled, choice in ((WUXGA, False, WINDOW), ((3440, 1440), True, WINDOW),
                                       ((1280, 800), False, '「显示模式」选「窗口」，「分辨率」选 1280×720'),
                                       (FULL_HD, True, '「显示模式」选「全屏」'), ((1366, 768), True, '「显示模式」选「全屏」')):
            with self.subTest(screen=screen, titled=titled):
                self.assertEqual(room(screen, titled).advice(), (WHERE, choice))
        self.assertIn('屏幕太小', room((1024, 768)).advice()[0])

    def test_other_texts_are_true_with_the_switch_on_or_off(self):
        """诊断页和停止说明不看开关：先写自己怎么改，再写开关开着时助手也会改。"""
        texts = [_client_item(SimpleNamespace(minimized=False, client=WUXGA), True).suggestion,
                 *(action for *_, action in KNOWN if '帮你改' in action)]
        self.assertEqual(len(texts), 3)
        for text in texts:
            self.assertRegex(text, f'^在游戏.*改[为成] 16:9.*「高级」里开着「{SWITCH}」时，.*助手也会帮你改')


@unittest.skipIf(np is None, '需要 NumPy 与 OpenCV')
class WrongRatioStartTest(StartHarness):
    def test_start_corrects_the_size_and_says_so(self):
        for screen, borderless, titled in CASES[:-1]:
            for bar, goal in ((False, borderless), (True, titled)):
                with self.subTest(screen=screen, titled=bar):
                    desktop = self.build(screen, screen=screen, titled=bar)
                    self.assertTrue(self.start(), self.error())
                    self.assertEqual(desktop.resizes, [(HWND, goal)])
                    self.assertEqual(desktop.placed, [room(screen, bar).fit()[1]])
                    self.assert_order(goal)
                    wrong = f'分辨率不对：现在是 {screen[0]}×{screen[1]}，只认 16:9'
                    self.assertEqual(self.told(), [(wrong,), (wrong, f'正在帮你改成 {goal[0]}×{goal[1]}…'),
                                                   (f'已改成 {goal[0]}×{goal[1]}，继续',)])
                    self.assertLess(self.alerts[0][0], 1, '点开始后马上说明，不等窗口稳定')
                    self.assertEqual((self.notices(), self.error()), ([], ''), '不再弹主界面通知')
                    self.assertIsNone(self.window._enforced_size)

    def test_screen_that_is_too_small_is_never_touched(self):
        for titled, on in ((False, True), (True, True), (True, False)):  # 打开开关也没用，不提它
            with self.subTest(titled=titled, on=on):
                desktop = self.build((1024, 768), screen=(1024, 768), titled=titled)
                self.advanced[SWITCH] = on
                self.assertFalse(self.start())
                self.assertEqual(desktop.resizes, [])
                self.assert_stopped('^分辨率不对：现在是 1024×768，只认 16:9。屏幕太小，放不下最低的 1280×720，'
                                    f'请先调高 Windows 的显示分辨率，{AGAIN}。$')

    def test_maximised_window_is_restored_first(self):
        desktop = self.build((1920, 1001), screen=FULL_HD)
        desktop.maximized = True
        self.assertTrue(self.start(), self.error())
        self.assertEqual((desktop.resizes, desktop.maximized), ([(HWND, (1600, 900))], False))

    def test_window_sticking_out_of_the_screen_is_brought_back(self):
        # 带标题栏的 1920×1200 客户区比屏幕还高，OK 认为窗口在屏幕外，取不到可用画面。
        desktop = self.build(WUXGA, screen=WUXGA)
        self.window.pos_valid = self.window.exists = False
        desktop.after_resize = lambda: self.window.__dict__.update(pos_valid=True, exists=True)
        self.assertTrue(self.start(), self.error())
        self.assertEqual(desktop.resizes, [(HWND, FULL_HD)])
        self.assert_order(FULL_HD)

    def test_waits_until_the_framework_follows_the_same_window(self):
        desktop = self.build(WUXGA, screen=WUXGA, titled=False)
        self.window.tracked = OTHER
        self.manager.do_refresh.side_effect = lambda *_: setattr(self.window, 'tracked', None)
        self.assertTrue(self.start(), self.error())
        self.manager.do_refresh.assert_called()
        self.assertEqual(desktop.resizes, [(HWND, FULL_HD)])

    def test_switched_off_only_explains(self):
        self.assertIn(f"'{SWITCH}': True", Path('main.py').read_text(encoding='utf-8'), '「高级」里要有这个开关，默认开')
        for titled in (False, True):
            with self.subTest(titled=titled):
                desktop = self.build(WUXGA, screen=WUXGA, titled=titled)
                self.advanced[SWITCH] = False
                self.assertFalse(self.start())
                self.assertEqual((desktop.resizes, desktop.placed, self.approved), ([], [], []))
                self.assertEqual(self.told(), [(WRONG,), (*STEPS, OFFER), (*STEPS[:2], f'{WINDOW}，{AGAIN}', OFFER)])
                self.assertEqual(self.error(), f'{WRONG}。{WHERE}，{WINDOW}，{AGAIN}，{OFFER}。')
        desktop = self.build(WUXGA, screen=QHD, resize=FULL_HD)
        self.advanced[SWITCH] = False
        self.assertTrue(self.start(), self.error())
        self.assertEqual(desktop.size, FULL_HD, '--resize 是明确的要求，不受开关影响')

    def test_cancelling_stops_at_once(self):
        desktop = self.build(WUXGA, screen=WUXGA, titled=False)
        desktop.resize_works = False
        desktop.after_resize = lambda: setattr(self.f10, 'return_value', True)
        self.assertFalse(self.start())
        self.assertEqual((self.approved, len(desktop.resizes), self.error()), ([], 1, ''))
        self.assertLess(desktop.now, 7)

    def test_refusal_leaves_the_steps_and_no_error_window(self):
        def refuse(*_):
            raise self.windows.pywintypes.error(5, 'SetWindowPos', 'Access is denied.')
        for denied in (False, True):
            for seen in (False, True):
                with self.subTest(denied=denied, seen=seen):
                    desktop = self.build(WUXGA, screen=WUXGA, titled=False)
                    desktop.resize_works, self.alert_seen = False, seen
                    if denied:
                        self.windows.win32gui.SetWindowPos = Mock(side_effect=refuse)
                    self.assertFalse(self.start())
                    self.assertEqual((desktop.size, self.approved, self.notices()), (WUXGA, [], []))
                    self.assertEqual(self.told()[-2:], [STEPS, (*STEPS[:2], f'{WINDOW}，{AGAIN}')])
                    self.ctrl.cancel_start.assert_called_once_with()
                    # 提醒正在画面上时不再弹错误；游戏被别的窗口盖住时，主界面用同一句话说明。
                    self.assertEqual(self.error(), '' if seen else
                                     f'{WRONG}。{WHERE}，{WINDOW}，{AGAIN}。')
                    self.assertTrue(self.communicate.starting_emulator.emit.call_args.args[0])

    def test_size_changed_back_is_corrected_once_more_only(self):
        desktop = self.build(WUXGA, screen=WUXGA, titled=False)
        desktop.after_resize = lambda: self.at(desktop.now + .3, lambda: setattr(desktop, 'size', WUXGA))
        self.assertFalse(self.start())
        self.assertEqual(desktop.resizes, [(HWND, FULL_HD)] * 2)
        self.assertEqual(self.told()[-2], STEPS)

    def test_following_the_steps_continues_the_same_start(self):
        # 1366×768 的屏幕放不下带标题栏的 1280×720：不动窗口，请玩家选全屏。
        desktop = self.build((1100, 700), screen=(1366, 768))
        self.at(12, lambda: desktop.__dict__.update(size=(1366, 768), titled=False))
        self.assertTrue(self.start(), self.error())
        self.assertEqual(desktop.resizes, [])
        self.assertIn('「显示模式」选「全屏」，改好会自动继续', self.told()[-2])
        self.assertEqual(self.told()[-1], ('已改成 1366×768，继续',))


    def test_command_line_start_only_explains(self):
        desktop = self.build(WUXGA, screen=WUXGA)
        with self.assertRaisesRegex(RuntimeError, f'^{WRONG}。请在游戏里改成 16:9.*「高级」里开着「{SWITCH}」时'):
            self.windows.connect_game()
        self.assertEqual((desktop.placed, self.alerts), ([], []))
        desktop.size = FULL_HD
        self.assertEqual(self.windows.connect_game()['windows']['capture_method'], ['WGC'])


@unittest.skipIf(np is None, '需要 NumPy 与 OpenCV')
class LiveSizeTest(StartHarness):
    """实时辅助等待时，看到尺寸不对的画面就调用 fix_live_size。"""

    def ready(self, size=FULL_HD, **options):
        """先正常开始一次，再清掉开始阶段的记录。"""
        desktop = self.build(size, screen=WUXGA, titled=False, **options)
        self.assertTrue(self.start(), self.error())
        self.alerts.clear()
        return desktop

    def look(self, seconds):
        until = self.desktop.now + seconds
        while self.desktop.now < until:
            self.windows.fix_live_size()
            self.desktop.now += .3

    def test_wrong_size_is_corrected_once_it_is_stable(self):
        desktop = self.ready()
        desktop.size = WUXGA
        self.look(4)
        self.assertEqual((self.told(), desktop.resizes), ([(WRONG,)], []))
        self.look(3)
        self.assertEqual(desktop.resizes, [(HWND, FULL_HD)])
        self.assertEqual(self.told()[1:], [(WRONG, '正在帮你改成 1920×1080…'), ('已改成 1920×1080，继续',)])

    def test_never_fights_with_the_player(self):
        for started_wrong in (False, True):
            with self.subTest(started_wrong=started_wrong):
                desktop = self.ready(WUXGA if started_wrong else FULL_HD)
                for _ in range(5):
                    desktop.size = WUXGA
                    self.look(8)
                self.assertEqual(desktop.resizes, [(HWND, FULL_HD)] * 2, '连同开始时那次最多两次')
                self.assertEqual(self.told()[-1], STEPS)
                self.assertGreater(self.alerts[-1][0], desktop.now - 1, '尺寸不对时一直提醒')

    def test_switch_works_while_waiting(self):
        desktop = self.ready()
        self.advanced[SWITCH] = False
        desktop.size = WUXGA
        self.look(10)
        self.assertEqual((desktop.resizes, self.told()[-1]), ([], (*STEPS, OFFER)))
        self.advanced[SWITCH] = True
        self.look(2)
        self.assertEqual(desktop.resizes, [(HWND, FULL_HD)])

    def test_refusal_is_not_repeated(self):
        desktop = self.ready()
        desktop.size, desktop.resize_works = WUXGA, False
        self.look(30)
        self.assertEqual(len(desktop.resizes), 1)
        self.assertEqual(self.told()[-1], STEPS)

    def test_attempt_counts_even_if_the_window_disappears_meanwhile(self):
        desktop = self.ready()
        desktop.after_resize = lambda: setattr(desktop, 'iconic', True)
        for _ in range(5):
            desktop.size, desktop.iconic = WUXGA, False
            self.look(8)
        self.assertEqual(len(desktop.resizes), 2)

    def test_dragging_the_window_is_not_interrupted(self):
        desktop = self.ready()
        for width in range(1500, 1520):
            desktop.size = (width, 1000)
            self.look(1)
        self.assertEqual(desktop.resizes, [])

    def test_restarted_game_is_left_alone_until_startup_is_over_then_counts_again(self):
        desktop = self.ready(WUXGA)
        desktop.size = WUXGA
        self.look(8)
        self.assertEqual(len(desktop.resizes), 2)
        self.alerts.clear()
        born = desktop.now
        desktop.pid, desktop.started, desktop.size = 8, born, WUXGA
        self.enterContext(patch.object(self.windows.time, 'time', lambda: desktop.now))
        self.look(28)
        self.assertEqual((len(desktop.resizes), self.alerts), (2, []))
        self.look(5)
        self.assertEqual(len(desktop.resizes), 3)

    def test_supported_sizes_and_other_clients_are_left_alone(self):
        for change in ({'size': (1366, 768)}, {'size': (1600, 900)}, {'size': WUXGA, 'path': PATH.replace('Game', 'Other')},
                       {'size': WUXGA, 'iconic': True}):
            with self.subTest(change=change):
                desktop = self.ready()
                desktop.__dict__.update(change)
                self.look(10)
                self.assertEqual((desktop.resizes, self.alerts), ([], []))

    def test_start_in_progress_and_requested_size_have_their_own_rules(self):
        desktop = self.ready()
        desktop.size, self.ctrl.starting = WUXGA, True
        self.look(10)
        self.assertEqual((desktop.resizes, self.alerts), ([], []))
        desktop = self.ready(resize=FULL_HD)
        desktop.size = WUXGA
        self.look(10)
        self.assertEqual((desktop.placed, self.alerts), ([], []))

    def test_nothing_happens_before_the_first_start(self):
        desktop = self.build(WUXGA, screen=WUXGA)
        self.look(10)
        self.assertEqual((desktop.resizes, self.alerts), ([], []))


if __name__ == '__main__':
    unittest.main()
