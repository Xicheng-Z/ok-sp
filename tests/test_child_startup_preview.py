import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src import child_startup_preview as startup


class StartupTests(unittest.TestCase):
    def test_current_user_only(self):
        trigger = SimpleNamespace(Type=9, Enabled=True, UserId='LAB')
        task = SimpleNamespace(Enabled=True, Definition=SimpleNamespace(Triggers=[trigger]))
        def matches():
            return startup._login_task(task, {'lab'})

        self.assertTrue(matches())
        for user in ('', None, 'another'):
            trigger.UserId = user
            self.assertFalse(matches())
        trigger.UserId = 'lab'
        for obj, field, value in ((task, 'Enabled', False), (trigger, 'Enabled', False), (trigger, 'Type', 0)):
            with patch.object(obj, field, value):
                self.assertFalse(matches())

    @unittest.skipUnless(os.name == 'nt', 'Windows only')
    def test_partial_results_and_session_boundary(self):
        try:
            from ok.child_session import win_api
            import win32ts
        except ImportError:
            self.skipTest('Windows ok-script required')

        def tasks():
            yield 'sample', 'demo.exe'
            raise PermissionError('private details')

        with (patch.object(win_api, 'current_session_id', return_value=1),
              patch.object(win32ts, 'WTSGetActiveConsoleSessionId', return_value=2) as console,
              patch.object(startup, '_run_names', return_value=[('demo', 'demo.exe')]) as read,
              patch.object(startup, '_folder_names', return_value=[]),
              patch.object(startup, '_task_names', tasks)):
            self.assertIn('主桌面', startup.preview()[1][0])
            read.assert_not_called()
            console.return_value = 1
            report = str(startup.preview())
            self.assertIn('demo', report)
            self.assertNotIn('启动文件夹', report)
            self.assertIn('sample', report)
            self.assertIn('未能完整读取', report)
            self.assertNotIn('private details', report)

    @unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen', 'offscreen only')
    def test_preview_only_on_click(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QTreeWidget, QLineEdit, QWidget
        from ok.ui.qt.kit.cards import SettingGroup, SettingRow
        from ok.ui.qt.kit.buttons import Button
        from PySide6.QtCore import Qt
        from unittest.mock import Mock
        from ok.ui.qt.kit.dialogs import Dialog

        app = QApplication.instance() or QApplication([])
        tab = QWidget()
        tab.resize(900, 650)
        tab.settings_group = SettingGroup(parent=tab)
        tab.close_apps_edit = QLineEdit('Manual.exe, QQ.exe', tab)
        tab._save_close_apps = Mock()
        tab.settings_group.add_row(SettingRow('关闭', '说明', tab.close_apps_edit, control_width=280))
        tab.show()
        shown = []
        with patch.object(startup, 'preview', return_value=([('Run', 'Weixin', 'Weixin.exe')], [])) as read:
            startup.add_preview(tab)
            button = tab.settings_group.rows[-1].control.findChild(Button)
            read.assert_not_called()

            def choose():
                dialog = next(d for d in tab.findChildren(Dialog) if d.isVisible())
                tree = dialog.findChild(QTreeWidget)
                for i in range(tree.topLevelItemCount()):
                    item = tree.topLevelItem(i)
                    shown.append(item.text(1))
                    if item.text(1) == 'Weixin.exe':
                        item.setCheckState(0, Qt.Checked)
                dialog.accept()

            QTimer.singleShot(500, choose)
            button.click()
            self.assertEqual(shown.count('Weixin.exe'), 1)
            self.assertEqual(tab.close_apps_edit.text(), 'Manual.exe, QQ.exe, Weixin.exe')
            tab._save_close_apps.assert_called_once_with()
            read.assert_called_once()
        from threading import Event

        released = Event()
        finished = Event()

        def slow():
            released.wait(3)
            finished.set()
            return [], []

        with patch.object(startup, 'preview', slow):
            def dismiss():
                for dialog in tab.findChildren(Dialog):
                    if dialog.isVisible():
                        dialog.reject()

            QTimer.singleShot(50, dismiss)
            button.click()
            tab._save_close_apps.assert_called_once_with()
            released.set()
            self.assertTrue(finished.wait(3))
            app.processEvents()
            self.assertFalse(any(d.isVisible() for d in tab.findChildren(Dialog)))
        tab.close()
        app.processEvents()

    def test_process_matching(self):
        self.assertEqual(startup._run_exe('"C:/Program Files/QQ.exe" /background'), 'QQ.exe')
        self.assertEqual(startup._run_exe('C:/wx/Weixin.exe -autorun'), 'Weixin.exe')
        for cmd in ['C:/Program Files/X.exe -q', 'ctfmon.exe', 'cmd.exe /c A', 'pythonw.exe abc', 'x,y.exe']:
            self.assertFalse(startup._run_exe(cmd))
        rows = [('Run', 'first', 'QQ.exe'), ('登录任务', 'second', 'qq.exe')]
        result = list(startup.choices(['qq.exe', 'manual.exe'], rows))
        self.assertEqual(result[0], ('QQ', 'qq.exe', 'Run · first、登录任务 · second'))
        self.assertEqual(len(result), 4)
