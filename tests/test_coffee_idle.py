"""速清空闲行程：五杯一轮、退出领奖与余额不足 20 的收尾。不连接游戏。"""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow.idle_balance import Balance
from src.daily_flow.modules import coffee, coffee_business, coffee_idle, coffee_reward


def cup_states(rounds=1):
    states = []
    for _ in range(rounds):
        states += [{'page': page} for page in ('beans', 'extras', 'brew', 'foam')] * 5
        states += [{'page': 'beans'}]
        paid = {'page': 'result', 'layout': 'three', 'won': True, 'again': (1298, 990), 'exit': None}
        paid_done = {'page': 'result', 'layout': 'paid', 'won': True, 'again': (1214, 990), 'exit': (705, 990)}
        states += [paid, dict(paid), paid_done, dict(paid_done)]
    return states


class IncomeReadingTest(TestCase):
    def test_wide_gap_inside_eleven_is_not_the_edge_of_the_icon(self):
        frame, boxes = np.zeros((1080, 1920, 3), np.uint8), []
        for left, right in ((1730, 1767), (1791, 1795), (1813, 1835), (1840, 1862)):  # 图标、1、15、8
            frame[48:74, left:right] = 240
        with patch.object(coffee_idle, 'read_region_words', lambda f, t, *box: boxes.append(box) or ('1158',)):
            self.assertEqual(coffee_idle._income(frame, None), 1158)
        self.assertLess(boxes[0][0], 1791)
        self.assertGreater(boxes[0][0], 1767)


class IdlePlayerTest(TestCase):
    def setUp(self):
        amounts = iter((60, 180, 360, 600, 1000))
        self.enterContext(patch.object(coffee_idle, '_income', lambda *_: next(amounts)))

    def test_counts_exactly_five_cups_then_escapes(self):
        p = coffee_idle.IdlePlayer()
        states = cup_states(1)
        seq = iter(states)
        task, hit = NS(), Mock()
        with patch.object(coffee.Player, 'step', side_effect=lambda *a: next(seq)):
            outcome = None
            for _ in range(40):
                outcome = p.step(None, task, hit)
                if outcome.get('page') == 'idle_escape':
                    break
        self.assertEqual(outcome['page'], 'idle_escape')
        self.assertEqual(p.cups_completed, 5)
        self.assertEqual(p.ending, 'escape')

    def test_four_cups_do_not_escape(self):
        p = coffee_idle.IdlePlayer()
        seq = iter([{'page': page} for page in ('beans', 'extras', 'brew', 'foam')] * 4 + [{'page': 'beans'}])
        task, hit = NS(), Mock()
        with patch.object(coffee.Player, 'step', side_effect=lambda *a: next(seq)):
            for _ in range(17):
                state = p.step(None, task, hit)
                self.assertNotEqual(state['page'], 'idle_escape')
        self.assertEqual(p.cups_completed, 4)
        self.assertIsNone(p.ending)

    def test_cups_without_foam_stage_are_still_counted(self):
        """实机有些订单没有奶泡步骤，中间还夹着 unknown/transition。"""
        p = coffee_idle.IdlePlayer()
        stages = []
        for index in range(5):
            stages += [{'page': 'beans'}, {'page': 'unknown'}, {'page': 'extras'},
                       {'page': 'transition'}, {'page': 'brew'}, {'page': 'unknown'}]
            if index % 2 == 0:
                stages += [{'page': 'foam'}, {'page': 'unknown'}]
        stages += [{'page': 'transition'}, {'page': 'beans'}]
        seq = iter(stages)
        task, hit = NS(), Mock()
        with patch.object(coffee.Player, 'step', side_effect=lambda *a: next(seq)):
            for _ in range(len(stages)):
                state = p.step(None, task, hit)
                if state.get('page') == 'idle_escape':
                    break
        self.assertEqual(state['page'], 'idle_escape')
        self.assertEqual(p.cups_completed, 5)

    def test_exit_transitions_and_pause_detection(self):
        p = coffee_idle.IdlePlayer()
        p.ending = 'escape'
        self.assertEqual(p.step(None, None, None)['page'], 'transition')
        p.escape_sent()
        task = NS()
        def end_step(frame, task_, phase):
            if phase == 'pause':
                return {'page': 'leave', 'click': (191, 985)}
            return {'page': 'end', 'click': (1131, 640)} if p.leave_clicks >= 2 else {'page': 'transition'}

        with patch.object(coffee_business, 'end_step', side_effect=end_step) as end:
            state = p.step(None, task, None)
            self.assertEqual(state['page'], 'idle_leave')
            self.assertEqual(end.call_args.args, (None, task, 'pause'))
            p.after_click(state, task)
            self.assertEqual(p.ending, 'pause')
            self.assertEqual(p.leave_clicks, 1)
            # 第一次点击被淡入动画吞掉时，下一帧仍是暂停菜单；此时要允许再次点击。
            state = p.step(None, task, None)
            self.assertEqual(state['page'], 'idle_leave')
            p.after_click(state, task)
            self.assertEqual(p.leave_clicks, 2)
            self.assertIn('重试 2/4', state.get('label', ''))
            # 确认框出现后只接受确认控件，不再把底下的暂停菜单点一遍。
            state = p.step(None, task, None)
            self.assertEqual(state['page'], 'idle_confirm')
            self.assertEqual(end.call_args.args, (None, task, 'leave'))
            p.after_click(state, task)
            self.assertEqual(p.ending, 'reward')

    def test_error_box_leaves_pause_button_visible_but_blocks_exit(self):
        player = coffee_idle.IdlePlayer()
        player.ending = 'pause'
        frame = np.zeros((1080, 1920, 3), np.uint8)
        task = NS(ocr=lambda **kwargs: [NS(name='退出经营')])
        frame[390:724, 540:1290] = 245
        self.assertNotIn('click', player.step(frame, task, None))
        frame[390:724, 540:1290] = 0
        self.assertEqual(player.step(frame, task, None)['page'], 'idle_leave')

    def test_exit_click_retry_has_a_limit_and_keeps_waiting_for_dialog(self):
        p = coffee_idle.IdlePlayer()
        p.ending = 'escape'
        p.escape_sent()
        task = NS()
        with patch.object(coffee_business, 'end_step', side_effect=lambda frame, task_, phase:
                          {'page': 'leave', 'click': (191, 985)} if phase == 'pause' else
                          {'page': 'transition'}):
            for _ in range(coffee_idle.MAX_LEAVE_CLICKS):
                state = p.step(None, task, None)
                self.assertEqual(state['page'], 'idle_leave')
                p.after_click(state, task)
            self.assertEqual(p.ending, 'confirm')
            self.assertEqual(p.step(None, task, None)['page'], 'transition')
            # 即使已经停止重试，确认框若随后出现仍可继续，不重复点退出经营。
            with patch.object(coffee_business, 'end_step', return_value={'page': 'end', 'click': (1131, 640)}):
                self.assertEqual(p.step(None, task, None)['page'], 'idle_confirm')

    def test_escape_interrupted_retries_only_on_business_page_and_respects_pause(self):
        """A10：发 Esc 失焦后，恢复时暂停菜单优先，需连续两张同代经营页才限次补按，过场/未知不补。"""
        task = NS()
        # 1) 恢复后需连续两张同代新帧确认仍在经营页，才限次补按，达到 MAX_ESCAPE_ATTEMPTS 次后停止。
        p = coffee_idle.IdlePlayer()
        p.cups_completed = 5
        p.ending = 'escape'
        with patch.object(coffee_business, 'end_step', return_value={'page': 'transition'}), \
             patch.object(coffee.Player, 'step', return_value={'page': 'beans'}):
            for attempt in range(1, coffee_idle.MAX_ESCAPE_ATTEMPTS + 1):
                p.escape_interrupted()
                self.assertEqual(p.step(None, task, None)['page'], 'transition')  # 单帧不补按
                state = p.step(None, task, None)
                self.assertEqual(state['page'], 'idle_escape')
                self.assertTrue(state.get('retry'))
                self.assertIn(f'{attempt}/{coffee_idle.MAX_ESCAPE_ATTEMPTS}', state['label'])
            # 超出上限后不再补按
            p.escape_interrupted()
            self.assertEqual(p.step(None, task, None)['page'], 'transition')
            self.assertEqual(p.step(None, task, None)['page'], 'transition')

        # 2) 恢复后暂停菜单已打开：直接切入 pause 返回 idle_leave，不补按 Esc。
        p2 = coffee_idle.IdlePlayer()
        p2.ending = 'escape'
        p2.escape_interrupted()
        with patch.object(coffee_business, 'end_step',
                          return_value={'page': 'leave', 'click': (191, 985), 'label': '退出经营'}):
            state = p2.step(None, task, None)
        self.assertEqual(state['page'], 'idle_leave')
        self.assertEqual(p2.ending, 'pause')
        self.assertEqual(p2.escape_retries, 0)

        # 3) 恢复后在过场/未知页：清空计数，不盲目补按。
        p3 = coffee_idle.IdlePlayer()
        p3.ending = 'escape'
        p3.escape_interrupted()
        pages = iter(({'page': 'beans'}, {'page': 'unknown'}, {'page': 'beans'}, {'page': 'transition'}, {'page': 'beans'}))
        with patch.object(coffee_business, 'end_step', return_value={'page': 'transition'}), \
             patch.object(coffee.Player, 'step', side_effect=lambda *a: next(pages)):
            for _ in range(5):
                self.assertEqual(p3.step(None, task, None)['page'], 'transition')
            self.assertEqual(p3.escape_retries, 0)

    def test_forces_theory_stage_instead_of_another_selected_stage(self):
        p = coffee_idle.IdlePlayer()
        wanted = {'page': 'select', 'click': (230, 462), 'label': '选择理论与实践', 'level': 6}
        with patch.object(coffee.Player, 'step', return_value={'page': 'list', 'click': (1, 1), 'level': 3}), \
             patch.object(coffee_business, 'business', return_value=wanted) as business:
            self.assertEqual(p.step(None, NS(), Mock()), wanted)
            self.assertEqual(business.call_args.args[3], coffee_business.DAILY)

    def test_brew_uses_fast_short_space_tap_without_precise_target(self):
        p = coffee_idle.IdlePlayer()
        precise = {'page': 'brew', 'keys': ('space',), 'seconds': .95, 'target_y': 449}
        with patch.object(coffee.Player, 'step', return_value=precise):
            state = p.step(None, NS(), Mock())
        self.assertEqual(state['page'], 'brew')
        self.assertEqual(state['keys'], ('space',))
        self.assertEqual(state['seconds'], coffee_idle.FAST_TAP_SECONDS)
        self.assertNotIn('target_y', state)

    def test_confirm_dialog_accepts_decoration_read_as_first_ocr_word(self):
        def read(frame, task, x, y, r, b):
            return {
                (550, 300): ('EESIVE8OALADEDONFAINS', '结束经营', '是否结束当前的日常营业关卡?'),
                (697, 604): ('取消',),
                (1040, 604): ('确认',),
            }[(x, y)]
        with patch.object(coffee_business, '_read', side_effect=read):
            state = coffee_business.end_step(None, NS(), 'leave')
        self.assertEqual(state, {'page': 'end', 'click': (1131, 640), 'label': '确认结束经营'})


class IncomeTest(TestCase):
    def setUp(self):
        self.player = coffee_idle.IdlePlayer()
        self.reads = []
        self.task = NS(info_set=Mock(), ocr=self.ocr)
        self.frame = np.zeros((1080, 1920, 3), np.uint8)
        self.frame[44:78, 1741:1788] = 240
        self.frame[47:74, 1807:1863] = 240

    def ocr(self, frame, **kwargs):
        self.reads.append(self.amount)
        self.assertLess(frame.shape[1], 240)
        return [] if self.amount is None else [NS(name=str(self.amount))]

    def step(self, page, amount=None, cards=()):
        self.amount = amount
        state = {'page': page, 'cards': cards}
        with patch.object(coffee.Player, 'step', lambda *args: state):
            return self.player.step(self.frame.copy(), self.task, lambda *args: None)['page']

    def test_spoiled_third_cup_and_fourth_delivery(self):
        self.step('beans', 0)
        for page, amount, cups in (('brew', 60, 1), ('brew', 180, 2), ('extras', 180, 2),
                                   ('brew', 360, 3), ('foam', 600, 4)):
            self.step(page)
            self.assertEqual(self.step('beans', amount), 'beans')
            self.assertEqual(self.player.cups_completed, cups)
            self.step('beans', amount)
        self.assertEqual(self.reads, [60, 180, 180, 360, 600])
        self.task.info_set.assert_any_call('已完成杯数', '3/5（营收 360）')

    def test_waits_for_goal_after_five_deliveries(self):
        for amount in (40, 100, 200, 400, 600, 999):
            self.step('brew')
            self.assertEqual(self.step('beans', amount), 'beans')
        self.step('extras')
        self.assertEqual(self.step('beans', '1,000'), 'idle_escape')
        self.assertEqual(self.player.cups_completed, 7)

    def test_eight_cup_limit(self):
        for cup in range(1, 9):
            self.step('foam')
            self.assertEqual(self.step('beans', cup * 100), 'beans' if cup < 8 else 'idle_escape')

    def test_two_misses_need_brew_or_foam_and_do_not_prove_goal(self):
        self.player.cups_completed = 4
        for page, cups in (('extras', 4), ('brew', 5), ('foam', 6)):
            self.step(page)
            self.step('unknown')
            self.assertEqual(self.step('beans', '6,00'), 'transition')
            self.assertEqual(self.step('beans'), 'beans')
            self.assertEqual(self.player.cups_completed, cups)
            self.step('beans')
        self.assertEqual(len(self.reads), 6)

    def test_new_frame_can_correct_a_miss(self):
        self.step('brew')
        self.step('beans', 60)
        self.step('brew')
        self.assertEqual(self.step('beans'), 'transition')
        self.step('beans', 60)
        self.assertEqual(self.player.cups_completed, 1)

    def test_lower_reading_does_not_make_old_income_count_twice(self):
        for amount in (180, 80, 180):
            self.step('brew')
            self.step('beans', amount)
        self.assertEqual(self.player.cups_completed, 1)

    def test_spoiled_order_gets_its_own_first_press(self):
        def next_step():
            state = {'page': 'beans', 'label': '下一步', 'cards': ('wine', 'nut')}
            with patch.object(coffee.Player, 'step', lambda *_: state):
                return self.player.step(self.frame, self.task, None)

        next_step()
        self.step('extras')
        self.step('beans', 0, ('wine', 'nut'))
        self.assertIn('keys', next_step())
        self.task.info_set.assert_any_call('咖啡速清操作', '咖啡豆与杯型·下一步短按空格 1/2')
        self.assertEqual(self.player.cups_completed, 0)

    def test_new_order_after_transition_when_intermediate_pages_were_missed(self):
        self.step('beans', 0, ('fruit',))
        self.step('transition')
        self.step('unknown')
        self.step('beans', 60, ('fruit', 'medium'))
        self.assertEqual(self.player.cups_completed, 1)

    def test_error_box_on_beans_is_not_a_cup_transition(self):
        self.step('beans', 0, ('fruit', '?'))
        self.frame[390:724, 540:1290] = 245
        self.frame[337:352, 1446:1471] = 220
        self.frame[211:239, 1535:1563] = 245
        self.frame[974:1003, 1644:1721] = 220
        marks = {'coffee_beans': (1485, 162), 'coffee_cups': (1484, 380),
                 'coffee_fruit': (204, 273), 'coffee_next': (1668, 988)}

        def hit(name, *args, **kwargs):
            return marks.get(name)

        for _ in range(3):
            state = self.player.step(self.frame, self.task, hit)
            self.assertEqual(state, {'page': 'unknown'})
            self.assertEqual(self.player.cups_completed, 0)
        self.frame[390:724, 540:1290] = 0
        self.amount = 60
        self.assertEqual(self.player.step(self.frame, self.task, hit)['keys'], ('space',))
        self.assertEqual(self.player.cups_completed, 0)
        self.assertEqual(self.reads, [])

    def test_finish_rereading_even_if_the_card_was_unclear(self):
        self.step('beans', 0, ('wine', 'nut'))
        self.step('transition')
        self.step('beans', None, ('wine', '?'))
        self.step('beans', 0, ('wine', 'nut'))
        self.assertEqual(self.reads, [None, 0])
        self.assertEqual(self.player.cups_completed, 0)


class IdleTaskFlowTest(TestCase):
    def run_idle(self, energy, rounds, first_leave_click_fails=False, partial=None):
        from src.daily_flow.activities import run_activity

        task = NS(config={'总超时（秒）': 60, '领取次数': 15}, idle_clear=True,
                  max_claims=15, sleep=Mock(), info_set=Mock())
        if partial is not None:
            task.config.update({'消耗模式': '部分', '部分领取次数': partial})
        win = NS(hwnd=1)
        task.executor = NS(method=NS(hwnd_window=win), feature_set=Mock(), _last_frame_time=0)
        def button(**kwargs):
            done = task._energy < 20 or (partial and energy - task._energy == partial * 20)
            return [NS(name='退出' if done else '重新挑战')]

        task.ocr = Mock(side_effect=button)
        frames = cup_states(rounds)
        index = [0]
        frame = np.zeros((1080, 1920, 3), np.uint8)

        def next_frame():
            task.executor._last_frame_time += 1
            return frame.copy()

        task.next_frame = next_frame
        task._energy = energy

        def claim(task_, *args, retry):
            self.assertTrue(callable(retry.remaining))
            task_._coffee_last_energy = Balance(task_._energy - coffee_reward.COST, 300)
            task_._energy -= coffee_reward.COST
            return coffee_reward.COST

        def reward_read(frame, task_, hit):
            return coffee_reward.Reward('ready', task_._energy, 300, coffee_reward.COST, (1298, 990), 0)

        native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=None,
                    check=Mock(), click_client=Mock(), send_reward_esc=Mock(), activity_keys=Mock())
        task._native = native

        def fake_step(player, frame, task_, hit):
            if type(player) is coffee.Player:
                return {'page': 'list'}
            if index[0] >= len(frames):
                raise AssertionError('超出行程帧序列')
            state = frames[index[0]]
            index[0] += 1
            return state

        def end_step(frame, task_, phase):
            if phase == 'pause':
                return {'page': 'leave', 'click': (191, 985)}
            if phase == 'workshop':
                return {'page': 'workshop_exit', 'click': (1131, 640)}
            if phase == 'leave':
                if first_leave_click_fails and native.click_client.call_count < 2:
                    return {'page': 'transition'}
                return {'page': 'end', 'click': (1131, 640)}
            return {'page': 'transition'}

        amounts = iter([60, 180, 360, 600, 1000] * rounds)
        with patch.object(coffee.Player, 'step', fake_step), \
             patch.object(coffee_idle, '_income', lambda *_: next(amounts)), \
             patch.object(coffee_business, 'end_step', side_effect=end_step), \
             patch('src.daily_flow.activities.unique_hit', return_value=None), \
             patch.object(coffee_reward, 'balance', side_effect=lambda *a: Balance(task._energy, 300)), \
             patch.object(coffee_idle, 'skip_point', return_value=(622, 990)), \
             patch.object(coffee_reward, 'read_reward', reward_read), \
             patch.object(coffee_reward, 'claim_once', side_effect=claim):
            status = run_activity(task, native, NS(assert_valid=Mock()), NS(assert_clear=Mock()),
                                  'coffee', coffee_idle.IdlePlayer, ())
        return status, native, task

    def test_five_cups_then_exit_and_final_exit(self):
        status, native, task = self.run_idle(31, 1)
        task.info_set.assert_any_call('当前操作', '已完成 5 杯，退出经营')
        labels = [call.args[0] for call in native.click_client.call_args_list]
        self.assertEqual(labels, ['activity_idle_leave', 'activity_idle_confirm', 'activity_result', 'activity_workshop_exit'])
        self.assertEqual(native.click_client.call_args_list[-2].args[1], (705, 990))
        self.assertEqual(native.send_reward_esc.call_count, 2)
        self.assertIn('已核验领取 1/15', status)
        self.assertIn('11/300', status)
        self.assertEqual(task._energy, 11)

    def test_first_swallowed_leave_click_is_dispatched_again(self):
        status, native, task = self.run_idle(31, 1, first_leave_click_fails=True)
        labels = [call.args[0] for call in native.click_client.call_args_list]
        self.assertEqual(labels, ['activity_idle_leave', 'activity_idle_leave',
                                  'activity_idle_confirm', 'activity_result', 'activity_workshop_exit'])
        self.assertIn('已核验领取 1/15', status)
        self.assertEqual(task._energy, 11)

    def test_rechallenges_until_energy_below_twenty(self):
        status, native, task = self.run_idle(51, 2)
        labels = [call.args[0] for call in native.click_client.call_args_list]
        self.assertEqual(labels, ['activity_idle_leave', 'activity_idle_confirm', 'activity_result',
                                  'activity_idle_leave', 'activity_idle_confirm', 'activity_result', 'activity_workshop_exit'])
        self.assertEqual(native.click_client.call_args_list[2].args[1], (1214, 990))
        self.assertEqual(native.click_client.call_args_list[-2].args[1], (705, 990))
        self.assertEqual(native.send_reward_esc.call_count, 3)
        self.assertIn('已核验领取 2/15', status)
        self.assertIn('11/300', status)
        self.assertEqual(task._energy, 11)


    def test_partial_stops_with_energy_left(self):
        status, native, task = self.run_idle(191, 2, partial=2)
        self.assertIn('已核验领取 2/2', status)
        self.assertIn('已点击「退出」', status)
        self.assertEqual(task._energy, 151)
        self.assertEqual(native.send_reward_esc.call_count, 3)

    def test_low_balance_skips_without_claim(self):
        for energy in (0, 19):
            status, native, task = self.run_idle(energy, 1)
            self.assertIn('已核验领取 0/15', status)
            self.assertIn('已点击「退出」', status)
            self.assertEqual(task._energy, energy)
            self.assertEqual(native.click_client.call_args_list[-2].args[1], (622, 990))
            self.assertEqual(native.send_reward_esc.call_count, 2)

    def test_exact_cost_is_claimed(self):
        status, _, task = self.run_idle(20, 1)
        self.assertIn('已核验领取 1/15', status)
        self.assertEqual(task._energy, 0)

    def test_skip_requires_balance_and_exact_button(self):
        hit = Mock(return_value=(622, 990))
        with patch.object(coffee_reward, 'result_view', return_value={'layout': 'three'}), \
             patch.object(coffee_reward, 'balance', return_value=Balance(19, 350)), \
             patch.object(coffee_idle, 'read_region_words', return_value=('跳过并退出',)) as words:
            self.assertEqual(coffee_idle.skip_point(None, None, hit, Balance(19, 350)), (622, 990))
            self.assertIsNone(coffee_idle.skip_point(None, None, hit, Balance(18, 350)))
            self.assertIsNone(coffee_idle.skip_point(None, None, hit, Balance(19, 300)))
            self.assertTrue(coffee_idle._same_balance(Balance(406, 350), Balance(405, 350), True))
            self.assertFalse(coffee_idle._same_balance(Balance(406, 300), Balance(405, 350), True))
            self.assertIsNone(coffee_idle.skip_point(None, None, hit, Balance(20, 350)))
            words.return_value = ('领取奖励',)
            self.assertIsNone(coffee_idle.skip_point(None, None, hit, Balance(19, 350)))

    def test_workshop_exit_requires_its_own_prompt_and_buttons(self):
        dialog = [('装饰', '结束经营'), ('是否退出咖啡工坊?',), ('返回',), ('退出',)]
        with patch.object(coffee_business, '_read', side_effect=dialog):
            state = coffee_business.end_step(None, NS(), 'workshop')
            self.assertEqual(state['page'], 'workshop_exit')
            self.assertEqual(state['click'], (1131, 640))
        for index, word in enumerate(('提示', '是否结束当前的日常营业关卡?', '取消', '确认')):
            wrong = dialog.copy()
            wrong[index] = (word,)
            with self.subTest(word=word), patch.object(coffee_business, '_read', side_effect=wrong):
                self.assertNotIn('click', coffee_business.end_step(None, NS(), 'workshop'))

    def test_unknown_list_or_dialog_stops_without_confirming(self):
        for page in ('unknown', 'list'):
            task, native = Mock(), Mock(point=None)
            with patch.object(coffee.Player, 'step', return_value={'page': page}), \
                 patch.object(coffee_business, 'end_step', return_value={'page': 'transition'}):
                result = coffee_idle.finish(task, native, NS(assert_clear=Mock()), Mock(), lambda f: lambda *a: None, Mock())
            self.assertIn('未确认', result)
            self.assertEqual(native.send_reward_esc.call_count, int(page == 'list'))
            native.click_client.assert_not_called()


class ClaimBudgetTest(TestCase):
    def test_partial_authorization(self):
        from src.daily_flow.reward_budget import idle_limit
        self.assertEqual(idle_limit({'领取次数': 15}), 15)
        for value in (True, 0, 16, -1, '2', None):
            self.assertEqual(idle_limit({'消耗模式': '部分', '部分领取次数': value}), 0)
        self.assertEqual(idle_limit({'消耗模式': '错误'}), 0)
        self.assertEqual(idle_limit({'消耗模式': '部分', '部分领取次数': 2}), 2)


    def test_partial_rejects_excess_budget_before_input(self):
        task = NS(config={'消耗模式': '部分', '部分领取次数': 1}, idle_clear=True, max_claims=15)
        native = Mock()
        self.assertEqual(coffee_reward.claim_once(task, native, None, None, None, None, 40), 0)
        native.click_client.assert_not_called()

    def test_skip_rechecks_after_hover_recovers_and_uses_new_target_without_duplicate(self):
        """finish 悬停复核一帧不符不抛 RuntimeError，放弃旧目标重新 stable 确认，恢复后只点一次。"""
        clicks = []
        native = NS(point=None, send_reward_esc=Mock())

        def click_client(action, point, guard):
            native.point = point
            try:
                guard()
            finally:
                native.point = None
            clicks.append((action, point))

        native.click_client = click_client
        # skip: 稳定在 (618, 990) -> 悬停读到 None（放弃不点）-> 重新稳定在新坐标 (620, 990) -> 悬停通过只点一次
        skips = iter([(618, 990), (618, 990), None, (620, 990), (620, 990), (620, 990)])
        exits = iter([{'page': 'workshop_exit', 'click': (1131, 640)}] * 3)
        with patch.object(coffee_idle, 'skip_point', side_effect=lambda *a, **k: next(skips, None)), \
             patch.object(coffee.Player, 'step', return_value={'page': 'list'}), \
             patch.object(coffee_business, 'end_step', side_effect=lambda *a, **k: next(exits, {'page': 'transition'})):
            result = coffee_idle.finish(Mock(), native, NS(assert_clear=Mock()), Mock(),
                                        lambda f: lambda *a: None, Mock(), skip_energy=Balance(19, 350))
        self.assertEqual(result, '已点击「退出」')
        self.assertEqual(clicks, [('activity_result', (620, 990)), ('activity_workshop_exit', (1131, 640))])
        self.assertEqual(native.send_reward_esc.call_count, 1)

    def test_skip_rechecks_after_hover_stops_at_limit_without_click(self):
        """finish 悬停复核一直不符时，在上限内停止返回未确认，零点击、不发 Esc。"""
        clicks = []
        native = NS(point=None, send_reward_esc=Mock())

        def click_client(action, point, guard):
            native.point = point
            try:
                guard()
            finally:
                native.point = None
            clicks.append((action, point))

        native.click_client = click_client
        seq = iter([(618, 990), (618, 990), None] * 10)
        with patch.object(coffee_idle, 'skip_point', side_effect=lambda *a, **k: next(seq, None)):
            result = coffee_idle.finish(Mock(), native, NS(assert_clear=Mock()), Mock(),
                                        Mock(), Mock(), skip_energy=Balance(19, 350))
        self.assertEqual(result, '未确认跳过并退出')
        self.assertEqual(clicks, [])
        native.send_reward_esc.assert_not_called()

    def test_idle_task_only_allows_fifteen_claims(self):
        from src.daily_flow.reward_budget import claim_allowed
        config = {'领取次数': 15}
        self.assertFalse(claim_allowed(config, 300, 20))
        self.assertTrue(claim_allowed(config, 300, 20, max_count=15))
        self.assertTrue(claim_allowed(config, 20, 20, max_count=15))
        self.assertFalse(claim_allowed(config, 320, 20, max_count=15))

    def test_idle_task_config_keeps_five_cup_goal_and_runtime_limit(self):
        from src.tasks.ActivityTask import CoffeeIdleTask
        task = CoffeeIdleTask(executor=NS(scene=None), app=None)
        self.assertEqual(task.title, '速清空闲行程')
        self.assertIsInstance(task.player(), coffee_idle.IdlePlayer)
        self.assertTrue(task.idle_clear)
        self.assertEqual(task.default_config['消耗模式'], '全部')
        self.assertEqual(task.config_type['消耗模式']['options'], ['全部', '部分'])
        self.assertEqual(task.default_config['部分领取次数'], 1)
        self.assertNotIn('领取次数', task.default_config)
        self.assertEqual(task.default_config['总超时（秒）'], 3600)
        self.assertNotIn('通关后进入下一关', task.default_config)
        self.assertNotIn('末关额外次数', task.default_config)


class NextStepSpaceTest(TestCase):
    """速清把「下一步」改为空格短按，两次不推进就回退点击。"""

    def _step(self, player, state):
        with patch.object(coffee_idle.Player, "step", return_value=dict(state)):
            return player.step(None, NS(info_set=Mock()), Mock())

    def test_next_step_returns_space_state_without_click(self):
        p = coffee_idle.IdlePlayer()
        state = {"page": "beans", "label": "下一步", "click": (1648, 989), "cards": ("milk",)}
        got = self._step(p, state)
        self.assertEqual(got["page"], "beans")
        self.assertEqual(got["keys"], ("space",))
        self.assertTrue(got["next_key"])
        self.assertNotIn("click", got)
        self.assertEqual(got["seconds"], coffee_idle.FAST_TAP_SECONDS)
        self.assertEqual(got["cards"], ("milk",))

    def test_same_page_waits_interval_between_taps_then_falls_back_to_click(self):
        p = coffee_idle.IdlePlayer()
        state = {"page": "extras", "label": "下一步", "click": (1648, 989)}
        with patch.object(coffee_idle, "monotonic", return_value=100.0):
            first = self._step(p, state)
            second = self._step(p, state)
        self.assertIn("keys", first)
        self.assertEqual(second, {"page": "extras"})
        with patch.object(coffee_idle, "monotonic", return_value=100.6):
            self.assertNotIn("keys", self._step(p, state))
        with patch.object(coffee_idle, "monotonic", return_value=101.1):
            third = self._step(p, state)
        self.assertIn("keys", third)
        with patch.object(coffee_idle, "monotonic", return_value=101.3):
            self.assertNotIn("click", self._step(p, state))
        with patch.object(coffee_idle, "monotonic", return_value=102.2):
            fourth = self._step(p, state)
        self.assertEqual(fourth, state)

    def test_first_press_works_without_confirming_unselected_syrup(self):
        player = coffee_idle.IdlePlayer()
        order = ('wine', 'large', 'nut')
        beans = {'page': 'beans', 'label': '下一步', 'cards': order}
        with patch.object(coffee_idle, 'monotonic', lambda: 10):
            self.assertIn('keys', self._step(player, beans))
        with patch.object(coffee_idle, 'monotonic', lambda: 10.6):
            self.assertNotIn('keys', self._step(player, beans))
        with patch.object(coffee_idle, 'monotonic', lambda: 10.8):
            syrup = {'page': 'extras', 'label': '榛果糖浆', 'click': (1651, 503), 'cards': order}
            self.assertEqual(self._step(player, syrup), syrup)
            self.assertIn('keys', self._step(player, dict(beans, page='extras')))

    def test_same_page_with_different_order_does_not_get_second_press(self):
        for page in ('beans', 'extras'):
            player = coffee_idle.IdlePlayer()
            state = {'page': page, 'label': '下一步', 'cards': ('wine', 'nut')}
            with patch.object(coffee_idle, 'monotonic', lambda: 10):
                self.assertIn('keys', self._step(player, state))
            with patch.object(coffee_idle, 'monotonic', lambda: 12):
                self.assertNotIn('keys', self._step(player, dict(state, cards=('wine', 'sugar'))))

    def test_new_cup_resets_next_step_space_tries(self):
        p = coffee_idle.IdlePlayer()
        state = {"page": "beans", "label": "下一步", "click": (1648, 989)}
        p.cups_completed = 1
        p._next_key_page = ("beans", 1)
        p._next_key_tries = 2
        with patch.object(coffee_idle, "monotonic", return_value=200.0):
            got = self._step(p, state)
        self.assertEqual(got, state)
        p.cups_completed = 2
        with patch.object(coffee_idle, "monotonic", return_value=200.3):
            got = self._step(p, state)
        self.assertIn("keys", got)


class IdleStageGuardTest(TestCase):
    def test_non_last_stage_returns_transition_instead_of_misclicking(self):
        p = coffee_idle.IdlePlayer()
        wrong_stage = {'page': 'list', 'click': (1667, 932), 'label': '苦中亦有甜 · 开始制作', 'level': 3}
        for wanted in ({'page': 'transition'}, {'page': 'unknown'}, {}):
            with self.subTest(wanted=wanted), \
                 patch.object(coffee.Player, 'step', return_value=dict(wrong_stage)), \
                 patch.object(coffee_business, 'business', return_value=wanted):
                got = p.step(None, NS(), Mock())
            self.assertEqual(got, {'page': 'transition'})
            self.assertNotIn('click', got)
        # 即便 super() 认为是末关，business 发现左栏不一致返回 transition 时也不能点
        last_stage = {'page': 'list', 'click': (1667, 932), 'label': '理论与实践 · 开始制作', 'level': coffee_business.LAST}
        with patch.object(coffee.Player, 'step', return_value=dict(last_stage)), \
             patch.object(coffee_business, 'business', return_value={'page': 'transition'}):
            self.assertEqual(p.step(None, NS(), Mock()), {'page': 'transition'})

    def test_propagates_locked_last_stuck_except_during_reward_wait(self):
        stuck = {'page': 'stuck', 'label': '未确认「理论与实践」已解锁'}
        wrong_stage = {'page': 'list', 'click': (1667, 932), 'level': 3}
        p = coffee_idle.IdlePlayer()
        now = [10.0]
        with patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee.Player, 'step', return_value=dict(wrong_stage)), \
             patch.object(coffee_business, 'business', return_value=stuck):
            self.assertEqual(p.step(None, NS(), Mock()), {'page': 'transition'})
            now[0] = 15.0
            self.assertEqual(p.step(None, NS(), Mock()), stuck)
        # 确认结束等待结算页期间，列表闪回不得传播 stuck 或点击开始
        p.ending = 'reward'
        with patch.object(coffee.Player, 'step', return_value=dict(wrong_stage)), \
             patch.object(coffee_business, 'business', side_effect=AssertionError('等待结算时不应调 business')):
            self.assertEqual(p.step(None, NS(), Mock()), {'page': 'transition'})

    def test_4k_ocr_parity_prevents_select_transition_oscillation_and_split_dialogs(self):
        frame = np.zeros((1080, 1920, 4), np.uint8)
        frame[101:142, 113:234, :3] = 220
        frame[912:952, 1613:1725, :3] = 220
        for i in range(len(coffee_business.STAGES)):
            y = round(270 + 106.67 * i)
            frame[y - 38:y + 6, 280:337, :3] = 220
            for x in (97, 132, 168):
                frame[y - 12:y + 12, x - 13:x + 13, 1] = 230
                frame[y - 12:y + 12, x - 5:x + 5, 1] = 60
        y_last = round(270 + 106.67 * coffee_business.LAST)
        frame[y_last - 42:y_last - 2, 50:58, 1] = 245

        words = {104: ('咖啡', '工坊'), 64: ('日常', '营业'), 526: ('理论', '与实践', '20'), 1560: ('开始', '制作')}
        task = NS(config={}, ocr=Mock())
        p = coffee_idle.IdlePlayer()
        with patch.object(coffee, 'read_region_words', side_effect=lambda f, t, x, *_: words.get(x, ())), \
             patch.object(coffee_business, '_read', side_effect=lambda f, t, x, *_: words.get(x, ())):
            got = p.step(frame, task, lambda *a, **k: None)
        self.assertEqual((got['page'], got['level'], got['click']), ('list', coffee_business.LAST, (1667, 932)))
        # 暂停/退出工坊/结束关卡/营业失败拆词同样认得出
        with patch.object(coffee_business, '_read', return_value=('退出', '经营')):
            self.assertEqual(coffee_business.end_step(None, NS(), 'pause')['page'], 'leave')
        with patch.object(coffee_business, '_read', side_effect=[('装饰', '结束', '经营'), ('是否退出', '咖啡工坊？'), ('返', '回'), ('退', '出')]):
            self.assertEqual(coffee_business.end_step(None, NS(), 'workshop')['page'], 'workshop_exit')
        with patch.object(coffee_business, '_read', side_effect=[('结束', '经营', '是否结束当前', '的日常营业关卡?'), ('取', '消'), ('确', '认')]):
            self.assertEqual(coffee_business.end_step(None, NS(), 'leave')['page'], 'end')
        p2 = coffee_idle.IdlePlayer()
        p2.ending = 'reward'
        fail_map = {858: ('营业', '失败'), 615: ('退', '出'), 1110: ('重新', '挑战')}
        with patch.object(coffee_idle, 'read_region_words', side_effect=lambda f, t, x, *_: fail_map.get(x, ())):
            failed = p2.step(np.zeros((1080, 1920, 4), np.uint8), NS(ocr=Mock()),
                             lambda name, *a, **k: (705, 989) if name == 'coffee_exit' else None)
        self.assertEqual((failed['page'], failed['click']), ('campaign_exit', (705, 989)))

    def _list_frame(self, lit_count, selected):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[101:142, 113:234] = 220
        frame[912:952, 1613:1725] = 220
        for i in range(lit_count):
            y = round(270 + 106.67 * i)
            frame[y - 38:y + 6, 280:337] = 220
            for x in (97, 132, 168):
                frame[y - 12:y + 12, x - 13:x + 13, 1] = 230
                frame[y - 12:y + 12, x - 5:x + 5, 1] = 60
        y_sel = round(270 + 106.67 * selected)
        frame[y_sel - 42:y_sel - 2, 50:58, 1] = 245
        return frame

    def test_idle_waits_for_dim_last_stage_then_recovers_without_duplicate_click(self):
        dim = self._list_frame(6, 5)
        lit = self._list_frame(7, 5)
        task = NS(config={}, ocr=Mock())
        now = [100.0]

        def words(frame, t, x, y, r, b):
            if x == 104:
                return ('咖啡工坊',)
            if x == 64:
                return ('日常营业',)
            if x == 526:
                return (coffee_business.STAGES[5], '15')
            if x == 1560:
                return ('开始制作',)
            if x == 73:
                return (coffee_business.STAGES[coffee_business.LAST],)
            return ()

        player = coffee_idle.IdlePlayer()
        with patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'read_region_words', side_effect=words), \
             patch.object(coffee_business, '_read', side_effect=words):
            first = player.step(dim, task, lambda *a, **k: None)
            self.assertEqual(first, {'page': 'transition'})
            self.assertNotIn('click', first)
            now[0] = 101.0
            second = player.step(lit, task, lambda *a, **k: None)
        self.assertEqual(second['page'], 'select')
        self.assertEqual(second['label'], '选择理论与实践')

    def test_idle_dim_last_stage_stops_at_deadline_even_with_parent_step_and_flicker(self):
        dim = self._list_frame(6, 5)
        blank = np.zeros((1080, 1920, 3), np.uint8)
        task = NS(config={}, ocr=Mock())
        now = [200.0]

        def words(frame, t, x, y, r, b):
            return {104: ('咖啡工坊',), 64: ('日常营业',),
                    526: (coffee_business.STAGES[5], '15'), 1560: ('开始制作',)}.get(x, ())

        player = coffee_idle.IdlePlayer()
        with patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'read_region_words', side_effect=words), \
             patch.object(coffee_business, '_read', side_effect=words):
            # 第 0 秒未亮：等待，不立刻 stuck
            self.assertEqual(player.step(dim, task, lambda *a, **k: None), {'page': 'transition'})
            # 中间夹了一帧黑屏闪烁，不重置 5 秒截止时间
            now[0] = 202.0
            self.assertEqual(player.step(blank, task, lambda *a, **k: None), {'page': 'unknown'})
            # 第 4 秒仍未亮（父类 super().step 每次成功读出列表，不应重置等待计时）
            now[0] = 204.0
            self.assertEqual(player.step(dim, task, lambda *a, **k: None), {'page': 'transition'})
            # 到 5 秒截止时限，返回 stuck
            now[0] = 205.0
            self.assertEqual(player.step(dim, task, lambda *a, **k: None),
                             {'page': 'stuck', 'label': '未确认「理论与实践」已解锁'})

    def test_idle_dim_last_stage_does_not_reset_on_single_frame_lit_flicker(self):
        """单帧亮起返回 select/list 或读不清时不重置 5 秒截止时间；真正点击进入下一步后才重置。"""
        dim = self._list_frame(6, 5)
        lit = self._list_frame(7, 5)
        lit_last = self._list_frame(7, 6)
        task = NS(config={}, ocr=Mock())
        now = [200.0]

        def words(frame, t, x, y, r, b):
            if x == 104:
                return ('咖啡工坊',)
            if x == 64:
                return ('日常营业',)
            if x == 526:
                selected_last = (frame[round(270 + 106.67 * 6) - 42:round(270 + 106.67 * 6) - 2, 50:58, 1] > 230).sum() >= 40
                return (coffee_business.STAGES[6], '20') if selected_last else (coffee_business.STAGES[5], '15')
            if x == 1560:
                return ('开始制作',)
            if x == 73:
                return (coffee_business.STAGES[coffee_business.LAST],)
            return ()

        player = coffee_idle.IdlePlayer()
        with patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'read_region_words', side_effect=words), \
             patch.object(coffee_business, '_read', side_effect=words):
            self.assertEqual(player.step(dim, task, lambda *a, **k: None), {'page': 'transition'})
            now[0] = 202.0
            selected = player.step(lit, task, lambda *a, **k: None)
            self.assertEqual(selected['page'], 'select')
            now[0] = 203.0
            self.assertEqual(player.step(dim, task, lambda *a, **k: None), {'page': 'transition'})
            now[0] = 204.5
            started = player.step(lit_last, task, lambda *a, **k: None)
            self.assertEqual(started['page'], 'list')
            now[0] = 205.0
            self.assertEqual(player.step(dim, task, lambda *a, **k: None),
                             {'page': 'stuck', 'label': '未确认「理论与实践」已解锁'})
            # 真正点击进入下一步（选择末关）后，重新获得完整 5 秒窗口。
            player.after_click(selected, task)
            now[0] = 210.0
            self.assertEqual(player.step(dim, task, lambda *a, **k: None), {'page': 'transition'})
            now[0] = 214.5
            self.assertEqual(player.step(dim, task, lambda *a, **k: None), {'page': 'transition'})
            now[0] = 215.0
            self.assertEqual(player.step(dim, task, lambda *a, **k: None),
                             {'page': 'stuck', 'label': '未确认「理论与实践」已解锁'})

    def test_idle_dim_last_stage_alternating_lit_flicker_stops_within_limit_in_run_activity(self):
        """末关亮暗逐帧交替闪烁时，run_activity 不会点击也不会突破 5 秒上限。"""
        from src.daily_flow.activities import run_activity

        dim = self._list_frame(6, 5)
        lit = self._list_frame(7, 5)
        now = [300.0]
        win = NS(hwnd=1)
        clicks = []
        idx = [0]

        def click_client(key, point, guard):
            guard()
            clicks.append((key, point))

        native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=None,
                    check=Mock(), click_client=click_client, activity_keys=Mock(), send_reward_esc=Mock())
        ex = NS(method=NS(hwnd_window=win), feature_set=Mock(), _last_frame_time=0)

        def next_frame():
            now[0] += .1
            ex._last_frame_time = now[0]
            frame = dim if idx[0] % 2 == 0 else lit
            idx[0] += 1
            return frame.copy()

        def sleep(seconds):
            now[0] += seconds

        def words(frame, t, x, y, r, b):
            if x == 104:
                return ('咖啡工坊',)
            if x == 64:
                return ('日常营业',)
            if x == 526:
                return (coffee_business.STAGES[5], '15')
            if x == 1560:
                return ('开始制作',)
            if x == 73:
                return (coffee_business.STAGES[coffee_business.LAST],)
            return ()

        task = NS(config={'总超时（秒）': 60, '消耗模式': '部分', '部分领取次数': 1}, idle_clear=True,
                  max_claims=15, executor=ex, next_frame=next_frame, sleep=sleep, info_set=Mock(), ocr=Mock())

        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), \
             patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch('src.daily_flow.activities.unique_hit', return_value=None), \
             patch.object(coffee, 'read_region_words', side_effect=words), \
             patch.object(coffee_business, '_read', side_effect=words):
            status = run_activity(task, native, NS(assert_valid=Mock()), NS(assert_clear=Mock()),
                                  'coffee', coffee_idle.IdlePlayer, ())
        self.assertEqual(status, '未确认「理论与实践」已解锁')
        self.assertEqual(clicks, [])
        self.assertLess(now[0] - 300.0, 7.0)

    def test_idle_dim_last_stage_recovers_in_run_activity_without_duplicate_click(self):
        from src.daily_flow.activities import run_activity

        dim = self._list_frame(6, 5)
        lit = self._list_frame(7, 5)
        lit_last = self._list_frame(7, 6)
        now = [300.0]
        win = NS(hwnd=1)
        clicks = []
        stage = [5]

        def click_client(key, point, guard):
            guard()
            clicks.append((key, point))
            if key == 'activity_select':
                stage[0] = 6

        native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=None,
                    check=Mock(), click_client=click_client, activity_keys=Mock(), send_reward_esc=Mock())
        frames = [dim, lit, lit, lit_last, lit_last]
        idx = [0]

        def next_frame():
            now[0] += .1
            ex._last_frame_time = now[0]
            if idx[0] < len(frames):
                frame = frames[idx[0]]
                idx[0] += 1
                return frame.copy()
            return lit_last.copy()

        ex = NS(method=NS(hwnd_window=win), feature_set=Mock(), _last_frame_time=0)

        def sleep(seconds):
            now[0] += seconds

        def words(frame, t, x, y, r, b):
            if x == 104:
                return ('咖啡工坊',)
            if x == 64:
                return ('日常营业',)
            if x == 526:
                return (coffee_business.STAGES[stage[0]], '20' if stage[0] == 6 else '15')
            if x == 1560:
                return ('开始制作',)
            if x == 73:
                return (coffee_business.STAGES[coffee_business.LAST],)
            return ()

        task = NS(config={'总超时（秒）': 60, '消耗模式': '部分', '部分领取次数': 1}, idle_clear=True,
                  max_claims=15, executor=ex, next_frame=next_frame, sleep=sleep, info_set=Mock(), ocr=Mock())

        class StopAfterStart(coffee_idle.IdlePlayer):
            def after_click(self, state, t):
                super().after_click(state, t)
                if state['page'] == 'list':
                    self._done = True

            def step(self, frame, t, hit):
                if getattr(self, '_done', False):
                    return {'page': 'stuck', 'label': '已开始'}
                return super().step(frame, t, hit)

        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), \
             patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch('src.daily_flow.activities.unique_hit', return_value=None), \
             patch.object(coffee, 'read_region_words', side_effect=words), \
             patch.object(coffee_business, '_read', side_effect=words):
            status = run_activity(task, native, NS(assert_valid=Mock()), NS(assert_clear=Mock()),
                                  'coffee', StopAfterStart, ())
        self.assertEqual(status, '已开始')
        self.assertEqual([k for k, _ in clicks], ['activity_select', 'activity_list'])

    def test_idle_escape_focus_loss_retries_and_reaches_pause(self):
        """A10 端到端：run_activity 发 Esc 时失焦，恢复后仍在经营页则补按 Esc 并进入暂停退出。"""
        from src.daily_flow.activities import run_activity
        from src.daily_flow.window_retry import INTERRUPTIONS, WindowTemporarilyBlocked

        self.addCleanup(INTERRUPTIONS.clear)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        now = [300.0]
        win = NS(hwnd=1)
        escapes = [0]
        clicks = []
        paused = [False]

        def send_reward_esc(guard):
            escapes[0] += 1
            if escapes[0] == 1:
                raise WindowTemporarilyBlocked('窗口失焦')
            paused[0] = True

        def click_client(key, point, guard):
            guard()
            clicks.append(key)

        native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=None,
                    check=Mock(), click_client=click_client, activity_keys=Mock(),
                    send_reward_esc=send_reward_esc)
        ex = NS(method=NS(hwnd_window=win), feature_set=Mock(), _last_frame_time=0)

        def next_frame():
            now[0] += .1
            ex._last_frame_time = now[0]
            return frame.copy()

        def sleep(seconds):
            now[0] += seconds

        task = NS(config={'总超时（秒）': 60, '消耗模式': '部分', '部分领取次数': 1}, idle_clear=True,
                  max_claims=15, executor=ex, next_frame=next_frame, sleep=sleep, info_set=Mock(), ocr=Mock(),
                  wait_window_ready=lambda *a: True)

        class EscapeOnStart(coffee_idle.IdlePlayer):
            def __init__(self):
                super().__init__()
                self._triggered = False

            def step(self, f, t, hit):
                if not self._triggered:
                    self._triggered = True
                    self.cups_completed = 5
                    self.ending = 'escape'
                    return {'page': 'idle_escape', 'label': '已完成 5 杯，退出经营'}
                if clicks:
                    return {'page': 'stuck', 'label': '已点击退出经营'}
                return super().step(f, t, hit)

        def fake_end_step(f, t, phase):
            if phase == 'pause' and paused[0]:
                return {'page': 'leave', 'click': (191, 985), 'label': '退出经营'}
            return {'page': 'transition'}

        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), \
             patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch('src.daily_flow.activities.unique_hit', return_value=None), \
             patch.object(coffee.Player, 'step', return_value={'page': 'beans'}), \
             patch.object(coffee_business, 'end_step', side_effect=fake_end_step):
            status = run_activity(task, native, NS(assert_valid=Mock()), NS(assert_clear=Mock()),
                                  'coffee', EscapeOnStart, ())
        self.assertEqual(status, '已点击退出经营')
        self.assertEqual(escapes[0], 2)
        self.assertEqual(clicks, ['activity_idle_leave'])

    def test_escape_interrupted_delayed_pause_menu_does_not_resend_esc(self):
        """A10 反例 1：已发 Esc 失焦，恢复后暂停菜单延迟淡入（第 2 帧或按前核对帧出现）→ 不补按 Esc。"""
        from src.daily_flow.activities import run_activity
        from src.daily_flow.window_retry import INTERRUPTIONS, WindowTemporarilyBlocked

        self.addCleanup(INTERRUPTIONS.clear)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for pause_on_read in (2, 3):  # 2=恢复后第2帧打开暂停；3=两帧经营页后按前核对帧打开暂停
            with self.subTest(pause_on_read=pause_on_read):
                now = [300.0]
                win = NS(hwnd=1)
                escapes = [0]
                clicks = []
                reads = [0]

                def send_reward_esc(guard):
                    escapes[0] += 1
                    if escapes[0] == 1:
                        raise WindowTemporarilyBlocked('窗口失焦')

                def click_client(key, point, guard):
                    guard()
                    clicks.append(key)

                native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=None,
                            check=Mock(), click_client=click_client, activity_keys=Mock(),
                            send_reward_esc=send_reward_esc)
                ex = NS(method=NS(hwnd_window=win), feature_set=Mock(), _last_frame_time=0)

                def next_frame():
                    now[0] += .1
                    ex._last_frame_time = now[0]
                    return frame.copy()

                def sleep(seconds):
                    now[0] += seconds

                task = NS(config={'总超时（秒）': 60, '消耗模式': '部分', '部分领取次数': 1}, idle_clear=True,
                          max_claims=15, executor=ex, next_frame=next_frame, sleep=sleep, info_set=Mock(), ocr=Mock(),
                          wait_window_ready=lambda *a: True)

                class EscapeOnStart(coffee_idle.IdlePlayer):
                    def __init__(self):
                        super().__init__()
                        self._triggered = False

                    def step(self, f, t, hit):
                        if not self._triggered:
                            self._triggered = True
                            self.cups_completed = 5
                            self.ending = 'escape'
                            return {'page': 'idle_escape', 'label': '已完成 5 杯，退出经营'}
                        if clicks:
                            return {'page': 'stuck', 'label': '已点击退出经营'}
                        return super().step(f, t, hit)

                def fake_end_step(f, t, phase):
                    if phase == 'pause':
                        reads[0] += 1
                        if reads[0] >= pause_on_read:
                            return {'page': 'leave', 'click': (191, 985), 'label': '退出经营'}
                    return {'page': 'transition'}

                with patch('src.daily_flow.activities.monotonic', lambda: now[0]), \
                     patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
                     patch.object(coffee, 'monotonic', lambda: now[0]), \
                     patch('src.daily_flow.activities.unique_hit', return_value=None), \
                     patch.object(coffee.Player, 'step', return_value={'page': 'beans'}), \
                     patch.object(coffee_business, 'end_step', side_effect=fake_end_step):
                    status = run_activity(task, native, NS(assert_valid=Mock()), NS(assert_clear=Mock()),
                                          'coffee', EscapeOnStart, ())
                self.assertEqual(status, '已点击退出经营')
                self.assertEqual(escapes[0], 1)  # 延迟淡入暂停菜单：未补按第二次 Esc
                self.assertEqual(clicks, ['activity_idle_leave'])

    def test_escape_interrupted_second_block_or_reconnect_resets_confirmation(self):
        """A10 反例 2：恢复后遇到重连或第二次遮挡，清空确认计数，需重新两张同代经营页才补按。"""
        # 1) 重连反例：第 1 帧经营页后发生重连，重连后第 1 帧不能与重连前拼成补按，再见同代第 2 帧才补按。
        task = NS()
        p = coffee_idle.IdlePlayer()
        p.cups_completed = 5
        p.ending = 'escape'
        p.escape_interrupted()
        epoch = [10]
        with patch.object(coffee_idle, 'recoveries', side_effect=lambda: epoch[0]), \
             patch.object(coffee_business, 'end_step', return_value={'page': 'transition'}), \
             patch.object(coffee.Player, 'step', return_value={'page': 'beans'}):
            self.assertEqual(p.step(None, task, None)['page'], 'transition')  # epoch=10 第 1 帧
            epoch[0] = 11  # 发生重连
            self.assertEqual(p.step(None, task, None)['page'], 'transition')  # epoch=11 第 1 帧，不拼旧帧
            self.assertEqual(p.escape_retries, 0)
            state = p.step(None, task, None)  # epoch=11 第 2 帧，同代两帧确认
            self.assertEqual(state['page'], 'idle_escape')
            self.assertEqual(p.escape_retries, 1)

        # 2) 第二次遮挡反例：run_activity 补按前再次失焦，未误发 Esc，第二次恢复后两帧+按前核对才补按。
        from src.daily_flow.activities import run_activity
        from src.daily_flow.window_retry import INTERRUPTIONS, WindowTemporarilyBlocked

        self.addCleanup(INTERRUPTIONS.clear)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        now = [300.0]
        win = NS(hwnd=1)
        escapes = [0]
        clicks = []
        paused = [False]
        second_block = [True]

        def send_reward_esc(guard):
            escapes[0] += 1
            if escapes[0] == 1:
                raise WindowTemporarilyBlocked('首次失焦')
            paused[0] = True

        def click_client(key, point, guard):
            guard()
            clicks.append(key)

        frame_calls = [0]

        def next_frame():
            now[0] += .1
            ex._last_frame_time = now[0]
            frame_calls[0] += 1
            # 第 1 帧首次 idle_escape，第 2-3 帧恢复后两张经营页，第 4 帧为按前核对帧：触发二次遮挡。
            if second_block[0] and frame_calls[0] == 4:
                second_block[0] = False
                raise WindowTemporarilyBlocked('二次遮挡')
            return frame.copy()

        native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=None,
                    check=Mock(), click_client=click_client, activity_keys=Mock(),
                    send_reward_esc=send_reward_esc)
        ex = NS(method=NS(hwnd_window=win), feature_set=Mock(), _last_frame_time=0)

        def sleep(seconds):
            now[0] += seconds

        task_run = NS(config={'总超时（秒）': 60, '消耗模式': '部分', '部分领取次数': 1}, idle_clear=True,
                      max_claims=15, executor=ex, next_frame=next_frame, sleep=sleep, info_set=Mock(), ocr=Mock(),
                      wait_window_ready=lambda *a: True)
        step_pages = []

        class EscapeOnStart(coffee_idle.IdlePlayer):
            def __init__(self):
                super().__init__()
                self._triggered = False

            def step(self, f, t, hit):
                if not self._triggered:
                    self._triggered = True
                    self.cups_completed = 5
                    self.ending = 'escape'
                    return {'page': 'idle_escape', 'label': '已完成 5 杯，退出经营'}
                if clicks:
                    return {'page': 'stuck', 'label': '已点击退出经营'}
                res = super().step(f, t, hit)
                step_pages.append(res['page'])
                return res

        def fake_end_step(f, t, phase):
            if phase == 'pause' and paused[0]:
                return {'page': 'leave', 'click': (191, 985), 'label': '退出经营'}
            return {'page': 'transition'}

        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), \
             patch.object(coffee_idle, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch('src.daily_flow.activities.unique_hit', return_value=None), \
             patch.object(coffee.Player, 'step', return_value={'page': 'beans'}), \
             patch.object(coffee_business, 'end_step', side_effect=fake_end_step):
            status = run_activity(task_run, native, NS(assert_valid=Mock()), NS(assert_clear=Mock()),
                                  'coffee', EscapeOnStart, ())
        self.assertEqual(status, '已点击退出经营')
        self.assertFalse(second_block[0])  # 确认真的触发了二次遮挡
        self.assertEqual(step_pages[:4], ['transition', 'idle_escape', 'transition', 'idle_escape'])
        self.assertEqual(escapes[0], 2)
        self.assertEqual(clicks, ['activity_idle_leave'])
