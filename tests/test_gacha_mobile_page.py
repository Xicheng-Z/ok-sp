"""Exercise the mobile dialog offscreen with a temporary store and a fake clipboard."""
import importlib.util
import json
import threading
import unittest
from unittest.mock import Mock, patch

from tests import test_gacha_page as ui


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Mobile dialog tests require PySide6')
class MobilePageTests(unittest.TestCase):
    setUpClass = classmethod(ui.GachaPageTests.setUpClass.__func__)
    page = ui.GachaPageTests.page
    settle = ui.GachaPageTests.settle
    words = ui.GachaPageTests.words

    def setUp(self):
        ui.GachaPageTests.setUp(self)
        self.out = self.store.folder.parent / 'backup.json'
        self.importer = Mock()
        self.clipboard = self.enterContext(patch('PySide6.QtGui.QGuiApplication.clipboard')).return_value
        self.clipboard.text.side_effect = lambda: self.clipboard.setText.call_args.args[0]
        self.choose = self.enterContext(patch('src.gacha.mobile_dialog.QFileDialog.getSaveFileName'))
        self.choose.return_value = (str(self.out), '')

    def open_mobile(self, page):
        self.assertTrue(page.mobile.isVisible() and page.mobile.isEnabled())
        page.mobile.click()
        self.app.processEvents()
        dialog = page.mobile_dialog
        self.assertTrue(dialog.isVisible())
        self.importer.assert_not_called()
        self.clipboard.setText.assert_not_called()
        self.choose.assert_not_called()
        self.assertFalse(self.out.exists())
        return dialog

    def test_empty_page_explains_how_to_import_without_exporting(self):
        page = self.page(self.importer)
        dialog = self.open_mobile(page)
        self.assertIn('一键导入', ' '.join(self.words(dialog)))
        self.assertFalse(dialog.copy_button.isEnabled())
        self.assertFalse(dialog.save_button.isEnabled())
        dialog.copy_button.click()
        dialog.save_button.click()
        self.clipboard.setText.assert_not_called()
        self.choose.assert_not_called()
        self.assertEqual(self.store.accounts(), [])

    def test_export_includes_all_pools_and_keeps_the_filtered_view(self):
        self.store.add('0007', ui.ROLES + ui.WEAPONS)
        before = self.store.snapshot('0007')
        page = self.page(self.importer)
        page.look.set_current('cards')
        page.pools.pick('3001')
        dialog = self.open_mobile(page)
        self.assertIn('仅在你点击复制或保存时导出 UID 和抽卡记录。OK-SP 不会上传，请只发给自己。', self.words(dialog))
        dialog.copy_button.click()
        self.clipboard.setText.assert_called_once()
        copied = self.clipboard.setText.call_args.args[0]
        self.assertEqual(json.loads(copied), {'uid': '0007', 'pulls': before[0]})
        dialog.save_button.click()
        self.assertEqual(self.out.read_bytes(), copied.encode('utf-8'))
        dialog.cancel_button.click()
        self.app.processEvents()
        self.assertEqual((page.uid, page.pools.current, page.records.only, page.records.cards),
                         ('0007', '3001', '3001', True))
        self.assertEqual(self.store.snapshot('0007'), before)

    def test_account_change_clears_feedback_and_replaces_the_payload(self):
        self.store.add('0007', ui.ROLES)
        self.store.add('0008', ui.WEAPONS)
        page = self.page(self.importer)
        page._switch_account('0007')
        dialog = self.open_mobile(page)
        dialog.copy_button.click()
        self.assertTrue(dialog.feedback.text())
        self.assertEqual(json.loads(self.clipboard.setText.call_args.args[0])['uid'], '0007')
        page._switch_account('0008')
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.feedback.text(), '')
        self.clipboard.setText.assert_called_once()
        dialog.copy_button.click()
        self.assertEqual(json.loads(self.clipboard.setText.call_args.args[0]), {'uid': '0008', 'pulls': ui.WEAPONS})

    def test_copy_and_backup_can_be_retried_after_failure_or_cancellation(self):
        self.store.add('0007', ui.ROLES)
        dialog = self.open_mobile(self.page(self.importer))
        before = dialog.feedback.text()
        self.choose.return_value = ('', '')
        with patch('src.gacha.mobile.MobileExport.save_to') as save:
            dialog.save_button.click()
            self.choose.assert_called_once()
            save.assert_not_called()
        self.assertEqual(dialog.feedback.text(), before)
        self.clipboard.setText.side_effect = RuntimeError('busy')
        dialog.copy_button.click()
        failure = dialog.feedback.text()
        self.assertTrue(failure)
        self.clipboard.setText.side_effect = None
        dialog.copy_button.click()
        self.assertEqual(self.clipboard.setText.call_count, 2)
        self.assertTrue(dialog.feedback.text())
        self.assertNotEqual(dialog.feedback.text(), failure)
        self.choose.return_value = (str(self.out), '')
        with patch('src.gacha.mobile.atomic_write_text', side_effect=PermissionError):
            dialog.save_button.click()
        failure = dialog.feedback.text()
        self.assertTrue(failure)
        self.assertFalse(self.out.exists())
        dialog.save_button.click()
        self.assertTrue(self.out.is_file())
        self.assertTrue(dialog.feedback.text())
        self.assertNotEqual(dialog.feedback.text(), failure)

    def test_slow_export_opens_immediately_and_cannot_replace_the_next_account(self):
        from src.gacha.mobile import prepare

        self.store.add('0007', ui.pulls('2001', [], 2000))
        self.store.add('0008', ui.WEAPONS)
        page = self.page(self.importer)
        page._switch_account('0007')
        gate, done = threading.Event(), threading.Event()

        def delayed(store, uid):
            if uid != '0007':
                return prepare(store, uid)
            gate.wait(2)
            data = prepare(store, uid)
            done.set()
            return data

        with patch('src.gacha.mobile_dialog.prepare', delayed):
            try:
                dialog = self.open_mobile(page)
                self.assertFalse(done.is_set())
                self.assertFalse(dialog.copy_button.isEnabled() or dialog.save_button.isEnabled())
                page._switch_account('0008')
            finally:
                gate.set()
            self.assertTrue(done.wait(2))
            self.settle(seconds=.08)
            dialog.copy_button.click()
        self.assertEqual(json.loads(self.clipboard.setText.call_args.args[0])['uid'], '0008')

    def test_long_export_becomes_available_without_a_second_click(self):
        rows = ui.pulls('2001', [], 2000)
        self.store.add('0007', rows)
        dialog = self.open_mobile(self.page(self.importer))
        self.settle(dialog.copy_button.isEnabled, seconds=2)
        self.assertTrue(dialog.save_button.isEnabled())
        dialog.copy_button.click()
        self.assertEqual(json.loads(self.clipboard.setText.call_args.args[0])['pulls'], rows)

    def test_replaced_code_falls_back_to_search(self):
        from src.gacha import mobile_dialog

        other = mobile_dialog.CODE.parents[1] / 'ok-sp.png'
        with patch.object(mobile_dialog, 'CODE', other):
            dialog = self.open_mobile(self.page(self.importer))
        words = ' '.join(self.words(dialog))
        self.assertIn('微信小程序搜索『破幕抽卡记录本』', words)
        self.assertNotIn('扫码', words)
        self.assertNotIn('扫一扫', words)
        self.assertTrue(dialog.image.isNull())

    def test_escape_dismisses_only_the_enlarged_code(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        self.store.add('0007', ui.ROLES)
        dialog = self.open_mobile(self.page(self.importer))
        self.assertTrue(dialog.code_button.isVisible() and dialog.code_button.isEnabled())
        dialog.code_button.click()
        self.app.processEvents()
        zoom = dialog.zoom_dialog
        self.assertIsNotNone(zoom)
        self.assertTrue(zoom.isVisible())
        self.app.sendEvent(zoom, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.settle(lambda: dialog.zoom_dialog is None)
        self.assertIsNone(dialog.zoom_dialog)
        self.assertTrue(dialog.isVisible() and dialog.copy_button.isEnabled())
        self.clipboard.setText.assert_not_called()
        self.choose.assert_not_called()

    def test_narrow_header_keeps_both_exports_and_import_reachable(self):
        self.store.add('0007', ui.ROLES)
        self.store.add('0008', ui.WEAPONS)
        for new in (False, True):
            with self.subTest(new=new):
                if new:
                    self.addCleanup(ui.NewLookTests.doClassCleanups)
                    ui.NewLookTests.setUpClass()
                page = self.page(self.importer, width=620)
                self.assertEqual(page.new, new)
                for button in (page.mobile, page.share, page.button):
                    self.assertTrue(button.isEnabled() and button.isVisible())
                    center = button.mapTo(page, button.rect().center())
                    hit = page.childAt(center)
                    self.assertTrue(hit is button or button.isAncestorOf(hit))
                page.close()
