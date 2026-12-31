"""领奖结果和行程读数的兼容边界，不执行领奖。"""
import ast
from pathlib import Path
import pickle
import unittest
from unittest.mock import Mock

from src.daily_flow import idle_balance, reward_result
from src.daily_flow.modules import coffee_reward, vine_reward
from tests.test_architecture import imports, under


class RewardBoundaryTests(unittest.TestCase):
    def test_rewards_do_not_import_other_games_for_shared_evidence(self):
        flow = Path(__file__).resolve().parents[1] / 'src' / 'daily_flow'
        games = ('coffee_reward', 'vine_reward')
        for name in ('reward_result', 'idle_balance', *('modules/' + n for n in games)):
            tree = ast.parse((flow / (name + '.py')).read_text(encoding='utf-8-sig'))
            package = 'src.daily_flow'
            forbidden = ('src.daily_flow.modules', 'src.tasks')
            if name.startswith('modules/'):
                package += '.modules'
                forbidden = tuple(package + '.' + n for n in games if name != 'modules/' + n)
            for line, target in imports(tree, package):
                self.assertFalse(under(target, *forbidden), f'{name}:{line} 不应依赖 {target}')

    def test_original_apis_use_the_shared_objects(self):
        for module in (coffee_reward, vine_reward):
            self.assertIs(module.Claim, reward_result.Claim)
            self.assertEqual(module.NOT_SUBMITTED, '未提交')
        self.assertEqual((vine_reward.PENDING, vine_reward.VERIFIED), ('已提交待核验', '已核验'))
        self.assertIs(vine_reward._energy, idle_balance.read_idle_balance)

    def test_old_claim_can_still_be_restored(self):
        # 由旧版 Claim(10, VERIFIED, None, 'ok') 生成的固定测试数据。
        old = (b'csrc.daily_flow.modules.vine_reward\nClaim\np0\n(I10\n'
               b'V\\u5df2\\u6838\\u9a8c\np1\nNVok\np2\ntp3\nRp4\n.')
        value = pickle.loads(old)
        self.assertIs(type(value), reward_result.Claim)
        self.assertEqual((int(value), value.stage, value.reason, value.text), (10, '已核验', None, 'ok'))

    def test_only_complete_balances_and_plausible_caps(self):
        for text in ('0/90', '1/099', '1/000', '1/345', '0/991', '117/1000', '117/35O', '117/35',
                     '/350', '117/', '117', '1/20/350', '17.5/350', '-1/350', '117/3500', '17/350?',
                     '120/350+', ' ５ ／ ３００ ＋ ', '120/350++', '120/350+1', '12 34/350',
                     '1 20/350', '120/350 99', '12345/350', '+120/350'):
            self.assertIsNone(idle_balance.parse_balance(text), text)
        self.assertEqual(idle_balance.parse_balance('0/100'), (0, 100))
        self.assertEqual(idle_balance.parse_balance('999/990'), (999, 990))
        self.assertIsNone(idle_balance.parse_balance('1200/350'))
        self.assertEqual(idle_balance.parse_balance('1200/350', digits=4), (1200, 350))
        self.assertEqual(idle_balance.parse_balance(' ５ ／ ３００ '), (5, 300))

    def test_street_ui_and_training_keep_strict_single_suffix_rules(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('需要 NumPy')
        from types import SimpleNamespace as NS
        from src import training
        from src.daily_observation import Word
        from src.daily_flow.modules import street_ui

        frame = np.zeros((1080, 1920, 3), np.uint8)
        for raw, street_ok, train_ok in (
            ('120/350++', None, None),
            ('120/350+?', None, None),
            ('120/350+', (120, 350), (120, 350)),
        ):
            with self.subTest(raw=raw):
                task = NS(ocr=lambda **_: [NS(name=raw, x=10, y=10, width=80, height=24)])
                self.assertEqual(street_ui.balance(frame, task), street_ok)
                self.assertEqual(training._energy([Word(raw, .90, .05)], set()), train_ok)

    def test_synthetic_balance_at_each_resolution(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest('需要 NumPy 和 OpenCV')
        from types import SimpleNamespace as NS
        from src.daily_flow.frame_gate import FrameGate
        from src.daily_flow.modules import hotel_reward, street_ui, training_vision

        def ocr(frame, threshold, **kwargs):
            self.assertTrue(frame.any())
            scores.append(threshold)
            return [NS(name=text, x=5, y=5, width=70, height=20)]

        def line(frame, det):
            self.assertFalse(det)
            self.assertTrue(frame.any())
            return [[(text, .90)]]

        task = NS(ocr=ocr, executor=NS(ocr_lib=lambda _: NS(ocr=line)))
        for size in (1920, 1080), (2560, 1440), (3840, 2160):
            gate = FrameGate()
            for expected in ((117, 350), (97, 350), (315, 300), (401, 350), (297, 240), (0, 240)):
                text = '%d/%d' % expected
                with self.subTest(size=size, text=text):
                    sample = np.zeros((1080, 1920, 3), np.uint8)
                    cv2.putText(sample, text, (1745, 68), cv2.FONT_HERSHEY_SIMPLEX, .56, (255, 255, 255), 1)
                    for _ in range(2):
                        frame = gate.accept(cv2.resize(sample, size), client_size=size)
                        scores = []
                        self.assertEqual(street_ui.balance(frame, task, street_ui.PURSE_AREA), expected)
                        self.assertEqual(coffee_reward.balance(frame, task), expected)
                        self.assertEqual(vine_reward._energy(frame, task), expected)
                        self.assertEqual(hotel_reward.energy(frame, task), expected)
                        self.assertEqual(training_vision._balance(task, frame, 1742), expected)
                        self.assertEqual(scores, [.80, .75, .80])

    def test_idle_balance_requires_a_single_confident_reading(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('需要 NumPy')
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[40:83, 1736:1842] = 123
        for answers, expected in (
            ([(' 0/300 ', .90)], (0, 300)), ([('300/300', 1)], (300, 300)),
            ([('301/300', 1)], (301, 300)), ([('1200/300+', .95)], (1200, 300)),
            ([(' ５ ／ ３００ ＋ ', .95)], (5, 300)),
            ([('50/300', .899)], None),
            ([('050/300', 1)], (50, 300)), ([('5/200', 1)], (5, 200)), ([('５/300', 1)], (5, 300)),
            ([('1 20/300', 1)], None), ([('120/300++', 1)], None), ([('120/300?', 1)], None),
            ([], None), ([('5/300', 1), ('5/300', 1)], None),
        ):
            with self.subTest(answers=answers):
                task = Mock()
                task.ocr = Mock(side_effect=AssertionError('idle_balance 不应调用 task.ocr'))
                library = task.executor.ocr_lib
                library.return_value.ocr.side_effect = lambda crop, det=True, a=answers: [a] if det is False else [[]]
                self.assertEqual(idle_balance.read_idle_balance(frame, task), expected)
                library.assert_called_once_with('default')
                calls = library.return_value.ocr.call_args_list
                self.assertEqual(len(calls), 1 if expected is not None else 2)
                self.assertEqual(calls[0].args[0].shape, (86, 212, 3))
                self.assertEqual(calls[0].kwargs, {'det': False})
                if expected is None:
                    self.assertIs(calls[1].args[0], calls[0].args[0])
                    self.assertEqual(calls[1].kwargs, {})
                task.ocr.assert_not_called()

    def test_idle_balance_boxed_fallback_requires_high_confidence_and_keeps_spaces(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('需要 NumPy')
        from types import SimpleNamespace as NS

        def box(x, text, score, y=10, h=24):
            return [[[x, y], [x+40, y], [x+40, y+h], [x, y+h]], (text, score)]

        frame = np.zeros((1080, 1920, 4), np.uint8)
        for det_result, boxed, expected in (
            ([[('50/300', .82)]], [[box(10, '50/300+', .95)]], (50, 300)),
            ([], [[box(140, '+', .92), box(10, '120', .95), box(52, '/350', .94)]], (120, 350)),
            ([], [[box(10, '235', .96, y=10, h=24), box(52, '/300', .95, y=12, h=24)]], (235, 300)),
            ([], [[box(10, '235', .96, y=4, h=20), box(52, '/300', .95, y=55, h=20)]], None),
            ([], [[box(10, '235', .96, y=10, h=20), box(52, '/300', .95, y=24, h=20)]], None),
            ([], [[[[[10, 10], [10, 10], [10, 34], [10, 34]], ('235/300', .95)]]], None),
            ([], [[box(10, '235/300', float('nan'))]], None),
            ([[('50/300', .82)]], [[box(10, '50/300', .81)]], None),
            ([[('50/300', .82)]], [[box(10, '50/300', .899)]], None),
            ([], [[box(10, '120', .96), box(52, '/350', .89)]], None),
            ([], [[box(10, '120/350', .96), box(120, '5', .81)]], None),
            ([], [[box(10, '1 20/350', .96)]], None),
            ([], [[box(10, '120/350++', .96)]], None),
            ([None], [[box(2, '5', .95), box(30, '120/350', .95)]], None),
            ([[]], [[box(10, '120/350', .95), box(110, '?', .95)]], None),
            (None, None, None),
        ):
            with self.subTest(det_result=det_result, boxed=boxed, expected=expected):
                seen = []

                def run_ocr(crop, det=True, r=det_result, b=boxed):
                    seen.append((crop.shape, det))
                    return r if det is False else b

                task = NS(ocr=Mock(side_effect=AssertionError('idle_balance 不应调用 task.ocr')),
                          executor=NS(ocr_lib=lambda _: NS(ocr=run_ocr)))
                self.assertEqual(idle_balance.read_idle_balance(frame, task), expected)
                self.assertEqual(seen, [((86, 212, 3), False), ((86, 212, 3), True)])
        self.assertIsNone(idle_balance.read_idle_balance(None, NS()))
        self.assertIsNone(idle_balance.read_idle_balance(np.zeros((100, 100, 3), np.uint8), NS()))

    def test_vine_claim_low_confidence_receipt_keeps_pending_and_raises_uncertain(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('需要 NumPy')
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        from src.daily_flow.journal import ActionJournal

        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[977:1005, 1194:1242] = 220
        before_anchors = {'vine_items', 'vine_failed', 'vine_reward_claim', 'vine_reward_preview',
                          'vine_cost', 'vine_exit', 'vine_again'}
        after_anchors = {'vine_items', 'vine_failed', 'vine_exit_free', 'vine_reward_coin'}

        def run_case(receipt_boxed, expect_ok):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                journal = ActionJournal(root/'pending.json', root/'estate.txt')
                clicked = [False]

                def engine_ocr(crop, det=True):
                    if not clicked[0]:
                        return [[('240/300', .96)]] if det is False else [[]]
                    if det is False:
                        return [[('235/300', .82)]]
                    return receipt_boxed

                def click(name, point, guard):
                    guard()
                    clicked[0] = True

                task = NS(config={'领取次数': 1}, sleep=Mock(),
                          ocr=Mock(side_effect=AssertionError('余额读数不应回退到 task.ocr')),
                          executor=NS(ocr_lib=lambda _: NS(ocr=engine_ocr)))
                native = NS(click_client=Mock(side_effect=click))
                lease = NS(assert_valid=Mock())

                def hit(name, *args, **kwargs):
                    anchors = after_anchors if clicked[0] else before_anchors
                    return (1306, 988) if name in anchors else None

                def region_words(f, t, *area):
                    if area == (880, 175, 1048, 225):
                        return ('竞秘失败',)
                    if not clicked[0]:
                        return {(1235, 906, 1380, 953): ('消耗:5',), (1210, 957, 1402, 1020): ('领取奖励',),
                                (908, 716, 1012, 770): ('5000',)}.get(area, ())
                    return {(883, 371, 1040, 456): ('获得道具',), vine_reward.AMOUNT_BOX: ('5000',)}.get(area, ())

                with (patch('src.daily_flow.ocr.read_region_words', side_effect=region_words),
                      patch('src.daily_flow.modules.vine_skip.page_preview', return_value=None)):
                    def observe(**kw):
                        return vine_reward.read_reward(frame, task, hit, **kw)
                    if not expect_ok:
                        with self.assertRaises(vine_reward.RewardUncertain):
                            vine_reward.claim_once(task, native, lease, journal, observe, Mock(), 5)
                        self.assertTrue(journal.has_pending())
                    else:
                        claim = vine_reward.claim_once(task, native, lease, journal, observe, Mock(), 5)
                        self.assertEqual(int(claim), 5)
                        self.assertFalse(journal.has_pending())
                    native.click_client.assert_called_once()

        run_case([[[[[10, 10], [90, 10], [90, 34], [10, 34]], ('235/300+', .81)]]], False)
        run_case([[[[[10, 4], [50, 4], [50, 24], [10, 24]], ('235', .96)],
                   [[[52, 55], [100, 55], [100, 75], [52, 75]], ('/300', .95)]]], False)
        run_case([[[[[10, 10], [90, 10], [90, 34], [10, 34]], ('235/300+', .94)]]], True)
