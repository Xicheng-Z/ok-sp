import unittest
from types import SimpleNamespace

from src import child_session_agent as agent


class LauncherEnumerationTests(unittest.TestCase):
    def test_every_callback_continues_to_last_launcher(self):
        exe = next(iter(agent.LAUNCHER_EXES))
        title = agent.LAUNCHER_TITLE

        def enumerate_windows(callback, arg):
            for hwnd in range(1, 9):
                self.assertIs(callback(hwnd, arg), True, hwnd)

        def visible(hwnd):
            if hwnd == 4:
                raise OSError
            return hwnd != 1

        def process(pid):
            if pid == 5:
                raise OSError
            return SimpleNamespace(exe=lambda: "other.exe" if pid == 6 else exe)

        gui = SimpleNamespace(
            EnumWindows=enumerate_windows, IsWindowVisible=visible,
            GetClassName=lambda h: "other" if h == 2 else agent.LAUNCHER_CLASS,
            GetWindowText=lambda h: "" if h == 3 else title,
        )
        api = SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, h), Process=process)
        self.assertEqual(agent._visible_launcher_windows(gui, api, api), [
            (0, "", ""), (0, "", ""), (7, exe, title), (8, exe, title),
        ])
