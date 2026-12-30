"""打轴页的鼠标操作、存盘和还原。离屏运行，不启动任务。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from src import look
from src.daily_flow.axis import Axis, Store, dump, make
from tests.test_look_settings import SettingsCase, QT

if QT:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent


TEAM = ('灰姑娘', '考狄莱', '馨西亚二世', '库拉蒂')
SAMPLE = Axis('日常', TEAM, (make('switch', 1), make('ultimate')),
              (make('switch', 1), make('skill'), make('attack'), make('switch', 2), make('finish')))


class AxisTests(SettingsCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.win.hide)
        self.win.resize(1200, 800)
        self.page.hide()
        self.store = Store(Path(self.enterContext(TemporaryDirectory())) / '轴')
        self.task = SimpleNamespace(enabled=False, config={'谁来打': '只提醒，我自己打'})

    def build(self, sample=SAMPLE, classic=False):
        from src import axis_page
        from src.look import axis, pages
        self.store.use(self.store.save(sample))
        self.original = self.store._file(sample.name).read_bytes()
        self.page = page = axis_page.build_page(self.store)
        page.task = lambda: self.task
        self.win.layout().addWidget(page)
        self.win._pages = {'打轴': page}
        self.loop, self.opening = page.boards['loop'], page.boards['opening']
        self.palette = page.palette_tiles
        if not classic:
            pages.added(self.win)
            self.view = page.findChild(axis.View)
        self.step(1)
        self.step(1)

    def saved(self):
        return self.store.load(self.page.axis.name, draft=True)

    def key_click(self, widget, key):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            self.app.sendEvent(widget, QKeyEvent(kind, key, Qt.NoModifier))

    def mouse(self, widget, kind, pos):
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
        self.app.sendEvent(widget, QMouseEvent(kind, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
                                               button, buttons, Qt.NoModifier))

    def click(self, widget, at=None):
        self.assertTrue(widget.isVisible() and widget.isEnabled())
        pos = at if at is not None else widget.rect().center()
        self.mouse(widget, QEvent.MouseButtonPress, pos)
        self.mouse(widget, QEvent.MouseButtonRelease, pos)
        self.step(1)

    def edit(self, index):
        self.click(self.loop, self.loop.cell(index).center().toPoint())
        pop = self.view.pop
        self.assertTrue(pop and pop.on and pop.body.isVisible())
        self.assertEqual((pop.key, pop.i), ('loop', index))
        return pop

    def escape(self):
        self.key_click(self.view.pop, Qt.Key_Escape)
        self.step(1)
        self.assertFalse(self.view.pop and self.view.pop.on)

    def choose(self, control, index):
        x = round(control.width() * (index + .5) / len(control.options))
        self.click(control, QPoint(x, control.height() // 2))

    def row(self, menu, i):
        y = menu.box.top() + menu.PAD + (i + .5) * menu.ROW - menu.slide.x
        self.click(menu, QPoint(round(menu.box.center().x()), round(y)))

    def test_edit_close_link_and_delete(self):
        self.build()
        pop = self.edit(1)
        self.click(pop.skip)
        self.click(pop, QPoint(5, 5))
        self.assertFalse(self.view.pop and self.view.pop.on)
        self.assertTrue(self.saved().loop[1].optional)
        cell = self.loop.cell(2)
        gap = QPoint(round(cell.left()) - 4, round(cell.center().y()))
        for linked in (True, False):
            self.click(self.loop, gap)
            self.assertEqual(self.saved().loop[2].joined, linked)
            self.assertFalse(self.view.pop and self.view.pop.on)
        self.edit(2)
        self.escape()
        self.click(self.edit(2).off)
        self.assertEqual(self.saved().loop[2:], SAMPLE.loop[3:])
        before = self.saved().loop
        self.click(self.palette, self.palette.cell(4).center().toPoint())
        self.assertEqual(self.saved().loop, before[:3] + (make('skill'),) + before[3:])

    def test_menu_consumes_first_cell_click(self):
        self.build()
        self.click(self.view.dots)
        self.assertTrue(self.view.menu_open())
        self.click(self.loop, self.loop.cell(1).center().toPoint())
        self.assertFalse(self.view.menu_open() or self.view.pop)
        self.assertEqual(self.loop.selected, -1)
        self.edit(1)

    def drag(self, source, i, target, j):
        from src import axis_local
        before = self.saved()
        path = self.store._file(before.name)
        original = path.read_bytes()
        picked = source.steps[i]
        start = source.cell(i).center().toPoint()
        dest = source.mapFromGlobal(target.mapToGlobal(target.cell(j).center().toPoint())) if target else QPoint(-80, -80)
        with patch.object(axis_local, 'edit', wraps=axis_local.edit) as write:
            self.mouse(source, QEvent.MouseButtonPress, start)
            for pos in ((start + dest) / 2, dest):
                self.mouse(source, QEvent.MouseMove, pos)
                self.step(.1)
                ghost = self.view.drag.ghost
                self.assertTrue(ghost and ghost.isVisible())
                center = ghost.mapToGlobal(ghost.rect().center())
                self.assertLessEqual((center - source.mapToGlobal(pos)).manhattanLength(), 3)
                write.assert_not_called()
                self.assertEqual(path.read_bytes(), original)
            if target:
                self.assertEqual(target.gap, j)
                self.assertEqual(self.view.drag.ghost.step, picked)
                expected = list(before.loop if target is self.loop else before.opening)
                if source is target:
                    expected.pop(i)
                expected.insert(j, picked)
                self.assertEqual(target.steps, tuple(expected))
            self.mouse(source, QEvent.MouseButtonRelease, dest)
            self.step(1)
            self.assertEqual(write.call_count, int(target is not None))
        self.assertIsNone(self.view.drag.ghost)
        if not target:
            self.assertEqual(path.read_bytes(), original)

    def test_drag_reorders_once_on_release(self):
        self.build()
        steps = SAMPLE.loop
        self.drag(self.loop, 1, self.loop, 3)
        self.assertEqual(self.saved().loop, steps[:1] + steps[2:4] + steps[1:2] + steps[4:])

    def test_palette_drag_inserts_in_middle(self):
        self.build()
        self.drag(self.palette, 8, self.loop, 2)
        self.assertEqual(self.saved().loop, SAMPLE.loop[:2] + (make('wait'),) + SAMPLE.loop[2:])

    def test_drag_from_loop_to_opening(self):
        self.build()
        self.drag(self.loop, 2, self.opening, 1)
        self.assertEqual(self.saved().opening, SAMPLE.opening[:1] + SAMPLE.loop[2:3] + SAMPLE.opening[1:])
        self.assertEqual(self.saved().loop, SAMPLE.loop[:2] + SAMPLE.loop[3:])

    def test_drop_outside_cancels(self):
        self.build()
        for source in (self.loop, self.palette):
            self.drag(source, 1, None, 0)
            self.assertEqual(self.saved(), SAMPLE)
            self.assertEqual(self.loop.steps, SAMPLE.loop)
            self.assertEqual(self.loop.gap, -1)


    def test_attack_units_and_interrupt(self):
        from src import axis_cells
        from src.daily_flow.axis import describe, how
        self.build(replace(SAMPLE, loop=(make('switch', 1), replace(make('attack'), seconds=1.5))))
        pop = self.edit(1)
        box = pop.body.geometry()
        self.assertEqual(pop.how.options, ['普通', '蓄力'])
        self.assertEqual(pop.after.current, 0)
        for choice in (1, 0, 1, 0):
            with patch.object(axis_cells, 'paint_tile', wraps=axis_cells.paint_tile) as draw:
                self.choose(pop.count, choice)
                self.win.grab()
            self.assertEqual(pop.body.geometry(), box)
            self.assertEqual((pop.time.isVisible(), pop.taps.isVisible()), (not choice, bool(choice)))
            step = self.saved().loop[1]
            self.assertEqual((step.seconds, step.taps), (0, 2) if choice else (1.3, 0))
            self.assertTrue(any(c.args[2] == step for c in draw.call_args_list))
            for line in (how(step), describe(step), dump(self.saved())):
                self.assertNotIn('秒' if choice else '下', line)
        for choice in (1, 0):
            self.choose(pop.after, choice)
            self.assertEqual(self.saved().loop[1].counts, choice)

    def test_recorded_attack_and_gauge(self):
        recorded = replace(make('attack'), seconds=1.5, taps=4, counts=3)
        self.build(replace(SAMPLE, loop=(make('switch', 1), make('gauge'), recorded)))
        path = self.store._file(SAMPLE.name)
        original = b'# legacy\n' + self.original
        path.write_bytes(original)
        self.page.reload()
        self.assertIsNone(self.edit(1).how)
        self.escape()
        pop = self.edit(2)
        self.assertEqual((pop.count.current, pop.time.value, pop.after.current), (0, 1.5, -1))
        self.assertFalse(pop.taps.isVisible())
        self.assertIn(('被打断后', '第 3 下起算数', pop.after, True), pop.rows())
        self.escape()
        self.assertEqual(path.read_bytes(), original)
        pop = self.edit(2)
        self.click(pop.time, QPoint(pop.time.width() - 10, 18))
        self.assertEqual(self.saved().loop[2], replace(recorded, seconds=1.55, taps=0))
        self.choose(pop.after, 1)
        self.assertEqual(self.saved().loop[2].counts, 1)

    def test_classic_count_without_seconds(self):
        with patch.object(look, '_log'):
            look.uninstall()
        self.build(replace(SAMPLE, loop=(make('switch', 1), replace(make('attack'), seconds=0, taps=4))), classic=True)
        self.click(self.loop, self.loop.cell(1).center().toPoint())
        self.assertTrue(self.page.taps.isVisible())
        self.assertFalse(self.page.seconds.isVisible() or self.page.seconds_label.isVisible())

    def test_attack_modes_and_carry_round_trip(self):
        self.build()
        pop = self.edit(2)
        self.assertEqual(pop.how.options, ['普通', '蓄力'])
        self.choose(pop.how, 1)
        charged = self.saved()
        self.assertEqual(charged.loop[2].kind, 'charge')
        self.click(pop.carry)
        self.assertEqual(self.saved().loop[2:6], (make('hold'), make('switch', 2),
                         replace(make('wait'), seconds=charged.loop[2].seconds), make('release')))
        self.click(pop.carry)
        self.assertEqual(self.saved(), charged)
        self.choose(pop.how, 0)
        self.assertEqual(self.saved().loop[2].kind, 'attack')

    def test_legacy_hold_release_and_dodge_are_read_only_on_open(self):
        old = replace(SAMPLE, loop=(make('switch', 1), make('hold'), make('switch', 2),
                                    make('wait'), make('release'), make('dodge')))
        self.build(old)
        path = self.store._file(old.name)
        self.assertEqual(path.read_bytes(), self.original)
        original = b'# legacy\n' + self.original
        path.write_bytes(original)
        self.page.reload()
        for i in (1, 4):
            pop = self.edit(i)
            self.assertEqual(pop.how.options[pop.how.current], '蓄力')
            self.assertTrue(pop.carry.isVisible() and pop.carry.isChecked())
            self.escape()
        pop = self.edit(5)
        self.assertEqual(pop.step.kind, 'dodge')
        self.assertIsNone(pop.how)
        self.assertFalse(pop.carry.isVisible())
        self.escape()
        self.assertEqual(path.read_bytes(), original)

    def test_program_only_shows_existing_notes(self):
        self.build(replace(SAMPLE, loop=SAMPLE.loop[:-1] + (replace(make('finish'), note='等黄圈'),)))
        self.assertTrue(self.edit(1).note.isVisible())
        self.escape()
        self.choose(self.view.who, 1)
        self.assertEqual(self.task.config['谁来打'], '程序打')
        self.assertFalse(self.edit(1).note.isVisible())
        self.escape()
        note = self.edit(4).note
        self.assertTrue(note.isVisible())
        self.assertEqual(note.text(), '等黄圈')

    def test_rename_change_team_and_select_other_scheme(self):
        from src import axis_local
        self.store.save(replace(SAMPLE, name='另一套'))
        self.build()
        v = self.view
        self.click(v.name)
        v.name.edit.setText('周常')
        self.key_click(v.name.edit, Qt.Key_Return)
        self.step(1)
        self.assertEqual(axis_local.selected(self.store), '周常')
        self.assertNotIn(SAMPLE.name, self.store.names())
        self.click(v.faces)
        pick = v.pop.picks[0]
        self.click(pick)
        index = next(i for i, name in enumerate(pick.options) if i and name not in TEAM)
        self.row(pick.menu, index)
        self.assertEqual(self.store.load('周常').team, (pick.options[index], *TEAM[1:]))
        self.escape()
        other = next(t for t in v.strip.cards if t.name == '另一套')
        self.click(v.strip, other.rect().center().toPoint())
        self.assertEqual((self.page.active, axis_local.selected(self.store)), ('另一套', '另一套'))

    def test_add_by_paste_reference_and_blank(self):
        from src.look.axis import Choices
        self.build()
        strip = self.view.strip
        pasted = replace(SAMPLE, name='朋友发的', loop=SAMPLE.loop[:2])
        with patch.object(type(self.app), 'clipboard', return_value=SimpleNamespace(text=lambda: dump(pasted))):
            for i in (2, 3, 5):
                names = self.store.names()
                self.click(strip, strip.add.rect().center().toPoint())
                menu, = [m for m in self.win.findChildren(Choices) if m.isVisible()]
                self.row(menu, i)
                self.assertEqual(set(self.store.names()) - set(names), {self.page.axis.name})
                saved = self.saved()
                if i == 2:
                    self.assertEqual(saved, pasted)
                elif i == 3:
                    self.assertIn('参考', saved.name)
                    self.assertEqual(saved.team, TEAM)
                    self.assertTrue(saved.loop)
                else:
                    self.assertFalse(saved.steps or saved.team)

    def test_current_scheme_scrolls_into_view(self):
        for i in range(16):
            self.store.save(replace(SAMPLE, name=f'{i:02}'))
        self.build()
        strip = self.view.strip
        tile = next(t for t in strip.cards if t.name == self.page.active)
        self.assertGreater(strip.shift.x, 0)
        self.assertGreaterEqual(tile.rect().left(), 0)
        self.assertLessEqual(tile.rect().right(), strip.add.rect().left())

    def check_classic(self):
        page = self.page
        self.assertTrue(page.scroll.isVisible())
        self.assertEqual(self.palette.steps, tuple(
            [make(kind, i) for kind in ('switch', 'ambush') for i in range(1, 5)] +
            [make(kind) for kind in ('skill', 'hold_skill', 'ultimate', 'finish', 'attack', 'charge',
                                     'hold', 'release', 'gauge', 'dodge', 'wait')]))
        for widget in (self.loop, self.opening, self.palette, page.new_button, page.record_button,
                       page.copy_button, page.in_button, page.out_button, page.help_button, page.delete_button):
            self.assertTrue(page.scroll.isAncestorOf(widget) and widget.isVisible())
        self.assertFalse({'fill', 'cell'} & vars(self.palette).keys())
        for board in page.boards.values():
            self.assertFalse({'cell', 'draw', 'link', 'gap', 'paintEvent'} & vars(board).keys())
        self.click(self.loop, self.loop.cell(1).center().toPoint())
        self.click(page.right_button)
        self.assertEqual(self.saved().loop[2].kind, 'skill')
        self.click(page.left_button)
        self.assertEqual(self.saved(), SAMPLE)
        self.click(page.drop_button)
        self.assertEqual(self.saved().loop, SAMPLE.loop[:1] + SAMPLE.loop[2:])

    def test_classic_from_start(self):
        with patch.object(look, '_log'):
            look.uninstall()
        self.build(classic=True)
        self.check_classic()

    def test_uninstall_while_editing_restores_classic(self):
        self.build()
        self.edit(1)
        with patch.object(look, '_log'):
            look.uninstall()
        self.step(1)
        self.check_classic()
