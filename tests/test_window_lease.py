"""用临时账本检查任务和人工归档的进程内互斥，不调用游戏或键鼠。"""
import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from src.daily_flow import actions, journal
from src.daily_flow.contracts import ActionPlan
from tests.test_architecture import imports, under


class LeaseBoundaryTests(TestCase):
    def test_existing_imports_share_classes_and_singleton(self):
        from src.daily_flow import window_lease
        for name in ('LeaseBusy', 'WindowLease', 'WindowLeaseManager',
                     'acquire_window_lease', 'default_lease_manager'):
            self.assertIs(getattr(actions, name), getattr(window_lease, name), name)
        self.assertIs(actions.default_lease_manager(), window_lease.default_lease_manager())

    def test_no_reverse_imports_even_inside_archive(self):
        source = Path(__file__).resolve().parents[1] / 'src' / 'daily_flow'
        for filename, forbidden in [('journal.py', 'src.daily_flow.actions'), ('window_lease.py', 'src')]:
            tree = ast.parse((source / filename).read_text(encoding='utf-8-sig'))
            for line, target in imports(tree, 'src.daily_flow'):
                self.assertFalse(under(target, forbidden), f'{filename}:{line} 不应依赖 {target}')


class WindowLeaseTests(TestCase):
    def test_cleanup_is_exclusive_and_cannot_leak_to_next_task(self):
        manager = actions.WindowLeaseManager()
        events = []
        self.assertFalse(manager.before_release(lambda: events.append('idle')))
        with self.assertRaisesRegex(RuntimeError, 'cleanup'):
            with manager.acquire():
                with ThreadPoolExecutor(max_workers=1) as pool:
                    self.assertFalse(pool.submit(manager.before_release, lambda: events.append('wrong')).result())
                self.assertTrue(manager.before_release(lambda: events.append(manager.held)))
                self.assertTrue(manager.before_release(lambda: self.fail_cleanup()))
        with manager.acquire():
            pass
        self.assertEqual(events, [True])

    @staticmethod
    def fail_cleanup():
        raise RuntimeError('cleanup')

    def test_release_on_error_and_stale_owner(self):
        manager = actions.WindowLeaseManager()
        with self.assertRaisesRegex(ValueError, 'interrupted'):
            with actions.acquire_window_lease(manager) as old:
                self.assertTrue(manager.held)
                self.assertFalse(actions.default_lease_manager().held)
                raise ValueError('interrupted')
        self.assertFalse(manager.held)
        with manager.acquire() as current:
            old.release()
            with self.assertRaisesRegex(RuntimeError, '租约已失效'):
                old.assert_valid()
            current.assert_valid()
            with self.assertRaisesRegex(actions.LeaseBusy, '已有任务正在操作游戏窗口'):
                manager.acquire()
        self.assertFalse(manager.held)
