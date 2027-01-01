import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from src import child_startup_plan as plan


class StartupPlan(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen', 'offscreen only')
    def test_normal_manager_collapsed_and_consent_bound_to_selection(self):
        from ok.ui.qt.kit.cards import SettingGroup
        from ok.ui.qt.kit.dialogs import Dialog
        from PySide6.QtWidgets import QApplication, QWidget, QCheckBox
        from src import child_startup_ui as ui
        from src.child_session_runtime import _confirm_child_start

        app = QApplication.instance() or QApplication([])
        tab = QWidget()
        self.addCleanup(tab.close)
        tab.settings = {}
        tab.settings_group = SettingGroup(parent=tab)
        ui.add_manager(tab)
        tab.show()
        app.processEvents()
        header, option, plan_row = tab.settings_group.rows
        self.assertTrue(option.isHidden() and plan_row.isHidden())
        self.assertFalse(option.control.isChecked())
        header.control.click()
        self.assertTrue(option.isVisible() and plan_row.isVisible())
        with patch.object(ui, 'manage') as manage:
            plan_row.control.click()
            manage.assert_called_once_with(tab)
        self.assertNotIn('startup_isolation', tab.settings)
        option.control.setChecked(True)
        self.assertIs(tab.settings['startup_isolation'], True)
        rows = [('Run', 'Demo', 'Demo.exe')]

        def remember(dialog):
            dialog.findChild(QCheckBox).setChecked(True)
            return True

        with patch.object(Dialog, 'exec', return_value=False):
            self.assertFalse(_confirm_child_start(tab, rows, ''))
            self.assertFalse(tab.settings['confirmed_startup_selection'])
        with patch.object(Dialog, 'exec', remember):
            self.assertTrue(_confirm_child_start(tab, rows, ''))
        with patch.object(Dialog, 'exec', return_value=False) as prompt:
            self.assertTrue(_confirm_child_start(tab, rows, ''))
            prompt.assert_not_called()
            self.assertFalse(_confirm_child_start(tab, [('Run', 'Other', 'Other.exe')], ''))
        option.control.setChecked(False)
        self.assertFalse(tab.settings['confirmed_startup_selection'])

    def test_protected(self):
        from src.child_startup_preview import protected_entry
        for row in [('Run','ctfmon','ctfmon.exe'), ('Run','ctfmon',''),
                    ('MSIX','Defender','MicrosoftSecurityApp/MicrosoftSecurityApp.exe'),
                    ('登录任务',r'\OkSpChildSessionGuard',''), ('Run','driver','DareuDriver.exe')]:
            self.assertTrue(protected_entry(*row[1:]))
            self.assertFalse(plan.eligible(row))
        self.assertFalse(plan.eligible(('Run','script','powershell.exe')))
        self.assertFalse(plan.eligible(('启动文件夹','other.exe','other.exe')))
        self.assertTrue(plan.eligible(('启动文件夹','demo.lnk','demo.exe')))

    @unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM')=='offscreen','offscreen only')
    def test_full_picker(self):
        self.check_picker(normal=False)

    @unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen', 'offscreen only')
    def test_normal_picker_does_not_enable_isolation(self):
        self.check_picker(normal=True)

    def check_picker(self, normal):
        from ok.child_session import protocol
        from ok.ui.qt.kit.cards import SettingGroup, SettingRow
        from ok.ui.qt.kit.buttons import Button
        from ok.ui.qt.kit.dialogs import Dialog
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QApplication, QWidget, QTreeWidget, QLineEdit, QComboBox
        from src import child_startup_preview as startup, child_msix_lab as guard

        app = QApplication.instance() or QApplication([])
        tab = QWidget()
        self.addCleanup(tab.close)
        tab.resize(1100, 720)
        tab.settings_group = SettingGroup(parent=tab)
        tab.close_apps_edit = QLineEdit('Manual.exe', tab)
        tab._save_close_apps = Mock()
        tab.settings_group.add_row(SettingRow('关闭', '说明', tab.close_apps_edit, control_width=280))
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(protocol, 'state_dir', return_value=root))
        from src import child_takeover
        tab.settings = {}
        self.enterContext(patch.object(child_takeover, 'ROOT', Path(root)))
        self.enterContext(patch.object(startup.isolation, 'LAB', not normal))
        self.enterContext(patch.object(guard,'pending',return_value=[]))
        rows = [('Run','Demo','Demo.exe'),('启动文件夹','Demo.lnk','Demo.exe'),
                ('登录任务','Demo','Demo.exe'),('MSIX','Demo / Sample','Demo.exe')]
        protected = ('Run','ctfmon','CTFMON.EXE')
        reader = self.enterContext(patch.object(startup,'preview',return_value=(rows+[protected],[])))
        from src.child_startup_ui import add_manager
        startup.add_preview(tab)
        add_manager(tab)
        tab.show()
        if normal:
            tab.settings_group.rows[-3].control.click()
        button = tab.settings_group.rows[-1].control
        path = Path(root) / ('selection.json' if normal else 'startup-preview.json')
        protocol.write_json(path,dict(version=1,rows=[list(protected)]))
        for mode in ('save','partial','corrupt'):
            if mode=='partial':
                reader.return_value = (rows[:2],['读取不完整'])
            if mode=='corrupt':
                path.write_text('broken')
            errors=[]
            def inspect():
                d=next((d for d in tab.findChildren(Dialog) if d.isVisible()),None)
                if d is None:
                    return
                tree=d.findChild(QTreeWidget)
                if not tree.topLevelItemCount():
                    return
                poll.stop()
                try:
                    buttons={b.text():b for b in d.findChildren(Button)}
                    self.assertFalse(buttons['一键恢复' if normal else '一键恢复样本'].isEnabled())
                    if mode=='corrupt':
                        self.assertFalse(d.ok_button.isEnabled())
                        d.reject()
                        return
                    n=tree.topLevelItemCount()
                    self.assertEqual(n,5 if mode=='save' else 4)
                    for i in range(n):
                        item=tree.topLevelItem(i)
                        if item.text(0)=='ctfmon':
                            self.assertTrue(item.isDisabled())
                            self.assertNotEqual(item.checkState(0),Qt.Checked)
                            self.assertIn('输入法', item.text(3))
                            continue
                        if mode=='save':
                            item.setCheckState(0,Qt.Checked)
                        self.assertEqual(item.checkState(0),Qt.Checked)
                    d.findChild(QComboBox).setCurrentIndex(1)
                    self.assertEqual(sum(not tree.topLevelItem(i).isHidden() for i in range(n)),n-3)
                    buttons['迁移预览'].click()
                    self.assertEqual(sum(not tree.topLevelItem(i).isHidden() for i in range(n)),4)
                    d.ok_button.click()
                except Exception as exc:
                    errors.append(exc)
                    d.reject()
            poll=QTimer(tab)
            poll.timeout.connect(inspect)
            poll.start(50)
            timeout=QTimer(tab)
            timeout.setSingleShot(True)
            timeout.timeout.connect(lambda: [d.reject() for d in tab.findChildren(Dialog)])
            timeout.start(5000)
            button.click()
            timeout.stop()
            self.assertFalse(poll.isActive())
            if errors:
                raise errors[0]
            if mode=='corrupt':
                self.assertEqual(path.read_text(),'broken')
            else:
                self.assertEqual(plan.load_plan(path),set(rows))
            app.processEvents()
        tab._save_close_apps.assert_not_called()
        self.assertFalse(tab.settings.get('startup_isolation'))
