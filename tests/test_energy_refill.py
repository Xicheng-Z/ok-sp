import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import energy_refill as er


class RefillTest(unittest.TestCase):
    def test_bottles(self):
        for args, expected in (((41, 30, 2, 0, 1), 1), ((41, 30, 1, 0, 5), 0), ((10, 60, 3, 0, 3), 3),
                               ((10, 60, 3, 0, 0), 0), ((200, 60, 4, 0, 5), 0), ((10, 30, 6, 100, 1), 0),
                               ((70, 60, 2, 0, 5), 1)):
            self.assertEqual(er.bottles(*args), expected, args)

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
                result = er.refill(task, native, journal, Mock(), Mock(), (1682, 61), 10, 1)
            except RuntimeError as error:
                result = str(error)
        return result, journal, [c.args[0] for c in native.click_client.call_args_list]

    def test_uses_one_and_confirms(self):
        a, b, c, o, n = (er.Refill('choose', 10, 10), er.Refill('amount', 10, 10), er.Refill('choose', 9, 70),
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
                er.before_training(task, native, Mock(), lambda: SimpleNamespace(page=page, energy=energy), Mock(), policy)
                self.assertEqual(refill.call_args and refill.call_args.args[-1], used)

    def test_mismatched_energy_uses_nothing(self):
        a = er.Refill('choose', 10, 30)
        result, journal, clicks = self.run_refill([a, a])
        self.assertIn('未使用', result)
        journal.begin.assert_not_called()
        self.assertEqual(clicks, ['energy_plus'])


if __name__ == '__main__':
    unittest.main()
