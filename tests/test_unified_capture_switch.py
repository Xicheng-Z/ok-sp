"""t69: ordinary no-window OK main with one unified capture list and dynamic switching."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sys

if sys.platform != 'win32':
    raise unittest.SkipTest('Windows framework required')

from src import windows
from src.config import GAME_CLASS, GAME_EXE, build_config, child_session_config
import main as entry


def isolated_manager(config, capture='windows'):
    from ok.device.DeviceManager import DeviceManager
    dm = DeviceManager.__new__(DeviceManager)
    dm.windows_capture_config = config['windows']
    dm.child_session_config = config.get('child_session')
    dm.device_dict = {'pc': {'device': 'windows', 'imei': 'pc'}}
    dm.config = {'preferred': 'pc', 'capture': capture, 'interaction': ''}
    dm._temp_capture = None
    dm._temp_interaction = None
    dm.in_child_session = False
    dm.interaction = None
    dm.capture_method = None
    dm._interaction_before_child_session = None
    dm.win_interaction_class = windows.地产前台键鼠
    dm.start = Mock(name='framework-start')
    return dm


class UnifiedCaptureSwitchTests(unittest.TestCase):
    def test_ordinary_noarg_direct_main_no_dialog_no_probe_and_task_flags(self):
        launched = Mock()
        class FakeApp:
            def start(self):
                launched.start()
        with patch.object(entry.sys, 'argv', ['main.py']), patch.dict('os.environ', {'OK_SP_GAME_EXE': ''}), \
             patch('pyappify.is_package_install', return_value=False), patch.object(entry.os, 'chdir'), \
             patch('src.windows.choose', side_effect=AssertionError('no choice dialog')), \
             patch('src.windows.connect_game', side_effect=AssertionError('no host probe/bind')), \
             patch('src.windows.win32_window.find_all_visible_windows', side_effect=AssertionError('no window enumeration')), \
             patch.object(entry, 'create_app', return_value=FakeApp()) as create:
            entry.main()
        config = create.call_args.args[0]
        self.assertEqual(config['windows']['capture_method'], ['WGC'])
        self.assertEqual(config['windows']['interaction'], [windows.地产前台键鼠])
        self.assertEqual(config['child_session'], {'resolution': (1920, 1080)})
        self.assertFalse(config['windows']['start_exe'])
        self.assertNotIn('_ok_initial_capture', config)
        self.assertIn(['src.tasks.DailyUnifiedTask', 'DailyUnifiedTask'], config['onetime_tasks'])
        self.assertIn(['src.tasks.CombatTask', 'CombatTask'], config['onetime_tasks'])
        launched.start.assert_called_once()

    def test_unified_builder_pure_config_host_only_builder_no_child(self):
        cfg = windows.connect_unified()
        self.assertEqual(set(cfg['child_session']), {'resolution'})
        self.assertEqual(cfg['windows']['exe'], [GAME_EXE])
        from src.config import GAME_TITLE_RE
        self.assertIs(cfg['windows']['title'], GAME_TITLE_RE)
        self.assertIsInstance(cfg['windows']['title'], __import__('re').Pattern)
        self.assertTrue(cfg['windows']['title'].search('SilverPalace  '))
        host = windows.connect_host_only()
        self.assertNotIn('child_session', host)
        self.assertEqual(host['windows']['capture_method'], ['WGC'])
        self.assertEqual(host['windows']['interaction'], [windows.地产前台键鼠])
        # configure must not overwrite lists or force temp state.
        windows.configure(cfg)
        self.assertEqual(cfg['windows']['capture_method'], ['WGC'])
        self.assertEqual(cfg['windows']['interaction'], [windows.地产前台键鼠])

    def test_real_framework_enumerates_two_unique_and_active_dependent_interaction(self):
        cfg = windows.connect_unified()
        dm = isolated_manager(cfg, 'windows')
        caps = dm.available_capture_methods({'device': 'windows'})
        self.assertEqual(caps, ['WGC', 'ChildSession'])
        self.assertEqual(len(caps), len(set(caps)))
        self.assertEqual(dm.get_preferred_capture(), 'WGC')
        self.assertEqual(dm.available_interaction_methods({'device': 'windows'}), ['地产前台键鼠'])
        self.assertEqual(dm.get_preferred_interaction(), '地产前台键鼠')
        dm_child = isolated_manager(cfg, 'ChildSession')
        self.assertEqual(dm_child.available_capture_methods({'device': 'windows'}), caps)
        self.assertEqual(dm_child.available_interaction_methods({'device': 'windows'}), ['ChildSession'])
        self.assertEqual(dm_child.get_preferred_interaction(), 'ChildSession')
        self.assertIsNone(dm_child._temp_capture); self.assertIsNone(dm_child._temp_interaction)

    def test_real_framework_bidirectional_switch_host_child_and_back_without_temp(self):
        cfg = windows.connect_unified()
        dm = isolated_manager(cfg, 'windows')
        rt = __import__('src.child_session_runtime', fromlist=['prepare_device_manager'])
        rt.install()
        rt.prepare_device_manager(dm)
        self.assertIsNone(dm._temp_capture); self.assertIsNone(dm._temp_interaction)
        self.assertIs(dm.win_interaction_class, windows.地产前台键鼠)
        with patch('ok.og', SimpleNamespace(executor=None, device_manager=dm)):
            dm.set_capture('ChildSession')
            self.assertEqual(dm.config['capture'], 'ChildSession')
            self.assertEqual(dm.config['interaction'], 'ChildSession')
            self.assertIs(dm.win_interaction_class, rt.ChildSessionAdapter)
            self.assertIsNone(dm._temp_capture); self.assertIsNone(dm._temp_interaction)
            self.assertGreaterEqual(dm.start.call_count, 1)
            dm.set_capture('WGC')
            self.assertEqual(dm.config['capture'], 'WGC')
            self.assertEqual(dm.config['interaction'], '地产前台键鼠')
            self.assertIs(dm.win_interaction_class, windows.地产前台键鼠)
            self.assertIsNone(dm._temp_capture); self.assertIsNone(dm._temp_interaction)
            # Another round trip remains possible and again never uses forced temp.
            dm.set_capture('ChildSession')
            self.assertIs(dm.win_interaction_class, rt.ChildSessionAdapter)
            dm.set_capture('WGC')
            self.assertEqual(dm.config['capture'], 'WGC')
            self.assertIs(dm.win_interaction_class, windows.地产前台键鼠)
            self.assertIsNone(dm._temp_capture); self.assertIsNone(dm._temp_interaction)

    def test_running_task_or_auto_entry_blocks_capture_and_interaction_switch(self):
        cfg = windows.connect_unified()
        rt = __import__('src.child_session_runtime', fromlist=['prepare_device_manager'])
        rt.prepare_device_manager(isolated_manager(cfg))
        dm = isolated_manager(cfg, 'windows')
        rt.prepare_device_manager(dm)
        for busy in (SimpleNamespace(current_task=SimpleNamespace(running=True), current_job=None, _exclusive_owner=None),
                     SimpleNamespace(current_task=None, current_job=object(), _exclusive_owner=None),
                     SimpleNamespace(current_task=None, current_job=None, _exclusive_owner='owner')):
            with self.subTest(busy=busy), patch('ok.og', SimpleNamespace(executor=busy, device_manager=dm)):
                with self.assertRaisesRegex(RuntimeError, '不能切换截图方式'):
                    dm.set_capture('ChildSession')
                with self.assertRaisesRegex(RuntimeError, '不能切换输入方式'):
                    dm.set_interaction('地产前台键鼠')
                self.assertEqual(dm.config['capture'], 'windows')
                dm.start.assert_not_called()
        dm2 = isolated_manager(cfg, 'windows')
        rt.prepare_device_manager(dm2)
        dm2.interaction = SimpleNamespace(_ok_auto_entry_active=True)
        with patch('ok.og', SimpleNamespace(executor=None, device_manager=dm2)):
            with self.assertRaisesRegex(RuntimeError, '自动进入'):
                dm2.set_capture('ChildSession')
            self.assertEqual(dm2.config['capture'], 'windows')
            self.assertIsNone(dm2._temp_capture); self.assertIsNone(dm2._temp_interaction)

    def test_idle_after_task_guard_allows_switch_and_initial_explicit_activation_uses_framework(self):
        cfg = windows.connect_child_session()
        dm = isolated_manager(cfg, 'windows')
        rt = __import__('src.child_session_runtime', fromlist=['prepare_device_manager', 'activate_initial_capture'])
        rt.prepare_device_manager(dm)
        with patch('ok.og', SimpleNamespace(executor=SimpleNamespace(current_task=None, current_job=None, _exclusive_owner=None), device_manager=dm)):
            self.assertTrue(rt.activate_initial_capture(dm, 'ChildSession'))
            self.assertEqual(dm.config['capture'], 'ChildSession')
            self.assertIs(dm.win_interaction_class, rt.ChildSessionAdapter)
            self.assertIsNone(dm._temp_capture); self.assertIsNone(dm._temp_interaction)
            # Already active: no repeated start or forced temp.
            before = dm.start.call_count
            self.assertFalse(rt.activate_initial_capture(dm, 'ChildSession'))
            self.assertEqual(dm.start.call_count, before)
            # Ordinary no hint leaves saved active capture alone.
            dm_other = isolated_manager(windows.connect_unified(), 'BitBlt')
            rt.prepare_device_manager(dm_other)
            self.assertFalse(rt.activate_initial_capture(dm_other, None))
            self.assertEqual(dm_other.config['capture'], 'BitBlt')
            self.assertIsNone(dm_other._temp_capture)

    def test_child_adapter_inputs_and_capture_readiness_follow_active_capture_no_crosstalk(self):
        from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
        rt = __import__('src.child_session_runtime', fromlist=['ChildSessionAdapter'])
        capture = ChildSessionCaptureMethod.__new__(ChildSessionCaptureMethod)
        capture.hwnd_window = SimpleNamespace(visible_monitors=[])
        adapter = rt.ChildSessionAdapter(capture, capture.hwnd_window, Mock())
        dm = SimpleNamespace(capture_method=capture, interaction=adapter, uses_child_session=lambda: True)
        with patch('ok.og', SimpleNamespace(device_manager=dm)):
            self.assertTrue(rt._ok_active_child_adapter(adapter))
            self.assertTrue(adapter.should_capture())
            # Switching away: stale adapter must not claim capture or create an input driver.
            dm.interaction = SimpleNamespace(should_capture=lambda: True)
            self.assertFalse(adapter.should_capture())
            with self.assertRaisesRegex(RuntimeError, '未发送子会话输入'):
                adapter.foreground_input()
            dm.interaction = adapter
            dm.capture_method = object()
            self.assertFalse(adapter.should_capture())
            with self.assertRaisesRegex(RuntimeError, '未发送子会话输入'):
                rt.ChildInputBase(adapter)
            # Wrong active flag also denies.
            dm.capture_method = capture
            dm.uses_child_session = lambda: False
            self.assertFalse(adapter.should_capture())
            with self.assertRaisesRegex(RuntimeError, '未发送子会话输入'):
                adapter.estate_input()

    def test_host_lazy_binding_rejects_child_capture_or_mismatch_and_never_binds_on_import(self):
        from src import estate_live
        from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
        child_capture = ChildSessionCaptureMethod.__new__(ChildSessionCaptureMethod)
        with patch('src.config.game_window', side_effect=AssertionError('must not probe for child capture')):
            with self.assertRaisesRegex(RuntimeError, '不是前台截图方式'):
                windows.ensure_host_binding(child_capture, fresh=True)
        host_capture = SimpleNamespace(hwnd_window=SimpleNamespace(hwnd=999))
        target = estate_live.Window(101, 88, 1., 'C:/mock/bin/' + GAME_EXE, 'SilverPalace', GAME_CLASS, (1920, 1080))
        with patch.object(estate_live, '_selected', None), \
             patch('src.config.game_window', return_value=(101, 'SilverPalace', GAME_EXE, target.path)) as probe, \
             patch.object(estate_live.win32process, 'GetWindowThreadProcessId', return_value=(1, 88)), \
             patch.object(estate_live, 'bind', side_effect=lambda hwnd, title, path, pid: setattr(estate_live, '_selected', target)) as bind:
            with self.assertRaisesRegex(RuntimeError, '尚未连接到已绑定的游戏窗口'):
                windows.ensure_host_binding(host_capture, fresh=True)
            probe.assert_called_once(); bind.assert_called_once_with(101, 'SilverPalace', target.path, 88)
            # Matching WGC capture proceeds; no extra bind when not fresh and already selected.
            host_capture.hwnd_window.hwnd = 101
            windows.ensure_host_binding(host_capture, fresh=False)
            self.assertEqual(probe.call_count, 1)
            with patch.object(estate_live, 'bind', wraps=bind) as rebind:
                with self.assertRaises(RuntimeError):
                    with patch('src.config.game_window', side_effect=RuntimeError('未找到白银之城')):
                        windows.ensure_host_binding(host_capture, fresh=True)

    def test_create_app_prepares_hooks_and_consumes_initial_capture_without_force(self):
        import importlib
        main = importlib.import_module('main')
        seen = {}
        rt = __import__('src.child_session_runtime', fromlist=['prepare_device_manager'])
        class DM:
            child_session_config = {'resolution': (1920, 1080)}
            _temp_capture = None; _temp_interaction = None
            def __init__(self):
                self.config = {'capture': 'windows', 'interaction': ''}
                self.windows_capture_config = windows.connect_unified()['windows']
                self.start = Mock()
            def available_interaction_methods(self, device=None): return ['地产前台键鼠']
            def get_preferred_capture(self): return self.config['capture']
            def set_capture(self, capture): self.config['capture'] = capture
        class App:
            def __init__(self, config):
                self.config = config; self.device_manager = DM()
                from ok.task.TaskExecutor import TaskExecutor
                from ok.core.start_controller import StartController
                self.task_executor = object.__new__(TaskExecutor)
                self.app = SimpleNamespace(start_controller=object.__new__(StartController))
                self.should_init_task_manager_headless = lambda: False
                self.global_config = SimpleNamespace(get_config=lambda options: {'Start/Stop': 'None'})
        def fake_ok(config):
            seen['config'] = config
            return App(config)
        basic = SimpleNamespace(name='ok-sp')
        with patch('pyappify.is_package_install', return_value=True), \
             patch('ok.OK', side_effect=fake_ok), patch('ok.ConfigOption'), \
             patch('ok.util.GlobalConfig.basic_options', basic), \
             patch('ok.util.GlobalConfig.CREATE_DESKTOP_SHORTCUT', 'd'), \
             patch('ok.util.GlobalConfig.CREATE_START_MENU_SHORTCUT', 'm'), \
             patch('ok.ui.qt.common.config.cfg', SimpleNamespace(path='exists')), \
             patch('ok.ui.qt.common.config.Language', SimpleNamespace(CHINESE_SIMPLIFIED=1)), \
             patch.object(__import__('pathlib').Path, 'exists', return_value=True):
            app = main.create_app(windows.connect_child_session())
        self.assertEqual(app.device_manager.config['capture'], 'ChildSession')
        self.assertTrue(app.device_manager._ok_switch_guards)
        self.assertNotIn('_ok_initial_capture', seen['config'])
        self.assertIsNone(app.device_manager._temp_capture); self.assertIsNone(app.device_manager._temp_interaction)



class _FakeScheduler:
    def __init__(self):
        self.queue=[]; self.executing=None; self.calls=[]; self.errors=[]
    def post(self, task, remove_existing=False, skip_if_running=False):
        self.calls.append((getattr(task,'__name__',repr(task)), remove_existing, skip_if_running))
        if remove_existing:
            self.queue=[x for x in self.queue if x != task]
        if skip_if_running and self.executing == task:
            return False
        self.queue.append(task); return True
    def run_one(self):
        if not self.queue: return False
        task=self.queue.pop(0); self.executing=task
        try: task()
        except Exception as exc:
            self.errors.append(exc)
        finally: self.executing=None
        return True
    def drain(self):
        n=0
        while self.run_one(): n+=1
        return n

class _HostCap:
    def __init__(self, method, records=None):
        self.method=method; self.closed=False; self.connected_flag=True
        self.records=records; self.hwnd_window=None
        if records is not None: records.append(('new',method,self))
    def connected(self): return self.connected_flag and not self.closed
    def close(self):
        if not self.closed and self.records is not None: self.records.append(('close',self.method,self))
        self.closed=True

class _FakeChildWindow:
    is_child_session=True
    def __init__(self, client, exit_event):
        self.client=client; self.exit_event=exit_event; self.hwnd=0; self.visible_monitors=[]
        self.exists=True; self.visible=True; self.width=1920; self.height=1080
        self.real_width=1920; self.real_height=1080; self.title=None
        self.frame_aspect_ratio=0; self.frame_width=0; self.frame_height=0
    def info(self, refresh=False): return {'exists': True, 'visible': True, 'width': 1920, 'height': 1080}
    def do_update_window_size(self): pass
    def stop(self): pass
    def update_window(self,*a,**k): pass
    def update_frame_size(self,*a,**k): pass
    def get_abs_cords(self,x,y): return x,y

class _FakeChildCap:
    def __init__(self, client, window, exit_event, records=None):
        self.client=client; self.hwnd_window=window; self.exit_event=exit_event
        self.closed=False; self.records=records; self.capture_failed=False
        self.method='ChildSession'
        if records is not None: records.append(('new','ChildSession',self))
    def get_frame(self, busy_wait=0): return None
    def get_frame_for_probe(self, timeout): return None
    def connected(self): return not self.closed and not self.capture_failed
    def close(self):
        if not self.closed and self.records is not None: self.records.append(('close','ChildSession',self))
        self.closed=True

def _real_switching_manager(*, factory=None, child_factory=None, initial='WGC'):
    """Real DeviceManager set_capture/set_interaction/do_start with fake factories + fake async scheduler."""
    import types, threading
    from ok.device.DeviceManager import DeviceManager
    from src import child_session_runtime as rt
    from ok.device.capture_methods import child_session as capmod
    cfg=windows.connect_unified()
    # Synthetic extra backends exercise queued host-to-host races, not product choices.
    cfg['windows']['capture_method'].extend(['BitBlt', 'BitBlt_RenderFull'])
    dm=DeviceManager.__new__(DeviceManager)
    dm.windows_capture_config=cfg['windows']
    dm.child_session_config=cfg['child_session']
    dm.device_dict={'pc': {'device':'windows','imei':'pc','hwnd':'SilverPalace','connected':True,'exe':[GAME_EXE]}}
    dm.config={'preferred':'pc','capture':initial,'interaction':'地产前台键鼠'}
    dm._temp_capture=None; dm._temp_interaction=None; dm.in_child_session=False
    dm._interaction_before_child_session=None
    dm.win_interaction_class=windows.地产前台键鼠
    dm.interaction=None; dm.capture_method=None
    dm.exit_event=threading.Event()
    dm._pc_hwnd_window=None; dm.hwnd_window=SimpleNamespace(hwnd=0,update_window=lambda *a,**k:None,stop=lambda:None,visible_monitors=[])
    dm.handler=_FakeScheduler()
    dm.start=lambda: dm.handler.post(dm.do_start, remove_existing=True, skip_if_running=True)
    for name in ('available_capture_methods','available_interaction_methods','get_preferred_capture','get_preferred_interaction',
                 '_active_capture','_active_interaction','get_preferred_device','set_preferred_device',
                 'set_capture','set_interaction','use_windows_capture','_use_child_session_capture','_leave_child_session',
                 'do_start','ensure_hwnd'):
        setattr(dm,name,types.MethodType(getattr(DeviceManager,name),dm))
    dm.child_session_client=lambda: SimpleNamespace(try_call=lambda *a,**k: None, call=lambda *a,**k: {})
    # Bind fake factories on capture module for child branch and DeviceManager module for host branch.
    return dm, rt, capmod

class RealFrameworkSwitchTests(unittest.TestCase):
    """t77: real DeviceManager do_start + fake capture factories/scheduler (offline)."""

    def _make(self, *, failing=None, raising=None, block=None, started=None, release=None, child_fail=False):
        records=[]; calls=[]; failing=set(failing or ())
        self.failing=failing
        raising=set(raising or ())
        self.raising=raising
        def host_factory(windows_config, current, hwnd, exit_event=None, selected_method=None):
            calls.append(selected_method)
            if block and selected_method == block:
                if started is not None: started.set()
                if release is not None: release.wait(3.0)
            if selected_method in raising:
                if current is not None and not getattr(current,'closed',False): current.close()
                raise RuntimeError(str(selected_method) + ' factory raise boom')
            if selected_method in self.failing:
                if current is not None and not getattr(current,'closed',False): current.close()
                return None
            if current is not None and not getattr(current,'closed',False) and getattr(current,'method',None) != selected_method:
                current.close()
            return _HostCap(selected_method, records)
        dm, rt, capmod = _real_switching_manager()
        class FakeChild(_FakeChildCap):
            def __init__(self, client, window, exit_event):
                if child_fail:
                    records.append(('new_failed','ChildSession',None))
                    raise RuntimeError('child capture factory failed')
                super().__init__(client, window, exit_event, records)
        patches=[
            patch('ok.device.DeviceManager.update_capture_method', side_effect=host_factory),
            patch.object(capmod, 'ChildSessionWindow', _FakeChildWindow),
            patch.object(capmod, 'ChildSessionCaptureMethod', FakeChild),
            patch('ok.device.DeviceManager.communicate', SimpleNamespace(adb_devices=SimpleNamespace(emit=lambda *a,**k:None), overlay_source_changed=SimpleNamespace(emit=lambda *a,**k:None))),
            patch('ok.og', SimpleNamespace(executor=None, device_manager=dm)),
        ]
        # Install project hooks on real upstream classes first; temporary fake factories follow.
        rt.install()
        for p in patches: self.addCleanup(p.stop); p.start()
        rt.prepare_device_manager(dm)
        dm.do_start()
        self.assertEqual(dm.config['capture'], 'WGC')
        self.assertIsInstance(dm.capture_method, _HostCap)
        self.assertFalse(dm.capture_method.closed)
        return dm, records, calls

    def test_request_after_wrapper_finishes_before_handler_clears_executing(self):
        dm, _, _ = self._make()
        dm.handler.executing = dm.do_start
        try:
            dm.set_capture('BitBlt')
            self.assertEqual(len(dm.handler.queue), 1)
        finally:
            dm.handler.executing = None
        dm.handler.drain()
        self.assertEqual(dm.capture_method.method, 'BitBlt')
        self.assertEqual(dm._ok_switch_applied_seq, dm._ok_switch_seq)

    def test_t77_rapid_switch_while_do_start_executing_coalesces_latest_no_stale_active(self):
        import threading
        started=threading.Event(); release=threading.Event()
        dm, records, calls = self._make(block='BitBlt_RenderFull', started=started, release=release)
        try:
            dm.set_capture('BitBlt_RenderFull')
            worker=threading.Thread(target=dm.handler.run_one, daemon=True)
            worker.start(); self.assertTrue(started.wait(2.0))
            # Second target while first do_start is still blocked in factory.
            dm.set_capture('WGC')
            self.assertEqual(dm.config['capture'],'WGC')
            release.set(); worker.join(3.0)
            dm.handler.drain()
            # Latest target is active; stale first factory result was never installed as active.
            self.assertEqual(dm.config['capture'],'WGC')
            self.assertIsInstance(dm.capture_method, _HostCap)
            self.assertEqual(dm.capture_method.method,'WGC', (calls,records,getattr(dm,'capture_method',None)))
            self.assertFalse(dm.capture_method.closed)
            # No closed host capture remains active or attached to interaction.
            active_caps=[r for kind,_,r in records if kind=='new']
            closed_caps=[r for kind,_,r in records if kind=='close']
            self.assertTrue(all(getattr(c,'closed',False) for c in closed_caps))
            self.assertFalse(dm._ok_switch_failed)
            self.assertIsNone(dm._ok_switch_error)
            self.assertGreaterEqual(calls.count('WGC'), 1)
            self.assertEqual(dm.capture_method.connected(), True)
            self.assertEqual(getattr(dm.interaction.capture, 'method', None), 'WGC')
        finally:
            release.set()

    def test_t77_multiple_rapid_targets_in_one_running_transition_only_latest_survives(self):
        import threading
        started=threading.Event(); release=threading.Event()
        dm, records, calls = self._make(block='BitBlt', started=started, release=release)
        try:
            dm.set_capture('BitBlt')
            worker=threading.Thread(target=dm.handler.run_one, daemon=True); worker.start()
            self.assertTrue(started.wait(2.0))
            dm.set_capture('ChildSession')
            dm.set_capture('BitBlt_RenderFull')
            release.set(); worker.join(3.0); dm.handler.drain()
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            self.assertEqual(getattr(dm.capture_method,'method',None),'BitBlt_RenderFull')
            self.assertFalse(dm.capture_method.closed)
            # No dead/closed backend assigned to the final interaction.
            self.assertEqual(getattr(dm.interaction.capture,'method',None),'BitBlt_RenderFull')
            self.assertFalse(getattr(dm.interaction.capture,'closed',False))
            # Only final target new-cap stays open among host captures; any other new cap closed.
            new_host=[r for kind,m,r in records if kind=='new' and m!='ChildSession']
            self.assertTrue(new_host)
            open_host=[r for r in new_host if not r.closed]
            self.assertEqual([r.method for r in open_host], ['BitBlt_RenderFull'])
        finally:
            release.set()

    def test_t77_failure_closes_stale_no_false_active_explicit_error_and_retry_same_target(self):
        dm, records, calls = self._make(failing={'BitBlt'})
        dm.set_capture('BitBlt'); dm.handler.drain()
        self.assertEqual(dm.config['capture'],'BitBlt')
        self.assertIsNone(dm.capture_method)
        self.assertEqual(dm.interaction, None)
        self.assertFalse(dm._ok_switch_failed is False)
        self.assertEqual(dm._ok_switch_error['stage'],'capture_unavailable')
        self.assertEqual(dm._ok_switch_error['capture'],'BitBlt')
        # old WGC backend was closed and never reused
        new_host=[r for kind,m,r in records if kind=='new' and m!='ChildSession']
        self.assertEqual([r.method for r in new_host], ['WGC'])
        self.assertTrue(new_host[0].closed)
        self.assertFalse(any(r is dm.capture_method for r in new_host))
        # Explicit retry to the SAME saved target must restart framework work (not no-op).
        self.failing.discard('BitBlt')
        dm.set_capture('BitBlt'); dm.handler.drain()
        self.assertEqual(dm.config['capture'],'BitBlt')
        self.assertIsInstance(dm.capture_method,_HostCap)
        self.assertEqual(dm.capture_method.method,'BitBlt')
        self.assertFalse(dm.capture_method.closed)
        self.assertFalse(dm._ok_switch_failed)
        self.assertIsNone(dm._ok_switch_error)
        self.assertEqual(dm.interaction.capture, dm.capture_method)
        # factory called WGC(initial), BitBlt(failed), BitBlt(retry)
        self.assertEqual(calls, ['WGC','BitBlt','BitBlt'])

    def test_t77_child_session_capture_failure_marks_failed_no_active_and_retry_or_switch_host_recovers(self):
        dm, records, calls = self._make(child_fail=True)
        dm.set_capture('ChildSession'); dm.handler.drain()
        self.assertEqual(dm.config['capture'],'ChildSession')
        self.assertTrue(dm._ok_switch_failed)
        self.assertEqual(dm._ok_switch_error['stage'],'do_start_exception')
        self.assertEqual(dm._ok_switch_error['error_type'],'RuntimeError')
        # Child capture factory raised: controller must report failed and detach/close stale backend.
        self.assertIsNone(dm.capture_method)
        self.assertEqual(dm.interaction,None)
        # Switch directly to another valid host target recovers.
        dm.set_capture('WGC'); dm.handler.drain()
        self.assertEqual(dm.config['capture'],'WGC')
        self.assertIsInstance(dm.capture_method,_HostCap)
        self.assertFalse(dm.capture_method.closed)
        self.assertFalse(dm._ok_switch_failed)
        self.assertIsNone(dm._ok_switch_error)
        self.assertEqual(getattr(dm.interaction.capture,'method',None),'WGC')

    def test_t77_running_task_or_auto_entry_blocks_switch_and_does_not_post_or_close_active(self):
        dm, records, calls = self._make()
        active=dm.capture_method
        for busy in (SimpleNamespace(current_task=SimpleNamespace(running=True), current_job=None, _exclusive_owner=None),
                     SimpleNamespace(current_task=None, current_job=object(), _exclusive_owner=None),
                     SimpleNamespace(current_task=None, current_job=None, _exclusive_owner='owner')):
            dm.handler.calls.clear()
            with patch('ok.og', SimpleNamespace(executor=busy, device_manager=dm)):
                for target in ('BitBlt','ChildSession','WGC'):
                    if target == 'BitBlt':
                        with self.assertRaisesRegex(RuntimeError,'不能切换截图方式'): dm.set_capture(target)
                    elif target == 'ChildSession':
                        with self.assertRaisesRegex(RuntimeError,'不能切换截图方式'): dm.set_capture(target)
                    else:
                        # same current target still rejected while busy? guard rejects before upstream no-op
                        with self.assertRaisesRegex(RuntimeError,'不能切换截图方式'): dm.set_capture(target)
                with self.assertRaisesRegex(RuntimeError,'不能切换输入方式'): dm.set_interaction('Pynput')
            self.assertEqual(dm.config['capture'],'WGC')
            self.assertIs(dm.capture_method,active); self.assertFalse(active.closed)
            self.assertEqual(getattr(dm.interaction.capture,'method',None),'WGC')
            self.assertEqual(dm.handler.calls,[])
        # auto-entry active also blocks
        dm.interaction._ok_auto_entry_active=True
        with patch('ok.og', SimpleNamespace(executor=None, device_manager=dm)):
            with self.assertRaisesRegex(RuntimeError,'自动进入'): dm.set_capture('ChildSession')
        dm.interaction._ok_auto_entry_active=False
        self.assertIs(dm.capture_method,active); self.assertEqual(dm.config['capture'],'WGC')

    def test_t77_failure_during_rapid_transition_never_installs_closed_backend(self):
        import threading
        started=threading.Event(); release=threading.Event()
        dm, records, calls = self._make(block='BitBlt', started=started, release=release, failing={'BitBlt'})
        try:
            dm.set_capture('BitBlt')
            worker=threading.Thread(target=dm.handler.run_one, daemon=True); worker.start()
            self.assertTrue(started.wait(2.0))
            # While failing older target is running, user requests final WGC (same as original but was closed by factory fail only in old block)
            dm.set_capture('BitBlt_RenderFull')
            release.set(); worker.join(3.0); dm.handler.drain()
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            self.assertIsInstance(dm.capture_method,_HostCap)
            self.assertEqual(dm.capture_method.method,'BitBlt_RenderFull')
            self.assertFalse(dm.capture_method.closed)
            self.assertFalse(dm._ok_switch_failed)
            self.assertIsNotNone(dm.interaction)
            self.assertFalse(getattr(dm.interaction.capture,'closed',False))
        finally:
            release.set()


    def test_t79_old_factory_raises_while_new_target_requested_reschedules_latest_once_and_propagates(self):
        import threading
        started=threading.Event(); release=threading.Event()
        dm, records, calls = self._make(block='BitBlt', started=started, release=release, raising={'BitBlt'})
        try:
            dm.set_capture('BitBlt')
            worker=threading.Thread(target=dm.handler.run_one, daemon=True); worker.start()
            self.assertTrue(started.wait(2.0))
            # Newer target arrives while old factory is blocked. Real handler's skip_if_running
            # would drop this post because the same controlled do_start is executing.
            dm.set_capture('BitBlt_RenderFull')
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            queued_before=len(dm.handler.queue)
            release.set(); worker.join(3.0)
            # Old failure is rethrown by the running attempt, not swallowed; fake handler captured it.
            self.assertEqual(len(dm.handler.errors),1)
            self.assertIsInstance(dm.handler.errors[0],RuntimeError)
            self.assertIn('BitBlt factory raise boom',str(dm.handler.errors[0]))
            # After old failure, before the single fresh attempt runs: latest config untouched,
            # old failure only in stale diagnostics, not marked as current failure.
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            self.assertFalse(dm._ok_switch_failed)
            self.assertIsNone(dm._ok_switch_error)
            self.assertEqual(dm._ok_switch_restarts,1)
            self.assertEqual(dm._ok_switch_stale_failures,1)
            self.assertEqual(dm._ok_switch_stale_error['stage'],'do_start_exception')
            self.assertEqual(dm._ok_switch_stale_error['capture'],'BitBlt')
            self.assertEqual(dm._ok_switch_stale_error['error_type'],'RuntimeError')
            self.assertTrue(dm._ok_switch_pending)
            self.assertEqual(len(dm.handler.queue),1)
            drain_count=dm.handler.drain()
            self.assertEqual(drain_count,1)  # exactly one fresh attempt for the newer seq
            self.assertEqual(len(dm.handler.errors),1)  # fresh attempt did not throw; old exception not swallowed
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            self.assertIsInstance(dm.capture_method,_HostCap)
            self.assertEqual(dm.capture_method.method,'BitBlt_RenderFull')
            self.assertFalse(dm.capture_method.closed)
            self.assertTrue(dm.capture_method.connected())
            self.assertEqual(getattr(dm.interaction.capture,'method',None),'BitBlt_RenderFull')
            self.assertIs(dm.interaction.capture,dm.capture_method)
            self.assertFalse(dm._ok_switch_failed)
            self.assertIsNone(dm._ok_switch_error)
            self.assertFalse(dm._ok_switch_pending)
            self.assertFalse(dm._ok_switch_running)
            self.assertEqual(dm._ok_switch_restarts,1)
            # Old partial WGC closed; only fresh latest host backend remains open.
            new_host=[r for kind,m,r in records if kind=='new' and m!='ChildSession']
            self.assertEqual([r.method for r in new_host],['WGC','BitBlt_RenderFull'])
            self.assertTrue(new_host[0].closed)
            self.assertFalse(new_host[1].closed)
            # Start posts: old request, newer request (dropped by skip_if_running), one reschedule.
            self.assertEqual(len(dm.handler.calls),3,calls and dm.handler.calls)
            self.assertTrue(dm.handler.calls[0][1] is True and dm.handler.calls[0][2] is True)
            self.assertTrue(dm.handler.calls[1][1] is True and dm.handler.calls[1][2] is True)
            self.assertTrue(dm.handler.calls[2][1] is True and dm.handler.calls[2][2] is False)
            self.assertEqual(calls,['WGC','BitBlt','BitBlt_RenderFull'])
            # Queue empty after drain: no further automatic posts/retries.
            self.assertEqual(dm.handler.queue,[])
        finally:
            release.set()

    def test_t79_fresh_attempt_failure_reported_once_no_retry_loop_then_manual_same_target_retry(self):
        import threading
        started=threading.Event(); release=threading.Event()
        dm, records, calls = self._make(block='BitBlt', started=started, release=release, raising={'BitBlt','BitBlt_RenderFull'})
        try:
            dm.set_capture('BitBlt')
            worker=threading.Thread(target=dm.handler.run_one, daemon=True); worker.start()
            self.assertTrue(started.wait(2.0))
            dm.set_capture('BitBlt_RenderFull')
            release.set(); worker.join(3.0)
            self.assertEqual(len(dm.handler.errors),1)
            self.assertEqual(dm.handler.drain(),1)
            # First old failure rescheduled once; fresh attempt for latest seq failed too and is reported once, no loop.
            self.assertEqual(len(dm.handler.errors),2)
            self.assertIsInstance(dm.handler.errors[1],RuntimeError)
            self.assertIn('BitBlt_RenderFull factory raise boom',str(dm.handler.errors[1]))
            self.assertEqual(dm.handler.queue,[])
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            self.assertIsNone(dm.capture_method)
            self.assertEqual(dm.interaction,None)
            self.assertTrue(dm._ok_switch_failed)
            self.assertIsNotNone(dm._ok_switch_error)
            self.assertEqual(dm._ok_switch_error['stage'],'do_start_exception')
            self.assertEqual(dm._ok_switch_error['capture'],'BitBlt_RenderFull')
            self.assertEqual(dm._ok_switch_error['error_type'],'RuntimeError')
            self.assertEqual(dm._ok_switch_stale_failures,1)
            self.assertEqual(dm._ok_switch_stale_error['capture'],'BitBlt')
            self.assertEqual(dm._ok_switch_restarts,1)
            self.assertEqual(len(dm.handler.calls),3)  # no additional automatic post beyond one reschedule
            self.assertEqual(calls,['WGC','BitBlt','BitBlt_RenderFull'])
            # Existing same-target manual retry remains: after the factory recovers, an
            # explicit set_capture to the SAME saved latest target restarts once and succeeds.
            self.raising.discard('BitBlt_RenderFull')
            dm.set_capture('BitBlt_RenderFull')
            self.assertEqual(len(dm.handler.queue),1)
            self.assertEqual(dm.handler.drain(),1)
            self.assertEqual(dm.config['capture'],'BitBlt_RenderFull')
            self.assertIsInstance(dm.capture_method,_HostCap)
            self.assertEqual(dm.capture_method.method,'BitBlt_RenderFull')
            self.assertFalse(dm.capture_method.closed)
            self.assertTrue(dm.capture_method.connected())
            self.assertIs(dm.interaction.capture,dm.capture_method)
            self.assertFalse(dm._ok_switch_failed)
            self.assertIsNone(dm._ok_switch_error)
            self.assertFalse(dm._ok_switch_pending)
            self.assertFalse(dm._ok_switch_running)
            self.assertEqual(len(dm.handler.errors),2)
            self.assertEqual(calls,['WGC','BitBlt','BitBlt_RenderFull','BitBlt_RenderFull'])
            self.assertEqual(dm._ok_switch_restarts,1)  # manual retry is not an automatic reschedule
            self.assertEqual(len(dm.handler.calls),4)
            self.assertTrue(dm.handler.calls[3][1] is True and dm.handler.calls[3][2] is True)
        finally:
            release.set()


if __name__ == '__main__':
    unittest.main()
