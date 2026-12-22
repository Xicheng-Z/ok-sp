"""#169 城中漫游列表的覆盖说明与翻页。只有画面识别和输入是替身，读屏、网关、记录和回执核验都用真实代码。

列表、任务名、滚动幅度和底部表现均为虚构，不代表游戏的真实样子。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.daily import DONE, READY, TODO, UNKNOWN, Item
from src.daily_flow.actions import WindowLeaseManager, check_task_runtime
from src.daily_flow.contracts import ActionPlan, ModuleStatus
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.modules import roam_paging as paging
from src.daily_flow.modules.pc_ui import page
from src.daily_flow.modules.reward_ui import CLOSE, ESC, HOME, MENU, OVERLAY, PC, Profile, Snapshot, Target
from src.daily_flow.modules.roam import RoamModule, read_roam
from src.daily_flow.report import DailyReport, result_rows
from src.daily_flow.window_retry import blocked, hard_stop
from tests.test_detective import StageHarness, np

try:
    import cv2
except ImportError:
    cv2 = None

PITCH, FIRST, TOP, BOTTOM = 169, 364, 300, 870     # 行距、首行按钮、列表上下沿（像素）
TIER_Y = {100: 342, 80: 429, 60: 515, 40: 601, 20: 688}
DOWN, UP = paging.DOWN, paging.UP


def todo(name, points=20):
    return SimpleNamespace(name=name, points=points, state=TODO)


def ready(name, points=20):
    return SimpleNamespace(name=name, points=points, state=READY)


def todos(count, start=1):
    return [todo(f'任务{start+i:02}') for i in range(count)]


class World:
    """一份可滚动的虚构列表。reads 给出每帧的真实读屏结果；send 按落点生效，点空也会记下。"""
    pending = None

    def __init__(self, clock, rows, *, total=0, done=(), step=PITCH, start='menu', offset=0, vanish=True, sweep=1):
        self.clock, self.rows, self.total, self.done = clock, list(rows), total, set(done)
        self.step, self.screen, self.offset = step, start, offset
        self.vanish, self.sweep = vanish, sweep      # 领取后行是否消失；一次领取完成几行
        self.sent, self.clicks, self.missed = [], [], []
        self.motion = []                             # 滚动途中的偏移，逐帧消耗
        self.on_scroll = lambda world, count: None   # 返回 'drop' 表示本次滚动无效
        self.on_read = lambda world: None
        self.scrolls = self.reads = 0
        self.unread = set()                          # 读不出名称的行
        self.gate, self.executor = FrameGate(), SimpleNamespace(
            _last_frame_time=0, ocr_lib=lambda _: SimpleNamespace(ocr=lambda crop, det: [[(str(self.total), .99)]]))
        self.info_set = lambda *_: None

    @property
    def limit(self):
        return max(0, PITCH*(len(self.rows)-3))

    def y(self, index):
        return FIRST + PITCH*index - round(self.offset)

    def gifts(self):
        return [t for t in TIER_Y if t <= self.total and t not in self.done]

    # ---- 画面识别替身 ----
    def words(self):
        for index, row in enumerate(self.rows):
            y, full = self.y(index), row.state != TODO
            name = '' if row.name in self.unread else row.name
            label = {READY: '领取', DONE: '已领取', TODO: '前往'}[row.state]
            for text, x, cy in ((name, 650, y-32), (f'进度{int(full)}/1', 615, y+42), (f'+{row.points}', 1335, y),
                                (label, 1542, y)):
                if text and TOP <= cy <= BOTTOM:
                    yield text, x, cy

    def ocr(self, frame, **_):
        height, width = frame.shape[:2]
        return [SimpleNamespace(name=text, x=(x-516)/1129*width-5, y=(cy-285)/581*height-5, width=10, height=10)
                for text, x, cy in self.words()]

    def hit(self, name, x, y, r, b, threshold):
        if name == 'roam_claim':
            found = [self.y(i) for i, row in enumerate(self.rows) if row.state == READY
                     and max(y, TOP) <= self.y(i)-13 and self.y(i)+13 <= min(b, BOTTOM)]
            assert len(found) < 2, '模板应唯一'
            return (1542, found[0]) if found else None
        level = next(t for t, cy in TIER_Y.items() if y < cy < b)
        state = 'gift_done' if level in self.done else 'gift' if level <= self.total else 'gift_locked'
        return (328, TIER_Y[level]) if name == state else None

    def frame(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for index, row in enumerate(self.rows):
            if row.state == READY and TOP < self.y(index) < BOTTOM:
                frame[self.y(index)-13:self.y(index)+14, 1480:1510] = 200
        for level in self.gifts():
            frame[TIER_Y[level]-19:TIER_Y[level]+19, 309:347] = 200
            frame[TIER_Y[level]-29:TIER_Y[level]-13, 344:360] = (30, 30, 230)
        return frame

    def __call__(self):
        self.reads += 1
        self.clock.now += .3
        override = self.on_read(self)
        if self.motion:
            self.offset = self.motion.pop(0)
        self.executor._last_frame_time = self.clock.now
        frame = self.frame()
        self.gate.accept(frame, self.executor)
        if override is not None:
            return override
        if self.screen == 'roam':
            return read_roam(frame, self, self.hit)
        return {'menu': page(MENU, (Target('roam_entry', (559, 481)),)), 'home': page(HOME),
                'overlay': Snapshot(OVERLAY, (Target(CLOSE, (960, 910)),))}[self.screen]

    # ---- 输入替身 ----
    def send(self, action, boxes):
        check_task_runtime(self.task)
        target, = [t for t in boxes if t.key == action]
        self.sent.append(action)
        if action == 'roam_entry':
            self.screen = 'roam'
        elif action == ESC:
            self.screen = 'home'
        elif action == CLOSE:
            self.screen = 'roam'
        elif action in (DOWN, UP):
            self.scroll(1 if action == DOWN else -1)
        elif action == 'footprint_claim':
            level = next(t for t, y in TIER_Y.items() if y == target.point[1])
            assert level in self.gifts()
            self.done.add(level)
            self.screen = 'overlay'
        else:
            self.click(target.point)

    def scroll(self, sign):
        self.scrolls += 1
        if self.on_scroll(self, self.scrolls) == 'drop':
            return
        goal = min(self.limit, max(0, self.offset + sign*self.step))
        if goal != self.offset:   # 先经过两帧途中位置，再停在终点
            self.motion = [self.offset + (goal-self.offset)*part for part in (.35, .7)] + [goal]

    def click(self, point):
        hit = [row for i, row in enumerate(self.rows) if row.state == READY and abs(self.y(i)-point[1]) <= 13]
        if not hit:
            self.missed.append(point)
            return
        taken = [row for row in self.rows[self.rows.index(hit[0]):] if row.state == READY][:self.sweep]
        self.clicks.append(hit[0].name)
        self.total += sum(row.points for row in taken)
        for row in taken:
            row.state = DONE
            if self.vanish:
                self.rows.remove(row)
        self.offset = min(self.offset, self.limit)


@unittest.skipUnless(np is not None and cv2 is not None, '需要 NumPy 和 OpenCV')
class RoamListCase(StageHarness):
    enabled = True

    def setUp(self):
        super().setUp()
        if self.enabled:
            switch = patch.object(paging, 'SCROLL_ENABLED', True)
            switch.start()
            self.addCleanup(switch.stop)

    def world(self, rows, **options):
        world = World(self.clock, rows, **options)
        world.task = self.task
        return world

    def play(self, world):
        with WindowLeaseManager().acquire() as lease:
            result = RoamModule(Profile(execution_scope=PC)).execute(self.task, lease, self.gateway, world, world)
        self.assertEqual(world.missed, [], '有点击落在没有可领按钮的位置')
        self.assertEqual(len(world.clicks), len(set(world.clicks)), '同一任务点了两次')
        self.assertEqual(world.sent.count('roam_claim'), len(world.clicks))
        return result

    def scrolls(self, world):
        return [key for key in world.sent if key in (DOWN, UP)]

    def assertCoverage(self, result, expected):
        for text in (paging.FINISHED, paging.ENDED, paging.UNCONFIRMED):
            (self.assertIn if text == expected else self.assertNotIn)(text, result.note)


class PagingRuleTests(unittest.TestCase):
    """纯判断，不需要画面。"""

    @staticmethod
    def items(names, state=TODO):
        return tuple(Item(n, '0/1 · 足迹 +20', '前往', state) for n in names)

    def view(self, names, total=40, done=(40, 20), state=TODO, all_read=True):
        payload = (total, (), (), done, self.items(names, state))
        return page('reward_roam', paging.scroll_targets(payload, all_read), payload)

    def test_switch_is_off_and_no_native_input_accepts_the_scroll_actions(self):
        self.assertIs(paging.SCROLL_ENABLED, False)
        root = Path(__file__).resolve().parents[1] / 'src'
        for name in ('estate_live.py', 'child_session_runtime.py'):
            self.assertNotIn('roam_scroll', (root / name).read_text(encoding='utf8'))

    def test_movement_needs_overlap_and_new_rows(self):
        for before, after, expected in (
                ('甲乙丙', '乙丙丁', paging.MOVED_DOWN), ('甲乙丙', '丙丁戊', paging.MOVED_DOWN),
                ('乙丙丁', '甲乙丙', paging.MOVED_UP), ('甲乙丙', '甲乙丙', paging.SAME),
                ('甲乙丙', '丁戊己', paging.UNCLEAR),     # 没有重叠，可能漏行
                ('甲乙丙', '乙丙', paging.UNCLEAR),       # 只少一行，可能是漏读
                ('甲乙丙', '甲丙乙', paging.UNCLEAR), ('甲乙丙', '丙甲乙', paging.UNCLEAR),
                ('甲乙丙', '乙丁戊', paging.UNCLEAR), ('甲乙丙', '乙乙丁', paging.UNCLEAR),
                ('', '甲', paging.UNCLEAR), ('甲', '', paging.UNCLEAR)):
            with self.subTest(before=before, after=after):
                self.assertEqual(paging.movement(self.items(before), self.items(after)), expected)

    def test_identity_ignores_progress_and_state_but_not_goal_or_reward(self):
        def one(value, state=TODO):
            return paging.row_ids((Item('任务甲', value, '', state),))
        base = one('0/2 · 足迹 +20')
        self.assertEqual(base, one('2/2 · 足迹 +20', READY))
        self.assertNotEqual(base, one('0/3 · 足迹 +20'))
        self.assertNotEqual(base, one('0/2 · 足迹 +30'))

    def test_coverage_never_says_done_without_evidence(self):
        full = (100, 80, 60, 40, 20)
        self.assertEqual(paging.coverage(100, full), paging.FINISHED)
        self.assertEqual(paging.coverage(130, full), paging.FINISHED)
        self.assertEqual(paging.coverage(80, full[1:]), paging.UNCONFIRMED)
        self.assertEqual(paging.coverage(100, full[1:]), paging.UNCONFIRMED)
        self.assertEqual(paging.coverage(80, full), paging.UNCONFIRMED)
        self.assertEqual(paging.coverage(80, full[1:], ended=True), paging.ENDED)

    def test_scroll_precondition(self):
        rows = self.items('甲乙')
        self.assertTrue(paging.can_scroll((40, (), (), (40, 20), rows)))
        for payload in ((40, (('甲', 20),), (), (40, 20), rows), (40, (), (40,), (20,), rows),
                        (100, (), (), (100, 80, 60, 40, 20), rows), (40, (), (), (40, 20)),
                        (40, (), (), (40, 20), ()), (40, (), (), (40, 20), self.items('甲甲')),
                        (40, (), (), (40, 20), self.items('甲', READY)),
                        (40, (), (), (40, 20), self.items('甲', UNKNOWN))):
            with self.subTest(payload=payload):
                self.assertFalse(paging.can_scroll(payload))
                self.assertEqual(paging.scroll_targets(payload, True), ())

    def drive(self, *pages, from_top=True, claims=0):
        state = paging.Paging(from_top=from_top, clock=lambda: 0)
        steps, current = [], self.view(pages[0])
        for names in pages[1:]:
            steps.append(state.step(current, claims))
            after = self.view(names)
            if not state.landed(current, after):
                break
            current = after
        return state, steps

    def test_end_needs_the_whole_round_trip(self):
        state, steps = self.drive('甲乙丙', '乙丙丁', '乙丙丁', '甲乙丙', '乙丙丁', '乙丙丁')
        self.assertTrue(state.ended)
        self.assertEqual(steps, [DOWN, DOWN, UP, DOWN, DOWN])
        self.assertIsNone(state.step(self.view('乙丙丁'), 0))
        for label, pages in (('只有不动', ('乙丙丁', '乙丙丁', '乙丙丁')),
                             ('上翻后翻不回来', ('乙丙丁', '乙丙丁', '甲乙丙', '甲乙丙')),
                             ('翻回后仍能下翻', ('乙丙丁', '乙丙丁', '甲乙丙', '乙丙丁', '丙丁戊')),
                             ('翻回时到了别的页', ('甲乙丙', '乙丙丁', '乙丙丁', '甲乙丙', '丙丁戊', '丙丁戊'))):
            with self.subTest(label):
                self.assertFalse(self.drive(*pages)[0].ended)
        self.assertFalse(self.drive('乙丙丁', '乙丙丁', '甲乙丙', '乙丙丁', '乙丙丁', from_top=False)[0].ended)

    def test_scroll_that_changes_footprint_or_gifts_is_not_trusted(self):
        for after in (self.view('乙丙丁', total=60, done=(60, 40, 20)), self.view('乙丙丁', done=(20,))):
            state = paging.Paging(from_top=True, clock=lambda: 0)
            before = self.view('甲乙丙')
            state.step(before, 0)
            self.assertFalse(state.landed(before, after))
            self.assertFalse(state.ended)

    def test_step_refuses_unread_rows_and_used_up_claims(self):
        state = paging.Paging(from_top=True, clock=lambda: 0)
        self.assertIsNone(state.step(self.view('甲乙丙'), 12))
        self.assertIsNone(state.step(self.view('甲乙丙', all_read=False), 0))
        self.assertEqual((state.scrolls, state.reason), (0, '有任务行未读清'))


class CoverageCauseTests(unittest.TestCase):
    def test_gap_notes_are_partial_and_errors_are_not(self):
        from src.daily_flow.failure import Kind, note_cause
        for note, kind, reason in (
                ('从历练切回城中漫游，还差 60 足迹，可见区域没有可领取的项目，未确认剩余列表，初始 40，礼盒已领 2/5，已回到主菜单，继续下一项',
                 Kind.PARTIAL, '还差 60 足迹，可见区域没有可领取的项目，未确认剩余列表'),
                ('还差 60 足迹，已翻页 5 次，查看过的区域没有可领取的项目，已查到末尾，初始 40',
                 Kind.PARTIAL, '还差 60 足迹，已翻页 5 次，查看过的区域没有可领取的项目，已查到末尾'),
                ('翻页后页面未稳定，未确认剩余列表，本项已停止', Kind.UNRECOGNIZED, '翻页后页面未稳定，未确认剩余列表')):
            with self.subTest(note):
                cause = note_cause(note)
                self.assertEqual((cause.kind, cause.reason), (kind, reason))
        self.assertIsNone(note_cause('达到本轮领取上限，初始 0，足迹 12，距 100 档还差 88，礼盒已领 0/5，未确认剩余列表'))


class DefaultOffTests(RoamListCase):
    enabled = False

    def test_hidden_claimable_row_is_reported_as_unconfirmed_and_never_scrolled(self):
        world = self.world([*todos(3), ready('下方可领')], total=40, done=(40, 20))
        result = self.play(world)
        self.assertEqual(world.sent, ['roam_entry', ESC])
        self.assertEqual(result.status, ModuleStatus.PARTIAL)
        self.assertCoverage(result, paging.UNCONFIRMED)
        self.assertIn('还差 60 足迹，可见区域没有可领取的项目，未确认剩余列表', result.note)
        self.assertNotIn('翻页', result.note)

    def test_reader_delivers_no_rows_or_scroll_targets(self):
        world = self.world(todos(5), total=40, done=(40, 20), start='roam')
        view = world()
        self.assertEqual(view.payload, (40, (), (), (40, 20)))
        self.assertEqual([t.key for t in view.targets], [ESC])
        with patch.object(paging, 'SCROLL_ENABLED', True):     # 同一画面，打开后才有
            self.assertEqual([t.key for t in world().targets], [ESC, DOWN, UP])

    def test_finished_runs_keep_their_status(self):
        cases = ((self.world(todos(3), total=100, done=TIER_Y), ModuleStatus.SKIPPED_NO_WORK),
                 (self.world([ready('可领', 20), *todos(2)], total=80, done=(80, 60, 40, 20)), ModuleStatus.COMPLETED))
        for world, status in cases:
            with self.subTest(status=status):
                result = self.play(world)
                self.assertEqual(result.status, status)
                self.assertCoverage(result, paging.FINISHED)

    def test_claims_then_gap_is_unconfirmed(self):
        world = self.world([ready('可领', 20), *todos(3)], total=0)
        result = self.play(world)
        self.assertEqual(world.sent, ['roam_entry', 'roam_claim', 'footprint_claim', CLOSE, ESC])
        self.assertEqual((result.status, result.verified_actions), (ModuleStatus.PARTIAL, 2))
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_twelve_claims_stay_the_limit(self):
        world = self.world([ready(f'可领{i:02}', 1) for i in range(15)], total=0)
        result = self.play(world)
        self.assertEqual(len(world.clicks), 12)
        self.assertEqual(result.status, ModuleStatus.PARTIAL)
        self.assertIn('达到本轮领取上限', result.note)
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_daily_report_shows_coverage_in_every_view(self):
        for world, expected in ((self.world(todos(4), total=0, start='roam'), paging.UNCONFIRMED),
                                (self.world(todos(3), total=100, done=TIER_Y), paging.FINISHED)):
            with self.subTest(expected):
                report = DailyReport.create()
                report.modules.append(self.play(world))
                report.finish('partial')
                self.assertIn(expected, dict(result_rows(report))['结果 · 城中漫游/足迹'])
                view = report.to_observation()
                self.assertIn(expected, view.items[0].evidence)
                self.assertIn(expected, view.detail)
                self.assertIn(expected, report.as_dict()['modules'][0]['note'])
                if expected == paging.UNCONFIRMED:      # 首行说明缺口和下一步，不写成故障
                    self.assertEqual(view.headline, '一键日常 · 城中漫游/足迹｜部分完成：还差 100 足迹，可见区域没有可领取的项目，'
                                     '未确认剩余列表｜建议：在游戏内打开城中漫游，手动下翻查看是否还有可领任务')
                else:
                    self.assertIn('已核验 0 项', view.headline)


class PagingFlowTests(RoamListCase):
    def test_claimable_row_below_is_claimed_at_its_new_position(self):
        world = self.world([*todos(4), ready('下方可领', 20), *todos(2, 5)], total=40, done=(40, 20))
        points, send = [], world.send
        def spy(action, boxes):
            points.extend(t.point for t in boxes if t.key == action == 'roam_claim')
            send(action, boxes)
        world.send = spy
        result = self.play(world)
        self.assertEqual(world.clicks, ['下方可领'])
        self.assertEqual(points, [(1542, 702)])
        self.assertEqual(world.sent[:4], ['roam_entry', DOWN, DOWN, 'roam_claim'])
        self.assertEqual((world.total, result.verified_actions), (60, 2))     # 一行加一档礼盒，翻页不计
        self.assertEqual(result.status, ModuleStatus.PARTIAL)
        self.assertCoverage(result, paging.UNCONFIRMED)                       # 翻页后领取过，不再认末尾
        self.assertTrue(result.returned_home)

    def test_visible_rows_and_gifts_come_before_any_scroll(self):
        world = self.world([ready('首屏可领', 20), *todos(4)], total=40, done=(20,))
        self.play(world)
        first = world.sent.index(DOWN)
        self.assertEqual(world.sent[:first], ['roam_entry', 'roam_claim', 'footprint_claim', CLOSE,
                                              'footprint_claim', CLOSE])

    def test_end_is_reported_only_after_round_trip_and_stops_scrolling(self):
        world = self.world(todos(5), total=40, done=(40, 20))
        result = self.play(world)
        self.assertEqual(world.sent, ['roam_entry', DOWN, DOWN, DOWN, UP, DOWN, DOWN, ESC])
        self.assertCoverage(result, paging.ENDED)
        self.assertEqual((result.status, result.verified_actions), (ModuleStatus.PARTIAL, 0))
        self.assertTrue(result.returned_home)

    def test_taking_over_an_open_list_never_claims_the_end(self):
        world = self.world(todos(5), total=40, done=(40, 20), start='roam', offset=PITCH)
        result = self.play(world)
        self.assertEqual(self.scrolls(world), [DOWN, DOWN])
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_ineffective_scroll_is_bounded_and_unconfirmed(self):
        # 列表一开始就不动；以及动过之后滚动失效：都不能当作末尾。
        for label, working, expected in (('从未移动', 0, [DOWN, UP]), ('中途失效', 1, [DOWN, DOWN, UP])):
            with self.subTest(label):
                world = self.world(todos(8), total=40, done=(40, 20))
                world.on_scroll = lambda w, n: 'drop' if n > working else None
                result = self.play(world)
                self.assertEqual(self.scrolls(world), expected)
                self.assertCoverage(result, paging.UNCONFIRMED)
                self.assertIn('翻页后列表未移动', result.note)
                self.assertTrue(result.returned_home)

    def test_one_dropped_scroll_does_not_hide_later_rows(self):
        world = self.world([*todos(5), ready('下方可领')], total=40, done=(40, 20))
        world.on_scroll = lambda w, n: 'drop' if n == 2 else None
        self.play(world)
        self.assertEqual(world.clicks, ['下方可领'])

    def test_bounce_back_is_not_movement(self):
        # 露出可领行两帧后弹回：两帧相同不算停稳，前面途中的帧也不能凑数。
        for motion in ([80, PITCH, PITCH, 80, 0], [40, 80, PITCH, PITCH, 0]):
            with self.subTest(motion=motion):
                world = self.world([*todos(3), ready('下方可领')], total=40, done=(40, 20))
                def bounce(w, n):
                    w.motion = list(motion)
                    return 'drop'
                world.on_scroll = bounce
                result = self.play(world)
                self.assertEqual(world.clicks, [])
                self.assertEqual(self.scrolls(world), [DOWN, UP])
                self.assertCoverage(result, paging.UNCONFIRMED)

    def test_late_bounce_after_settling_is_caught_before_the_click(self):
        world = self.world([*todos(3), ready('下方可领')], total=40, done=(40, 20))
        def bounce(w, n):
            w.motion = [PITCH]*paging.SETTLE_FRAMES + [0]
            return 'drop'
        world.on_scroll = bounce
        self.play(world)
        self.assertNotIn('roam_claim', world.sent)
        self.assertFalse(self.journal.has_pending())

    def test_half_rows_are_never_clicked(self):
        # 底部：滚动只露出可领行的一部分，进度行被截断或按钮低于允许范围。110 像素时整行可见，作为正例。
        for step, clicked in ((12, []), (30, []), (60, []), (85, []), (110, ['半行可领'])):
            with self.subTest(step=step):
                world = self.world([*todos(3), ready('半行可领'), *todos(3, 4)], total=40, done=(40, 20), step=step)
                world.on_scroll = lambda w, n: 'drop' if n > 1 else None
                result = self.play(world)
                self.assertEqual(world.clicks, clicked)
                self.assertCoverage(result, paging.UNCONFIRMED)
        # 顶部：按钮贴着上沿、只剩按钮文字，或只剩进度行。
        for offset, clicked in ((40, []), (60, []), (70, []), (0, ['半行可领'])):
            with self.subTest(offset=offset):
                world = self.world([ready('半行可领'), *todos(5)], total=40, done=(40, 20), start='roam', offset=offset)
                world.on_scroll = lambda w, n: 'drop'
                self.play(world)
                self.assertEqual(world.clicks, clicked)

    def test_half_row_with_a_visible_button_label_makes_the_page_unknown(self):
        world = self.world([ready('半行可领'), *todos(5)], total=40, done=(40, 20), start='roam', offset=60)
        self.assertEqual(world(), Snapshot())

    def test_jump_without_overlap_uses_no_coordinate(self):
        world = self.world([*todos(4), ready('下方可领'), *todos(4, 5)], total=40, done=(40, 20), step=PITCH*4)
        result = self.play(world)
        self.assertEqual((world.clicks, self.scrolls(world)), ([], [DOWN]))
        self.assertIn('翻页后列表变化无法核对', result.note)
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_row_turning_claimable_without_movement_is_left_alone(self):
        rows = todos(5)
        world = self.world(rows, total=40, done=(40, 20))
        def turn(w, n):
            rows[1].state = READY
            return 'drop'
        world.on_scroll = turn
        result = self.play(world)
        self.assertEqual((world.clicks, self.scrolls(world)), ([], [DOWN]))
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_unread_row_blocks_scrolling(self):
        world = self.world(todos(5), total=40, done=(40, 20))
        world.unread.add('任务02')
        result = self.play(world)
        self.assertEqual(self.scrolls(world), [])
        self.assertIn('有任务行未读清', result.note)

    def test_unread_last_row_never_becomes_the_end(self):
        world = self.world(todos(5), total=40, done=(40, 20))
        world.unread.add('任务05')
        self.assertCoverage(self.play(world), paging.UNCONFIRMED)

    def test_one_claim_may_finish_several_visible_rows_on_a_later_page(self):
        for vanish in (True, False):
            with self.subTest(vanish=vanish):
                world = self.world([*todos(3), ready('可领甲', 10), ready('可领乙', 10), *todos(3, 4)], total=40,
                                   done=(40, 20), sweep=2, vanish=vanish, step=2*PITCH)
                result = self.play(world)
                self.assertEqual(world.clicks, ['可领甲'])           # 乙已一并完成，不再点
                self.assertEqual((world.total, result.verified_actions), (60, 2))
                self.assertIn('footprint_claim', world.sent)         # 新亮起的 60 档随后领取
                self.assertFalse(self.journal.has_pending())

    def test_claim_that_also_finishes_unseen_rows_stays_pending(self):
        # 乙还在画面外：足迹增加超过可见消失行的合计，沿用 #89 的严格核对，保留记录并停手。
        world = self.world([*todos(3), ready('可领甲', 10), ready('可领乙', 10), *todos(3, 4)], total=40,
                           done=(40, 20), sweep=2)
        result = self.play(world)
        self.assertEqual(result.status, ModuleStatus.UNCERTAIN)
        self.assertEqual(world.sent[-1], 'roam_claim')
        self.assertTrue(self.journal.has_pending())

    def test_claimed_row_reappearing_on_a_later_page_is_not_sent_again(self):
        world = self.world([*todos(3), ready('重现'), *todos(4, 4)], total=40, done=(40, 20), vanish=False)
        def revive(w, n):
            if w.clicks:
                next(r for r in w.rows if r.name == '重现').state = READY
        world.on_scroll = revive
        result = self.play(world)          # play 会核对同一任务只点一次
        self.assertEqual(world.clicks, ['重现'])
        self.assertIn('目标已操作，本轮不再领取', result.note)

    def test_reaching_100_stops_scrolling(self):
        world = self.world([*todos(3), ready('下方可领', 60), *todos(4, 4)], total=40, done=(40, 20))
        result = self.play(world)
        self.assertEqual(self.scrolls(world), [DOWN])
        self.assertEqual((result.status, result.verified_actions), (ModuleStatus.COMPLETED, 4))
        self.assertCoverage(result, paging.FINISHED)

    def test_claim_limit_is_shared_by_all_pages(self):
        # 每三行一项可领，领取次数跨页累计；放宽翻页上限，确保先碰到领取上限。
        rows = [row for i in range(15) for row in (todo(f'未完{i:02}', 5), todo(f'未做{i:02}', 5), ready(f'可领{i:02}', 1))]
        world = self.world(rows, total=0, vanish=False)
        with patch.object(paging, 'MAX_SCROLLS', 99), patch.object(paging, 'MAX_SECONDS', 9999):
            result = self.play(world)
        self.assertEqual(len(world.clicks), 12)
        self.assertEqual(result.verified_actions, 12)
        self.assertEqual(world.sent[-2:], ['roam_claim', ESC])     # 用完次数后不再翻页
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_scroll_count_and_time_are_bounded(self):
        world = self.world(todos(40), total=40, done=(40, 20))
        with patch.object(paging, 'MAX_SECONDS', 9999):
            result = self.play(world)
        self.assertEqual(self.scrolls(world), [DOWN]*12)
        self.assertIn('达到翻页次数上限', result.note)
        self.assertCoverage(result, paging.UNCONFIRMED)
        world = self.world(todos(40), total=40, done=(40, 20))
        with patch.object(paging, 'MAX_SECONDS', 10):
            result = self.play(world)
        self.assertTrue(1 < len(self.scrolls(world)) < 12)
        self.assertIn('达到翻页时限', result.note)

    def test_total_timeout_stops_paging_without_more_input(self):
        world = self.world(todos(40), total=40, done=(40, 20))
        self.gateway.deadline = self.clock() + 12
        result = self.play(world)
        self.assertEqual(world.sent[-1], DOWN)
        self.assertLess(len(self.scrolls(world)), 12)
        self.assertIn('总超时', result.note)
        self.assertFalse(result.returned_home)

    def test_interruption_after_scroll_sends_nothing_more(self):
        for label, error in (('失焦', lambda: blocked('所选窗口不在前台，已停止输入。')),
                             ('接管', lambda: hard_stop('检测到按键或鼠标按下，停止输入。'))):
            with self.subTest(label):
                world = self.world(todos(6), total=40, done=(40, 20))
                fired = []
                def once(w):
                    if w.scrolls and not fired:     # 之后画面照常可读，确认不是靠读不到画面才没有输入
                        fired.append(True)
                        raise error()
                world.on_read = once
                result = self.play(world)
                self.assertEqual(world.sent, ['roam_entry', DOWN])
                self.assertFalse(result.returned_home)
                self.assertNotEqual(result.status, ModuleStatus.COMPLETED)

    def test_unknown_or_covered_page_after_scroll_sends_nothing_more(self):
        for label, view in (('未识别', Snapshot()), ('弹层', Snapshot(OVERLAY, (Target(CLOSE, (960, 910)),)))):
            with self.subTest(label):
                world = self.world(todos(6), total=40, done=(40, 20))
                world.on_read = lambda w: view if w.scrolls else None
                result = self.play(world)
                self.assertEqual(world.sent, ['roam_entry', DOWN])
                self.assertIn('翻页后页面未稳定，未确认剩余列表', result.note)

    def test_pending_record_appearing_blocks_scroll_and_claim(self):
        world = self.world([*todos(3), ready('下方可领')], total=40, done=(40, 20))
        plan = ActionPlan('mail', 'mail-1', 'reward_mail', 'mail_claim', '等待界面回执', mutating=True)
        def leave_record(w):
            if w.scrolls and not self.journal.has_pending():
                self.journal.begin(plan)
        world.on_read = leave_record
        result = self.play(world)
        self.assertEqual(world.sent, ['roam_entry', DOWN])
        self.assertEqual(result.status, ModuleStatus.UNCERTAIN)
        self.assertTrue(self.journal.has_pending())

    def test_footprint_change_during_scroll_is_never_counted_as_a_claim(self):
        world = self.world(todos(6), total=30, done=(20,))
        def grow(w, n):
            w.total = 35
        world.on_scroll = grow
        result = self.play(world)
        self.assertEqual((result.verified_actions, self.scrolls(world)), (0, [DOWN]))
        self.assertIn('翻页后足迹或礼盒变化', result.note)
        self.assertCoverage(result, paging.UNCONFIRMED)

    def test_driver_without_scroll_support_fails_closed(self):
        world = self.world(todos(6), total=40, done=(40, 20))
        send = world.send
        def native(action, boxes):
            if action in (DOWN, UP):
                raise RuntimeError('不支持的日常输入')
            send(action, boxes)
        world.send = native
        result = self.play(world)
        self.assertEqual(self.scrolls(world), [])
        self.assertEqual(result.status, ModuleStatus.FAILED)
        self.assertFalse(self.journal.has_pending())


if __name__ == '__main__':
    unittest.main()
