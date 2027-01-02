"""Batch 2 新界面交互与生命周期回归测试（B5/B6/B7/B8/B11）。离屏运行。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.look.motion import Clock, clock
from tests.test_look import QT


@unittest.skipUnless(QT, '需要 OK 和 Qt')
class LookUiGuardDeskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_look_desk import DeskTests
        DeskTests.setUpClass()
        cls.app = DeskTests.app

    def setUp(self):
        from tests.test_look_desk import DeskTests
        DeskTests.setUp(self)

    def _daily_desk(self):
        self.page.select_task(self.daily)
        self.app.processEvents()
        clock.settle()
        return self.page.desk

    def test_b5_restore_unfolded_external_card_only_resets_that_task(self):
        """B5：展开旅馆等独立任务子卡后点恢复默认，只重置该任务，不动整套日常。"""
        desk = self._daily_desk()
        self.daily.config['邮件'] = False
        self.daily.config['希尔伯特旅馆'] = True
        default_runs = self.hotel.default_config['刷取次数']
        self.hotel.config['刷取次数'] = default_runs + 2

        hotel_tile = next(t for t in desk.board.tiles if t.key == '希尔伯特旅馆')
        desk.unfold(hotel_tile)
        self.app.processEvents()
        clock.settle()

        desk.restore()
        self.app.processEvents()

        self.assertEqual(self.hotel.config['刷取次数'], default_runs)
        self.assertIs(self.daily.config['邮件'], False)
        self.assertIs(self.daily.config['希尔伯特旅馆'], True)

        desk.take_back()
        self.app.processEvents()
        self.assertEqual(self.hotel.config['刷取次数'], default_runs + 2)
        self.assertIs(self.daily.config['邮件'], False)

    def test_b5_restore_unfolded_daily_subcard_only_resets_that_card_keys(self):
        """B5：展开日常自有子卡（如每日送礼）后点恢复默认，只重置该卡配置，不动其他日常项。"""
        from src.daily_flow.modules import gift_plan as gift

        desk = self._daily_desk()
        self.daily.config['邮件'] = False
        default_people = self.daily.default_config[gift.PEOPLE]
        self.daily.config[gift.PEOPLE] = default_people + 3

        gift_tile = next(t for t in desk.board.tiles if t.key == gift.ENABLED)
        desk.unfold(gift_tile)
        self.app.processEvents()
        clock.settle()

        desk.restore()
        self.app.processEvents()

        self.assertEqual(self.daily.config[gift.PEOPLE], default_people)
        self.assertIs(self.daily.config['邮件'], False)

    def test_b5_undo_blocked_when_daily_or_target_task_starts_or_queues(self):
        """B5 复审边界：恢复默认后目标任务或日常开始运行/排队，点撤销或直接触发回调都不覆盖配置。"""
        from src.daily_flow import consumption_plan as cp

        desk = self._daily_desk()
        self.daily.config[cp.ALLOW] = True
        train_tile = next(t for t in desk.board.tiles if t.key == cp.AUTO)
        desk.unfold(train_tile)
        self.app.processEvents()
        clock.settle()

        desk.restore()
        self.app.processEvents()
        self.assertIs(self.daily.config[cp.ALLOW], False)
        self.assertIsNotNone(desk.undone)
        saved_back = desk.undone

        # 日常进入排队后，点撤销按钮与直接调用 back 均被拦截，不得写回授权开关
        self.daily.executor.onetime_task_queue.append(self.daily)
        try:
            desk.undo.click()
            self.app.processEvents()
            self.assertIs(self.daily.config[cp.ALLOW], False)
            self.assertEqual(desk.sub.now, '任务运行中，无法撤销')

            self.assertIs(saved_back(), False)
            self.assertIs(self.daily.config[cp.ALLOW], False)
        finally:
            self.daily.executor.onetime_task_queue.clear()

        # 独立子任务（旅馆）自身开始运行后，撤销同样被拦截
        desk.fold()
        self.app.processEvents()
        clock.settle()
        default_runs = self.hotel.default_config['刷取次数']
        self.hotel.config['刷取次数'] = default_runs + 2
        hotel_tile = next(t for t in desk.board.tiles if t.key == '希尔伯特旅馆')
        desk.unfold(hotel_tile)
        self.app.processEvents()
        clock.settle()

        desk.restore()
        self.app.processEvents()
        self.assertEqual(self.hotel.config['刷取次数'], default_runs)
        hotel_back = desk.undone
        self.assertIsNotNone(hotel_back)

        self.hotel._enabled = True
        self.hotel.running = True
        try:
            desk.undo.click()
            self.app.processEvents()
            self.assertEqual(self.hotel.config['刷取次数'], default_runs)
            self.assertEqual(desk.sub.now, '任务运行中，无法撤销')

            self.assertIs(hotel_back(), False)
            self.assertEqual(self.hotel.config['刷取次数'], default_runs)
        finally:
            self.hotel.running = False
            self.hotel._enabled = False

    def test_b6_weekly_full_page_first_count_enables_mode(self):
        """B6：重案回顾在「更多设置」整页首次填次数时，应自动联动切换消耗方式。"""
        from src.daily_flow import consumption_plan as cp

        desk = self._daily_desk()
        self.daily.config[cp.WEEK_MODE_KEY] = cp.MODE_NONE
        for key in cp.WEEK_COUNT_KEYS.values():
            self.daily.config[key] = 0

        weekly_tile = next(t for t in desk.board.tiles if t.key == '自动重案回顾')
        desk.unfold(weekly_tile)
        self.app.processEvents()
        clock.settle()

        first_count_key = next(iter(cp.WEEK_COUNT_KEYS.values()))
        self.daily.config[first_count_key] = 1
        desk.cards.body.edited(first_count_key)
        self.app.processEvents()

        self.assertEqual(self.daily.config[cp.WEEK_MODE_KEY], cp.MODE_ALL)
        self.assertTrue(cp.weekly_plan(self.daily.config).ok)

    def test_b8_alt_arrow_on_unpicked_tile_does_not_raise(self):
        """B8：日常未选卡片按 Alt+方向键不应抛 ValueError，也不改变顺序。"""
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        desk = self._daily_desk()
        board = desk.board
        unpicked = next(t for t in board.tiles if not board.picked(t))
        before_order = list(board.order)
        board.focus = unpicked

        for key in (Qt.Key_Right, Qt.Key_Left, Qt.Key_Up, Qt.Key_Down):
            self.app.sendEvent(board, QKeyEvent(QEvent.KeyPress, key, Qt.AltModifier))
            self.app.processEvents()

        self.assertEqual(board.order, before_order)
        self.assertIs(board.focus, unpicked)

    def test_b11_more_button_unregisters_springs_on_destroy(self):
        """B11：小窗点「更多设置」销毁后，按钮弹簧已注销，后续时钟步进不触碰已删除 C++ 对象。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        desk = self._daily_desk()
        weekly_tile = next(t for t in desk.board.tiles if t.key == '自动重案回顾')
        desk.open_sheet(desk.board, weekly_tile, 1.0)
        self.app.processEvents()
        clock.settle()

        sheet = desk.sheet
        self.assertIsNotNone(sheet)
        self.assertIsNotNone(sheet.all)
        more_btn = sheet.all
        over_spring, held_spring, grow_spring = more_btn.over, more_btn.held, sheet.grow

        center = QPointF(more_btn.rect().center())
        press = QMouseEvent(QEvent.MouseButtonPress, center, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        release = QMouseEvent(QEvent.MouseButtonRelease, center, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        self.app.sendEvent(more_btn, press)
        self.app.sendEvent(more_btn, release)
        self.app.processEvents()

        self.assertNotIn(over_spring, clock.moving)
        self.assertNotIn(held_spring, clock.moving)
        self.assertNotIn(grow_spring, clock.moving)
        self.assertEqual(over_spring.heard, [])
        self.assertEqual(held_spring.heard, [])
        self.assertEqual(grow_spring.heard, [])

        deleted_errors = []
        orig_safe = Clock._safe

        def spy_safe(call):
            try:
                return call()
            except RuntimeError as err:
                if 'already deleted' in str(err):
                    deleted_errors.append(str(err))
                    return None
                raise

        with patch.object(Clock, '_safe', staticmethod(spy_safe)):
            for _ in range(10):
                clock.step(1 / 60)
                self.app.processEvents()
        self.assertEqual(deleted_errors, [])
        self.assertIs(Clock._safe, orig_safe)


@unittest.skipUnless(QT, '需要 OK 和 Qt')
class LookUiGuardAdvancedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_look_settings import SettingsCase
        SettingsCase.setUpClass()
        cls.app = SettingsCase.app

    def setUp(self):
        from tests.test_look_settings import SettingsCase
        SettingsCase.setUp(self)

    def open_page(self):
        from tests.test_look_settings import SettingsCase
        return SettingsCase.open_page(self)

    def test_b7_shared_budget_respects_home_lock(self):
        """B7：日常运行/锁定期间，高级设置中的共享预算禁止修改。"""
        from ok import ConfigOption, og
        from ok.util.GlobalConfig import GlobalConfig
        from src import combat_preferences as prefs, task_settings
        from src.daily_flow import reward_budget as budget
        from src.look.advanced import Advanced, BUDGET_KEYS, Group
        from src.look.desk_meta import TIME
        from src.task_registry import MAP_ACCESS

        store = GlobalConfig([
            ConfigOption(task_settings.COMBAT_SECTION, prefs.DEFAULTS.copy(), config_type={}),
            ConfigOption(task_settings.MAP_SECTION, {MAP_ACCESS: []}, config_type={
                MAP_ACCESS: {'type': 'multi_selection', 'options': ['自动悬赏']}}),
        ])
        daily = type('DailyUnifiedTask', (), {})()
        daily.default_config = {**budget.DEFAULTS, TIME: 900, '保存执行报告': True}
        daily.config = {**daily.default_config, budget.TRIP_ENABLED: True, budget.TRIP_LIMIT: 120}
        daily.config_type = budget.CONFIG_TYPE
        og.executor.global_config = store
        og.executor.get_all_tasks.return_value = [daily]

        locked_state = {'on': True}
        fake_desk = SimpleNamespace(locked=lambda: locked_state['on'], daily_task=daily,
                                    board=None, edited=lambda *_: None)
        page = Advanced(SimpleNamespace(dock=SimpleNamespace(desk=lambda: fake_desk)))
        self.addCleanup(page.deleteLater)
        page.resize(740, 720)
        page.show()
        self.app.processEvents()

        play = page.scroll.widget().findChildren(Group)[0]
        budget_fields = [f for f in play.fields if f.key in BUDGET_KEYS]
        self.assertTrue(budget_fields)
        for field in budget_fields:
            self.assertFalse(field.isEnabled())

        locked_state['on'] = False
        page.open()
        self.app.processEvents()
        play = page.scroll.widget().findChildren(Group)[0]
        toggle_field = next(f for f in play.fields if f.key == budget.TRIP_ENABLED)
        limit_field = next(f for f in play.fields if f.key == budget.TRIP_LIMIT)
        self.assertTrue(toggle_field.isEnabled())

        locked_state['on'] = True
        toggle_field._write(False)
        limit_field._write(60)
        self.app.processEvents()

        self.assertIs(daily.config[budget.TRIP_ENABLED], True)
        self.assertEqual(daily.config[budget.TRIP_LIMIT], 120)
        self.assertFalse(toggle_field.isEnabled())
        self.assertFalse(limit_field.isEnabled())

        # 任务结束后无需重开页面，收到任务结束信号即可自动恢复可编辑并正常写入
        from ok.core.events import communicate
        locked_state['on'] = False
        communicate.task_done.emit(daily)
        self.app.processEvents()

        self.assertTrue(toggle_field.isEnabled())
        self.assertTrue(limit_field.isEnabled())
        toggle_field.control.click()
        self.app.processEvents()
        self.assertIs(daily.config[budget.TRIP_ENABLED], False)
