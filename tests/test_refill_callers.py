"""会补药的四处都走真的 replenish()，只替换画面和输入，数实际按了几次「使用」。

一瓶到账、还没核验过领奖以前，读数变少只可能是读错：不再打开补充页，也不再用第二瓶。"""
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.daily_flow import failure, reward_budget as rb
from src.daily_flow.contracts import ModuleStatus
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import energy_refill as er, hotel_reward as hotel, hotel_special as special
from src.daily_flow.modules import training_run as tr, weekly_review_runner as weekly
from src.tasks.BaseSPTask import start_energy_run
from tests import test_training_run, test_weekly_review_runner

CARD = {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 4}
STOPPED = '上一瓶已补到 61 精力、还没领奖，现在却读到 1，停止补充'


class Bag:
    """补充页：选药 → 数量 → 到账。energy 是画面上显示的精力，读错时各页读到的都是它。"""

    def __init__(self, energy, owned=9):
        self.energy, self.owned = energy, owned
        self.page, self.point, self.pressed = 'source', None, []

    def click_client(self, name, point, guard):
        self.point = None
        guard()
        self.point = point
        guard()
        self.pressed.append(name)
        if name == 'energy_confirm':
            self.energy += er.GAIN
            self.owned -= 1
        self.page = {'energy_plus': 'choose', 'energy_reward_open': 'choose', 'energy_choose': 'amount',
                     'energy_confirm': 'choose', 'energy_close': 'source'}[name]

    def read(self, _image, _task):
        if self.page == 'source':
            return er.Refill()
        return er.Refill(self.page, self.owned, er.Balance(self.energy, 240))

    @property
    def opened(self):
        return sum(name in ('energy_plus', 'energy_reward_open') for name in self.pressed)

    @property
    def drunk(self):
        return self.pressed.count('energy_confirm')


class RefillCallersTest(unittest.TestCase):
    def daily(self):
        """同一轮里各玩法共用的计数。"""
        return NS(config=dict(CARD), shared_budget=rb.SharedBudget.start(CARD), _sp_bottles=0, _sp_unspent=None,
                  sleep=Mock(), info_set=Mock())

    def potions(self, bag, frame=lambda: None):
        """真的 replenish()，只把点击换成补充页的假输入。"""
        real = er.replenish
        clock = [0.]

        def tick():
            clock[0] += .01
            return clock[0]

        for item in (patch.object(er, 'replenish', lambda task, native, *a, **k: real(task, bag, *a, **k)),
                     patch.object(er, 'reader', return_value=frame), patch.object(er, 'read', bag.read),
                     patch.object(er, 'monotonic', tick)):
            item.start()
            self.addCleanup(item.stop)

    # ---- 重案回顾：详情页和领奖面板 ----
    def weekly(self, bag, *, owner=None, after_fight=lambda: None, panel=()):
        """从大世界打一场。after_fight 在打完后执行；panel 依次顶替领奖面板前几次读到的精力。"""
        case = test_weekly_review_runner.WeeklyClaimTests('test_refill_before_weekly_entry')
        case.setUp()
        self.addCleanup(case.doCleanups)
        task, game = case.task, case.game
        task.config.update(CARD)
        owner = owner or self.daily()
        task.within = owner
        case.native.point = (0, 0)
        # 画面上的精力只有一份：补充页加的、领奖扣的都落在 bag 上。
        shared_energy = property(lambda _: bag.energy, lambda _, value: setattr(bag, 'energy', value))
        game = case.game = type('Game', (NS,), {'energy': shared_energy})(**vars(game))
        read_panel, wrong = weekly._claim_panel, iter(panel)

        def seen_panel(*args):
            found = read_panel(*args)
            value = next(wrong, None) if isinstance(found, weekly.ClaimPanel) else None
            return found if value is None else replace(found, energy=value)

        def fight(*args, **kwargs):
            game.state = 'victory'
            after_fight()
            return '战斗画面消失，已停止。共操作 3 次'

        self.potions(bag, case._frame)
        with (patch.object(weekly, '_claim_panel', seen_panel),
              patch.object(weekly, '_claim_detail_energy', lambda *_: er.Balance(bag.energy, 240)),
              patch.object(weekly.combat, 'run_combat', side_effect=fight),
              weekly_lease() as lease):
            result = case.module.run(task, lease, case.gateway)
        return result, game, owner, case

    def test_weekly_detail_refill_then_panel_misread_never_opens_a_second(self):
        bag = Bag(1)
        result, game, owner, case = self.weekly(bag, after_fight=lambda: setattr(bag, 'energy', 1))
        self.assertEqual(bag.pressed, ['energy_plus', 'energy_choose', 'energy_confirm', 'energy_close'])
        self.assertEqual((owner._sp_bottles, game.claim_clicks), (1, 0))
        # 停在领奖面板上，奖励留给玩家。
        self.assertEqual((result.status, game.state), (ModuleStatus.UNCONFIRMED, 'panel'))
        self.assertIn('上一瓶已补到 61 精力、还没领奖，领奖面板却读到 1', result.note)
        self.assertFalse(case.gateway.journal.has_pending())
        self.assertEqual(owner._sp_unspent, 61)

    def test_weekly_one_misread_then_right_again_still_claims(self):
        for now in (61, 62):
            with self.subTest(now=now):
                bag = Bag(1)
                result, game, owner, _ = self.weekly(
                    bag, after_fight=lambda now=now: setattr(bag, 'energy', now), panel=(1,))
                self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
                self.assertEqual((bag.drunk, game.claim_clicks, bag.energy), (1, 1, now - 60))
                self.assertIsNone(owner._sp_unspent)
                self.doCleanups()

    def test_weekly_panel_refill_is_kept_for_the_next_fight_until_claimed(self):
        """详情页够用、打完却不够：在领奖面板补。领到以后，下一场照常能补。"""
        owner = self.daily()
        for bottles in (1, 2):
            bag = Bag(60)
            result, game, _, _ = self.weekly(bag, owner=owner, after_fight=lambda: setattr(bag, 'energy', 59))
            self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
            self.assertEqual(bag.pressed[0], 'energy_reward_open')
            self.assertEqual((bag.drunk, owner._sp_bottles, game.claim_clicks), (1, bottles, 1))
            self.doCleanups()

    def test_weekly_entered_again_after_an_unclaimed_refill_stops_before_the_page(self):
        owner, bag = self.daily(), Bag(1)
        self.weekly(bag, owner=owner, after_fight=lambda: setattr(bag, 'energy', 1))
        self.doCleanups()
        bag = Bag(1)
        result, game, _, _ = self.weekly(bag, owner=owner)
        self.assertEqual((bag.pressed, owner._sp_bottles, game.claim_clicks), ([], 1, 0))
        self.assertIn(STOPPED, result.note)

    # ---- 旅馆 ----
    def hotel(self, bag, *, owner, mode=special.REWARD_MULT_DOUBLE, after_refill=None, lease=None):
        config = {special.CFG_CLAIM_REWARD: True, special.CFG_REWARD_MULT: mode}
        task = NS(config=config, within=owner, shared_budget=owner.shared_budget, sleep=Mock(), info_set=Mock())
        cost, clicks, looks = hotel.BUTTONS[mode][0], [], []

        def offer(*_):
            if clicks or bag.page != 'source':
                return None
            if after_refill is not None and bag.drunk:
                looks.append(1)
                if len(looks) > 3:      # 先让到账核对看清，再开始读错
                    return hotel.Offer(after_refill, 240, cost, (1, 2))
            return hotel.Offer(bag.energy, 240, cost, (1, 2))

        def click(name, point, guard):
            guard()
            clicks.append(name)
            bag.energy -= cost

        native = NS(point=(0, 0), click_client=click)
        self.potions(bag)
        with (patch.object(hotel, 'read_offer', offer),
              patch.object(hotel, 'energy', lambda *_: er.Balance(bag.energy, 240)),
              patch.object(hotel, '_text', lambda *_: '已获得' if clicks else '')):
            try:
                result = hotel.claim_once(task, native, ActionJournal().for_module('hotel'), lambda: None, Mock(),
                                          lease=lease or NS())
            except RuntimeError as error:
                result = str(error)
        self.doCleanups()
        return result, clicks

    def test_hotel_double_gets_both_bottles_and_the_next_chest_too(self):
        owner = self.daily()
        for total in (2, 4):
            bag = Bag(1)
            result, clicks = self.hotel(bag, owner=owner)
            self.assertEqual((result, len(clicks)), ((120, ''), 1))
            self.assertEqual((bag.drunk, owner._sp_bottles, owner._sp_unspent), (2, total, None))

    def test_hotel_claim_started_again_after_a_misread_uses_no_more(self):
        owner = self.daily()
        bag = Bag(1)
        result, clicks = self.hotel(bag, owner=owner, mode=special.REWARD_MULT_SINGLE, after_refill=1)
        self.assertIn('用药后未确认', result)
        self.assertEqual((bag.drunk, clicks), (1, []))
        bag = Bag(1)
        result, clicks = self.hotel(bag, owner=owner, mode=special.REWARD_MULT_SINGLE)
        self.assertEqual((result, bag.pressed, clicks, owner._sp_bottles), (STOPPED, [], [], 1))

    # ---- 历练 ----
    def training(self, bag, *, owner, after_refill=None):
        case = test_training_run.TrainingRunTest('test_auto_rate_rechecks_double_after_one_bottle')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.task.executor, case.task.within = NS(feature_set=Mock()), owner
        looks = []

        def scene(page):
            value = bag.energy
            if after_refill is not None and bag.drunk and bag.page == 'source':
                looks.append(1)
                if len(looks) > 2:      # 关掉补充页时看清一次，之后一直读错
                    value = after_refill
            return tr.Scene(page, (1132, 762), value, alternate=(1314, 477), energy_cap=240)

        self.potions(bag)
        receipt = tr.TrainingReceipt()
        with patch.object(tr, 'recognize', lambda *_a, **_k: scene('double') if bag.page == 'source' else tr.Scene()):
            try:
                case.play(tr.replace(case.first, energy=bag.energy, energy_cap=240), initial='double',
                          energy=bag.energy, receipt=receipt, payout_sample=scene)
                error = ''
            except RuntimeError as caught:
                error = str(caught)
        self.doCleanups()
        return error, receipt, case.moves.count('training_confirm')

    def test_training_misread_after_a_refill_never_opens_a_second(self):
        owner = self.daily()
        bag = Bag(1)
        error, receipt, claims = self.training(bag, owner=owner, after_refill=1)
        self.assertIn('用药后未确认', error)
        self.assertEqual((bag.drunk, claims), (1, 0))
        bag = Bag(1)
        error, receipt, claims = self.training(bag, owner=owner)
        self.assertEqual((error, bag.pressed, claims, owner._sp_bottles), (STOPPED, [], 0, 1))

    def test_training_refills_again_once_the_last_one_was_claimed(self):
        owner = self.daily()
        for total in (1, 2):
            bag = Bag(1)
            error, receipt, claims = self.training(bag, owner=owner)
            self.assertEqual((error, receipt.verified, claims), ('', True, 1))
            self.assertEqual((bag.drunk, owner._sp_bottles, owner._sp_unspent), (1, total, None))

    # ---- 同一轮里换玩法、换一轮 ----
    def test_other_modes_in_the_same_run_know_the_last_bottle(self):
        def run(name, bag, owner):
            if name == 'weekly':
                result, game, _, _ = self.weekly(bag, owner=owner)
                self.doCleanups()
                return result.note, game.claim_clicks
            if name == 'hotel':
                result, clicks = self.hotel(bag, owner=owner, mode=special.REWARD_MULT_SINGLE)
                return str(result), len(clicks)
            error, _, claims = self.training(bag, owner=owner)
            return error, claims

        for name in ('weekly', 'hotel', 'training'):
            for claimed in (False, True):
                with self.subTest(next=name, claimed=claimed):
                    owner = self.daily()
                    result, clicks = self.hotel(Bag(1), owner=owner, mode=special.REWARD_MULT_SINGLE,
                                                after_refill=None if claimed else 1)
                    self.assertEqual(len(clicks), int(claimed), result)
                    bag = Bag(1)
                    note, claims = run(name, bag, owner)
                    self.assertEqual((bag.drunk, bag.opened, claims), (1,)*3 if claimed else (0,)*3, note)
                    self.assertEqual(owner._sp_bottles, 1 + claimed)
                    self.assertEqual(STOPPED in note, not claimed)

    def test_a_new_run_forgets_the_last_bottle(self):
        daily = self.daily()
        task = NS(config={}, executor=NS(get_task_by_class_name=lambda _name: daily), _sp_bottles=1, _sp_unspent=61)
        start_energy_run(task)
        self.assertEqual((task._sp_bottles, task._sp_unspent), (0, None))

    def test_the_reason_is_told_as_a_contradiction(self):
        self.assertIs(failure.error_cause(RuntimeError(STOPPED)).kind, failure.Kind.CONFLICT)


def weekly_lease():
    from src.daily_flow.actions import acquire_window_lease
    return acquire_window_lease()


if __name__ == '__main__':
    unittest.main()
