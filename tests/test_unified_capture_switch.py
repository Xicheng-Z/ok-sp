"""普通窗口和纯宿主入口的配置、输入互斥和「开始」分流。用真实的 OK 设备管理器，不连接窗口。"""
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if sys.platform == 'win32':
    from ok.device import DeviceManager as dm_module
    from src import estate_live, windows


@unittest.skipUnless(sys.platform == 'win32', '需要 Windows：src.windows 导入时依赖 pywin32 和 OK 运行库')
class UnifiedCaptureTests(unittest.TestCase):
    def manager(self, config, **saved):
        """走真实的 __init__；saved 是上次保存的截图和输入方式。"""
        values = {'preferred': 'pc', 'capture': 'windows', 'interaction': '', **saved}
        with patch.object(dm_module, 'Config', return_value=values), patch.object(dm_module, 'Handler'), \
                patch.object(dm_module, 'HwndWindow'), patch.object(dm_module, 'IS_WINDOWS', True), \
                patch.object(dm_module, '_running_in_child_session', return_value=False):
            dm = dm_module.DeviceManager(config)
        dm.device_dict = {'pc': {'device': 'windows', 'imei': 'pc'}}
        return dm

    def use(self, dm):
        self.enterContext(patch('ok.og', SimpleNamespace(device_manager=dm, executor=SimpleNamespace(
            is_executor_thread=lambda: True, current_task=None, current_job=None))))
        return dm

    def test_switch_post_and_restore_selection(self):
        config = windows.game_config()
        dm = self.manager(config)
        with patch.object(dm, 'start'):
            dm.set_interaction('后台PostMessage')
            self.assertIs(dm.win_interaction_class, windows.后台PostMessage)
            restored = self.manager(config, interaction=dm.config['interaction'])
            self.assertTrue(restored.win_interaction_class.post_enabled())
            dm.set_interaction('后台WindowPos')
            restored = self.manager(config, interaction=dm.config['interaction'])
            self.assertIs(restored.win_interaction_class, windows.后台WindowPos)
            self.assertTrue(restored.win_interaction_class.window_pos)
            dm.set_interaction('地产前台键鼠')
            self.assertIs(dm.win_interaction_class, windows.地产前台键鼠)

    def test_child_entry_offers_both_and_pairs_the_input(self):
        config = windows.connect_child_session()
        dm = self.manager(config, capture='WGC')
        self.assertEqual(dm.available_capture_methods(), ['WGC', 'ChildSession'])
        self.assertEqual(dm.available_interaction_methods(), ['地产前台键鼠', '后台PostMessage', '后台WindowPos'])
        dm.set_capture('ChildSession')
        self.assertEqual(dm.available_interaction_methods(), ['ChildSession'])
        dm.set_capture('WGC')
        self.assertIs(dm.win_interaction_class, windows.地产前台键鼠)

    def test_explicit_host_only_never_shows_or_loads_the_child_session(self):
        """包括上次退出时保存了 ChildSession 的情况。"""
        with patch.dict(sys.modules, {'src.child_session_runtime': None}):  # 导入会失败
            config = windows.game_config()
            windows.configure(config)
            self.assertNotIn('child_session', config)
            dm = self.use(self.manager(config, capture='ChildSession', interaction='ChildSession'))
            self.assertEqual(dm.available_capture_methods(), ['WGC'])
            self.assertEqual(dm.get_preferred_capture(), 'WGC')
            self.assertEqual(dm.get_preferred_interaction(), '地产前台键鼠')
            self.assertIs(dm.win_interaction_class, windows.地产前台键鼠)
            self.assertFalse(dm.uses_child_session())
            self.assertFalse(windows._use_child_backend(dm))
            driver = Mock()
            self.assertIs(windows.地产前台键鼠(None)._new_input(driver), driver.return_value)

    def test_host_input_is_blocked_while_the_child_session_is_used_or_failed(self):
        dm = self.use(self.manager(windows.connect_child_session(), capture='ChildSession'))
        host = windows.地产前台键鼠(None)
        late = estate_live.LiveInput.__new__(estate_live.LiveInput)  # 切换前创建的驱动
        late.capture, late.hwnd_window = SimpleNamespace(capture_hwnd=0), None
        late.check_window, late.target = Mock(), 101
        with patch.object(estate_live.win32api, 'GetAsyncKeyState', return_value=0):
            for failed, message in ((False, '未发送宿主输入'), (True, '未发送宿主输入')):
                with self.subTest(failed=failed):
                    dm._ok_switch_failed = failed
                    self.assertRaisesRegex(RuntimeError, message, host.foreground_input)
                    self.assertRaisesRegex(RuntimeError, message, host.estate_input)
                    self.assertRaisesRegex(RuntimeError, '截图目标已切换', late.check)
                    self.assertRaisesRegex(RuntimeError, '截图目标已切换', late.clickable)
            dm._ok_switch_failed = False
            dm.config['capture'] = 'WGC'
            late._check_binding()
            dm._ok_switch_seq, dm._ok_switch_applied_seq = 2, 1  # 切走又切回，尚未执行
            self.assertRaisesRegex(RuntimeError, '截图目标已切换', late.check)
            self.assertRaisesRegex(RuntimeError, '未发送宿主输入', host.foreground_input)
            assist = SimpleNamespace()  # 常驻任务改用停止异常，OK 不会关掉它的开关
            with patch('ok.og.executor', SimpleNamespace(current_task=assist, trigger_tasks=[assist])):
                from ok.task.exceptions import TaskDisabledException
                self.assertRaises(TaskDisabledException, late.check)
                self.assertRaises(TaskDisabledException, host.foreground_input)
            dm._ok_switch_applied_seq = 2
            late._check_binding()
            dm._ok_switch_failed = True  # 切回宿主时失败
            self.assertRaisesRegex(RuntimeError, '截图目标已切换', late.check)

    def test_start_follows_the_current_capture(self):
        dm = self.use(self.manager(windows.connect_child_session(), capture='ChildSession'))
        from src.tasks.LauncherTask import LauncherTask
        native = Mock(return_value='child')
        resize = Mock()
        controller = SimpleNamespace(start_device=native, start_exe=False, resize_to_requested_size=resize)

        def start(task, exit_after):
            if controller.start_exe:
                return controller.start_device(initial_refresh_done=True)
            controller.resize_to_requested_size()
            return 'host'

        controller._do_start = start
        windows.install_game_start(SimpleNamespace(config=windows.connect_child_session(),
                                                   start_controller=controller))
        self.assertFalse(controller.start_exe)
        self.assertEqual(controller._do_start(), 'child')
        native.assert_called_once_with(initial_refresh_done=True)
        with patch('src.tasks.LauncherTask._start_game_device') as host:
            LauncherTask.run(SimpleNamespace())
            host.assert_not_called()
        self.assertFalse(controller.start_exe)
        native.side_effect = RuntimeError('cancelled')
        self.assertRaisesRegex(RuntimeError, 'cancelled', controller._do_start)
        self.assertFalse(controller.start_exe)
        dm.config['capture'] = 'WGC'
        with patch.object(windows, '_start_game_device', return_value='desktop') as host:
            self.assertEqual(controller._do_start(), 'host')
            host.assert_not_called()
            self.assertEqual(controller.start_device(initial_refresh_done=True), 'desktop')
            host.assert_called_once_with(controller, initial_refresh_done=True)
        resize.assert_not_called()
        self.assertIs(controller._oksp_resize, resize)
        self.assertFalse(controller.start_exe)
        dm._ok_switch_failed = True
        self.assertRaisesRegex(RuntimeError, '点刷新重试', controller._do_start)
        self.assertEqual(native.call_count, 2)

    def test_window_events_do_not_reconnect_the_host_during_child_use(self):
        dm = self.use(self.manager(windows.connect_child_session(), capture='ChildSession'))
        dm.hwnd_window = SimpleNamespace(exists=True, hwnd=101)
        dm.refresh = Mock()
        with patch.object(windows, '_auto_last_request', -10.0), patch.object(windows, '_clear_stale_selected'):
            windows._maybe_auto_connect()
            dm.refresh.assert_not_called()
            dm.config['capture'] = 'WGC'
            windows._maybe_auto_connect()
            dm.refresh.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
