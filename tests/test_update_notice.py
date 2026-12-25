import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import update_notice

try:
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication, QWidget
    from ok.ui.qt.about.UpdateCard import UpdateCard
    from ok.ui.qt.kit import Toast
    from pyappify import calculate_update_notes, is_greater_version
except ImportError:
    UpdateCard = None


@unittest.skipIf(UpdateCard is None, '需要 OK 和 Qt')
class UpdateNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.api = SimpleNamespace(is_package_install=Mock(return_value=True),
                                   get_version_list=Mock(return_value=[dict(version='v0.0.10', update_note=['修复卡顿'])]),
                                   is_greater_version=is_greater_version, calculate_update_notes=calculate_update_notes,
                                   update_to_version=Mock(return_value={'mocked': True}))
        window = self.window = QWidget()
        self.addCleanup(window.deleteLater)
        self.card = card = UpdateCard('v0.0.9', self.api, parent=window, exit_event=threading.Event())
        window.about_tab = SimpleNamespace(update_card=card, check_for_updates=card.check_for_updates)
        window.switch_to = Mock()
        window._game_starting_or_started = lambda: True
        window._startup_update_check = lambda: None
        window._show_new_version_toast = lambda version: card.update_to_version(version)
        card.new_version_available.connect(window._show_new_version_toast)
        self.badges = []
        card.update_available_changed.connect(self.badges.append)
        self.executor = SimpleNamespace(paused=False, onetime_tasks=[], trigger_tasks=[], current_task=None,
                                        start=Mock(), stop_current_task=Mock(), pause=Mock())
        self.enterContext(patch('ok.og', SimpleNamespace(executor=self.executor)))
        update_notice.install(window)

    def wait_for(self, action, signal):
        loop = QEventLoop()
        signal.connect(loop.quit)
        QTimer.singleShot(3000, loop, loop.quit)
        action()
        if self.card._busy:
            loop.exec()
        signal.disconnect(loop.quit)
        self.assertFalse(self.card._busy)

    def check(self):
        self.wait_for(self.window._startup_update_check, self.card._versions_loaded)

    def test_running_game_and_task_check_once_and_only_open_about(self):
        task = self.executor.current_task = SimpleNamespace(enabled=True)
        self.executor.onetime_tasks.append(task)
        threads = []
        entries = self.api.get_version_list.return_value
        self.api.get_version_list.side_effect = lambda **kw: threads.append(threading.current_thread()) or entries
        self.check()
        self.window._startup_update_check()
        self.api.get_version_list.assert_called_once_with(release_only=True, exit_event=self.card.exit_event)
        self.assertNotEqual(threads, [threading.current_thread()])
        self.assertEqual(self.badges, [True])
        toast, = self.window.findChildren(Toast)
        self.assertIn('v0.0.10', toast.title_label.text())
        self.assertFalse(toast.isWindow())
        self.window.switch_to.assert_not_called()
        toast.action_buttons[0].click()
        self.window.switch_to.assert_called_once_with(self.window.about_tab)
        self.assertIn('修复卡顿', self.card.notes_edit.text())
        self.assertTrue(toast.isHidden())
        self.card.new_version_available.emit('v0.0.10')
        self.assertEqual(self.window.findChildren(Toast), [toast])
        self.card.update_button.click()
        self.assertIn('任务正在运行', self.window.findChildren(Toast)[-1].message_label.text())
        self.api.update_to_version.assert_not_called()
        self.executor.start.assert_not_called()
        self.executor.stop_current_task.assert_not_called()
        self.executor.pause.assert_not_called()
        self.assertTrue(task.enabled)

    def test_same_older_and_test_versions_have_no_notice_or_badge(self):
        self.api.get_version_list.return_value = [
            dict(version='v0.0.11-beta.1', relation='newer'), dict(version='v0.0.10', prerelease=True),
            dict(version='v0.0.9'), dict(version='v0.0.8')]
        self.check()
        self.assertEqual(self.badges, [False])
        self.assertFalse(self.window.findChildren(Toast))
        self.api.update_to_version.assert_not_called()

    def test_new_release_after_installed_beta(self):
        self.card.current_version = 'v0.0.10-beta.1'
        self.api.get_version_list.return_value = [
            dict(version='v0.0.11-beta.1', relation='other'), dict(version='v0.0.10', relation='other')]
        self.check()
        toast, = self.window.findChildren(Toast)
        self.assertIn('v0.0.10', toast.title_label.text())
        self.assertNotIn('beta', toast.title_label.text())
        self.assertEqual(self.card.versions[0]['relation'], 'newer')

    def test_timeout_is_quiet_and_manual_check_still_uses_own_choice(self):
        status = self.card.status_label.text()
        self.card.test_version_checkbox.setChecked(True)
        self.api.get_version_list.side_effect = TimeoutError('连接超时')
        with self.assertLogs('ok', 'WARNING') as logged:
            self.check()
        self.assertEqual(len(logged.records), 1)
        self.assertIn('连接超时', logged.output[0])
        self.api.get_version_list.assert_called_once_with(release_only=True, exit_event=self.card.exit_event)
        self.assertEqual(self.card.status_label.text(), status)
        self.assertFalse(self.card.status_label.toolTip())
        self.api.get_version_list.side_effect = None
        self.wait_for(self.card.check_button.click, self.card._versions_loaded)
        self.api.get_version_list.assert_called_with(release_only=False, exit_event=self.card.exit_event)
        self.assertTrue(self.card.update_button.isEnabled())
        self.assertFalse(self.window.findChildren(Toast))
        self.api.update_to_version.assert_not_called()

    def test_active_assist_waits_but_idle_update_uses_original_button(self):
        self.check()
        toast, = self.window.findChildren(Toast)
        toast.close_button.click()
        self.window.switch_to.assert_not_called()
        assist = SimpleNamespace(enabled=True, live_assist=True)
        self.executor.trigger_tasks.append(assist)
        self.card.update_button.click()
        self.api.update_to_version.assert_not_called()
        self.assertTrue(assist.enabled)
        assist.enabled = False
        self.wait_for(self.card.update_button.click, self.card._update_finished)
        self.api.update_to_version.assert_called_once_with('v0.0.10', exit_event=self.card.exit_event)

    def test_launcher_or_checkout_does_not_fetch(self):
        self.api.is_package_install.return_value = False
        with self.assertLogs('ok', 'INFO') as logged:
            self.window._startup_update_check()
        self.assertEqual(len(logged.records), 1)
        self.api.get_version_list.assert_not_called()
        self.assertFalse(self.window.findChildren(Toast))

    def test_manager_disables_the_update_card(self):
        from ok.ui.qt.about.AboutTab import AboutTab
        window = QWidget()
        self.addCleanup(window.deleteLater)
        with patch.dict(os.environ, OK_DISABLE_PYAPPIFY='1'), self.assertLogs('ok', 'INFO') as logged:
            window.about_tab = AboutTab({'gui_icon': 'assets/ok-sp.ico'}, self.api, parent=window)
            update_notice.install(window)
        self.assertIsNone(window.about_tab.update_card)
        self.assertTrue(any('OK_DISABLE_PYAPPIFY' in line for line in logged.output))
        self.api.get_version_list.assert_not_called()
        self.assertFalse(window.findChildren(Toast))
