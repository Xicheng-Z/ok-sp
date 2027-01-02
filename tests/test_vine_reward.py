"""红藤整局奖励的授权、扣费和回执测试，无游戏输入。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules.vine_reward import Reward, claim_once, read_reward


class VineRewardTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.journal = ActionJournal(root/'pending.json', root/'estate.txt')
        self.task = SimpleNamespace(config={'领取次数': 1}, sleep=Mock())
        self.native, self.guard = Mock(), Mock()
        self.lease = SimpleNamespace(assert_valid=Mock())
        self.before = Reward('ready', '竞秘失败', 240, 300, (1306, 988))
        self.after = Reward('paid', '竞秘失败', 235, 300)

    def attempt(self, *samples, budget=5):
        reads = iter(samples)
        return claim_once(self.task, self.native, self.lease, self.journal,
                          lambda **_: next(reads, None), self.guard, budget)

    def test_exact_permission_limit_and_button(self):
        with patch.dict(self.task.config, {'自动领取红藤奖励': True, '本轮空闲行程上限': 5}, clear=True):
            self.assertEqual(self.attempt(), 0)
        for value in (0, 4, 6, 10, True, 5.):
            self.assertEqual(self.attempt(budget=value), 0)
        for wrong in (True, False, 0, 11, '2', -1):
            with patch.dict(self.task.config, {'领取次数': wrong}):
                self.assertEqual(self.attempt(), 0)
        self.guard.assert_not_called()
        for value in (None, self.after, replace(self.before, outcome='回合胜利'),
                      replace(self.before, point=(974, 988)), replace(self.before, energy=4)):
            self.assertEqual(self.attempt(value, value, value), 0)
            self.assertEqual(self.attempt(self.before, self.before, value), 0)
        self.native.click_client.assert_not_called()
        self.assertFalse(self.journal.has_pending())

    def test_single_click_and_same_outcome_debit(self):
        def click(name, point, guard):
            self.assertTrue(self.journal.has_pending())
            self.assertEqual((name, point), ('vine_claim',(1306,988)))
            guard()
        self.native.click_client.side_effect = click
        self.task.config['领取次数'] = 3
        for i, outcome in enumerate(('竞秘失败', '竞秘胜利', '竞秘成功')):
            before = replace(self.before, outcome=outcome, energy=240-i*5)
            after = replace(self.after, outcome=outcome, energy=235-i*5)
            cost = self.attempt(before, before, before, None, after, None, after, after, budget=15-i*5)
            self.assertEqual(cost, 5)
            self.assertEqual(self.attempt(after, budget=10-i*5), 0)
            self.native.click_client.assert_called_once()
            self.assertFalse(self.journal.has_pending())
            self.native.click_client.reset_mock()

    def test_mismatched_result_retains_journal_and_blocks_retry(self):
        wrong = replace(self.after, outcome='竞秘胜利')
        self.assertEqual(self.attempt(*[self.before]*3, wrong, self.after, self.after), 5)
        self.assertFalse(self.journal.has_pending())
        self.native.click_client.assert_called_once()
        self.native.click_client.reset_mock()
        with self.assertRaisesRegex(RuntimeError, '结果不明'):
            self.attempt(*[self.before]*3, self.after, wrong, self.after)
        self.assertTrue(self.journal.has_pending())
        with self.assertRaises(RuntimeError):
            self.attempt(*([self.before]*3))
        self.native.click_client.assert_called_once()

    def test_cap_must_match_even_when_the_debit_is_right(self):
        before = replace(self.before, energy=401, cap=350)
        after = replace(self.after, energy=396, cap=350)
        self.assertEqual(self.attempt(before, before, before, after, after), 5)
        wrong = replace(after, cap=300)
        self.assertEqual(self.attempt(before, before, before, wrong, after, after), 5)
        self.assertFalse(self.journal.has_pending())
        self.native.click_client.reset_mock()
        with self.assertRaisesRegex(RuntimeError, '结果不明'):
            self.attempt(before, before, before, wrong, wrong, after)
        self.assertTrue(self.journal.has_pending())
        self.assertIn('上限', self.journal.current.uncertain)
        self.native.click_client.assert_called_once()

    def test_wrong_balance_is_not_a_receipt(self):
        with self.assertRaisesRegex(RuntimeError, '结果不明'):
            self.attempt(*([self.before]*3), replace(self.after, energy=240))
        self.assertTrue(self.journal.has_pending())
        self.native.click_client.assert_called_once()

    def _wrong_once_then_exact_twice(self, count):
        self.task.config['领取次数'] = count
        before = replace(self.before, shares=count, total=count)
        correct = replace(self.after, energy=before.energy-5*count, shares=count)
        wrong = replace(correct, shares=count+1)
        read = Mock(side_effect=[before]*3 + [wrong, correct, correct])
        result = claim_once(self.task, self.native, self.lease, self.journal, read, self.guard, count*5)
        self.assertEqual(result, count*5)
        self.assertIsNone(result.reason)
        self.assertEqual(read.call_count, 6)
        self.assertFalse(self.journal.has_pending())
        self.native.click_client.assert_called_once()

    def test_single_share_recovers_after_one_wrong_amount(self):
        self._wrong_once_then_exact_twice(1)

    def test_multiple_shares_recover_after_one_wrong_amount(self):
        self._wrong_once_then_exact_twice(3)

    def test_conflict_then_unread_amount_waits_until_deadline_and_never_claims_again(self):
        from src.daily_flow.modules import vine_reward as vine
        now, pressed = [0.], []
        self.task.config['领取次数'] = 3
        self.task.sleep = lambda seconds: now.__setitem__(0, now[0]+seconds)
        self.native.click_client.side_effect = lambda *_: pressed.append(now[0])
        before = replace(self.before, shares=3, total=3)
        wrong = replace(self.after, energy=225, shares=2)
        blank = replace(wrong, shares=0)
        with patch.object(vine, 'monotonic', lambda: now[0]), self.assertRaises(vine.RewardUncertain) as caught:
            self.attempt(*[before]*3, wrong, *[blank]*120, budget=15)
        self.assertEqual(caught.exception.detail, '到账道具数量与份数不符')
        self.assertAlmostEqual(now[0] - pressed[0], 10.)
        self.assertTrue(self.journal.has_pending())
        self.native.click_client.assert_called_once()

    def test_delayed_receipt_uses_elapsed_time_and_needs_two_matching_frames(self):
        from src.daily_flow.modules import vine_reward as vine
        now = [0.]
        self.task.sleep = lambda seconds: now.__setitem__(0, now[0]+seconds)
        with patch.object(vine, 'monotonic', lambda: now[0]):
            self.assertEqual(self.attempt(*[self.before]*3, *[None]*26, self.after, self.after), 5)
            self.assertGreater(now[0], 2.5)
            self.native.click_client.assert_called_once()

    def test_reconnect_near_deadline_allows_two_new_receipt_frames(self):
        from src.daily_flow import reconnect
        from src.daily_flow.modules import vine_reward as vine
        self.addCleanup(reconnect._recoveries.reset, reconnect._recoveries.set(0))
        now, receipts = 0., 0

        def advance(seconds):
            nonlocal now
            now += seconds

        def read(**_):
            nonlocal receipts
            if not self.native.click_client.called:
                return self.before
            receipts += 1
            if receipts == 1:
                advance(9.75)
            if receipts == 2:
                advance(40)
                reconnect.recovered()
                return None
            return self.after

        self.task.sleep = advance
        with patch.object(vine, 'monotonic', lambda: now):
            self.assertEqual(claim_once(self.task, self.native, self.lease, self.journal, read, self.guard, 5), 5)
        self.assertEqual(receipts, 4)
        self.native.click_client.assert_called_once()
        self.assertFalse(self.journal.has_pending())

    def test_slow_recognition_cannot_confirm_a_frame_after_the_deadline(self):
        from src.daily_flow.modules import vine_reward as vine
        now, reads = [0.], []

        def read(**_):
            reads.append(now[0])
            if len(reads) <= 3:
                return self.before
            now[0] += vine.RECEIPT_SECONDS / 2
            return self.after

        self.task.sleep = lambda seconds: now.__setitem__(0, now[0]+seconds)
        with patch.object(vine, 'monotonic', lambda: now[0]), self.assertRaises(vine.RewardUncertain):
            claim_once(self.task, self.native, self.lease, self.journal, read, self.guard, 5)
        self.assertEqual(len(reads), 5)
        self.assertTrue(self.journal.has_pending())
        self.native.click_client.assert_called_once()

    def test_preview_and_post_claim_ui(self):
        try:
            import cv2  # noqa: F401
            import numpy as np
        except ImportError:
            self.skipTest('需要本地 OK 识别环境')
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[977:1005,1194:1242]=220
        anchors = {'vine_items', 'vine_failed', 'vine_reward_claim', 'vine_reward_preview',
                   'vine_cost', 'vine_exit', 'vine_again'}
        def hit(name, *args, **kwargs):
            return (1306,988) if name in anchors else None
        with patch('src.daily_flow.modules.vine_reward._energy', return_value=(240, 300)) as energy, \
                patch('src.daily_flow.ocr.read_region_words') as read:
            def view(title='竞秘失败', fee='消耗:5', amount='5000'):
                read.side_effect = [(title,), *([()] if title == '竞秘胜利' else []), (fee,), ('领取奖励',), (amount,), ()]
                return read_reward(frame, self.task, hit)
            self.assertEqual(view(),self.before)
            self.assertIsNone(view(fee='消耗:15'))
            self.assertIsNone(view(amount='500'))
            self.assertIsNone(view(title='回合胜利'))
            self.assertIsNone(view(title='竞秘成功'))
            anchors.remove('vine_failed')
            self.assertEqual(view(title='竞秘胜利').outcome, '竞秘胜利')
            anchors.update(('vine_failed','vine_exit_free','vine_reward_coin'))
            self.assertIsNone(view())
            anchors.difference_update(('vine_cost','vine_exit','vine_reward_claim','vine_reward_preview','vine_again'))
            energy.return_value=(235, 300)
            read.side_effect=[('竞秘失败',),('获得道具',),('5000',)]
            self.assertEqual(read_reward(frame,self.task,hit),self.after)

    def test_first_clear_multi_item_row_reads_amount_under_coin(self):
        from src.daily_flow.modules import vine_reward as vine
        from tests.test_vine_skip import Page
        try:
            import numpy as np  # noqa: F401
        except ImportError:
            self.skipTest('需要本地 OK 识别环境')

        def make_page(items, coin_center):
            page = Page(*items, title='竞秘成功', heading='获得道具', left='退出', right='重新挑战')

            def hit(name, x, y, r, b, threshold=.9):
                if name == 'vine_reward_coin':
                    if coin_center and x <= coin_center[0] <= r and y <= coin_center[1] <= b:
                        return coin_center
                    return None
                if name in ('vine_items', 'vine_exit_free'):
                    return (x + r) // 2, (y + b) // 2
                return None

            return page, hit

        # 首通 3 道具并排：左 30、中 5（落在居中 AMOUNT_BOX）、右银币 20000/50000（位于 x=1104）
        for amount, expected_shares in (('20000', 4), ('50000', 10), ('5000', 1)):
            page, hit = make_page([('30', 816, 600), ('5', 960, 600), (amount, 1104, 600)], (1104, 520))
            with self.subTest(amount=amount), \
                    patch.object(vine, '_energy', return_value=(280, 300)), \
                    patch('src.daily_flow.ocr.read_region_words', new=page.read):
                got = read_reward(page.base, self.task, hit, many=True)
                self.assertEqual(got, Reward('paid', '竞秘成功', 280, 300, shares=expected_shares))
                if expected_shares == 1:
                    self.assertEqual(read_reward(page.base, self.task, hit), Reward('paid', '竞秘成功', 280, 300))

        # 2 道具并排（银币在右侧 x=1032）与 3 道具并排（银币在左侧 x=816）
        for items, center, expected_shares in (
                ([('30', 888, 600), ('15000', 1032, 600)], (1032, 520), 3),
                ([('10000', 816, 600), ('5', 960, 600), ('30', 1104, 600)], (816, 520), 2)):
            page, hit = make_page(items, center)
            with self.subTest(center=center), \
                    patch.object(vine, '_energy', return_value=(270, 300)), \
                    patch('src.daily_flow.ocr.read_region_words', new=page.read):
                self.assertEqual(read_reward(page.base, self.task, hit, many=True),
                                 Reward('paid', '竞秘成功', 270, 300, shares=expected_shares))

        # 证据暂缺（如缺少行程余额）时，_seen_amount 仍只看银币下方，不把中间首通道具 5 误报为矛盾
        page, hit = make_page([('30', 816, 600), ('5', 960, 600), ('20000', 1104, 600)], (1104, 520))
        with patch.object(vine, '_energy', return_value=None), \
                patch('src.daily_flow.ocr.read_region_words', new=page.read):
            self.assertEqual(read_reward(page.base, self.task, hit, many=True),
                             Reward('amount', '', -1, None, shares=4))

        # 银币下方数量确实错误时仍报 MISMATCH；找不到银币时不误认为已到账
        bad_page, bad_hit = make_page([('30', 816, 600), ('5', 960, 600), ('19999', 1104, 600)], (1104, 520))
        with patch.object(vine, '_energy', return_value=(280, 300)), \
                patch('src.daily_flow.ocr.read_region_words', new=bad_page.read):
            self.assertEqual(read_reward(bad_page.base, self.task, bad_hit, many=True),
                             Reward('paid', '竞秘成功', 280, 300, shares=vine.MISMATCH))

        no_coin_page, no_coin_hit = make_page([('30', 816, 600), ('5', 960, 600), ('20000', 1104, 600)], None)
        with patch.object(vine, '_energy', return_value=(280, 300)), \
                patch('src.daily_flow.modules.vine_skip._read', new=no_coin_page.read), \
                patch('src.daily_flow.ocr.read_region_words', new=no_coin_page.read):
            self.assertIsNone(read_reward(no_coin_page.base, SimpleNamespace(ocr=no_coin_page.ocr), no_coin_hit))

        # 端到端 claim_once：领取 4 份后落到首通 3 道具并排结算页，能正常核验，不误报数量不符
        self.task.config['领取次数'] = 4
        before = Reward('ready', '竞秘成功', 300, 300, (1330, 989), shares=4, total=4)
        receipt_page, receipt_hit = make_page([('30', 816, 600), ('5', 960, 600), ('20000', 1104, 600)], (1104, 520))
        calls = [0]

        def read(**kwargs):
            calls[0] += 1
            if calls[0] <= 3:
                return before
            return read_reward(receipt_page.base, self.task, receipt_hit, **kwargs)

        with patch.object(vine, '_energy', return_value=(280, 300)), \
                patch('src.daily_flow.ocr.read_region_words', new=receipt_page.read):
            result = claim_once(self.task, self.native, self.lease, self.journal, read, self.guard, 20)
        self.assertEqual(result, 20)
        self.assertFalse(self.journal.has_pending())
