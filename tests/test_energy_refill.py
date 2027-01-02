import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.idle_balance import Balance
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import energy_refill as er


class RefillTest(unittest.TestCase):
    def test_only_first_selected_purple_card(self):
        import numpy as np
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        image[410:465, 870:900] = (200, 80, 140)
        image[401:512, [822, 955]] = 240
        self.assertTrue(er.purple_selected(image))
        image[401:512, [967, 1097]] = 240
        self.assertFalse(er.purple_selected(image))
        image[401:512, [822, 955]] = 0
        self.assertFalse(er.purple_selected(image))
        image[401:512, [822, 955]] = 240
        image[401:512, [967, 1097]] = 0
        image[410:465, 870:900] = (30, 180, 240)
        self.assertFalse(er.purple_selected(image))

    def test_reward_refill_and_limit(self):
        task = SimpleNamespace(config={er.LIMIT: 2}, sleep=Mock(), info_set=Mock())
        lease = SimpleNamespace()
        for second in (False, True):
            journal, native = Mock(spec=ActionJournal), Mock()
            before = er.Refill('choose', 5, Balance(1, 240))
            amount = er.Refill('amount', 5, before.energy)
            back = er.Refill('back', energy=Balance(61, 240))
            pages = iter([before]*3 + [amount]*3*second + [back]*2)
            with patch.object(er, 'reader', return_value=Mock()), patch.object(er, 'read', lambda *_: next(pages)):
                result = er.replenish(task, native, lease, journal, Mock(), before.energy, (1131, 763),
                                      offer_balance=lambda _: before.energy)
            self.assertEqual(result, 61)
            journal.confirm.assert_called_once()
            self.assertEqual([c.args[0] for c in native.click_client.call_args_list],
                             ['energy_reward_open', 'energy_choose'] + ['energy_confirm']*second)
        self.assertFalse(er.can_cover(task, lease, 1, 60))
        self.assertFalse(er.can_cover(task, SimpleNamespace(), 60, 60))
        task.config[er.LIMIT] = 0
        self.assertFalse(er.can_cover(task, SimpleNamespace(), 1, 60))

    def test_card_authorization_and_shared_counter(self):
        owner = SimpleNamespace(config={er.LIMIT: 4}, _sp_bottles=1)
        task = SimpleNamespace(config={}, within=owner)
        self.assertEqual(er.remaining(task, SimpleNamespace()), 3)
        # 补足迹传入 LIMIT: 0 时覆盖日常卡片，不喝药。
        topup = SimpleNamespace(config={er.LIMIT: 0}, within=owner)
        self.assertEqual(er.remaining(topup, SimpleNamespace()), 0)
        owner._sp_bottles = 4
        self.assertEqual(er.remaining(task, SimpleNamespace()), 0)

    def test_daily_count_survives_new_window_lease(self):
        task = SimpleNamespace(config={er.LIMIT: 2}, _sp_bottles=1)
        self.assertEqual(er.remaining(task, SimpleNamespace()), 1)
        self.assertFalse(er.can_cover(task, SimpleNamespace(), 1, 60, reserve=10))
        task._sp_bottles += 1
        self.assertFalse(er.can_cover(task, SimpleNamespace(), 1, 60))

    def test_reward_open_interruption_keeps_pending_and_never_retries(self):
        task = SimpleNamespace(config={er.LIMIT: 1}, sleep=Mock())
        native, journal = Mock(), Mock(spec=ActionJournal)
        def interrupt(*args):
            journal.begin.assert_called_once()
            raise RuntimeError('窗口变化')

        native.click_client.side_effect = interrupt
        with patch.object(er, 'reader', return_value=Mock()), self.assertRaisesRegex(RuntimeError, '窗口变化'):
            er.replenish(task, native, SimpleNamespace(), journal, Mock(), Balance(59, 240), (1131, 763),
                         offer_balance=lambda _: Balance(59, 240))
        native.click_client.assert_called_once()
        journal.mark_uncertain.assert_called_once()
        journal.confirm.assert_not_called()

    def test_round_receipt_and_budget_at_open_press(self):
        from contextlib import nullcontext
        from src.daily_flow import reward_budget as rb

        for change in ('before_press', 'after_press', 'sibling_budget'):
            with self.subTest(change=change):
                cfg = {rb.ENABLED: True, rb.ENERGY_LIMIT: 60, er.LIMIT: 1}
                owner = SimpleNamespace(config=cfg, shared_budget=rb.SharedBudget.start(cfg), _sp_bottles=0)
                task = SimpleNamespace(config={}, within=owner, sleep=Mock())
                root = ActionJournal()
                journal = root.for_module('training')
                sibling = root.for_module('weekly_review')
                initial = Balance(1, 240)
                page = [initial]
                sent = []
                budget = owner.shared_budget.energy

                class Native:
                    point = None

                    def click_client(driver, name, point, guard, *, once=None):
                        guard()
                        driver.point = point
                        if change == 'before_press':
                            page[0] = None
                        if change == 'sibling_budget':
                            self.assertTrue(budget.begin('other', 30, balance=60, authorized=30))
                        guard()
                        with once if once is not None else nullcontext():
                            sent.append(name)
                        if change == 'after_press':
                            page[0] = None
                            guard()
                        raise RuntimeError('unexpected dispatch')

                    click_client.tracks_press = True

                native = Native()
                with patch.object(er, 'reader', return_value=lambda: page[0]):
                    with self.assertRaises(RuntimeError):
                        er.replenish(task, native, SimpleNamespace(), journal, lambda: None,
                                     initial, (1, 2), offer_balance=lambda image: image)
                owner.shared_budget.check_records(root)
                self.assertEqual(sent, ['energy_reward_open'] if change == 'after_press' else [])
                self.assertEqual(bool(sibling.pending_message()), change == 'after_press')
                self.assertEqual(budget.journal_locked, change == 'after_press')
                self.assertEqual(budget.pending, 'other' if change == 'sibling_budget' else None)
                self.assertEqual(owner._sp_bottles, 0)
                if change == 'after_press':
                    self.assertTrue(journal.current.uncertain)
                    with self.assertRaises(RuntimeError):
                        sibling.assert_clear()

    def test_changed_selection_never_confirms(self):
        task = SimpleNamespace(config={er.LIMIT: 1}, sleep=Mock())
        before = er.Refill('choose', 5, Balance(1, 240))
        native, journal = Mock(), Mock(spec=ActionJournal)
        with (patch.object(er, 'reader', return_value=Mock()),
              patch.object(er, 'read', side_effect=[before, before, er.Refill()]),
              patch.object(er, '_text', return_value=''), self.assertRaises(RuntimeError)):
            er.replenish(task, native, SimpleNamespace(), journal, Mock(), before.energy, (1131, 763),
                         offer_balance=lambda _: before.energy)
        self.assertEqual(native.click_client.call_count, 1)
        journal.mark_uncertain.assert_called_once()

    def test_only_matching_source_can_open_refill(self):
        for entry in ('offer_balance', 'detail_balance'):
            for change in ('page', 'balance', 'permission', 'shared_limit'):
                with self.subTest(entry=entry, change=change):
                    settings = {er.LIMIT: 1}
                    task = SimpleNamespace(config=settings, sleep=Mock())
                    lease = SimpleNamespace()
                    original = Balance(1, 240)
                    screen = {'page': 'source', 'balance': original}
                    sent = []
                    native = SimpleNamespace(point=None)

                    def source(image):
                        if change == 'permission' and native.point is not None:
                            settings[er.LIMIT] = 0  # 授权在核对最新画面期间被撤销。
                        return image['balance'] if image['page'] == 'source' else None

                    def press(name, point, guard):
                        guard()
                        if change == 'page':
                            screen['page'] = 'popup'
                        elif change == 'balance':
                            screen['balance'] = Balance(2, 240)
                        elif change == 'shared_limit':
                            lease._sp_bottles = 1
                        native.point = point
                        guard()
                        sent.append(name)
                        raise AssertionError('guard did not stop the send')

                    native.click_client = press
                    journal = Mock(spec=ActionJournal, wraps=ActionJournal().for_module('training'))
                    with (patch.object(er, 'reader', return_value=lambda: screen),
                          self.assertRaises(RuntimeError)):
                        er.replenish(task, native, lease, journal,
                                     Mock(), original, (1131, 763), **{entry: source})
                    self.assertEqual(sent, [])
                    journal.withdraw_unsent.assert_called_once()
                    journal.mark_uncertain.assert_not_called()

    def test_dismissing_refill_requires_the_same_page_at_press(self):
        initial, topped = Balance(1, 240), Balance(61, 240)
        for stopped in ('obtained_before_close', 'close', 'obtained_after_close'):
            with self.subTest(stopped=stopped):
                task = SimpleNamespace(config={er.LIMIT: 1}, sleep=Mock(), info_set=Mock())
                screen = [initial]
                sent = []
                before, after = er.Refill('choose', 3, initial), er.Refill('choose', 2, topped)
                got = er.Refill('obtained')
                native, journal = SimpleNamespace(point=None), Mock(spec=ActionJournal)
                forbidden = 'energy_close' if stopped == 'close' else 'energy_obtained'

                def press(name, point, guard):
                    native.point = None
                    guard()
                    if name == forbidden:
                        screen[0] = er.Refill()  # 在悬停期间换页。
                    native.point = point
                    guard()
                    sent.append(name)
                    if name == forbidden:
                        raise AssertionError('clicked on a different screen')
                    screen[0] = {'energy_reward_open': before, 'energy_choose':
                                 got if stopped == 'obtained_before_close' else after,
                                 'energy_close': got}[name]

                native.click_client = press
                with (patch.object(er, 'reader', return_value=lambda: screen[0]),
                      patch.object(er, 'read', side_effect=lambda image, _: image if isinstance(image, er.Refill) else er.Refill()),
                      self.assertRaises(RuntimeError)):
                    er.replenish(task, native, SimpleNamespace(), journal, Mock(), initial, (1131, 763),
                                 offer_balance=lambda image: image if isinstance(image, Balance) else None)
                self.assertNotIn(forbidden, sent)
                if stopped == 'obtained_before_close':
                    journal.mark_uncertain.assert_called_once()
                    journal.confirm.assert_not_called()
                else:
                    journal.confirm.assert_called_once()  # (+60, -1) 已确认，未乱点关闭。

    def test_obtained_hint(self):
        words = {(890, 208, 1030, 262): '已获得'}
        with patch.object(er, '_text', lambda f, t, box: words.get(box, '')):
            for hint, page in (('点击空白区域关闭', 'obtained'), ('点击空自区域关闭', 'obtained'),
                               ('点击空白区域查看', 'unknown'), ('点击空白处继续', 'unknown')):
                words[850, 970, 1070, 1012] = hint
                self.assertEqual(er.read(None, None).page, page, hint)

    def test_potion_pages_read_both_numbers(self):
        choose = {(470, 268, 640, 318): er.TITLE, (838, 506, 940, 536): '3',
                  (740, 568, 1180, 612): er.SENTENCE, (1060, 738, 1204, 790): '确认',
                  (1644, 36, 1738, 86): '117/350'}
        amount = {(565, 312, 732, 362): er.TITLE, (830, 486, 892, 518): '1/3',
                  (790, 524, 890, 556): '稳定剂', (870, 574, 1050, 612): '兑换次数:1',
                  (1060, 694, 1204, 746): '确认', (1788, 36, 1880, 86): '117/350'}
        with patch.object(er, '_text', lambda frame, task, box: frame.get(box, '')), patch.object(er, 'purple_selected', return_value=True):
            for page in (choose, amount):
                self.assertEqual(er.read(page, None).energy, (117, 350))

    def test_bottles(self):
        for args, expected in (((41, 30, 2, 0, 1), 1), ((41, 30, 1, 0, 5), 0), ((10, 60, 3, 0, 3), 3),
                               ((10, 60, 3, 0, 0), 0), ((200, 60, 4, 0, 5), 0), ((10, 30, 6, 100, 1), 0),
                               ((70, 60, 2, 0, 5), 1)):
            self.assertEqual(er.bottles(Balance(args[0], 240), *args[1:]), expected, args)

    def test_bottles_follow_cost_order_and_stop_at_full(self):
        for balance, costs, reserve, limit, expected in (
                (30, (60, 30), 0, 3, 1),
                (0, (60, 30), 0, 3, 2),
                (30, (60, 30), 90, 1, 0),
                (30, (60, 30), 60, 1, 0),  # 不能跳过付不起的首场去打单倍
                (30, (30, 60), 60, 1, 1),
                (120, (60,) * 5, 0, 3, 2),
                (121, (60,) * 5, 0, 3, 1)):
            with self.subTest(balance=balance, costs=costs, reserve=reserve):
                self.assertEqual(er.bottles_for_costs(Balance(balance, 240), costs, reserve, limit), expected)

    def test_bottles_use_the_displayed_cap(self):
        self.assertEqual(er.bottles(Balance(200, 350), 60, 5, 0, 3), 2)
        self.assertEqual(er.bottles(Balance(100, 140), 60, 2, 0, 3), 0)

    def test_count_refill_obeys_runs_budget_and_reserves(self):
        task = SimpleNamespace(config={er.LIMIT: 3}, sleep=Mock(), info_set=Mock())
        for runs, budget, reserve, shared_reserve, expected in (
                (1, 90, 0, 0, 0), (2, 89, 0, 0, 0), (2, 90, 0, 0, 1),
                (2, 90, 60, 0, 2), (2, 90, 0, 90, 0)):
            policy = SimpleNamespace(cost=60, runs=runs, budget=budget, reserve=reserve)
            with self.subTest(policy=policy, shared=shared_reserve), patch.object(er, 'refill') as use:
                er.before_training(task, Mock(), Mock(), lambda: SimpleNamespace(page='list', energy=60, energy_cap=240),
                                   Mock(), policy, costs=(60, 30), shared_reserve=shared_reserve)
                self.assertEqual(use.call_args.args[-2] if use.called else 0, expected)

    def run_refill(self, views, close=True):
        views = iter(views)
        last = [None]
        def read(*_):
            last[0] = next(views, last[0])
            return last[0]
        journal, native = Mock(spec=ActionJournal), Mock()
        task = SimpleNamespace(sleep=lambda s: None, info_set=Mock())
        with patch.object(er, 'read', read), patch.object(er, '_text', lambda *a: '70/240'):
            try:
                result = er.refill(task, native, journal, Mock(), Mock(), (1682, 61), Balance(10, 240), 1)
            except RuntimeError as error:
                result = str(error)
        return result, journal, [c.args[0] for c in native.click_client.call_args_list]

    def test_uses_one_and_confirms(self):
        a, b, c, o, n = (er.Refill('choose', 10, Balance(10, 240)), er.Refill('amount', 10, Balance(10, 240)), er.Refill('choose', 9, Balance(70, 240)),
                         er.Refill('obtained'), er.Refill())
        result, journal, clicks = self.run_refill([a, a, b, b, c, c, o, n])
        self.assertEqual(result, 70)
        journal.confirm.assert_called_once()
        self.assertEqual(clicks, ['energy_plus', 'energy_choose', 'energy_confirm', 'energy_close', 'energy_obtained'])

    def test_off_by_default_and_only_for_more_fights(self):
        policy = SimpleNamespace(cost=30, budget=60, runs=2, reserve=0)
        size, window = (1920, 1080), SimpleNamespace(hwnd=7)
        native = SimpleNamespace(size=size, hwnd_window=window, target=7)
        for limit, energy, page, used in ((0, 10, 'list', None), (None, 10, 'list', None), (True, 10, 'list', None),
                                          (3, 60, 'list', None), (3, 10, 'portal', None), (3, 10, 'list', 1)):
            now = [0.]
            task = SimpleNamespace(config={} if limit is None else {er.LIMIT: limit}, info_set=Mock(),
                                   sleep=lambda s: now.__setitem__(0, now[0]+s))
            with self.subTest(limit=limit, energy=energy, page=page), patch.object(er, 'refill') as refill, \
                    patch.object(er, 'monotonic', lambda: now[0]):
                er.before_training(task, native, Mock(), lambda: SimpleNamespace(page=page, energy=energy, energy_cap=240), Mock(), policy)
                self.assertEqual(refill.call_args and refill.call_args.args[-2], used)

    def test_standalone_uses_card_instead_of_old_potion_setting(self):
        policy = SimpleNamespace(cost=60, budget=180, runs=3, reserve=0)
        for old, card in ((3, 0), (0, 1), (3, 2)):
            task = SimpleNamespace(config={er.LIMIT: old}, energy_config={er.LIMIT: card}, sleep=Mock(), info_set=Mock())
            with self.subTest(old=old, card=card), patch.object(er, 'refill') as use:
                er.before_training(task, Mock(), Mock(), lambda: SimpleNamespace(page='list', energy=60, energy_cap=240),
                                   Mock(), policy, [])
                self.assertEqual(use.call_args.args[-2] if use.called else 0, card)

    def test_limit_is_shared_when_moving_to_another_dungeon(self):
        """第一个副本补过药却不能直达，换下一个时只能用剩下的额度。"""
        policy = SimpleNamespace(cost=60, budget=240, runs=4, reserve=0)
        window = SimpleNamespace(hwnd=7)
        native = SimpleNamespace(size=(1920, 1080), hwnd_window=window, target=7)

        def refill(*args):
            args[-1].extend(['t']*args[-2])
        for limit, expected in ((1, [1]), (3, [3]), (4, [3, 1])):
            used, calls = [], []
            task = SimpleNamespace(config={er.LIMIT: limit}, info_set=Mock(), sleep=lambda s: None)
            with self.subTest(limit=limit), patch.object(er, 'refill', side_effect=refill) as mock:
                for _ in range(3):  # 每次都像刚打开列表一样，余额不够
                    er.before_training(task, native, Mock(), lambda: SimpleNamespace(page='list', energy=10, energy_cap=240), Mock(),
                                       policy, used)
                calls = [c.args[-2] for c in mock.call_args_list]
            self.assertEqual((calls, len(used)), (expected, limit))

    def test_potion_counts_once_it_is_pressed_even_if_the_result_is_unknown(self):
        a, b = er.Refill('choose', 10, Balance(10, 240)), er.Refill('amount', 10, Balance(10, 240))
        used, views, last, now = [], iter([a, a, b, b]), [None], [0.]

        def read(*_):
            last[0] = next(views, er.Refill())
            return last[0]
        task = SimpleNamespace(sleep=lambda s: now.__setitem__(0, now[0]+s), info_set=Mock())
        journal = Mock(spec=ActionJournal)
        with patch.object(er, 'read', read), patch.object(er, 'monotonic', lambda: now[0]), \
                self.assertRaises(RuntimeError):
            er.refill(task, Mock(), journal, Mock(), Mock(), (1682, 61), Balance(10, 240), 1, used)
        self.assertEqual(len(used), 1)
        journal.mark_uncertain.assert_called_once()

    def test_changed_cap_before_and_after_the_potion(self):
        a = er.Refill('choose', 10, Balance(10, 240))
        b = er.Refill('amount', 10, Balance(10, 240))
        wrong = er.Refill('amount', 10, Balance(10, 300))
        _, journal, clicks = self.run_refill([a, a, wrong, wrong])
        self.assertNotIn('energy_confirm', clicks)
        journal.begin.assert_not_called()
        wrong = er.Refill('choose', 9, Balance(70, 300))
        _, journal, clicks = self.run_refill([a, a, b, b, wrong, wrong])
        self.assertEqual(clicks.count('energy_confirm'), 1)
        journal.mark_uncertain.assert_called_once()

    def test_energy_not_readable_at_first_is_waited_for(self):
        """弹窗刚淡入时精力读成空，等读出来再用，不拿空读数去比。"""
        blank, a = er.Refill('choose', 10), er.Refill('choose', 10, Balance(10, 240))
        empty, b = er.Refill('amount', 10), er.Refill('amount', 10, Balance(10, 240))
        c, o, n = er.Refill('choose', 9, Balance(70, 240)), er.Refill('obtained'), er.Refill()
        result, journal, clicks = self.run_refill([blank]*3+[a, a]+[empty]*3+[b, b, c, c, o, n])
        self.assertEqual(result, 70)
        journal.confirm.assert_called_once()
        self.assertEqual(clicks.count('energy_confirm'), 1)

    def test_mismatched_energy_uses_nothing(self):
        a = er.Refill('choose', 10, Balance(30, 240))
        result, journal, clicks = self.run_refill([a, a])
        self.assertIn('未使用', result)
        journal.begin.assert_not_called()
        self.assertEqual(clicks, ['energy_plus'])


if __name__ == '__main__':
    unittest.main()
