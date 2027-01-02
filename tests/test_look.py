"""新界面：不该接时不接，接到一半出错时全部还原，拖动改的顺序真的存进设置。离屏运行，不碰游戏。"""
import ctypes
import gc
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

if os.name == 'nt':
    ctypes.windll.kernel32.SetErrorMode(0x8007)

from src import look
from src.daily_flow import daily_order

QT = all(importlib.util.find_spec(name) for name in ('PySide6', 'ok', 'numpy'))


class LookImports(unittest.TestCase):
    def test_components_have_no_import_cycle_even_inside_functions(self):
        from graphlib import TopologicalSorter
        from tests.test_architecture import ROOT, module_edges

        modules = dict(module_edges(path.relative_to(ROOT), path.read_bytes())
                       for path in (ROOT / 'src/look').glob('*.py'))
        graph = TopologicalSorter()
        for source, (_, edges) in modules.items():
            for _, target in edges:
                if not target.startswith('src.look.') and target != 'src.look':
                    continue
                # from src.look import shell 指向子模块，导入函数则指向定义它的模块。
                while target and target not in modules:
                    target = target.rpartition('.')[0]
                graph.add(source, target)
        graph.prepare()


@unittest.skipUnless(QT, '需要 OK 和 Qt')
class LookTests(unittest.TestCase):
    def test_white_edges_stay_white_with_the_strongest_grain(self):
        """纯白的边线加上最大的噪点不能绕回 0，不然白边上会冒黑点（浅色渐变、125% 缩放时每张卡片一个）。"""
        import numpy as np
        from PySide6.QtGui import QImage
        from src.look import glass
        glass._plate.cache_clear()
        self.addCleanup(glass._plate.cache_clear)
        with patch.object(glass, '_grain', lambda h, w: np.full((h, w), .999995, np.float32)):
            image = glass._plate(242, 64, 24, 'tile', 0, 1.25, '渐变', False)[1].toImage()
        image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
        solid = pixels[pixels[..., 3] > 250]
        self.assertGreater(len(solid), 100)
        self.assertGreater(solid[:, :3].min(), 200)

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from ok.ui.qt.kit import qss, theme
        from ok.ui.qt.kit.theme import DARK_TOKENS, LIGHT_TOKENS
        from ok.ui.qt.MainWindow import MainWindow
        from ok.ui.qt.tasks.tasks_page import TasksPage
        changes, after = look._patches()
        self.spots = [(qss, '_TEMPLATE'), (theme, 'accent'), (theme, 'color'), (TasksPage, '__init__'),
                      *((MainWindow, name) for name in ('__init__', 'add_page', 'remove_page', 'switch_to')),
                      *((owner, name) for owner, name, _ in (*changes, *after))]
        self.tokens = DARK_TOKENS, LIGHT_TOKENS
        self.before = self.state()
        self.addCleanup(lambda: look._undo and look.uninstall())

    def state(self):
        return [vars(owner).get(name) for owner, name in self.spots], [dict(tokens) for tokens in self.tokens]

    def assertUntouched(self):
        (spots, tokens), (old, colors) = self.state(), self.before
        for (owner, name), now, was in zip(self.spots, spots, old):
            self.assertIs(now, was, f'{getattr(owner, "__name__", owner)}.{name} 没有还原')
        self.assertEqual(tokens, colors)
        self.assertEqual((look._undo, look._wins, look._desks), ([], [], []))
        self.assertFalse(daily_order.shown)

    def test_original_interface_can_be_chosen_for_the_next_start(self):
        from ok.util.config import Config
        from ok.util.GlobalConfig import GlobalConfig
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(Config, 'config_folder', folder))
        self.assertTrue(look.wanted(folder))  # 没选过就是新界面
        saved = GlobalConfig([look.option()]).get_config(look.OPTION)
        self.assertTrue(saved[look.SWITCH] and look.wanted(folder))
        saved[look.SWITCH] = False  # 和在「设置」里关掉是同一个写法
        self.assertFalse(look.wanted(folder))
        saved[look.SWITCH] = True
        self.assertTrue(look.wanted(folder))
        Path(folder, look.OPTION + '.json').write_text('写坏了', encoding='utf-8')
        self.assertTrue(look.wanted(folder))

    def test_other_framework_version_is_left_alone(self):
        with patch.object(look, 'VERSION', '0.0.0'), patch.object(look, '_log') as log:
            self.assertFalse(look.install())
        log.assert_called_once()
        self.assertUntouched()

    def test_installation_preserves_component_order_in_both_groups(self):
        from src.look import pages, plates, popups, settings, shell
        expected = [part.patches() for part in (shell, settings, plates, popups, pages)]
        for actual, groups in zip(look._patches(), zip(*expected, strict=True), strict=True):
            self.assertEqual([(owner, name) for owner, name, _ in actual],
                             [(owner, name) for group in groups for owner, name, _ in group])

    def test_failure_half_way_restores_everything(self):
        changes, after = look._patches()
        seen = []

        def fail(_):
            seen.append(self.state())
            raise RuntimeError('接到一半')

        broken = [*changes, (changes[0][0], 'paintEvent', fail)]
        with patch.object(look, '_patches', return_value=(broken, after)), patch.object(look, '_log'):
            self.assertFalse(look.install())
        self.assertNotEqual(seen[0][0], self.before[0])  # 出错之前确实已经换了一批
        self.assertUntouched()

    def test_widgets_drawn_before_the_rollback_go_back_to_the_original(self):
        """Qt 会记住控件画过时用的函数。还原以后再画要走原来的，不能去找已经回收的，那样整个程序会崩。"""
        from PySide6.QtWidgets import QWidget
        seen = []

        class Box(QWidget):
            def paintEvent(self, _event):
                seen.append('原来的')

        look._undo.append(lambda: None)
        look._patch(Box, 'paintEvent', lambda old: lambda box, event: seen.append('新的'))
        box = Box()
        self.addCleanup(box.deleteLater)
        box.grab()
        self.assertEqual(set(seen), {'新的'})
        with patch.object(look, '_log'):
            look.uninstall()
        gc.collect()
        seen.clear()
        box.grab()
        self.assertEqual(set(seen), {'原来的'})

    def test_rollback_skips_deleted_widgets_and_keeps_reverse_order(self):
        from PySide6.QtWidgets import QWidget
        from shiboken6 import delete
        from src.look.shell import restore

        live, gone = QWidget(), QWidget()
        self.addCleanup(live.deleteLater)
        calls = []
        restore(live, lambda: calls.append('first'))
        restore(gone, lambda: calls.append('deleted'))
        restore(live, lambda: calls.append('last'))
        delete(gone)
        with patch.object(look, '_log'):
            look.uninstall()
            look.uninstall()
        self.assertEqual(calls, ['last', 'first'])
        self.assertUntouched()

    def test_header_shows_the_icon_of_the_program(self):
        from PySide6.QtGui import QColor, QIcon, QPixmap
        from ok.ui.qt.kit.window import KitWindow
        from src.look import shell
        window, picture = KitWindow(), QPixmap(64, 64)
        self.addCleanup(window.deleteLater)
        shell.portrait(window)
        for name in ('#c02030', '#2060c0'):
            picture.fill(QColor(name))
            window.setWindowIcon(QIcon(picture))
            shown = window.title_bar.icon_label.grab().toImage()
            self.assertEqual({shown.pixelColor(x, y).name() for x in (1, 18, 34) for y in (1, 18, 34)}, {name})

    def test_dragged_order_is_saved_and_can_be_undone(self):
        from ok import og
        from ok.ui.qt.tasks.tasks_page import TasksPage
        from ok.util.config import Config
        from src.tasks.DailyUnifiedTask import DailyUnifiedTask
        self.enterContext(patch.object(Config, 'config_folder', self.enterContext(TemporaryDirectory())))
        executor = MagicMock(paused=True, current_task=None, exclusive_owner=None, basic_options={})
        from tests.test_look_desk import MemoryPlans
        self.enterContext(patch('src.daily_flow.daily_plans.Plans', MemoryPlans))
        executor.current_job = None
        task = DailyUnifiedTask(executor=executor, app=None)
        task.load_config()
        task._enabled = False
        executor.onetime_tasks, executor.trigger_tasks, executor.onetime_task_queue = [task], [], []
        executor.active_trigger_task_count.return_value = 0
        device = MagicMock()
        device.get_preferred_device.return_value = dict(device='windows', connected=True, resolution='3840x2160')
        for key, value in dict(executor=executor, task_manager=None, app=SimpleNamespace(tr=lambda s: s),
                               config={'gui_title': 'ok-sp助手'}, device_manager=device).items():
            self.enterContext(patch.object(og, key, value, create=True))
        self.assertTrue(look.install())
        page = TasksPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.dispose)
        self.assertEqual(look._desks, [page])
        board = page.desk.board
        self.assertTrue({'声望奖励', '成就奖励'} <= {tile.key for tile in board.tiles})
        tile = next(tile for tile in board.tiles if tile.key == '邮件')
        mates, back = board.mates(tile), board.keep()
        others = [other.key for other in mates if other is not tile]
        board.shift(mates, mates.index(tile), 0 if mates.index(tile) else 1)
        board.told(tile, back)
        saved = daily_order.arranged(task.config)
        self.assertNotEqual(saved, list(daily_order.DEFAULT))
        self.assertEqual(task.config[daily_order.KEY], saved)
        self.assertEqual([key for key in saved if key in others], [key for key in daily_order.DEFAULT if key in others])
        back()
        self.assertEqual(daily_order.arranged(task.config), list(daily_order.DEFAULT))

    def test_style_load_keeps_legacy_background_key_and_falls_back(self):
        from ok.ui.qt.common.config import cfg
        from ok.ui.qt.kit import theme
        from ok.util.config import Config
        from src.look import style
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(Config, 'config_folder', folder))
        self.enterContext(patch.object(cfg, 'save'))
        self.enterContext(patch.object(cfg, 'theme_mode', cfg.theme_mode))
        self.enterContext(patch.dict(style.state, preset=style.PLAIN, saved=None))
        self.addCleanup(theme.set_theme, theme.mode)
        self.addCleanup(style.restore)
        Path(folder, 'look.json').write_text('{"background": "渐变"}', encoding='utf-8')
        style.load()
        self.assertEqual(style.preset(), style.BLEND)
        style.choose(style.PLAIN, False)
        self.assertEqual(style.state['saved']['background'], style.PLAIN)
        Path(folder, 'look.json').write_text('{"background": "不存在的预设"}', encoding='utf-8')
        style.load()
        self.assertEqual(style.preset(), style.PLAIN)
        self.assertIsInstance(hash(style.current()), int)

    def test_all_presets_define_complete_parseable_specs(self):
        from src.look import style
        expected_veils = {
            (style.PLAIN, True): (30, 32, 40, 70),
            (style.PLAIN, False): (250, 251, 255, 120),
            (style.BLEND, True): (17, 22, 36, 120),
            (style.BLEND, False): (250, 252, 255, 140),
        }
        expected_preview = {
            (style.PLAIN, True): (255, 255, 255, 34),
            (style.PLAIN, False): (233, 236, 244, 255),
            (style.BLEND, True): (255, 255, 255, 46),
            (style.BLEND, False): (255, 255, 255, 150),
        }
        self.assertEqual(len(style.PRESETS), 4)
        for label, preset_name, night in style.PRESETS:
            spec = style.spec(preset_name, night)
            self.assertEqual((spec.label, spec.preset, spec.dark), (label, preset_name, night))
            self.assertEqual(spec.sky is None, preset_name == style.PLAIN)
            for token_name in ('badge_ok', 'badge_none', 'control_base', 'chip_fill', 'veil', 'preview_body'):
                color = style.parse_color(spec.tokens[token_name])
                self.assertTrue(color.isValid(), f'{label}.{token_name}')
            veil = style.parse_color(spec.tokens['veil'])
            self.assertEqual((veil.red(), veil.green(), veil.blue(), veil.alpha()), expected_veils[preset_name, night])
            body = style.parse_color(spec.tokens['preview_body'])
            self.assertEqual((body.red(), body.green(), body.blue(), body.alpha()), expected_preview[preset_name, night])

    def test_controls_caches_and_geometry_follow_theme_changes_and_cleanup_safely(self):
        from dataclasses import replace
        from PySide6.QtWidgets import QApplication
        from shiboken6 import delete
        from ok.ui.qt.kit import theme
        from src.look import controls, style
        import sys
        errors = []
        self.enterContext(patch.object(sys, 'excepthook', lambda *args: errors.append(args)))
        old_preset, old_mode = style.preset(), theme.mode
        self.addCleanup(theme.set_theme, old_mode)
        self.addCleanup(style.state.update, preset=old_preset)
        self.addCleanup(controls.clear_caches)
        self.assertTrue(look.install())
        # 1. 颜色缓存随 style.fill() / 主题切换更新
        style.state['preset'] = style.PLAIN
        style.fill()
        theme.set_theme('dark')
        self.assertEqual(controls.tone('window').name(), '#000000')
        theme.set_theme('light')
        self.assertEqual(controls.tone('window').name(), '#ffffff')
        style.state['preset'] = style.BLEND
        style.fill()
        self.assertEqual(controls.tone('window').name(), '#d3e2f6')
        # 2. 字体度量缓存随主题字体族变化，且自绘控件重算几何
        pill = controls.Pill('glass', '主题切换测试')
        segments = controls.Segments(['一', '二二'])
        select = controls.Select(['默认选项'])
        stepper = controls.Stepper(10, 0, 99, 1)
        chips = controls.Chips(['选项甲', '选项乙'])
        controls.clear_caches()
        base_font = controls.font(13)
        base_pill_w = pill.width_.to
        alt_fonts = ('Consolas', 'Courier New', 'Microsoft YaHei UI')
        patched_specs = dict(style.SPECS)
        key = style.current()
        patched_specs[key] = replace(patched_specs[key], text_fonts=alt_fonts, title_fonts=alt_fonts)
        with patch.object(style, 'SPECS', patched_specs):
            theme.changed.emit()
            self.assertEqual(list(controls.font(13).families())[:1], ['Consolas'])
            self.assertNotEqual(controls.font(13).families(), base_font.families())
            self.assertGreater(pill.width_.to, 0)
            self.assertEqual(pill.width_.to, pill._need())
            self.assertEqual(segments.w.to, segments.edges[-1] + segments.pad)
            self.assertEqual(select.w.to, select._need())
            self.assertEqual(stepper.w.to, stepper._need())
            self.assertEqual(len(chips.spots), 2)
            # 若字体不同宽度改变，Pill 应同步更新目标宽度
            if controls.wide('主题切换测试', *pill.TEXT[pill.kind]) != 0:
                self.assertTrue(base_pill_w > 0)
        # 3. 控件销毁后触发 theme.changed 不抛 RuntimeError
        for widget in (pill, segments, select, stepper, chips):
            delete(widget)
        QApplication.processEvents()
        theme.changed.emit()
        self.assertEqual(errors, [], f'Unexpected slot errors: {errors!r}')

    def test_danger_button_disabled_style_distinguishes_from_enabled_across_presets(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication, QWidget
        from ok.ui.qt.common.config import cfg
        from ok.ui.qt.kit import Button, Card, theme
        from ok.ui.qt.kit.theme import contrast_ratio
        from src.look import style

        old_mode = theme.mode
        old_preset = style.state['preset']
        self.addCleanup(theme.set_theme, old_mode)
        self.addCleanup(style.state.update, preset=old_preset)
        self.enterContext(patch.object(cfg, 'save'))
        self.enterContext(patch.object(cfg, 'theme_mode', cfg.theme_mode))
        self.enterContext(patch.dict(style.state, saved=None))
        self.enterContext(patch.object(look, '_log'))
        self.assertTrue(look.install())

        root = QWidget()
        root.setObjectName('kitRoot')
        root.resize(320, 160)
        theme.install(root)
        self.addCleanup(root.deleteLater)
        self.addCleanup(root.close)
        card = Card(root)
        card.setGeometry(16, 16, 288, 128)
        enabled = Button('删除', 'trash', 'danger', 'small', parent=card)
        disabled = Button('删除', 'trash', 'danger', 'small', parent=card)
        disabled.setEnabled(False)
        enabled.setGeometry(20, 20, 96, 30)
        disabled.setGeometry(20, 72, 96, 30)

        def sample(button, image):
            pos = button.mapTo(root, QPoint(0, 0))
            bg = image.pixelColor(pos.x() + 4, pos.y() + button.height() // 2)
            lpos = button._text_label.mapTo(root, QPoint(0, 0))
            best = bg
            best_diff = -1
            for x in range(lpos.x(), lpos.x() + button._text_label.width()):
                for y in range(lpos.y(), lpos.y() + button._text_label.height()):
                    color = image.pixelColor(x, y)
                    diff = abs(color.red() - bg.red()) + abs(color.green() - bg.green()) + abs(color.blue() - bg.blue())
                    if diff > best_diff:
                        best_diff, best = diff, color
            return bg, best

        for label, preset, dark in style.PRESETS:
            with self.subTest(preset=label):
                style.choose(preset, dark)
                theme._apply(root)
                QApplication.processEvents()
                image = QImage(root.size(), QImage.Format_ARGB32)
                image.fill(style.parse_color(style.spec().tokens['window']))
                root.render(image)
                en_bg, en_txt = sample(enabled, image)
                dis_bg, dis_txt = sample(disabled, image)
                self.assertNotEqual(dis_bg, en_bg)
                self.assertNotEqual(dis_txt, en_txt)
                self.assertGreaterEqual(contrast_ratio(dis_txt, dis_bg), 4.0)


if __name__ == '__main__':
    unittest.main()
