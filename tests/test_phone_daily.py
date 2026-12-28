"""手机和网页上的一键日常和设置：和电脑任务页一致，写入前核对，会多花的先问。只用任务的默认设置，不启动任务。"""
import importlib.util
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from src.phone import settings
from src.phone.asking import Ask, confirm

HAS_OK = all(importlib.util.find_spec(name) for name in ('ok', 'numpy', 'PySide6'))


class AskTests(unittest.TestCase):
    def test_an_answer_only_fits_the_very_same_question(self):
        with self.assertRaises(Ask) as asked:
            confirm({}, '开始？', ['消耗 60'], '开始')
        shown = asked.exception.reply()['confirm']
        confirm({'confirm': shown['id']}, '开始？', ['消耗 60'], '开始')
        with self.assertRaises(Ask):
            confirm({'confirm': shown['id']}, '开始？', ['消耗 120'], '开始')


class CheckTests(unittest.TestCase):
    def test_values_have_to_fit_the_setting(self):
        whole = {'kind': 'whole', 'min': 1, 'max': 5}
        choice = {'kind': 'choice', 'options': [{'key': '甲'}, {'key': '乙'}]}
        order = {**choice, 'kind': 'order', 'most': 2}
        good = [({'kind': 'switch'}, True), (whole, 3), ({**whole, 'kind': 'number'}, 2.5), (choice, '乙'), (order, ['乙', '甲']), ({'kind': 'text'}, '字')]
        for row, value in good:
            self.assertEqual(settings.checked(row, value), value)
        self.assertEqual(settings.checked({**choice, 'kind': 'choices'}, ['乙', '甲']), ['甲', '乙'])
        bad = [({'kind': 'switch'}, 1), (whole, True), (whole, 6), (whole, 0), (whole, 2.5), (whole, '3'), (whole, float('nan')), (choice, '丙'), (choice, ['甲']),
               (order, ['甲', '甲']), (order, ['丙']), (order, '甲'), ({'kind': 'text'}, '两\n行'), ({'kind': 'text'}, 'x' * 5000), ({'kind': 'text'}, None)]
        for row, value in bad:
            with self.assertRaises(ValueError, msg=(row, value)):
                settings.checked(row, value)

    def test_only_spending_more_is_asked(self):
        row = {'key': '连续挑战上限', 'kind': 'whole', 'value': 2, 'spend': '精力'}
        self.assertEqual([settings.rises(row, value) for value in (1, 2, 3)], [False, False, True])
        coins = {'key': '最多花多少古董币', 'kind': 'whole', 'value': 100, 'spend': '古董币'}
        self.assertEqual([settings.rises(coins, value) for value in (0, 50, 100, 200)], [True, False, False, True])
        self.assertFalse(settings.rises({**coins, 'value': 0}, 50))  # 0 是不限，改成 50 是收紧


@unittest.skipUnless(HAS_OK, '需要 OK 和 PySide6')
class DailyTests(unittest.TestCase):
    def setUp(self):
        from src.daily_flow import extras
        from src.tasks import DailyUnifiedTask as module
        self.task = module.DailyUnifiedTask(executor=MagicMock(), app=None)
        self.task.config = dict(self.task.default_config)
        others = {key: NS(config={}, name=key) for key in extras.TASKS}
        self.enterContext(patch('src.phone.daily._extras', return_value=others))
        self.others = others

    def test_the_list_is_the_one_on_the_pc(self):
        from src.daily_flow import extras
        from src.look import desk
        from src.phone.words import ITEMS
        with patch.object(desk, 'after_items', return_value=[]):
            shown = [(key, group, name, icon) for group, rows in desk.daily_items(self.task) for key, name, icon, *_ in rows if key]
        ours = [(key, group, name, icon) for key, (group, name, icon, _) in ITEMS.items() if key not in extras.TASKS]
        self.assertEqual(ours, shown)
        self.assertEqual({key for key in ITEMS if key not in {one[0] for one in ours}}, set(extras.TASKS))

    def test_every_setting_can_be_reached_from_the_list(self):
        from src.phone import daily
        everything = {row['key'] for row in settings.task_page(self.task).settings()}
        reached = set(daily.ITEMS)
        for item in (*daily.ITEMS, daily.RUN):
            keys = daily.item_keys(self.task, item)
            if keys:
                reached |= {row['key'] for row in settings.task_page(self.task, item, keys).settings()}
        self.assertEqual(everything - reached, set())

    def test_every_page_has_a_label_and_a_known_kind(self):
        for row in settings.task_page(self.task).settings():
            self.assertTrue(row['label'])
            self.assertIn(row['kind'], ('switch', 'whole', 'number', 'text', 'lines', 'choice', 'choices', 'order'))
            settings.checked(row, row['value'])  # 默认值自己要过得去

    def test_adding_a_costly_part_is_asked_and_a_free_one_is_not(self):
        from src.phone import daily
        self.assertEqual(daily.set_items(self.task, {'邮件': True}, {}), {'邮件': True})
        self.others['速清空闲行程'].config.update({'消耗模式': '全部'})
        with self.assertRaises(Ask) as asked:
            daily.set_items(self.task, {'速清空闲行程': True}, {})
        self.assertTrue(any('空闲行程' in line for line in asked.exception.lines))
        for wrong in ({}, {'不存在': True}, {'邮件': 1}, None):
            with self.assertRaises(ValueError):
                daily.set_items(self.task, wrong, {})

    def test_the_order_is_only_kept_where_it_is_used(self):
        from src.daily_flow import daily_order
        from src.phone import daily
        with patch.object(daily_order, 'shown', False), self.assertRaises(ValueError):
            daily.set_order(self.task, ['邮件'])
        with patch.object(daily_order, 'shown', True), patch.object(daily_order, 'save') as save:
            daily.set_order(self.task, ['邮件', '城市地产'])
            save.assert_called_once_with(self.task.config, ['邮件', '城市地产'])
            for wrong in (['邮件', '邮件'], ['不存在'], '邮件'):
                with self.assertRaises(ValueError):
                    daily.set_order(self.task, wrong)


class LayerTests(unittest.TestCase):
    def test_the_phone_side_never_touches_the_games_input(self):
        from tests.test_architecture import DRIVERS, ROOT, module_edges, under
        for path in sorted((ROOT / 'src/phone').glob('*.py')):
            source, (_, edges) = module_edges(path.relative_to(ROOT), path.read_bytes())
            self.assertFalse([target for _, target in edges if under(target, *DRIVERS)], source)


if __name__ == '__main__':
    unittest.main()
