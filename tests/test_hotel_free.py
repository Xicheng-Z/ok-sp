"""退房后的小大厅。只替换读字、切页和输入，红点、按钮、奖励和记录走真实逻辑。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from src.daily_flow import failure, stop_outcome
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.contracts import ModuleStatus
from src.daily_flow.journal import ActionJournal, list_pending_records
from src.daily_flow.modules import hotel_entry, hotel_free as free
from src.daily_flow.modules.hotel_free import POINTS, WEEKLY
from src.daily_flow.orchestrator import DailyOrchestrator
from tests.test_daily_flow import FakeModule


GOLD = (130, 190, 225)
CELLS = {WEEKLY: (737, 503), POINTS: (326, 834)}
PLATES = {'辉煌岁月': (1115, 947, 1350, 1011), '窃语与秘辛': (1416, 873, 1651, 937), '摩登时代': (1628, 772, 1863, 836)}
KEYS = {'辉煌岁月': (1080, 981), '窃语与秘辛': (1381, 907), '摩登时代': (1593, 806)}  # 牌子左边的钥匙牌


class LobbyTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.journal = ActionJournal(folder / 'daily-pending.json', folder / 'estate-pending.txt')
        self.task = NS(config={}, sleep=lambda n: None)
        self.native = NS(point=None, click_client=self.click)
        self.here, self.dots, self.actions = 'lobby', set(), []
        self.level = '辉煌岁月'
        self.mode, self.popups, self.hint, self.flash, self.slide = '', 0, '点击空白区域关闭', 0, []
        self.enterContext(patch.object(hotel_entry, '_text', self.text))
        self.enterContext(patch.object(free, '_text', self.text))

    def text(self, frame, task, box):
        if self.here == 'level':
            return {free.HEADER: f'希尔伯特旅馆{self.level}层级', (1430, 97, 1650, 138): self.level+'层级',
                    (1539, 953, 1742, 1026): '登记入住'}.get(box, '')
        if self.here == 'lobby':
            return {free.HEADER: '希尔伯特旅馆', **{plate: name+'层级' for name, plate in PLATES.items()},
                    (72, 285, 235, 356): '每周报酬', (69, 385, 185, 436): 'Lv.7'}.get(box, '')
        if self.here == 'got':
            return {free.gift_ui.GOT_AREA: '已获得', free.gift_ui.GOT_HINT_AREA: self.hint}.get(box, '')
        return {(568, 311, 793, 377): '每周报酬', free.HEADER: '积分兑换',
                (1540, 734, 1663, 779): '' if self.mode == 'partial' else '功绩进度',
                (255, 579, 416, 636): '积分等级'}.get(box, '')

    def read(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        if self.flash:
            self.flash -= 1
            return frame
        if self.here == 'got':
            frame[225:245, 915:1005] = GOLD
            return frame
        if self.here in ('level', POINTS):
            frame[47:56, 1832:1842] = frame[63:72, 1862:1870] = frame[76:80, 1831:1859] = GOLD
        elif self.here in (WEEKLY, 'lobby'):
            for y in (48, 64):
                for x in (1834, 1847):
                    frame[y:y+8, x:x+8] = GOLD
        if self.here == 'lobby':
            frame[50:65, 120:260] = 210
            for name, point in [('会员特权', (181, 186)), (WEEKLY, (177, 290)), (POINTS, (137, 395))]:
                if name in self.dots:
                    cv2.circle(frame, point, 7, (30, 70, 245), -1)
        if self.here in CELLS:
            x, y = CELLS[self.here]
            radius = 52 if self.here == WEEKLY else 62
            if self.here == WEEKLY:
                frame[405:421, x-56:x+56] = GOLD
            else:
                x += self.slide.pop(0) if self.slide else 0
                for left, right in ((x-206, x-82), (x-62, x+62), (x+82, x+119)):  # 前一格已到，后一格只到三成
                    frame[902:925, left:right] = GOLD
                frame[906:920, x-14:x+14] = frame[906:920, x-158:x-130] = (40, 40, 40)
            if self.here in self.dots:
                frame[y-radius:y-radius+3, x-radius:x-10] = GOLD
                frame[y+radius-3:y+radius, x+8:x+radius] = GOLD
            else:
                frame[y-10:y+10, x-12:x+12] = (80, 210, 160)
        return frame

    def click(self, label, point, check):
        self.native.point = None
        check()
        self.native.point = point
        if self.mode == 'focus' and point in CELLS.values():
            self.away = True
        if self.mode == 'changed' and point in CELLS.values():
            self.here = 'other'
        if self.mode == 'flash':
            self.flash = 2
        if self.mode == 'long fade' and point in CELLS.values():
            self.flash = 13
        check()
        self.actions.append(point)
        if point == free.CORNER:
            self.assertIn(self.here, ('level', WEEKLY, POINTS))
            self.here = 'lobby'
        elif point in KEYS.values():
            self.assertEqual(self.here, 'lobby')
            self.here, self.level = 'level', next(name for name in KEYS if KEYS[name] == point)
        elif self.here == 'lobby':
            self.kind = {(130, 315): WEEKLY, (110, 420): POINTS}[point]
            self.assertIn(self.kind, self.dots)
            self.here = 'other' if self.mode == 'unknown' else self.kind
        elif self.here == 'got':
            self.assertEqual(point, (960, 991))
            self.popups -= 1
            if not self.popups:
                if self.mode != 'still':
                    self.dots.remove(self.kind)
                self.here = 'lobby' if self.mode == 'direct' else self.kind
        else:
            self.assertEqual(point, CELLS[self.kind])
            self.assertTrue(self.journal.for_module(self.kind).has_pending())
            if self.mode == 'no receipt':
                self.dots.remove(self.kind)
            elif self.mode != 'lost':
                self.here, self.popups = 'got', 2 if self.kind == WEEKLY else 1

    def collect(self):
        def guard():
            if getattr(self, 'away', False):
                raise RuntimeError('窗口失焦')
            self.journal.assert_clear()
        return free.collect(self.task, self.native, self.journal, self.read, guard)

    def test_empty_and_member_only_do_not_click(self):
        for self.dots in (set(), {'会员特权'}):
            self.assertIn('没有可领', self.collect())
            self.assertEqual(self.actions, [])

    def test_weekly_progress_reads_only_a_complete_fraction(self):
        frame = self.read()
        for text, expected in [('3000/3000', (3000, 3000)), ('1500/3000', (1500, 3000)),
                               ('0/3000', (0, 3000)), (None, None), ('', None), ('3000/', None),
                               ('3000/3O00', None), ('3000/3000积分', None)]:
            with self.subTest(text=text), patch.object(free, '_text', return_value=text) as read:
                self.assertEqual(free.weekly_reward_progress(frame, self.task), expected)
                read.assert_called_once_with(frame, self.task, (78, 331, 195, 358))

    def test_weekly_only_claim_leaves_points_and_member_alone(self):
        self.dots = {WEEKLY, POINTS, '会员特权'}
        self.assertIs(free.weekly_reward_has_red_dot(self.read()), True)
        note = free.collect(self.task, self.native, self.journal, self.read, self.journal.assert_clear, weekly_only=True)
        self.assertIn('每周报酬已领取', note)
        self.assertEqual(self.actions.count(CELLS[WEEKLY]), 1)
        self.assertIs(free.weekly_reward_has_red_dot(self.read()), False)
        self.assertEqual(self.dots, {POINTS, '会员特权'})
        self.assertFalse(list_pending_records(self.journal))

    def test_covered_dot_is_not_evidence_of_an_empty_lobby(self):
        frame = self.read()
        frame[290:294, 173:185] = (30, 70, 245)
        self.assertIsNone(free.lobby(frame, self.task))
        with patch.object(free, 'weekly_reward_progress', return_value=(3000, 3000)):
            self.assertIsNone(free.full_weekly_reward(frame, self.task))

    def test_full_progress_requires_lobby_and_minimum_target(self):
        frame = self.read()
        with patch.object(free, 'weekly_reward_progress', return_value=(550, 500)):
            self.assertEqual(free.full_weekly_reward(frame, self.task), (550, 500, False))
            frame[29:98, 100:297] = 0
            self.assertIsNone(free.full_weekly_reward(frame, self.task))

    def test_unreached_or_missing_gold_border_cannot_be_claimed(self):
        self.here, self.dots = POINTS, {POINTS}
        frame = self.read()
        frame[900:927, 336:390] = 0
        self.assertFalse(free.rewards(frame, POINTS)[0])
        frame = self.read()
        frame[765:790, 256:326] = 0
        self.assertFalse(free.rewards(frame, POINTS)[0])

    def test_points_row_may_stop_anywhere(self):
        self.dots = {POINTS}
        for x in (182, 206, 350, 1478, 1502, 1601):
            with self.subTest(x=x), patch.dict(CELLS, {POINTS: (x, 834)}):
                self.here = POINTS
                self.assertEqual(free.rewards(self.read(), POINTS)[0], [(x, 834)])
                self.here, self.actions = 'lobby', []
                self.assertIn('积分兑换已领取', self.collect())
                self.assertEqual(self.actions.count((x, 834)), 1)
                self.dots.add(POINTS)

    def test_lobby_and_reward_need_two_new_frames_after_a_gap(self):
        from src.daily_flow.frame_gate import FrameGate, read_frame
        self.here, self.dots = 'level', {POINTS}
        original = self.read
        counts = {'lobby': 0, POINTS: 0}
        clicked = {}
        gate = FrameGate()
        self.native.size, self.native.check = (1920, 1080), lambda: None
        self.task.executor = NS(_last_frame_time=0)

        def capture():
            if self.here in counts:
                counts[self.here] += 1
            if counts.get(self.here) != 2:
                self.task.executor._last_frame_time += 1
            return original()

        def click(label, point, check):
            if self.here in counts:
                clicked.setdefault(self.here, counts[self.here])
            self.click(label, point, check)

        self.task.next_frame, self.native.click_client = capture, click
        self.read = lambda: read_frame(gate, self.task, self.native, lambda: None)
        self.assertIn('积分兑换已领取', self.collect())
        self.assertEqual(clicked, {'lobby': 5, POINTS: 4})

    def test_waits_until_the_points_row_stops(self):
        self.dots, self.slide = {POINTS}, [300, 144, 60, 20, 4]
        self.assertIn('积分兑换已领取', self.collect())
        self.assertEqual(self.actions.count(CELLS[POINTS]), 1)

    def sliding_lobby(self, visible, returns=2):
        self.here, self.dots = 'level', {POINTS}
        read = self.read

        def slide():
            frame = read()
            if self.here == 'lobby' and self.actions.count(free.CORNER) == returns and not next(visible, True):
                frame[30:90, 1815:1875] = 0
            return frame

        self.read = slide
        return self.collect()

    def test_wait_before_opening_points(self):
        note = self.sliding_lobby(iter([True, False, True, True]), returns=1)
        self.assertEqual(note, '积分兑换已领取')
        self.assertEqual(self.actions.count(free.ENTRIES[POINTS]), 1)

    def test_wait_for_two_lobby_frames_after_points(self):
        note = self.sliding_lobby(iter([True, False, True, True]))
        self.assertEqual(note, '积分兑换已领取')
        self.assertEqual(self.here, 'level')
        self.assertEqual(self.actions.count(CELLS[POINTS]), 1)
        self.assertEqual(self.actions.count((1080, 981)), 1)

    def test_unsteady_lobby_keeps_claim_result_without_clicking(self):
        note = self.sliding_lobby(iter([True, False] * 16))
        self.assertEqual(note, '积分兑换已领取，旅馆大厅画面未稳定，已停手')
        self.assertIs(failure.known_cause(note.split('，', 1)[1]).kind, failure.Kind.TIMEOUT)
        self.assertEqual(self.here, 'lobby')
        self.assertEqual(self.actions, [free.CORNER, free.ENTRIES[POINTS], CELLS[POINTS],
                                        free.gift_ui.BLANK, free.CORNER])
        self.assertFalse(list_pending_records(self.journal))

    def collect_with_unread_level(self, times):
        """大厅和红点都认得出来，只有等级文字有几张读不到。"""
        self.here, self.dots = 'level', {POINTS}
        unread = iter([''] * times)

        def text(frame, task, box):
            found = self.text(frame, task, box)
            return next(unread, found) if found == 'Lv.7' else found

        with patch.object(free, '_text', text):
            return self.collect()

    def test_entry_missed_once_is_looked_at_again(self):
        """2027-01-02 实机：红点连着两张都认出来，紧接着一张没认准入口，有奖励却没领。"""
        for times in (1, 5):
            with self.subTest(times):
                self.actions.clear()
                self.assertEqual(self.collect_with_unread_level(times), '积分兑换已领取')
                self.assertEqual(self.actions.count(free.ENTRIES[POINTS]), 1)

    def test_entry_never_recognized_is_not_clicked(self):
        self.assertEqual(self.collect_with_unread_level(99), '积分兑换入口没认准，未领取')
        self.assertEqual(self.actions, [free.CORNER, (1080, 981)])

    def test_blank_frame_after_a_claim_does_not_skip_the_next_reward(self):
        self.here, self.dots = 'level', {WEEKLY, POINTS}
        confirm = ActionJournal.confirm

        def blink(journal, *args):
            confirm(journal, *args)
            self.flash = 1

        with patch.object(ActionJournal, 'confirm', blink):
            self.assertEqual(self.collect(), '每周报酬已领取，积分兑换已领取')
        self.assertFalse(list_pending_records(self.journal))

    def test_level_click_avoids_covering_the_text(self):
        self.here = 'level'
        self.collect()
        self.assertLess(self.actions[-1][0], 1115)

    def test_nothing_returns_to_the_original_level(self):
        for self.level, point in KEYS.items():
            level = self.level
            with self.subTest(level):
                self.actions.clear()
                self.here = 'level'
                self.assertNotIn('未确认', self.collect())
                self.assertEqual(self.actions, [free.CORNER, point])
                self.assertEqual((self.here, self.level), ('level', level))

    def test_another_page_with_a_back_arrow_is_not_a_level_page(self):
        self.here = POINTS
        self.assertIsNone(free._difficulty(self.read(), self.task))

    def test_one_or_both_and_two_popups(self):
        for items in ((WEEKLY,), (POINTS,), (WEEKLY, POINTS)):
            with self.subTest(items=items):
                self.actions.clear()
                self.here, self.dots = 'level', {'会员特权', *items}
                note = self.collect()
                self.assertEqual(note.count('已领取'), len(items))
                expected = [free.CORNER]
                for item in items:
                    expected.extend([free.ENTRIES[item], CELLS[item]])
                    expected.extend([(960, 991)] * (2 if item == WEEKLY else 1))
                    expected.append(free.CORNER)
                self.assertEqual(self.actions, expected + [(1080, 981)])
                self.assertEqual(list_pending_records(self.journal), [])

    def test_receipt_then_lobby_without_dot(self):
        self.mode, self.dots = 'direct', {POINTS}
        self.assertIn('积分兑换已领取', self.collect())
        self.assertFalse(list_pending_records(self.journal))

    def test_close_hint_allows_one_misread_character(self):
        self.here = 'got'
        for self.hint, seen in (('点击空自区城关闭', False), ('点击空白处继续', False), ('点击空自区域关闭', True)):
            self.assertEqual(bool(free.received(self.read(), self.task)), seen, self.hint)
        self.here, self.dots = 'lobby', {POINTS}
        self.assertIn('积分兑换已领取', self.collect())
        self.assertFalse(list_pending_records(self.journal))

    def test_lost_click_only_blocks_its_own_reward(self):
        run = stop_outcome.Run.begin(self.journal)
        self.mode, self.dots = 'lost', {WEEKLY}
        note = self.collect()
        result = stop_outcome.hotel_result('旅馆', '旅馆已完成，' + note, {}, run)
        self.assertIn('退房后领取免费奖励没看清结果，本轮跳过', result.headline())
        self.assertEqual(result.record, WEEKLY)
        self.assertTrue(result.pending)
        self.journal.assert_clear()
        self.dots.add(POINTS)
        self.mode = ''
        self.assertIn('积分兑换已领取', self.collect())
        self.assertEqual(self.actions.count(CELLS[WEEKLY]), 1)
        self.assertEqual(self.actions.count(free.ENTRIES[WEEKLY]), 1)
        record, = list_pending_records(self.journal)
        self.assertEqual(record.kind, WEEKLY)
        self.assertIn('每周报酬', record.title)
        self.assertFalse(list_pending_records(ActionJournal(self.journal.path)))

    def test_daily_does_not_treat_free_rewards_as_blocking(self):
        self.mode, self.dots = 'lost', {POINTS}
        self.collect()
        mail = FakeModule('mail', '邮件')
        for auth, calls in ((None, 0), (True, 1)):
            report = DailyOrchestrator(self.task, [mail], ActionGateway(self.task, self.journal),
                                       config={'自动执行授权': auth}, lease_manager=WindowLeaseManager()).run()
            self.assertEqual(mail.calls, calls)
            if auth:
                self.assertIn('旅馆积分兑换', '，'.join(report.notes))
        self.assertIs(report.modules[0].status, ModuleStatus.COMPLETED)
        self.assertEqual(report.lock_note, '旅馆积分兑换没看清结果，本轮跳过。')
        self.assertTrue(self.journal.for_module(POINTS).has_pending())

    def test_tick_alone_or_popup_alone_is_not_enough(self):
        for self.mode, kind in (('no receipt', WEEKLY), ('still', POINTS)):
            self.dots = {kind}
            self.assertIn('结果不明', self.collect())
            self.assertEqual(self.actions.count(CELLS[kind]), 1)
            self.assertTrue(self.journal.for_module(kind).has_pending())

    def test_unknown_screen_no_blind_close(self):
        self.mode, self.dots = 'unknown', {WEEKLY}
        self.assertIn('没认出', self.collect())
        self.assertEqual(self.actions, [free.ENTRIES[WEEKLY]])

    def test_only_title_and_button_proven_can_close_but_not_claim(self):
        self.mode, self.dots = 'partial', {WEEKLY}
        self.assertIn('没认出可领', self.collect())
        self.assertEqual(self.actions, [free.ENTRIES[WEEKLY], free.CORNER])

    def test_focus_loss_stops_before_click_and_withdraws_unsent(self):
        self.mode, self.dots = 'focus', {POINTS}
        with self.assertRaisesRegex(RuntimeError, '窗口失焦'):
            self.collect()
        self.assertEqual(self.actions, [free.ENTRIES[POINTS]])
        self.assertFalse(self.journal.for_module(POINTS).has_pending())

    def test_button_lighting_up_under_the_cursor_is_read_again(self):
        """12-25 实机：光标落到「辉煌岁月层级」上，按钮变亮的那一瞬间没认出大厅，奖励领完了却报「领奖画面变了」。"""
        self.mode, self.here, self.dots = 'flash', 'level', {POINTS}
        self.assertNotIn('已停手', self.collect())
        self.assertEqual(self.here, 'level')
        self.assertFalse(self.journal.for_module(POINTS).has_pending())

    def test_reward_hover_waits_through_two_seconds_of_unreadable_frames(self):
        clock = [0.]
        self.mode, self.dots = 'long fade', {WEEKLY}
        self.task.sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        with patch.object(free, 'monotonic', lambda: clock[0]):
            self.assertIn('已领取', self.collect())
        self.assertEqual(self.actions.count(CELLS[WEEKLY]), 1)
        self.assertFalse(self.journal.for_module(WEEKLY).has_pending())

    def test_changed_page_after_hover_stops_input(self):
        self.mode, self.dots = 'changed', {WEEKLY}
        self.assertIn('已停手', self.collect())
        self.assertEqual(self.actions, [free.ENTRIES[WEEKLY]])
        self.assertFalse(self.journal.for_module(WEEKLY).has_pending())
        self.journal.for_module(POINTS).assert_clear()
