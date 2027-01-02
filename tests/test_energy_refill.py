import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.idle_balance import Balance
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import energy_refill as er


HAS_OK = importlib.util.find_spec('ok') is not None


class RefillTest(unittest.TestCase):
    def test_closing_page_allows_one_recovered_point(self):
        before = er.Refill('choose', 5, Balance(1, 240))
        after = er.Refill('choose', 4, Balance(61, 240))
        for back, ok in ((61, True), (62, True), (63, False), (60, False)):
            with self.subTest(back=back):
                task = SimpleNamespace(config={er.LIMIT: 1}, sleep=Mock(), info_set=Mock())
                native, sent = Mock(point=None), []
                native.click_client.side_effect = lambda name, *_a, **_k: sent.append(name)
                clock = iter(range(0, 1000))

                def read(*_):
                    if 'energy_close' in sent:
                        return er.Refill()
                    return after if 'energy_choose' in sent else before

                def offer(_image):
                    return Balance(back, 240) if 'energy_close' in sent else before.energy

                with (patch.object(er, 'reader', return_value=Mock()), patch.object(er, 'read', side_effect=read),
                      patch.object(er, 'monotonic', side_effect=lambda: next(clock) * .1)):
                    def drink():
                        return er.replenish(task, native, SimpleNamespace(), Mock(spec=ActionJournal), Mock(),
                                            before.energy, (1131, 763), offer_balance=offer)
                    if ok:
                        self.assertEqual(drink(), back)
                    else:
                        with self.assertRaisesRegex(RuntimeError, '未确认返回'):
                            drink()
                self.assertEqual(sent.count('energy_choose'), 1)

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
            er.spent(task, lease)   # 领到奖以后才轮到下一瓶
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

    def _simulate_training(self, start_energy, *, limit, bottles, runs=8, rate=None, auto_rate=False,
                           task=None, on_after_claim=None):
        """用真实 run_training + run_rounds + execute + SharedBudget 模拟完整历练消耗与当场喝药。"""
        from src.daily_flow import consumption_plan as cp, reward_budget as rb
        from src.daily_flow.modules import training_run as tr

        rate = rate or tr.DOUBLE
        card = {rb.ENABLED: True, rb.ENERGY_LIMIT: limit, er.LIMIT: bottles}
        cfg = {tr.TARGET: '日常筹备', '日常筹备': tr.EXERCISE, tr.ALLOW: True,
               tr.RATE: rate, tr.RUNS: runs, tr.RESERVE: 0}
        if auto_rate:
            cfg[tr.training_options.AUTO] = True
            cfg[cp.TRAIN_MODE_KEY] = cp.MODE_ALL
            cfg[cp.TRAIN_ALL_PLAN_KEY] = cp.training_all_to_config([tr.EXERCISE])
            cfg[cp.RATE_KEY] = cp.RATE_AUTO
        if task is None:
            shared = rb.SharedBudget.start(card)
            task = SimpleNamespace(
                config=cfg,
                energy_config=card,
                shared_budget=shared,
                _sp_bottles=0,
                sleep=lambda s: None,
                info_set=Mock(),
                log_info=Mock(),
                executor=SimpleNamespace(feature_set=Mock()),
            )
        else:
            task.config.update(cfg)
            shared = task.shared_budget
        journal = ActionJournal().for_module('training')
        lease = SimpleNamespace()
        energy = [start_energy]
        events = []
        claim_count = [0]
        state = [tr.Scene('list', (872, 458), energy[0], energy_cap=240)]
        reward_mode = ['double' if rate == tr.DOUBLE else 'single']

        def send(name, point, guard, *, once=None):
            guard()
            if name == 'training_list':
                state[0] = tr.Scene('travel', (1470, 916), energy[0], energy_cap=240)
            elif name == 'training_travel':
                state[0] = tr.Scene('open_prompt')
            elif name == 'training_difficulty':
                state[0] = tr.Scene('enter', (1580, 960), energy[0], level=5, energy_cap=240)
            elif name == 'training_enter':
                state[0] = tr.Scene('battle')
            elif name == 'training_single':
                reward_mode[0] = 'double'
                state[0] = tr.Scene('double', (1132, 762), energy[0], alternate=(1314, 477), energy_cap=240)
            elif name == 'training_double':
                reward_mode[0] = 'single'
                state[0] = tr.Scene('single', (1132, 762), energy[0], alternate=(1314, 611), energy_cap=240)
            elif name == 'training_confirm':
                cost = 60 if reward_mode[0] == 'double' else 30
                self.assertGreaterEqual(energy[0], cost)
                events.append(('claim', cost, energy[0], task._sp_bottles))
                energy[0] -= cost
                claim_count[0] += 1
                state[0] = tr.Scene('result', (960, 900), double_badge=cost == 60,
                                    retry_point=(1400, 900), retry_label_cost=30)
                if on_after_claim is not None:
                    on_after_claim(claim_count[0])
            elif name == 'training_retry':
                state[0] = tr.Scene('battle')
            elif name == 'training_result':
                state[0] = tr.Scene('open_prompt')

        def keys(seq, dur, guard, **kwargs):
            guard()
            if state[0].page == 'open_prompt':
                state[0] = tr.Scene('difficulty', (1580, 960), energy[0], level=5, energy_cap=240)
            elif state[0].page == 'reward_prompt':
                page = reward_mode[0]
                other = 611 if page == 'single' else 477
                state[0] = tr.Scene(page, (1132, 762), energy[0], alternate=(1314, other), energy_cap=240)

        def combat(*args, **kwargs):
            state[0] = tr.Scene('reward_prompt')
            return '胜利'

        def fake_replenish(t, nat, lse, jrn, grd, balance, point, **kwargs):
            # 经过真实的 automatic / remaining / counter / shared 校验后才允许喝药。
            self.assertGreater(er.remaining(t, lse), 0)
            self.assertLess(balance.amount, kwargs.get('price', 60))
            self.assertLessEqual(balance.amount + er.GAIN, balance.cap)
            run = er.counter(t, lse)
            run._sp_bottles = getattr(run, '_sp_bottles', 0) + 1
            events.append(('drink', balance.amount, run._sp_bottles))
            energy[0] += er.GAIN
            page = reward_mode[0]
            other = 611 if page == 'single' else 477
            state[0] = tr.Scene(page, (1132, 762), energy[0], alternate=(1314, other), energy_cap=240)
            return energy[0]

        def fake_pre_refill(t, nat, jrn, frm, grd, plus, balance, count, used=None):
            for _ in range(count):
                t._sp_bottles = getattr(t, '_sp_bottles', 0) + 1
                if used is not None:
                    used.append(1)
                events.append(('drink', energy[0], t._sp_bottles))
                energy[0] += er.GAIN
            state[0] = tr.Scene(state[0].page, state[0].point, energy[0],
                                level=state[0].level, energy_cap=240)
            return energy[0]

        def sample(reward=False, **kwargs):
            if state[0].page in ('single', 'double'):
                page = reward_mode[0]
                other = 611 if page == 'single' else 477
                return tr.Scene(page, (1132, 762), energy[0], alternate=(1314, other), energy_cap=240)
            return state[0]

        driver = SimpleNamespace(click_client=send, activity_keys=keys, point=None,
                                 post_enabled=lambda: False)
        session = SimpleNamespace(sample=sample, guard=lambda: None, turn_probe=None,
                                  measure_turn=None, walk_probe=None)
        with (patch.object(tr, 'open_session', return_value=session),
              patch.object(tr.combat, 'run_combat', side_effect=combat),
              patch.object(er, 'replenish', side_effect=fake_replenish, create=True),
              patch.object(er, 'refill', side_effect=fake_pre_refill),
              patch.object(er, 'before_training', wraps=er.before_training) as pre_drink):
            receipt = tr.TrainingReceipt()
            tr.run_training(task, driver, lease, journal, target=tr.EXERCISE, receipt=receipt,
                            direct_only=auto_rate, auto_rate=auto_rate, planned_runs=runs if auto_rate else None)
        return shared.energy.spent, task._sp_bottles, energy[0], events, pre_drink.called

    def test_full_240_limit_360_spends_own_first_then_drinks_2_bottles_to_360(self):
        """从满 240 开始、上限 360（2 瓶）：先花完自带 240，不够再喝 2 瓶，总计花 360。"""
        spent, drank, left, events, pre_called = self._simulate_training(240, limit=360, bottles=2, runs=6)
        self.assertEqual((spent, drank, left), (360, 2, 0))
        self.assertFalse(pre_called)
        claims = [e for e in events if e[0] == 'claim']
        drinks = [i for i, e in enumerate(events) if e[0] == 'drink']
        # 前 4 场（240 精力）一瓶未喝，第 5、6 场领奖时才各自喝 1 瓶。
        self.assertEqual(len(claims), 6)
        self.assertTrue(all(c[3] == 0 for c in claims[:4]))
        self.assertEqual(drinks, [4, 6])

    def test_start_100_limit_360_spends_own_first_and_never_exceeds_220(self):
        """从 100 开始、上限 360（2 瓶）：先花自带精力，最多喝 2 瓶，总花费不超过 220。"""
        for auto_rate, expected_spent in ((True, 210), (False, 180)):
            with self.subTest(auto_rate=auto_rate):
                spent, drank, left, events, pre_called = self._simulate_training(
                    100, limit=360, bottles=2, runs=8, auto_rate=auto_rate)
                # 第一场一定先花自带精力，不先喝药。
                self.assertEqual(events[0][0], 'claim')
                self.assertEqual(events[0][3], 0)
                self.assertFalse(pre_called)
                self.assertEqual(drank, 2)
                self.assertEqual(spent, expected_spent)
                self.assertLessEqual(spent, 220)

    @unittest.skipUnless(HAS_OK, '需要 ok-script')
    def test_duplicate_daily_start_never_resets_bottles_or_exceeds_cap(self):
        """一键日常运行中重复启动被拒时，不得清零已用瓶数；原轮次结束后新轮次才从 0 重计。"""
        import tempfile
        from pathlib import Path
        from src.daily_flow import daily_checkpoint_runtime as rt, extras, reward_budget as rb
        from src.daily_flow.daily_resume import CheckpointStore
        from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
        from src.daily_flow.modules import training_run as tr
        from src.tasks import DailyUnifiedTask as entry

        card = {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 2, '保存执行报告': False,
                '自动执行授权': True, tr.ALLOW: True}
        task = SimpleNamespace(
            config=dict(card),
            default_config={},
            sleep=lambda s: None,
            info_set=Mock(),
            log_info=Mock(),
            log_warning=Mock(),
            log_error=Mock(),
            show_results=Mock(),
            clear_results=Mock(),
            check_runtime=Mock(),
            executor=SimpleNamespace(feature_set=Mock()),
        )
        observed = {}

        with tempfile.TemporaryDirectory() as tmp:
            store = CheckpointStore(Path(tmp) / 'daily-resume.json')

            def make_recorder(t, cfg, *, persist=True):
                return rt.RuntimeCheckpointRecorder(store, ['training'], 'digest-dup', persist=persist)

            class TrainingHookModule:
                module_id = 'training'
                display_name = '自动历练'
                order = 50
                evidence_level = EvidenceLevel.OFFLINE_VERIFIED

                def run(self_mod, run_task, lease, gateway, **options):
                    def on_after_claim(n):
                        if n == 3:
                            # 第三场结算后（已花 180、喝完 2 瓶）模拟同一实例被重复启动。
                            observed['before_dup'] = (run_task._sp_bottles, run_task.shared_budget)
                            run_task._sp_unspent = 61
                            entry.DailyUnifiedTask.run(run_task)
                            observed['after_dup'] = (run_task._sp_bottles, run_task.shared_budget)
                            observed['unspent'] = run_task._sp_unspent

                    spent, drank, left, events, _ = self._simulate_training(
                        100, limit=360, bottles=2, runs=8, task=run_task, on_after_claim=on_after_claim)
                    observed['result'] = (spent, drank, left, events)
                    return ModuleResult('training', ModuleStatus.COMPLETED, '自动历练', actions=1, returned_home=True)

            task.build_modules = Mock(return_value=[TrainingHookModule()])
            fake_orch = Mock()

            def run_orch(t, modules, gateway, **kwargs):
                from src.daily_flow.report import DailyReport
                rep = DailyReport.create()
                for m in modules:
                    rep.modules.append(m.run(t, SimpleNamespace(), gateway))
                return rep.finish('completed')

            fake_orch.side_effect = lambda t, mods, gw, **kw: SimpleNamespace(run=lambda: run_orch(t, mods, gw, **kw))

            with (patch.object(entry, 'create_recorder_for_task', side_effect=make_recorder),
                  patch.object(entry, 'DailyOrchestrator', side_effect=fake_orch),
                  patch.object(entry, 'check_camera_input'),
                  patch.object(entry, 'ActionJournal', return_value=ActionJournal()),
                  patch.object(entry.og, 'my_app', Mock(), create=True),
                  patch.object(extras, 'chosen', return_value=[])):
                entry.DailyUnifiedTask.run(task)

            # 重复启动被拒绝且没有重置瓶数或替换账本；最终严格停在 2 瓶、180 精力（<=220）。
            self.assertEqual(observed['before_dup'][0], 2)
            self.assertEqual(observed['after_dup'][0], 2)
            self.assertEqual(observed['unspent'], 61)   # 上一瓶补到多少也照样记着
            self.assertIs(observed['before_dup'][1], observed['after_dup'][1])
            spent, drank, left, events = observed['result']
            self.assertEqual((spent, drank, left), (180, 2, 40))
            self.assertEqual(sum(1 for e in events if e[0] == 'drink'), 2)
            self.assertTrue(any('跳过重复启动' in str(c) for c in task.log_warning.call_args_list))

            # 计划损坏拦截时同样不得重置瓶数。
            task._plan_error = '计划损坏'
            entry.DailyUnifiedTask.run(task)
            self.assertEqual(task._sp_bottles, 2)
            task._plan_error = None

            # 前一轮结束释放锁后，新一轮成功取得运行权时从 0 重新计数。
            seen_fresh = []

            class CheckFreshModule:
                module_id = 'training'
                display_name = '自动历练'
                order = 50
                evidence_level = EvidenceLevel.OFFLINE_VERIFIED

                def run(self_mod, run_task, lease, gateway, **options):
                    seen_fresh.append((run_task._sp_bottles, run_task._sp_unspent))
                    return ModuleResult('training', ModuleStatus.COMPLETED, '自动历练', actions=0, returned_home=True)

            task._sp_unspent = 61
            task.build_modules = Mock(return_value=[CheckFreshModule()])
            with (patch.object(entry, 'create_recorder_for_task', side_effect=make_recorder),
                  patch.object(entry, 'DailyOrchestrator', side_effect=fake_orch),
                  patch.object(entry, 'check_camera_input'),
                  patch.object(entry, 'ActionJournal', return_value=ActionJournal()),
                  patch.object(entry.og, 'my_app', Mock(), create=True),
                  patch.object(extras, 'chosen', return_value=[])):
                entry.DailyUnifiedTask.run(task)
            self.assertEqual(seen_fresh, [(0, None)])

    @unittest.skipUnless(HAS_OK, '需要 ok-script')
    def test_daily_shares_bottles_across_three_modes_and_standalone_resets(self):
        """一键日常里历练、重案、旅馆共用瓶数；单次/独立入口各自从 0 重新计数。"""
        from src.daily_flow import reward_budget as rb
        from src.tasks.BaseSPTask import start_energy_run

        card = {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 3}
        daily = SimpleNamespace(config=card, shared_budget=rb.SharedBudget.start(card),
                                _sp_bottles=0, sleep=Mock(), info_set=Mock())
        hotel_in_daily = SimpleNamespace(config={}, within=daily, sleep=Mock(), info_set=Mock())

        def drink_once(task, lease):
            before = er.Refill('choose', 5, Balance(10, 240))
            back = er.Refill('back', energy=Balance(70, 240))
            pages = iter([before]*3 + [back]*2)
            with patch.object(er, 'reader', return_value=Mock()), patch.object(er, 'read', lambda *_: next(pages)):
                left = er.replenish(task, Mock(), lease, ActionJournal().for_module('training'),
                                    Mock(), Balance(10, 240), (1131, 763), offer_balance=lambda _: Balance(10, 240))
            er.spent(task, lease)   # 领到奖以后才轮到下一瓶
            return left

        # 一键日常里：历练（1）+ 重案回顾（2）+ 旅馆换新租约（3）共用同一份计数器。
        self.assertEqual(drink_once(daily, SimpleNamespace()), 70)
        self.assertEqual(drink_once(daily, SimpleNamespace()), 70)
        self.assertEqual(drink_once(hotel_in_daily, SimpleNamespace()), 70)
        self.assertEqual(daily._sp_bottles, 3)
        self.assertEqual(er.remaining(daily, SimpleNamespace()), 0)
        self.assertEqual(er.remaining(hotel_in_daily, SimpleNamespace()), 0)
        self.assertFalse(er.can_cover(hotel_in_daily, SimpleNamespace(), 10, 60, shared=daily.shared_budget.energy))

        # 独立入口：每次 start_energy_run 都从 0 重新计数。
        executor = SimpleNamespace(get_task_by_class_name=lambda name: daily if name == 'DailyUnifiedTask' else None)
        for _ in range(2):
            standalone = SimpleNamespace(config={}, executor=executor, sleep=Mock(), info_set=Mock())
            start_energy_run(standalone)
            self.assertEqual(standalone._sp_bottles, 0)
            self.assertEqual(er.remaining(standalone, SimpleNamespace()), 3)
            self.assertEqual(drink_once(standalone, SimpleNamespace()), 70)
            self.assertEqual(standalone._sp_bottles, 1)
            # 再次启动同一独立任务，重新从 0 数。
            start_energy_run(standalone)
            self.assertEqual(standalone._sp_bottles, 0)
            self.assertEqual(er.remaining(standalone, SimpleNamespace()), 3)

    def test_zero_bottles_and_yellow_currency_never_used(self):
        """设为不喝时一瓶都不用；选中第二格（黄币）或文案不符时一律拒绝。"""
        task = SimpleNamespace(config={er.LIMIT: 0}, _sp_bottles=0, sleep=Mock(), info_set=Mock())
        lease = SimpleNamespace()
        self.assertEqual(er.automatic(task), 0)
        self.assertEqual(er.remaining(task, lease), 0)
        self.assertFalse(er.can_cover(task, lease, 10, 60))
        native, journal = Mock(), ActionJournal().for_module('training')
        with patch.object(er, 'reader', return_value=Mock()), self.assertRaises(RuntimeError):
            er.replenish(task, native, lease, journal, Mock(), Balance(10, 240), (1131, 763),
                         offer_balance=lambda _: Balance(10, 240))
        native.click_client.assert_not_called()

        # 非紫色稳定剂文案（例如黄币兑换）绝不被 read() 认成可确认页。
        yellow = {(470, 268, 640, 318): er.TITLE, (838, 506, 940, 536): '50',
                  (740, 568, 1180, 612): '消耗50原石补充60精力', (1060, 738, 1204, 790): '确认',
                  (1644, 36, 1738, 86): '10/240'}
        with patch.object(er, '_text', lambda frame, t, box: frame.get(box, '')), \
             patch.object(er, 'purple_selected', return_value=True):
            self.assertEqual(er.read(yellow, None).page, 'unknown')

    def test_energy_card_removes_training_only_potion_hint(self):
        """精力卡片去掉「目前只有自动历练会喝药」的旧提示。"""
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / 'src/look/today.py').read_text(encoding='utf-8')
        self.assertNotIn('目前只有「自动历练」会喝药', source)
        self.assertNotIn('目前只有自动历练会喝药', source)


if __name__ == '__main__':
    unittest.main()
