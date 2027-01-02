"""Synthetic receipts only. These tests must not load or control a game."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import ash_flow
import growth
from atlas_store import write_json
from client import Stop
from vision import Page, Word


def preview(level='1→2', price='消耗盎司：500', balance='12,000', *extra):
    return Page([
        Word('摩戈', 200, 82), Word('角色升级', 1450, 76), Word('升级材料', 1410, 693),
        Word('普通经验', 1450, 800), Word('×1', 1430, 872), Word('升级', 1617, 990),
        Word(level, 1468, 150), Word(price, 1650, 925), Word(balance, 1654, 63),
        *extra,
    ])


class Preview(unittest.TestCase):
    def test_full_level_range(self):
        for good in ('1→2', '1/20→2/20', '1＞2'):
            bill = growth.experience_preview(preview(good), '摩戈', 1, 20, 2)
            self.assertEqual(bill[3:], (500, 12000))
        for bad in ('1→20', '11→2', '1→2.0', '1/20→2/30', '1/20→20/20', '1→2/20', '1→2→3'):
            with self.subTest(level=bad), self.assertRaises(Stop):
                growth.experience_preview(preview(bad), '摩戈', 1, 20, 2)
        for conflicting in ('1→20', '1→2'):
            p = preview()
            p.items.append(Word(conflicting, 1500, 165))
            self.assertRaises(Stop, growth.experience_preview, p, '摩戈', 1, 20, 2)

    def test_currency_price_and_balance(self):
        self.assertEqual(growth.ounce_bill(preview(price='12,000盎司')), (12000, 12000))
        for bad in ('盎司', '500', '消耗晶体：500', '消耗盎司：12001', '消耗盎司：120,000',
                    '盎司：1,2000', '盎司：500.0', '盎司：-500', '盎司：500+100', '0盎司'):
            with self.subTest(price=bad), self.assertRaises(Stop):
                growth.ounce_bill(preview(price=bad, balance='999999'))
        for bad in ('499', '4,99', '', '500+'):
            self.assertRaises(Stop, growth.ounce_bill, preview(balance=bad))
        for extra in (Word('510盎司', 1700, 926), Word('500', 1700, 926),
                      Word('499', 1680, 67), Word('另需50盎司', 902, 826)):
            p = preview()
            p.items.append(extra)
            self.assertRaises(Stop, growth.ounce_bill, p)

    def test_special_route_requires_exact_price(self):
        self.assertEqual(growth.ounce_bill(preview(price='12,000'), exact=12000), (12000, 12000))
        for fee in ('1200', '120,000', '12000.0'):
            self.assertRaises(Stop, growth.ounce_bill, preview(price=fee, balance='200000'), exact=12000)


class Checkpoints(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.general = self.root / '养成记录.json'
        self.special = self.root / '厄什栗断点.json'
        self.enterContext(patch.object(growth, 'DATA', self.root))
        self.enterContext(patch.object(ash_flow, 'FILE', self.special))

    def test_switch_target_never_erases_unresolved_special_actions(self):
        for kind in ('craft', 'promote', 'trial', 'xp'):
            with self.subTest(kind=kind):
                j = ash_flow.Journal()
                j.before(kind, stock=(2, 11, 2))
                if kind == 'trial':
                    j.move('receipt', '领奖待核对', pending={**j.data['pending'], 'claimed': True})
                before = self.special.read_bytes()
                self.assertTrue(growth.training_pending('厄什栗'))
                reader = MagicMock()
                with self.assertRaises(growth.TrainingPending):
                    growth.train(reader, '厄什栗', 42)
                self.assertFalse(reader.mock_calls)
                growth.check_training('厄什栗', 41)
                self.assertFalse(self.general.exists())
                self.assertEqual(self.special.read_bytes(), before)
                j.clear('inspect', '核对通过')
                growth.check_training('厄什栗', 42)
                self.assertFalse(growth.training_pending('厄什栗'))

    def test_old_trial_cannot_be_replaced_by_another_route_or_character(self):
        write_json(self.general, dict(character='厄什栗', target=42, events=[], submitted=True))
        os.utime(self.general, (1_600_000_000, 1_600_000_000))
        before = self.general.read_bytes()
        reader = MagicMock()
        self.assertRaises(growth.TrainingPending, ash_flow.run, reader, '厄什栗', 41)
        self.assertRaises(growth.TrainingPending, growth.train, reader, '摩戈', 2)
        self.assertFalse(reader.mock_calls)
        reader.read.return_value = None, Page([])
        with patch('growth.exploring', return_value=False):
            self.assertRaisesRegex(Stop, '有效时间', growth.train, reader, '厄什栗', 42)
        self.assertFalse(self.special.exists())
        self.assertEqual(self.general.read_bytes(), before)

    def test_broken_journal_fails_closed(self):
        for path in (self.special, self.general):
            path.write_text('{', encoding='utf8')
            self.assertTrue(growth.training_pending('厄什栗'))
            self.assertRaises(growth.TrainingPending, growth.check_training, '厄什栗', 42)
            self.assertEqual(path.read_text(encoding='utf8'), '{')
            path.unlink()

    def test_inconsistent_journal_cannot_start_a_new_action(self):
        j = ash_flow.Journal()
        j.move('verify_craft', '意图缺失')
        self.assertRaises(growth.TrainingPending, growth.check_training, '厄什栗', 42)
        j.move('verify_promote', '动作冲突', pending={'kind': 'xp'})
        self.assertRaises(growth.TrainingPending, growth.check_training, '厄什栗', 41)

    def test_unconfirmed_trial_stays_pending(self):
        reader = MagicMock()
        record = dict(character='厄什栗', target=42, submitted=True, fluid_before=2, events=[])
        write_json(self.general, record)
        reader.read.return_value = None, Page([Word('角色身份', 800, 180)])
        with patch('growth.exploring', return_value=False), \
                patch('growth.reselect', return_value=(None, None, 40, 40)), \
                patch('growth.cost_screen', return_value=(None, None, (2, 10, 5))):
            self.assertRaisesRegex(Stop, '原液增加', growth.train, reader, '厄什栗', 42)
        self.assertTrue(growth.training_pending('厄什栗'))
        self.assertRaises(growth.TrainingPending, growth.check_training, '厄什栗', 41)
        reader.tracked.assert_not_called()

    def simulate_level(self, reader, first, second, goal, after):
        role = Page([Word('角色升级', 350, 965)])
        empty = Page([Word('摩戈', 200, 82)])
        pages = [(None, p, 'level') for p in (empty, first, second)]

        def submit(before, action):
            before()
            self.assertTrue(growth.training_pending('摩戈'))
            return action()

        reader.tracked.side_effect = submit
        with patch('growth.BOOK') as book, patch('atlas_actions.preselect'), \
                patch('growth.reselect', side_effect=[(None, role, 1, 20), (None, role, after, 20)]), \
                patch('growth.observe', side_effect=pages):
            book.is_file.return_value = True
            return growth.train(reader, '摩戈', goal)

    def test_changed_preview_never_submits(self):
        for change in (preview('1→20'), preview(price='600盎司'), preview(balance='1000')):
            reader = MagicMock()
            self.assertRaises(Stop, self.simulate_level, reader, preview(), change, 2, 2)
            reader.tracked.assert_not_called()
            self.assertEqual(reader.press_ui.call_count, 1)  # opened the panel only
            self.assertFalse(growth.training_pending('摩戈'))

    def test_partial_progress_is_not_completion(self):
        reader = MagicMock()
        with self.assertRaises(growth.GoalUnmet):
            self.simulate_level(reader, preview(), preview(), 3, 2)
        reader.tracked.assert_called_once()
        self.assertFalse(growth.training_pending('摩戈'))

    def test_missing_receipt_rechecks_without_repeating(self):
        reader = MagicMock()
        self.assertRaises(Stop, self.simulate_level, reader, preview(), preview(), 2, 1)
        self.assertTrue(growth.training_pending('摩戈'))
        self.assertRaises(growth.TrainingPending, growth.train, reader, '摩戈', 3)
        with patch('growth.reselect', return_value=(None, None, 2, 20)):
            self.assertIn('已升至 2 级', growth.train(reader, '摩戈', 2))
        reader.tracked.assert_called_once()
        self.assertFalse(growth.training_pending('摩戈'))
