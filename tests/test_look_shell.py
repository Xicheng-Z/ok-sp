"""打轴从导航首次打开，键盘能选方案和编辑步骤。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.test_look_settings import SettingsCase


class AxisShellTests(SettingsCase):
    def test_dock_opens_axis_and_keyboard_edits_the_selected_scheme(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QStackedWidget
        from ok.ui.qt.kit import NavigationView
        from ok.ui.qt.shell.lazy_page import LazyPage
        from ok.ui.qt.shell.nav_icons import nav_icon
        from src import axis_page
        from src.daily_flow.axis import Axis, Store, make
        from src.look import axis, plates, shell

        def press(widget, key):
            for kind in (QEvent.KeyPress, QEvent.KeyRelease):
                self.app.sendEvent(widget, QKeyEvent(kind, key, Qt.NoModifier))

        store = Store(Path(self.enterContext(TemporaryDirectory())) / '轴')
        for name in ('A', 'B'):
            store.save(Axis(name, ('灰姑娘',), (), (make('switch', 1), make('attack'))))
        store.use('A')
        win = self.win
        self.page.hide()
        win.resize(1600, 800)
        win.navigation = NavigationView()
        win.navigation.add_section('run', '运行')
        win.navigation.add_item('ok_sp_axis', '打轴', nav_icon('file'), 'run')
        lazy = LazyPage(lambda: axis_page.build_page(store))
        lazy.setObjectName('ok_sp_axis')
        win._pages = {'ok_sp_axis': lazy}
        win.stack = QStackedWidget()
        win.layout().addWidget(win.stack)
        win.stack.addWidget(self.page)
        win.stack.addWidget(lazy)
        win.switch_to = win.stack.setCurrentWidget
        win.dock = shell.Dock(win)
        win.dock.sync()
        with patch.object(shell, 'animations', return_value=False):
            win.dock.pick('打轴')
        self.step(1)
        self.assertTrue(lazy.is_built())
        page = lazy.page()
        view = page.findChild(axis.View)
        self.assertTrue(view.isVisible())
        for card in (view.editor_card, view.action_card):
            self.assertIs(plates.canvas(card), lazy)
            self.assertTrue(card.property(plates.PLATE))
            self.assertLessEqual(card.width(), 1100)
        view.strip.setFocus()
        press(view.strip, Qt.Key_Right)
        press(view.strip, Qt.Key_Return)
        self.step(1)
        self.assertEqual(page.active, 'B')
        loop = page.boards['loop']
        loop.setFocus()
        press(loop, Qt.Key_Right)
        press(loop, Qt.Key_Return)
        self.step(1)
        self.assertTrue(view.pop.on)
        press(view.pop, Qt.Key_Escape)
        self.step(1)
        self.assertTrue(loop.hasFocus())
