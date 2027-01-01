"""自动探索任务边界。使用 OK 任务实例，不连接设备。"""
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch


@skipUnless(all(find_spec(name) for name in ('ok', 'numpy', 'PySide6')), '需要 OK 和 Qt')
class ExplorationEntryTests(TestCase):
    def setUp(self):
        from src.tasks.ExploreTask import ExploreTask

        self.executor = SimpleNamespace(scene=None, interaction=Mock(), next_frame=Mock())
        self.executor.interaction.post_enabled.return_value = True
        self.task = ExploreTask(executor=self.executor, app=None)
        self.task.config = dict(self.task.default_config)
        self.task.log_warning = Mock()
        self.run_flow = self.enterContext(patch('src.daily_flow.modules.exploration.explore_run.run_exploration'))

    def test_start_passes_snapshot_and_displays_result(self):
        self.run_flow.return_value = '确认 1 个，未确认 1 个'
        self.task.run()
        self.run_flow.assert_called_once_with(
            self.task, region='全部已支持区域', content='普通宝箱', limit=2, minutes=10, resume=True, review='',
        )
        self.assertEqual(self.task.info['结果'], self.run_flow.return_value)

    def test_review_consumed_even_when_preflight_fails(self):
        self.assertNotIn('进度核对码', self.task.default_config)
        self.task.config['进度核对码'] = '历史设置'
        self.task.approved_review = '本次核对'
        self.run_flow.side_effect = RuntimeError('中断')
        with self.assertRaises(RuntimeError):
            self.task.run()
        self.assertEqual(self.run_flow.call_args.kwargs['review'], '本次核对')
        self.run_flow.side_effect = None
        self.run_flow.return_value = '停止'
        self.task.run()
        self.assertEqual(self.run_flow.call_args.kwargs['review'], '')

    def test_read_does_not_click_mode_prompt(self):
        with patch('src.daily_flow.mode_prompt.next_frame') as close:
            self.assertIs(self.task.next_frame(), self.executor.next_frame.return_value)
        self.executor.next_frame.assert_called_once_with()
        close.assert_not_called()

    def test_invalid_settings_stop_before_flow(self):
        from ok.task.exceptions import TaskDisabledException

        for key, value in [('开箱数量上限', True), ('开箱数量上限', 21), ('运行时限（分钟）', 0),
                           ('继续上次探索', 1), ('探索区域', ''), ('探索内容', '机关箱')]:
            with self.subTest(key=key, value=value), patch.dict(self.task.config, {key: value}), \
                    self.assertRaises(TaskDisabledException):
                self.task.run()
        self.run_flow.assert_not_called()
