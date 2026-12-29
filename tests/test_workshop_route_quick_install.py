"""工坊两种详情和独立路线库共用临时目录、模拟目录服务与离屏任务页。"""
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import time

from src import workshop_cloud as cloud, workshop_route_dialog as dialog_ui, workshop_routes as routes
from tests.test_workshop_community_routes import package, shared
from tests.test_workshop_install import PageCase


class QuickInstallTests(PageCase):
    def setUp(self):
        super().setUp()
        from ok import og
        from src.daily_flow.modules import atlas_icons, atlas_points, gather_route, harvest_materials
        from src.tasks import GatherTask as ui

        self.ui = ui
        self.data = shared()
        self.publish(package(self.data), slug='test-route', title='合成路线', category='采集路线',
                     kind='gather_route', schema=2)
        self.item = cloud.parse(self.row)
        self.enterContext(patch.object(gather_route, 'ROOT', self.root/'路线'))
        ports = {self.data['destination']: dict(x=10000, y=20000)}
        names = ('材料甲', '材料乙')
        self.enterContext(patch.object(harvest_materials, 'require_catalog', return_value=names))
        self.enterContext(patch.object(atlas_points, 'selectable', return_value=ports))
        self.template = self.enterContext(patch.object(atlas_icons, 'has_template', return_value=True))
        self.enterContext(patch.object(routes, 'catalog', return_value=(set(names), set(ports))))
        self.enterContext(patch('ok.ui.qt.tasks.tasks_page.start_pending', return_value=False))
        self.enterContext(patch('ok.ui.qt.kit.show_toast'))
        self.window.tasks_page = NS(select_task=Mock())
        self.executor = NS(scene=None, onetime_tasks=[], current_job=None, start=Mock())
        self.enterContext(patch.object(og, 'executor', self.executor, create=True))
        self.task = ui.GatherTask(self.executor, None)
        self.executor.onetime_tasks.append(self.task)
        self.executor.get_task_by_class_name = Mock(return_value=self.task)
        self.task.config = dict(self.task.default_config)
        self.task.config.update({ui.MODE: ui.JSON_MODE, ui.MATERIAL: '材料乙', ui.JSON_ROUTES: ['old-selection']})
        self.before = self.task.config.copy()
        self.task.route_file = self.root/'巡逻点.json'
        self.task.run = Mock()

    def tearDown(self):
        self.task.run.assert_not_called()
        self.executor.start.assert_not_called()
        self.manager._confirm_import.assert_not_called()

    def assert_activated(self):
        self.assertEqual(routes.selected('材料甲'), self.data)
        self.assertEqual(self.task.config, self.before | {self.ui.MODE: self.ui.AUTO, self.ui.MATERIAL: '材料甲'})
        self.window.switch_to.assert_called_once_with(self.window.tasks_page)
        self.window.tasks_page.select_task.assert_called_once_with(self.task)

    def assert_unchanged(self):
        self.assertEqual(routes.choices(), {})
        self.assertEqual(self.task.config, self.before)
        self.window.switch_to.assert_not_called()

    def preview(self):
        self.build(True)
        self.shop.details(self.item)
        sheet = self.shop.gallery.sheet
        self.assertTrue(sheet.save_only.isHidden())
        self.finish()
        self.assertEqual(sheet.action.accessibleName(), '安装并前往采集')
        self.assertTrue(sheet.save_only.isVisible())
        self.assertFalse(list(routes.library()))
        self.assert_unchanged()
        return sheet

    def test_gallery_installs_and_selects_without_starting(self):
        sheet = self.preview()
        sheet.action.click()
        self.assertFalse(sheet.save_only.isEnabled())
        self.assertFalse(sheet.action.isEnabled())
        self.finish()
        self.assertIsNone(self.shop.gallery.sheet)
        self.assert_activated()

    def test_old_interface_installs_from_preview(self):
        from ok.ui.qt.kit import Dialog
        self.build(False)
        self.shop.details(self.item)

        def confirm(dialog):
            from PySide6.QtWidgets import QPushButton
            self.assertEqual(dialog.ok_button.text(), dialog_ui.INSTALL_ROUTE)
            self.assertIn('仅保存', [button.text() for button in dialog.findChildren(QPushButton)])
            self.assert_unchanged()
            return True

        with patch.object(Dialog, 'exec', confirm):
            self.finish()
        self.finish()
        self.assert_activated()

    def test_old_interface_can_save_without_activating(self):
        from ok.ui.qt.kit import Dialog
        from PySide6.QtWidgets import QPushButton
        self.build(False)
        self.shop.details(self.item)

        def save(dialog):
            dialog.open()
            next(b for b in dialog.findChildren(QPushButton) if b.text() == '仅保存').click()
            return dialog.result()

        with patch.object(Dialog, 'exec', save):
            self.finish()
        self.finish()
        self.assertEqual(len(list(routes.library())), 1)
        self.assert_unchanged()

    def test_busy_at_click_or_on_return_cannot_change_selection(self):
        sheet = self.preview()
        self.executor.current_job = object()
        sheet.action.click()
        self.assertEqual(self.manager._start_job.call_count, 1)
        self.assertIn('排队', self.shop.info.text())
        self.executor.current_job = None
        sheet.action.click()
        self.executor.current_job = object()
        self.finish()
        self.assertIn('已保存', self.shop.info.text())
        self.assertEqual(len(list(routes.library())), 1)
        self.assert_unchanged()

    def test_dismissed_preview_does_not_redirect_after_download(self):
        sheet = self.preview()
        sheet.action.click()
        sheet.dismiss()
        self.finish()
        self.assert_unchanged()

    def test_revision_changed_after_preview_prevents_install(self):
        self.preview().action.click()
        self.row['revision'] += 1
        with self.assertRaisesRegex(ValueError, '变化'):
            self.finish()
        self.assertFalse(list(routes.library()))
        self.assert_unchanged()

    def test_missing_map_or_icon_keeps_local_reason(self):
        self.build(True)
        self.template.return_value = False
        self.shop.details(self.item)
        with self.assertRaisesRegex(ValueError, '传送点图标'):
            self.finish()
        with patch.object(routes, 'catalog', side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(ValueError, '导入本机地图'):
                self.finish()
        self.assert_unchanged()

    def browse(self, action):
        from PySide6.QtWidgets import QDialog, QPlainTextEdit, QPushButton, QWidget
        host = QWidget()
        host.tasks_page, host.switch_to = self.window.tasks_page, self.window.switch_to
        self.addCleanup(host.deleteLater)
        dialog = dialog_ui.route_dialog(host, client=self.client, task=self.task)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        dialog.show()
        errors = []

        def click(page, label):
            until = time.monotonic()+3
            while time.monotonic() < until:
                self.app.processEvents()
                for button in page.findChildren(QPushButton):
                    if button.text() == label and button.isEnabled():
                        button.click()
                        return
                time.sleep(.01)
            self.fail('未出现可操作按钮 '+label)

        def visit(page):
            try:
                page.show()
                click(page, '预览路线')
                until = time.monotonic()+3
                while not page.findChild(QPlainTextEdit).toPlainText() and time.monotonic() < until:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertIn('材料甲', page.findChild(QPlainTextEdit).toPlainText())
                self.assertFalse(list(routes.library()))
                if action == '切换作品':
                    from ok.ui.qt.kit import ComboBox
                    selected = page.findChild(ComboBox)
                    selected.setCurrentIndex(1)
                    self.assertFalse(page.findChild(QPlainTextEdit).toPlainText())
                    self.assertFalse(any(b.text() == dialog_ui.INSTALL_ROUTE
                                         for b in page.findChildren(QPushButton)))
                    return
                click(page, action)
                until = time.monotonic()+3
                while page.isVisible() and time.monotonic() < until:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertEqual(page.result(), QDialog.Accepted)
            except Exception as exc:
                errors.append(exc)
            finally:
                page.close()

        with patch.object(QDialog, 'exec', visit):
            click(dialog, '工坊下载')
        if errors:
            raise errors[0]
        self.assertEqual(dialog.isVisible(), action != '安装并前往采集')
        self.assertEqual(len(list(routes.library())), int(action != '切换作品'))

    def test_route_library_quick_install(self):
        self.browse('安装并前往采集')
        self.assert_activated()

    def test_route_library_save_only(self):
        self.browse('仅保存')
        self.assert_unchanged()

    def test_switching_the_selected_work_requires_a_new_preview(self):
        from dataclasses import replace
        with patch.object(routes, 'online', return_value=[self.item, replace(self.item, number=47)]):
            self.browse('切换作品')
        self.assert_unchanged()
