"""冷启动复现前序用例丢掉日志小窗模块、手机拿不到尺寸提醒的问题。"""
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
from types import ModuleType
import unittest

from tests.module_stubs import stub_modules

PHONE = 'tests.test_phone_state.NeedTests.test_a_wrong_window_size_is_told_before_any_task_runs'
RESIZE = 'tests.test_native_resize_contract.NativeResizeTest.'
CASES = (
    RESIZE + 'test_enforcement_double_follows_the_real_rules',
    RESIZE + 'test_failed_request_only_alerts_and_keeps_enforcing',
    'tests.test_stop_outcome.HotelTests.test_door_handoff_alerts_keep_their_text_level_and_duration',
)


@unittest.skipUnless(all(find_spec(name) for name in ('ok', 'numpy', 'cv2', 'PySide6')), '需要 OK 和 Qt')
class PhoneIsolationTests(unittest.TestCase):
    def check_order(self, first):
        # 每组单独启动，否则前一轮已加载的 startup_resize 会掩盖下一轮污染。
        code = """
import os, sys, unittest
sys.path.insert(0, os.getcwd())
suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not (result.wasSuccessful() and result.testsRun == 2 and not result.skipped))
"""
        result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', code, first, PHONE],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True,
                                encoding='utf-8', errors='replace', timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout[-500:] + result.stderr[-2000:])

    def test_real_alert_after_stubbed_tasks_and_resize(self):
        for first in CASES:
            with self.subTest(first=first):
                self.check_order(first)

    @unittest.skipUnless(sys.platform == 'win32', '定时启动预览需要 Windows 窗口接口')
    def test_real_alert_after_timed_start(self):
        first = 'tests.test_daily_timer.StartupNoticeTests.test_only_timed_start_skips_update_source_and_version_page'
        self.check_order(first)


class ModuleCleanupTests(unittest.TestCase):
    def test_parent_and_cache_restored_independently_even_on_error(self):
        parent = ModuleType('_alert_fixture')
        name, fake = '_alert_fixture.overlay', '_alert_fixture_stub'
        for key in (parent.__name__, name, fake):
            self.assertNotIn(key, sys.modules)
            self.addCleanup(sys.modules.pop, key, None)
        sys.modules[parent.__name__] = parent
        for cached in (True, False):
            for attached in (True, False):
                if cached:
                    sys.modules[name] = ModuleType(name)
                else:
                    sys.modules.pop(name, None)
                if attached:
                    parent.overlay = ModuleType(name)
                else:
                    vars(parent).pop('overlay', None)
                old_cache = sys.modules.get(name)
                old_attr = getattr(parent, 'overlay', None)
                with self.assertRaisesRegex(RuntimeError, '模拟异常'), stub_modules({fake: object()}, fresh=(name,)):
                    self.assertNotIn(name, sys.modules)
                    self.assertFalse(hasattr(parent, 'overlay'))
                    sys.modules[name] = parent.overlay = ModuleType(name)
                    raise RuntimeError('模拟异常')
                self.assertIs(sys.modules.get(name), old_cache)
                self.assertIs(getattr(parent, 'overlay', None), old_attr)
                self.assertNotIn(fake, sys.modules)
