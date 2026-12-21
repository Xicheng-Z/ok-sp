"""t72: anchored compiled title pattern matches real unmodified OK find_hwnd with trailing spaces.

Only in-memory fake Win32/process data is used; no enumeration of the real desktop.
"""
import json
import re
import sys
import types
import unittest
from unittest.mock import patch

from src import config as app_config
from src.config import GAME_CLASS, GAME_EXE, GAME_TITLE, GAME_TITLE_PATTERN, GAME_TITLE_RE


class FakeWin32:
    """In-memory window table implementing only what real win32_window.find_hwnd calls."""
    def __init__(self):
        self.rows = {}
        self.next_hwnd = 100
        self.text_reads = 0

    def add(self, title, *, exe=GAME_EXE, cls=GAME_CLASS, width=1920, height=1080, hwnd=None):
        if hwnd is None:
            hwnd = self.next_hwnd
            self.next_hwnd += 1
        self.rows[hwnd] = dict(title=title, exe=exe, cls=cls, width=width, height=height, pid=hwnd + 1000)
        return hwnd

    def gui(self):
        stub = types.SimpleNamespace()
        stub.IsWindow = lambda hwnd: int(hwnd) in self.rows
        stub.IsWindowEnabled = lambda hwnd: int(hwnd) in self.rows
        stub.IsWindowVisible = lambda hwnd: int(hwnd) in self.rows
        stub.GetClassName = lambda hwnd: self.rows[int(hwnd)]['cls']
        stub.GetWindowText = self._title
        def enum(callback, extra):
            for h in list(self.rows):
                callback(h, extra)
            return True
        stub.EnumWindows = enum
        return stub

    def _title(self, hwnd):
        self.text_reads += 1
        return self.rows[int(hwnd)]['title']

    def executable(self, hwnd):
        r = self.rows[int(hwnd)]
        path = 'C:/Mock/' + r['exe']
        return r['exe'], path, ''

    def bounds(self, hwnd):
        r = self.rows[int(hwnd)]
        return 0, 0, 0, 0, r['width'], r['height'], 1.0

    def find(self, title, *, exe_names=None, class_name=GAME_CLASS, frame_width=0, frame_height=0, **kw):
        from ok.util import win32_window
        with patch.object(win32_window, 'win32gui', self.gui()), \
             patch.object(win32_window, 'get_exe_by_hwnd', self.executable), \
             patch.object(win32_window, 'get_window_bounds', self.bounds), \
             patch.object(win32_window, 'get_player_id_from_cmdline', lambda cmd: 0):
            return win32_window.find_hwnd(title, exe_names if exe_names is not None else [GAME_EXE],
                                          frame_width, frame_height, class_name=class_name, **kw)


class WindowTitleMatchingTests(unittest.TestCase):
    def test_pattern_is_compiled_anchored_and_accepts_no_or_trailing_whitespace_only(self):
        self.assertIsInstance(GAME_TITLE_PATTERN, re.Pattern)
        self.assertNotIsInstance(GAME_TITLE_PATTERN, str)
        self.assertEqual(GAME_TITLE, 'SilverPalace')
        for ok in ('SilverPalace', 'SilverPalace ', 'SilverPalace  ', 'SilverPalace\t', 'SilverPalace \t '):
            with self.subTest(ok=ok):
                self.assertIsNotNone(GAME_TITLE_PATTERN.search(ok))
        for bad in (' SilverPalace', '  SilverPalace  ', 'SilverPalace Helper', 'SilverPalace2',
                    'SilverPalaceX', 'xSilverPalace', 'Silver Palace', 'silverpalace',
                    'SilverPalace X', 'SilverPalace\nHelper', 'SilverPalace_', 'SilverPalaces'):
            with self.subTest(bad=bad):
                self.assertIsNone(GAME_TITLE_PATTERN.search(bad))


@unittest.skipUnless(sys.platform == 'win32', 'Requires Windows and ok-script')
class WindowsFrameworkMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from src import windows
        except ModuleNotFoundError as exc:
            if exc.name not in {'ok', 'win32gui', 'win32process', 'pywintypes', 'psutil', 'PySide6'}:
                raise
            raise unittest.SkipTest(str(exc)) from exc
        cls.windows = windows

    def setUp(self):
        self.fake = FakeWin32()

    def test_unified_host_only_and_child_session_share_same_compiled_pattern_and_keep_exe_class(self):
        for label, cfg in (('unified', self.windows.connect_unified()), ('host_only', self.windows.connect_host_only()),
                           ('child_route', self.windows.connect_child_session())):
            with self.subTest(route=label):
                self.assertIs(cfg['windows']['title'], GAME_TITLE_RE)
                self.assertEqual(cfg['windows']['exe'], [GAME_EXE])
                self.assertEqual(cfg['windows']['hwnd_class'], GAME_CLASS)
                self.assertEqual(cfg['windows']['capture_method'], ['WGC'])
                self.assertIs(cfg['windows']['start_exe'], label == 'child_route')
                if label == 'host_only':
                    self.assertNotIn('child_session', cfg)
                else:
                    self.assertEqual(cfg['child_session'], {'resolution': (1920, 1080)})
        # Direct build_config/raw env diagnostics remain strings for explicit callers.
        self.assertEqual(app_config.build_config(GAME_EXE, GAME_CLASS, '测试 1')['windows']['title'], '测试 1')
        self.assertNotIn('title', app_config.build_config(GAME_EXE, GAME_CLASS)['windows'])

    def test_real_framework_find_hwnd_accepts_no_space_single_and_two_trailing_spaces(self):
        from ok.util import win32_window
        for i, title in enumerate((GAME_TITLE, GAME_TITLE + ' ', GAME_TITLE + '  ')):
            with self.subTest(title=repr(title)):
                self.fake.rows.clear()
                hwnd = self.fake.add(title)
                name, found, path, x, y, w, h, hwnds = self.fake.find(GAME_TITLE_PATTERN)
                self.assertEqual(found, hwnd)
                self.assertEqual(name, title)
                self.assertEqual((w, h), (1920, 1080))
                self.assertEqual([r[0] for r in hwnds], [hwnd])
                # The framework source still dispatches non-str compiled patterns through re.search.
                self.assertFalse(isinstance(GAME_TITLE_PATTERN, str))
        # A literal str tight comparison still reproduces the old failure for trailing spaces.
        self.fake.rows.clear()
        self.fake.add(GAME_TITLE + '  ')
        self.assertEqual(self.fake.find('SilverPalace')[1], 0)

    def test_real_framework_rejects_similar_titles_wrong_process_and_wrong_class(self):
        cases = [
            dict(title='SilverPalace Helper'),
            dict(title='SilverPalace2'),
            dict(title='xSilverPalace'),
            dict(title=' SilverPalace'),
            dict(title='Silver Palace  '),
            dict(title='silverpalace  '),
            dict(title='SilverPalace  ', exe='OtherGame.exe'),
            dict(title='SilverPalace  ', cls='OtherWindow'),
            dict(title='SilverPalace  ', width=10),
            dict(title='SilverPalace  ', height=10),
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                self.fake.rows.clear()
                self.fake.add(**kwargs)
                self.assertEqual(self.fake.find(GAME_TITLE_PATTERN)[1], 0)
        # Among several decoys plus real trailing-space client, exactly the real one wins.
        self.fake.rows.clear()
        self.fake.add('SilverPalace Helper', exe=GAME_EXE)
        self.fake.add('SilverPalace  ', exe='OtherGame.exe')
        real = self.fake.add('SilverPalace  ', exe=GAME_EXE)
        self.assertEqual(self.fake.find(GAME_TITLE_PATTERN)[1], real)

    def test_no_window_then_late_launch_framework_resolves_reconnect_without_restart(self):
        from ok.util import win32_window
        # No host window yet: framework search is side-effect-free and returns no hwnd.
        self.assertEqual(self.fake.find(GAME_TITLE_PATTERN)[1], 0)
        self.assertEqual(self.fake.find(GAME_TITLE_PATTERN)[1:], (0, None, 0, 0, 0, 0, []))
        self.assertEqual(self.fake.rows, {})
        # Game later starts with real title + two trailing spaces; same immutable config matches.
        cfg = self.windows.connect_unified()
        late_hwnd = self.fake.add('SilverPalace  ')
        first = self.fake.find(cfg['windows']['title'])
        self.assertEqual(first[1], late_hwnd)
        self.assertEqual(first[0], 'SilverPalace  ')
        # Window recreated with a new HWND/title trailing variant, same config resolves new target.
        self.fake.rows.clear()
        recreated = self.fake.add('SilverPalace ', hwnd=777)
        second = self.fake.find(cfg['windows']['title'])
        self.assertEqual(second[1], recreated)
        # Untouched title mode and exe/class continue rejecting only wrong class/exe.
        self.fake.rows.clear()
        self.fake.add('SilverPalace  ', exe='Other.exe')
        self.assertEqual(self.fake.find(cfg['windows']['title'])[1], 0)

    def test_child_session_window_spec_json_is_serializable_and_preserves_exe_class(self):
        from ok.child_session import host, protocol
        cfg = self.windows.connect_unified()
        spec = host.window_spec(cfg['windows'])
        self.assertIsNone(spec['title'])  # upstream only forwards str titles; regex->None, no crash
        self.assertEqual(spec['exe'], [GAME_EXE])
        self.assertEqual(spec['hwnd_class'], GAME_CLASS)
        text = json.dumps(spec, ensure_ascii=False)
        decoded = json.loads(text)
        self.assertEqual(decoded, {'exe': [GAME_EXE], 'hwnd_class': GAME_CLASS, 'title': None})
        # write_agent_config only serializes the filtered spec; intercept protocol.write_json in-memory.
        captured = {}
        def fake_write(path, data):
            captured['path'] = path
            captured['data'] = data
            return json.dumps(data, ensure_ascii=False)
        with patch.object(protocol, 'write_json', side_effect=fake_write):
            written = host.write_agent_config('C:/MockProject', cfg['windows'], ['QQ.exe'], True)
        self.assertEqual(captured['data'], written)
        self.assertEqual(captured['data']['window']['exe'], [GAME_EXE])
        self.assertEqual(captured['data']['window']['hwnd_class'], GAME_CLASS)
        self.assertIsNone(captured['data']['window']['title'])
        self.assertIsInstance(json.dumps(captured['data']), str)
        # Original live config keeps its compiled pattern object untouched.
        self.assertIs(cfg['windows']['title'], GAME_TITLE_RE)
        self.assertEqual(cfg['windows']['exe'], [GAME_EXE])
        self.assertEqual(cfg['windows']['hwnd_class'], GAME_CLASS)

    def test_delayed_host_binding_and_game_window_identity_still_use_raw_trailing_title(self):
        raw_title = 'SilverPalace  '
        windows_list = [(555, raw_title, GAME_EXE, 'C:/Mock/' + GAME_EXE)]
        self.assertEqual(app_config.game_window(windows_list, lambda hwnd: GAME_CLASS),
                         (555, raw_title, GAME_EXE, 'C:/Mock/' + GAME_EXE))
        # ensure_host_binding remains gated by capture hwnd and binds game_window's raw identity title.
        capture = types.SimpleNamespace(hwnd_window=types.SimpleNamespace(hwnd=555))
        from src import estate_live
        with patch.object(estate_live, '_selected', None), \
             patch('src.windows.win32_window.find_all_visible_windows', return_value=windows_list), \
             patch('src.windows.win32gui.GetClassName', return_value=GAME_CLASS), \
             patch('src.windows.win32process.GetWindowThreadProcessId', return_value=(1, 88)), \
             patch('src.estate_live.Window.identify', return_value=estate_live.Window(555, 88, 1., 'C:/Mock/' + GAME_EXE, raw_title, GAME_CLASS, (1920, 1080))):
            self.windows.ensure_host_binding(capture, fresh=True)
            self.assertEqual(estate_live._selected.title, raw_title)
            self.assertEqual(estate_live._selected.hwnd, 555)
        wrong = types.SimpleNamespace(hwnd_window=types.SimpleNamespace(hwnd=556))
        with patch.object(estate_live, '_selected', None), \
             patch('src.windows.win32_window.find_all_visible_windows', return_value=windows_list), \
             patch('src.windows.win32gui.GetClassName', return_value=GAME_CLASS), \
             patch('src.windows.win32process.GetWindowThreadProcessId', return_value=(1, 88)), \
             patch('src.estate_live.Window.identify', return_value=estate_live.Window(555, 88, 1., 'C:/Mock/' + GAME_EXE, raw_title, GAME_CLASS, (1920, 1080))):
            with self.assertRaisesRegex(RuntimeError, '尚未连接到已绑定的游戏窗口'):
                self.windows.ensure_host_binding(wrong, fresh=True)


if __name__ == '__main__':
    unittest.main()
