"""main() 的命令行到启动配置路由。

用假 src.windows / src.launcher / pyappify 隔离平台依赖，Linux 也能运行；
只核对选中了哪个配置工厂和参数消费结果，不连接游戏、不弹窗。
"""
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

import main
from src.config import MANUAL_TASKS


def _config(route):
    # 与 build_config 一致：普通入口给出六项手动任务，register_tasks 只按 --combat/--activities 收窄。
    return {'route': route, 'onetime_tasks': [list(item) for item in MANUAL_TASKS]}


class MainCliRoutingTest(unittest.TestCase):
    def run_main(self, args, *, platform='linux'):
        windows = types.ModuleType('src.windows')
        windows.choose = Mock(side_effect=lambda **kw: _config('choose'))
        windows.connect_unified = Mock(side_effect=lambda: _config('unified'))
        windows.connect_host_only = Mock(side_effect=lambda: _config('host_only'))
        windows.connect_child_session = Mock(side_effect=lambda: _config('child'))
        launcher = types.ModuleType('src.launcher')
        launcher.connect_task = Mock(side_effect=lambda: _config('task'))
        pyappify = types.ModuleType('pyappify')
        pyappify.is_package_install = Mock(return_value=False)
        app = Mock()
        create = Mock(return_value=app)
        admin = Mock()
        argv = ['main.py', *args]
        with patch.dict(sys.modules, {'src.windows': windows, 'src.launcher': launcher, 'pyappify': pyappify}), \
                patch.object(sys, 'argv', argv), patch.object(sys, 'platform', platform), \
                patch.dict(os.environ, {'OK_SP_GAME_EXE': ''}), \
                patch.object(main.os, 'chdir'), \
                patch.object(main, 'create_app', create), \
                patch.object(main, 'ensure_task_admin', admin), \
                patch.object(main, 'config_from_env', Mock(side_effect=AssertionError('env route not expected'))):
            main.main()
        config = create.call_args.args[0]
        app.start.assert_called_once_with()
        return {'config': config, 'argv': argv[1:], 'windows': windows, 'launcher': launcher, 'admin': admin}

    @staticmethod
    def names(config):
        return [name for _, name in config['onetime_tasks']]

    def assert_only(self, result, route):
        windows, launcher = result['windows'], result['launcher']
        called = {name: getattr(windows, name).called
                  for name in ('choose', 'connect_unified', 'connect_host_only', 'connect_child_session')}
        called['connect_task'] = launcher.connect_task.called
        self.assertEqual([name for name, hit in called.items() if hit], [route])
        self.assertEqual(result['config']['route'], {
            'choose': 'choose', 'connect_unified': 'unified', 'connect_host_only': 'host_only',
            'connect_child_session': 'child', 'connect_task': 'task'}[route])

    def test_no_args_opens_unified_main_window(self):
        r = self.run_main([])
        self.assert_only(r, 'connect_unified')
        self.assertEqual(r['argv'], [])
        self.assertIn('CombatTask', self.names(r['config']))

    def test_headless_flags_use_host_only_config_and_keep_flag_for_runtime(self):
        for flag in ('-h', '--headless'):
            with self.subTest(flag=flag):
                r = self.run_main([flag])
                self.assert_only(r, 'connect_host_only')
                self.assertEqual(r['argv'], [flag])

    def test_no_child_session_uses_host_only_config_not_wait_dialog(self):
        for extra, expected in (([], None), (['--combat'], ['CombatTask']),
                                (['--activities'], ['CoffeeTask', 'VineTask'])):
            with self.subTest(extra=extra):
                r = self.run_main(['--no-child-session', *extra, '--no-child-session'])
                self.assert_only(r, 'connect_host_only')
                self.assertEqual(r['argv'], [])
                if expected:
                    self.assertEqual(self.names(r['config']), expected)

    def test_child_session_uses_child_config(self):
        r = self.run_main(['--child-session'])
        self.assert_only(r, 'connect_child_session')
        self.assertEqual(r['argv'], [])

    def test_tools_uses_offline_dialog_without_task_registration(self):
        r = self.run_main(['--tools'])
        self.assert_only(r, 'choose')
        r['windows'].choose.assert_called_once_with(tools=True)
        self.assertEqual(self.names(r['config']), [name for _, name in MANUAL_TASKS])
        self.assertEqual(r['argv'], [])

    def test_combat_and_activities_keep_unified_window_with_filtered_tasks(self):
        r = self.run_main(['--combat'])
        self.assert_only(r, 'connect_unified')
        self.assertEqual(self.names(r['config']), ['CombatTask'])
        r = self.run_main(['--activities'])
        self.assert_only(r, 'connect_unified')
        self.assertEqual(self.names(r['config']), ['CoffeeTask', 'VineTask'])

    def test_task_number_routes_to_task_launcher_with_elevation_and_legacy_mapping(self):
        r = self.run_main(['-t', '6'], platform='win32')
        self.assert_only(r, 'connect_task')
        r['admin'].assert_called_once_with(['-t', '6'])
        self.assertEqual(r['argv'], ['--task', 'CombatTask'])
        r = self.run_main(['--no-child-session', '-t', 'VineTask'])
        self.assert_only(r, 'connect_task')
        r['admin'].assert_not_called()
        self.assertEqual(r['argv'], ['-t', 'VineTask'])


    def test_retired_estate_and_riding_numbers_stop_before_any_route(self):
        # main #142：旧地产编号 2 与骑术编号在任何入口前拒绝，子会话入口也一样。
        for args, message in ((['-t', '2'], '独立地产入口已移除'), (['--child-session', '-t', 'GameEstateTask'], '独立地产入口已移除'),
                              (['-t', '5'], '骑术任务已移除'), (['--activities', '-t', '3'], '骑术任务已移除')):
            with self.subTest(args=args):
                with self.assertRaisesRegex(RuntimeError, message):
                    self.run_main(args)

    def test_task_one_keeps_number_for_daily_unified(self):
        r = self.run_main(['-t', '1'])
        self.assert_only(r, 'connect_task')
        self.assertEqual(r['argv'], ['-t', '1'])
        self.assertEqual(self.names(r['config'])[0], 'DailyUnifiedTask')

if __name__ == '__main__':
    unittest.main()
