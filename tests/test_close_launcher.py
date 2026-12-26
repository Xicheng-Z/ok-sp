"""游戏关闭后强制关闭官方启动器与高级设置开关的单元测试。"""
from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import game_start, windows


class FakeProc:
    def __init__(self, pid, name, exe='', *, fail_exe=False, fail_kill=False):
        self.pid = pid
        self.info = {'pid': pid, 'name': name}
        if exe:
            self.info['exe'] = exe
        self._exe = exe
        self._fail_exe = fail_exe
        self._fail_kill = fail_kill
        self.killed = False

    def exe(self):
        if self._fail_exe:
            raise OSError('access denied')
        return self._exe

    def kill(self):
        if self._fail_kill:
            raise OSError('cannot kill')
        self.killed = True


class CloseLauncherTest(unittest.TestCase):
    def test_default_disabled(self):
        self.assertFalse(game_start.close_launcher_enabled(None))
        fake_og = SimpleNamespace(global_config=SimpleNamespace(get_config=lambda _name: {}))
        self.assertFalse(game_start.close_launcher_enabled(fake_og))
        fake_on = SimpleNamespace(
            global_config=SimpleNamespace(get_config=lambda _name: {game_start.CLOSE_LAUNCHER_SWITCH: True})
        )
        self.assertTrue(game_start.close_launcher_enabled(fake_on))

    def test_match_official_launcher_processes(self):
        root = 'D:/Games/SilverPalaceLauncherCN'
        self.assertEqual(game_start._is_official_launcher_process('SilverPalaceLauncherCN.exe', ''), 1)
        self.assertEqual(game_start._is_official_launcher_process('silverpalacelauncherglobal.exe', ''), 1)
        self.assertEqual(
            game_start._is_official_launcher_process('Launcher.exe', r'D:\Games\SilverPalaceLauncherCN\Launcher.exe'),
            1,
        )
        self.assertEqual(
            game_start._is_official_launcher_process('Launcher.exe', r'D:\Games\Other\PC Games\754910\TapTap\Launcher.exe'),
            1,
        )
        self.assertEqual(
            game_start._is_official_launcher_process('Launcher.exe', r'D:\Games\CustomRoot\Launcher.exe', launcher_root=root),
            0,
        )
        self.assertEqual(
            game_start._is_official_launcher_process('Launcher.exe', r'D:\Games\SilverPalaceLauncherCN\Launcher.exe', launcher_root=root),
            1,
        )
        self.assertEqual(game_start._is_official_launcher_process('SilverPalaceMonitorCN.exe', ''), 2)
        self.assertEqual(
            game_start._is_official_launcher_process(
                'EpicWebHelper.exe',
                r'D:\Games\SilverPalaceLauncherCN\1.2.8.2416\EpicWebHelper.exe',
            ),
            2,
        )
        self.assertEqual(
            game_start._is_official_launcher_process(
                'EpicWebHelper.exe',
                r'C:\Program Files (x86)\Epic Games\Launcher\Engine\Binaries\Win64\EpicWebHelper.exe',
            ),
            0,
        )
        self.assertEqual(
            game_start._is_official_launcher_process('Launcher.exe', r'D:\Games\OtherGame\Launcher.exe'),
            0,
        )
        self.assertEqual(
            game_start._is_official_launcher_process(game_start.GAME_EXE, ''),
            0,
        )

    def test_kill_official_launchers_orders_main_before_helpers(self):
        procs = [
            FakeProc(10, 'EpicWebHelper.exe', r'D:\Games\SilverPalaceLauncherCN\1.2.8.2416\EpicWebHelper.exe'),
            FakeProc(11, 'EpicWebHelper.exe', r'C:\Epic Games\EpicWebHelper.exe'),
            FakeProc(12, 'SilverPalaceMonitorCN.exe', r'D:\Games\SilverPalaceLauncherCN\1.2.8.2416\SilverPalaceMonitorCN.exe'),
            FakeProc(13, 'SilverPalaceLauncherCN.exe', r'D:\Games\SilverPalaceLauncherCN\1.2.8.2416\SilverPalaceLauncherCN.exe'),
            FakeProc(14, 'Launcher.exe', r'D:\Games\SilverPalaceLauncherCN\Launcher.exe'),
            FakeProc(15, 'Launcher.exe', '', fail_exe=True),
            FakeProc(16, 'SilverPalaceLauncherCN.exe', ''),
            FakeProc(17, 'SilverPalaceClient-Win64-Shipping.exe', ''),
        ]
        killed = game_start.kill_official_launchers(process_iter=lambda: procs, self_pid=16)
        self.assertEqual([item[0] for item in killed], [13, 14, 10, 12])
        self.assertFalse(procs[1].killed)  # Epic Games WebHelper
        self.assertFalse(procs[5].killed)  # unreadable Launcher.exe
        self.assertFalse(procs[6].killed)  # self_pid
        self.assertFalse(procs[7].killed)  # game process

    def test_kill_continues_after_single_failure(self):
        procs = [
            FakeProc(1, 'SilverPalaceLauncherCN.exe', '', fail_kill=True),
            FakeProc(2, 'SilverPalaceMonitorCN.exe', ''),
        ]
        killed = game_start.kill_official_launchers(process_iter=lambda: procs, self_pid=999)
        self.assertEqual(killed, [(2, 'SilverPalaceMonitorCN.exe')])

    def test_wait_and_kill_waits_for_game_exit(self):
        now = [0.0]
        checks = iter([True, True, False])
        killed = []

        def sleep(seconds):
            now[0] += seconds

        result = game_start.wait_and_kill_launchers(
            timeout=5.0,
            poll_interval=0.5,
            sleep=sleep,
            clock=lambda: now[0],
            game_present=lambda: next(checks),
            killer=lambda: killed.append(True),
        )
        self.assertTrue(result)
        self.assertEqual(killed, [True])

    def test_wait_and_kill_skips_when_game_stays_open_or_disabled(self):
        now = [0.0]
        killed = []
        result = game_start.wait_and_kill_launchers(
            timeout=1.0,
            poll_interval=0.5,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            clock=lambda: now[0],
            game_present=lambda: True,
            killer=lambda: killed.append(True),
        )
        self.assertFalse(result)
        self.assertEqual(killed, [])

        result2 = game_start.wait_and_kill_launchers(
            timeout=1.0,
            should_run=lambda: False,
            game_present=lambda: False,
            killer=lambda: killed.append(True),
        )
        self.assertFalse(result2)
        self.assertEqual(killed, [])

    def test_main_defines_advanced_switch(self):
        text = (ROOT / 'main.py').read_text(encoding='utf-8')
        self.assertIn(f"'{game_start.CLOSE_LAUNCHER_SWITCH}': False", text)
        self.assertIn(f"'{game_start.CLOSE_LAUNCHER_SWITCH}':", text)

    def test_install_launcher_closer_hooks_events(self):
        from ok.core.events import EventSignal

        notification = EventSignal('notification')
        quit_sig = EventSignal('quit')
        fake_comm = SimpleNamespace(notification=notification, quit=quit_sig)
        advanced = {game_start.CLOSE_LAUNCHER_SWITCH: True}
        fake_og = SimpleNamespace(
            global_config=SimpleNamespace(get_config=lambda _name: advanced),
            device_manager=SimpleNamespace(config={'pc_full_path': r'D:\Games\SilverPalaceLauncherCN\Silver Palace\SilverPalace\Binaries\Win64\SilverPalaceClient-Win64-Shipping.exe'}),
        )
        app = SimpleNamespace()
        wait_calls = []
        kill_calls = []
        done = threading.Event()

        def fake_wait(**kwargs):
            wait_calls.append(kwargs['game_path'])
            kwargs['killer']()
            done.set()
            return True

        def fake_kill(**kwargs):
            kill_calls.append(kwargs['game_path'])
            return [(123, 'SilverPalaceLauncherCN.exe')]

        with patch('ok.og', fake_og), \
                patch('ok.core.events.communicate', fake_comm), \
                patch.object(game_start, 'wait_and_kill_launchers', side_effect=fake_wait), \
                patch.object(game_start, 'kill_official_launchers', side_effect=fake_kill):
            windows.install_launcher_closer(app)
            windows.install_launcher_closer(app)  # idempotent
            self.assertEqual(len(notification._subscribers), 1)
            self.assertEqual(len(quit_sig._subscribers), 1)

            # Unrelated quit (e.g. updater) must not kill launcher.
            quit_sig.emit()
            self.assertEqual(wait_calls, [])
            self.assertEqual(kill_calls, [])

            # Game Exited notification triggers async wait + kill.
            notification.emit('Game Exited', None, True, True, None, None, None)
            self.assertTrue(done.wait(timeout=2.0))
            self.assertEqual(len(wait_calls), 1)
            self.assertEqual(len(kill_calls), 1)

            # Auto exit + quit kills immediately without blocking on wait_and_kill_launchers.
            notification.emit('Auto exit because game exited', None, False, True, None, None, None)
            quit_sig.emit()
            self.assertEqual(len(wait_calls), 1)
            self.assertEqual(len(kill_calls), 2)

            # Disabled switch does not kill.
            advanced[game_start.CLOSE_LAUNCHER_SWITCH] = False
            notification.emit('Auto exit because game exited', None, False, True, None, None, None)
            quit_sig.emit()
            self.assertEqual(len(kill_calls), 2)


if __name__ == '__main__':
    unittest.main()
