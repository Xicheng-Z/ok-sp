"""红藤关卡页「开始竞秘」安全补点、切关复核与防吞点回归测试。"""
import unittest
from unittest.mock import Mock, patch

from src.daily_flow import failure
from src.daily_flow.modules import vine_progress, vine_roles
from tests import test_vine_settle as settle
from tests import test_vine_shop_newgame as games
from tests.test_vine_afu_start import NOTICE, _Flow, carousel, stage


def _first_row_board(frame):
    from tests.test_vine_progress import VineProgressTests
    board = VineProgressTests().image(0, completed=(), locked=(1, 2))
    board[900:1080, 1400:1920] = 220
    return board


def _completed_row_board(frame):
    from tests.test_vine_progress import VineProgressTests
    board = VineProgressTests().image(0, completed=(0,), locked=(1, 2))
    board[900:1080, 1400:1920] = 220
    return board


class StageBeginRetryTests(_Flow):
    """关卡页「开始竞秘」首点被吞时的受限安全补点与防盲点边界。"""

    def test_stage_begin_first_click_swallowed_retries_after_2s_and_enters(self):
        click_times = []
        swallowed = [True]
        base_click = self.click

        def click(key, point, guard):
            if key == 'activity_stage' and swallowed[0]:
                guard()
                self.native.point = point
                guard()
                self.inputs.append((key, point))
                click_times.append(self.clock)
                self.native.point = None
                swallowed[0] = False
                return
            if key == 'activity_stage':
                click_times.append(self.clock)
            base_click(key, point, guard)

        self.native.click_client.side_effect = click
        self.script(([stage()], 'activity_stage'), ([NOTICE], None))
        result = self.run_flow()

        self.assertIn('确认提示', result)
        self.assertEqual(self.inputs, [('activity_stage', (1668, 988)), ('activity_stage', (1668, 988))])
        self.assertEqual(len(click_times), 2)
        self.assertGreaterEqual(click_times[1] - click_times[0], 2.0)
        sleep_args = [call.args[0] for call in self.task.sleep.call_args_list]
        self.assertIn(.65, sleep_args)
        infos = [call.args for call in self.task.info_set.call_args_list]
        self.assertIn(('本次重试', '开始竞秘 · 1/2'), infos)
        self.assertIn(('牌局状态', '已点但未换页，复核后重试 1/2'), infos)

    def test_advancing_retry_preserves_role_switched_context_and_rechecks_next_stage_ready(self):
        self.settings[vine_roles.AUTO_ROLE_OPTION] = True
        swallowed = [True]
        base_click = self.click
        ready_calls = []
        real_ready = vine_progress.next_stage_ready

        def spy_ready(frame, count=8, *, allow_first=False):
            ok = real_ready(frame, count, allow_first=allow_first)
            ready_calls.append((count, allow_first, ok))
            return ok

        def click(key, point, guard):
            if key == 'activity_stage' and swallowed[0]:
                guard()
                self.native.point = point
                guard()
                self.inputs.append((key, point))
                self.native.point = None
                swallowed[0] = False
                return
            base_click(key, point, guard)

        self.native.click_client.side_effect = click
        afu_stage = dict(stage(), paint=_first_row_board)
        self.script(([carousel(1, status='已通关 8/8')], 'vine_next_role'),
                    ([carousel(2)], 'activity_challenge'),
                    ([afu_stage], 'activity_stage'),
                    ([NOTICE], None))
        result = self.run_flow([
            patch('src.daily_flow.modules.vine_roles.next_role_arrow', return_value=(1848, 533)),
            patch('src.daily_flow.modules.vine_progress.next_stage_ready', side_effect=spy_ready),
        ])

        self.assertIn('确认提示', result)
        self.assertEqual(self.keys(), ['vine_next_role', 'activity_challenge', 'activity_stage', 'activity_stage'])
        # 首次点击前+复核、补点前+复核均携带 allow_first=True
        self.assertGreaterEqual(len(ready_calls), 4)
        self.assertTrue(all(allow_first and ok for _, allow_first, ok in ready_calls))

    def test_advancing_retry_aborts_when_next_stage_ready_becomes_false(self):
        self.settings[vine_roles.AUTO_ROLE_OPTION] = True
        swallowed = [True]
        board = [_first_row_board]
        base_click = self.click

        def paint(frame):
            return board[0](frame)

        def click(key, point, guard):
            if key == 'activity_stage' and swallowed[0]:
                guard()
                self.native.point = point
                guard()
                self.inputs.append((key, point))
                self.native.point = None
                swallowed[0] = False
                # 首点后左栏选中行变成已通关，补点复核必须拒绝
                board[0] = _completed_row_board
                return
            base_click(key, point, guard)

        self.native.click_client.side_effect = click
        afu_stage = dict(stage(), paint=paint)
        self.script(([carousel(1, status='已通关 8/8')], 'vine_next_role'),
                    ([carousel(2)], 'activity_challenge'),
                    ([afu_stage], 'activity_stage'),
                    ([NOTICE], None))
        result = self.run_flow_or_stop([
            patch('src.daily_flow.modules.vine_roles.next_role_arrow', return_value=(1848, 533)),
        ])

        self.assertEqual(result, '新关卡选择已变化，未进入竞秘')
        self.assertEqual(self.keys(), ['vine_next_role', 'activity_challenge', 'activity_stage'])

    def test_advancing_retry_aborts_when_page_leaves_during_recheck(self):
        self.settings[vine_roles.AUTO_ROLE_OPTION] = True
        swallowed = [True]
        base_click = self.click
        leaving = [False]

        def click(key, point, guard):
            if key == 'activity_stage' and swallowed[0]:
                guard()
                self.native.point = point
                guard()
                self.inputs.append((key, point))
                self.native.point = None
                swallowed[0] = False
                return
            if key == 'activity_stage':
                leaving[0] = True
            base_click(key, point, guard)

        orig_capture = self.capture

        def capture():
            if leaving[0] and self.native.point is not None:
                self.phase = len(self.phases) - 1
                self.pos = 0
            return orig_capture()

        self.native.click_client.side_effect = click
        self.task.next_frame = capture
        afu_stage = dict(stage(), paint=_first_row_board)
        self.script(([carousel(1, status='已通关 8/8')], 'vine_next_role'),
                    ([carousel(2)], 'activity_challenge'),
                    ([afu_stage], 'activity_stage'),
                    ([NOTICE], None))
        result = self.run_flow_or_stop([
            patch('src.daily_flow.modules.vine_roles.next_role_arrow', return_value=(1848, 533)),
        ])

        self.assertIn('红藤点击前复核未通过', result)
        self.assertEqual(self.keys(), ['vine_next_role', 'activity_challenge', 'activity_stage'])

    def test_stage_begin_retry_exhausted_stops_with_screenshot_and_failure_cause(self):
        for has_shot, configured_limit in ((True, 3), (True, 5), (False, 3)):
            with self.subTest(has_shot=has_shot, configured_limit=configured_limit):
                self.setUp()
                self.task.vine_retry = {'红藤重试次数': configured_limit, '红藤重试间隔（秒）': 2}
                if has_shot:
                    self.task.screenshot = Mock()
                self.script(([stage()], None))
                result = self.run_flow()

                # 首次点击 + 最多 2 次补点 = 共 3 次
                self.assertEqual(self.keys(), ['activity_stage'] * 3)
                self.assertEqual(result, '「开始竞秘」后界面未变化（已点但未换页，重试 2 次），已停止')
                cause = failure.known_cause(result)
                self.assertIsNotNone(cause)
                self.assertEqual(cause.kind, failure.Kind.TIMEOUT)
                self.assertEqual(cause.step, '开始竞秘')
                self.assertEqual(cause.retries, '重试 2 次')
                if has_shot:
                    self.task.screenshot.assert_called_once()
                    self.assertEqual(self.task.screenshot.call_args.kwargs['name'], '红藤未识别')
                    self.assertIsNotNone(self.task.screenshot.call_args.kwargs['frame'])

    def test_stage_resume_never_retries_when_unchanged(self):
        self.task.screenshot = Mock()
        self.script(([carousel(2, status='进行中：难度I 4/9')], 'activity_challenge'),
                    ([stage(2, resume=True)], None))
        result = self.run_flow()

        self.assertEqual(self.keys(), ['activity_challenge', 'activity_stage'])
        self.assertEqual(result, '「继续游戏」后界面未变化，已停止')
        cause = failure.known_cause(result)
        self.assertIsNotNone(cause)
        self.assertEqual(cause.kind, failure.Kind.TIMEOUT)
        self.assertEqual(cause.step, '继续游戏')
        self.task.screenshot.assert_called_once()


class StageSettleSafetyTests(games.NewGameCase):
    """安全回归：关卡页「结算」绝对不重试。"""

    def test_stage_settle_never_retries_even_when_screen_stays_on_settle(self):
        game = games.Game(self.journal, ('settle', 'settle'))
        with patch.object(games, 'build', new=settle.scene):
            result = game.run()
        self.assertEqual(game.inputs, [('settle', 'activity_stage')])
        self.assertFalse(game.claims)
        self.assertNotIn('本次重试', dict(game.infos))
        self.assertFalse(self.journal.has_pending())
        self.assertTrue(result)


if __name__ == '__main__':
    unittest.main()
