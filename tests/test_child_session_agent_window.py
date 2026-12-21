"""Offline mock-only tests for strict child-session agent game-window matching.

Only in-memory fake Win32/process objects are used. No real desktop enumeration,
process inspection, RPC, filesystem, config writes, or live agent installation.
"""
import json
import sys
import threading
import types
import unittest
from unittest.mock import patch

from src import child_session_agent as wrapper


class FakeProcess:
    def __init__(self, names, raise_on_name=False):
        self.names = names
        self.raise_on_name = raise_on_name
        self.opened = []

    def Process(self, pid):
        self.opened.append(pid)
        names, raise_on_name = self.names, self.raise_on_name
        class Process:
            def name(self):
                if raise_on_name:
                    raise OSError("process identity unavailable")
                return names[pid]
        return Process()


def fake_gui(rows):
    return types.SimpleNamespace(
        IsWindowVisible=lambda hwnd: rows[hwnd]["visible"],
        GetClassName=lambda hwnd: rows[hwnd]["cls"],
        GetWindowText=lambda hwnd: rows[hwnd]["title"],
        EnumWindows=lambda callback, extra: [callback(h, extra) for h in rows],
    )


class AgentWindowTitleTests(unittest.TestCase):
    def _real_window_class(self):
        from ok.child_session.agent_server import GameWindow
        return GameWindow

    def _window(self, spec):
        window = self._real_window_class()(threading.Event())
        window.configure(spec)
        return window

    def _install_stubbed(self, *, provision=None):
        """Install the real wrapper into in-memory fake modules only."""
        fake_ok = types.ModuleType("ok")
        fake_pkg = types.ModuleType("ok.child_session")
        fake_input = types.ModuleType("ok.child_session.agent_input")
        fake_server = types.ModuleType("ok.child_session.agent_server")
        fake_host = types.ModuleType("ok.child_session.host")
        fake_host.agent_script = lambda: "upstream-agent"
        fake_input.NotInFront = type("NotInFront", (Exception,), {})

        class Input:
            def __init__(self): pass
            def key_down(self, *a, **k): return True
            def key_up(self, *a, **k): return True
            def mouse_down(self, *a, **k): return True
            def mouse_up(self, *a, **k): return True
            def click(self, *a, **k): return True
            def send_key(self, *a, **k): return True
            def move_relative(self, *a, **k): return True

        fake_input.Input = Input

        class Agent:
            def __init__(self, *a, **k): pass
            def handle(self, cmd, req): return {"orig": cmd}, None
            def serve(self): return "served"
            def frame(self): return None

        fake_server.Agent = Agent
        if provision is not None:
            provision(fake_server)
        else:
            fake_server.GameWindow = self._real_window_class()
        fake_server._relaunch_elevated = None
        mods = {"ok": fake_ok, "ok.child_session": fake_pkg,
                "ok.child_session.agent_input": fake_input,
                "ok.child_session.agent_server": fake_server,
                "ok.child_session.host": fake_host}
        fake_pkg.agent_input, fake_pkg.agent_server, fake_pkg.host = fake_input, fake_server, fake_host
        saved = {name: sys.modules.get(name) for name in mods}
        saved_patched = wrapper._PATCHED
        real_window = self._real_window_class()
        saved_window = (real_window.configure, real_window._matches)
        def restore():
            real_window.configure, real_window._matches = saved_window

        self.addCleanup(restore)
        for name, mod in mods.items():
            sys.modules[name] = mod
        wrapper._PATCHED = False
        patches = [patch("src.child_session_paths.configure", lambda p: "<isolated-state>"),
                   patch.object(wrapper, "_install_guard_on_agent", return_value=False)]
        try:
            for q in patches: q.start()
            wrapper._install()
        finally:
            for q in reversed(patches): q.stop()
            wrapper._PATCHED = saved_patched
            for name, mod in saved.items():
                if mod is None: sys.modules.pop(name, None)
                else: sys.modules[name] = mod
        return fake_server.Agent, fake_server

    def test_upstream_window_spec_drops_compiled_title_but_keeps_exe_class(self):
        from ok.child_session import host
        from src.windows import connect_unified
        cfg = connect_unified()
        spec = host.window_spec(cfg["windows"])
        self.assertIsNone(spec["title"])
        self.assertEqual(spec["exe"], ["SilverPalaceClient-Win64-Shipping.exe"])
        self.assertEqual(spec["hwnd_class"], "UnrealWindow")
        self.assertEqual(json.loads(json.dumps(spec)),
                         {"exe": spec["exe"], "hwnd_class": "UnrealWindow", "title": None})

    def test_installed_real_agent_window_rejects_wrong_titles_same_process_and_class(self):
        Agent, server = self._install_stubbed()
        self.assertEqual(server.Agent.__init__.__name__, "agent_init")
        self.assertIs(server.GameWindow, self._real_window_class())
        from ok.child_session import host
        spec = host.window_spec({"title": None, "exe": ["SilverPalaceClient-Win64-Shipping.exe"],
                                 "hwnd_class": "UnrealWindow"})
        bad_titles = ["SilverPalace Helper", "SilverPalace2", "xSilverPalace", " SilverPalace",
                      "Silver Palace  ", "silverpalace  ", "SilverPalace X", "SilverPalace_",
                      "SilverPalaces", "SilverPalace\nHelper", "", "  "]
        for title in bad_titles:
            with self.subTest(title=repr(title)):
                window = self._window(spec)
                self.assertTrue(getattr(window, "_oksp_strict_game_title", False))
                rows = {7: {"title": title, "cls": "UnrealWindow",
                            "name": "SilverPalaceClient-Win64-Shipping.exe", "visible": True}}
                procmod = types.SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, 1007))
                ps = FakeProcess({1007: rows[7]["name"]})
                with patch.dict(sys.modules, {"win32gui": fake_gui(rows),
                                              "win32process": procmod, "psutil": ps}):
                    self.assertFalse(window._matches(7))
                    self.assertEqual(window.hwnd, 0)

    def test_installed_real_agent_window_accepts_exact_title_and_trailing_whitespace(self):
        Agent, server = self._install_stubbed()
        from ok.child_session import host
        spec = host.window_spec({"title": None, "exe": ["SilverPalaceClient-Win64-Shipping.exe"],
                                 "hwnd_class": "UnrealWindow"})
        for title in ["SilverPalace", "SilverPalace ", "SilverPalace  ", "SilverPalace\t", "SilverPalace \t "]:
            with self.subTest(title=repr(title)):
                window = self._window(spec)
                rows = {7: {"title": title, "cls": "UnrealWindow",
                            "name": "SilverPalaceClient-Win64-Shipping.exe", "visible": True}}
                procmod = types.SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, 1007))
                ps = FakeProcess({1007: rows[7]["name"]})
                with patch.dict(sys.modules, {"win32gui": fake_gui(rows),
                                              "win32process": procmod, "psutil": ps}):
                    self.assertTrue(window._matches(7))

    def test_installed_real_agent_window_still_rejects_wrong_exe_class_visibility_and_unreadable(self):
        Agent, server = self._install_stubbed()
        from ok.child_session import host
        spec = host.window_spec({"title": None, "exe": ["SilverPalaceClient-Win64-Shipping.exe"],
                                 "hwnd_class": "UnrealWindow"})
        cases = [
            {"title": "SilverPalace  ", "cls": "UnrealWindow", "name": "OtherGame.exe", "visible": True},
            {"title": "SilverPalace  ", "cls": "OtherWindow", "name": "SilverPalaceClient-Win64-Shipping.exe", "visible": True},
            {"title": "SilverPalace  ", "cls": "UnrealWindow", "name": "SilverPalaceClient-Win64-Shipping.exe", "visible": False},
        ]
        for row in cases:
            with self.subTest(row=row):
                window = self._window(spec)
                procmod = types.SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, 1007))
                ps = FakeProcess({1007: row["name"]})
                with patch.dict(sys.modules, {"win32gui": fake_gui({7: row}),
                                              "win32process": procmod, "psutil": ps}):
                    self.assertFalse(window._matches(7))
        rows = {7: {"title": "SilverPalace  ", "cls": "UnrealWindow",
                    "name": "SilverPalaceClient-Win64-Shipping.exe", "visible": True}}
        window = self._window(spec)
        procmod = types.SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, 1007))
        ps = FakeProcess({1007: rows[7]["name"]}, raise_on_name=True)
        with patch.dict(sys.modules, {"win32gui": fake_gui(rows),
                                      "win32process": procmod, "psutil": ps}):
            self.assertFalse(window._matches(7))

        class BadTitleGui:
            def IsWindowVisible(self, hwnd): return True
            def GetClassName(self, hwnd): return "UnrealWindow"
            def GetWindowText(self, hwnd): raise OSError("title read failed")

        # Stub exe identity also succeeds here, but an unreadable title must fail closed
        # before the original substring predicate could return True.
        window = self._window(spec)
        ps = FakeProcess({1007: rows[7]["name"]})
        with patch.dict(sys.modules, {"win32gui": BadTitleGui(), "win32process": procmod, "psutil": ps}):
            self.assertFalse(window._matches(7))

    def test_configure_roundtrip_and_idempotent_wrapper_install(self):
        seen = []
        class OldWindow:
            def configure(self, spec):
                seen.append(spec)
                exe = spec.get("exe") or []
                self.exe_names = [e.lower() for e in ([exe] if isinstance(exe, str) else exe)]
                self.hwnd_class = spec.get("hwnd_class")
                self.title = spec.get("title")
            def _matches(self, hwnd): return "old-upstream"
        class FakeServer:
            GameWindow = OldWindow
        OldWindow.__module__ = "ok.child_session.agent_server"
        OldWindow.__name__ = "GameWindow"
        try:
            wrapper._install_game_window_title(FakeServer)
            configure, matches = OldWindow.configure, OldWindow._matches
            wrapper._install_game_window_title(FakeServer)
        finally:
            OldWindow.__module__ = __name__
            OldWindow.__name__ = "OldWindow"
        self.assertIs(OldWindow.configure, configure)
        self.assertIs(OldWindow._matches, matches)
        window = OldWindow()
        spec = {"exe": ["SilverPalaceClient-Win64-Shipping.exe"], "hwnd_class": "UnrealWindow", "title": None}
        window.configure(spec)
        self.assertEqual(seen, [spec])
        self.assertIsNone(window.title)
        self.assertTrue(window._oksp_strict_game_title)
        # Strict branch evaluates the title through Win32 only, never the old substring method.
        gui = types.SimpleNamespace(GetWindowText=lambda hwnd: "SilverPalace Helper")
        with patch.dict(sys.modules, {"win32gui": gui}):
            self.assertFalse(window._matches(7))
        # A new configuration must reset prior strict state.
        window.configure({"title": "Explicit"})
        self.assertFalse(window._oksp_strict_game_title)
        self.assertEqual(window._matches(7), "old-upstream")

    def test_other_agent_classes_and_nonmatching_specs_keep_original_upstream_behavior(self):
        class OtherWindow:
            def configure(self, spec):
                exe = spec.get("exe") or []
                self.exe_names = [e.lower() for e in ([exe] if isinstance(exe, str) else exe)]
                self.hwnd_class = spec.get("hwnd_class")
                self.title = spec.get("title")
            def _matches(self, hwnd): return ("upstream", self.title, self.hwnd_class)
        class OtherServer:
            GameWindow = OtherWindow
        wrapper._install_game_window_title(OtherServer)
        window = OtherWindow()
        for spec in ({"exe": ["other.exe"], "hwnd_class": "OtherClass", "title": "Explicit"},
                     {"exe": ["silverpalaceclient-win64-shipping.exe"], "hwnd_class": "UnrealWindow", "title": "SilverPalace"},
                     {"exe": ["SilverPalaceClient-Win64-Shipping.exe"], "hwnd_class": "UnrealWindow", "title": ""},
                     {"exe": ["SilverPalaceClient-Win64-Shipping.exe"], "hwnd_class": "OtherClass", "title": None},
                     {"exe": ["silverpalaceclient-win64-shipping.exe"], "hwnd_class": "UnrealWindow", "title": None}):
            with self.subTest(spec=spec):
                window.configure(spec)
                self.assertFalse(getattr(window, "_oksp_strict_game_title", False))
                self.assertEqual(window._matches(7), ("upstream", spec.get("title"), spec.get("hwnd_class")))

    def test_no_spec_keeps_upstream_empty_behavior_and_explicit_title_stays_substring(self):
        Agent, server = self._install_stubbed()
        window = self._window({})
        self.assertFalse(getattr(window, "_oksp_strict_game_title", False))
        rows = {7: {"title": "SubstringMatch", "cls": "UnrealWindow", "name": "Other.exe", "visible": True}}
        procmod = types.SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (0, 1007))
        ps = FakeProcess({1007: rows[7]["name"]})
        with patch.dict(sys.modules, {"win32gui": fake_gui(rows), "win32process": procmod, "psutil": ps}):
            self.assertFalse(window._matches(7))
            window.configure({"title": "Substring"})
            self.assertFalse(getattr(window, "_oksp_strict_game_title", False))
            self.assertTrue(window._matches(7))
            window.configure({"title": "SilverPalace"})
            self.assertFalse(window._matches(7))
            # Explicit titles retain upstream substring matching, including trailing spaces.
            rows[7]["title"] = "SilverPalace  "
            self.assertTrue(window._matches(7))
            self.assertFalse(getattr(window, "_oksp_strict_game_title", False))

    def test_agent_title_rules_are_self_contained_and_match_host_config_semantics(self):
        import builtins
        import inspect
        from src import config as host_config
        self.assertEqual(wrapper.GAME_TITLE, host_config.GAME_TITLE)
        self.assertEqual(wrapper.GAME_EXE, host_config.GAME_EXE)
        self.assertEqual(wrapper.GAME_CLASS, host_config.GAME_CLASS)
        self.assertEqual(wrapper.GAME_TITLE_PATTERN.pattern, host_config.GAME_TITLE_PATTERN.pattern)
        self.assertEqual(wrapper.GAME_TITLE_PATTERN.flags, host_config.GAME_TITLE_PATTERN.flags)
        for title in ("SilverPalace", "SilverPalace ", "SilverPalace  ", "SilverPalace\t", "SilverPalace \t "):
            with self.subTest(valid=repr(title)):
                self.assertIsNotNone(wrapper.GAME_TITLE_PATTERN.search(title))
                self.assertEqual(bool(wrapper.GAME_TITLE_PATTERN.search(title)),
                                 bool(host_config.GAME_TITLE_PATTERN.search(title)))
        for title in (" SilverPalace", "SilverPalace Helper", "SilverPalace2", "xSilverPalace",
                      "Silver Palace  ", "silverpalace  ", "SilverPalaces", "SilverPalace_",
                      "SilverPalace X", "SilverPalace\nHelper", "", "  "):
            with self.subTest(invalid=repr(title)):
                self.assertIsNone(wrapper.GAME_TITLE_PATTERN.search(title))
                self.assertEqual(bool(wrapper.GAME_TITLE_PATTERN.search(title)),
                                 bool(host_config.GAME_TITLE_PATTERN.search(title)))
        source = inspect.getsource(wrapper._install_game_window_title)
        self.assertNotIn("src.config", source)
        self.assertNotIn("src.vision", source)
        # The patcher must work when host-side config/vision cannot be imported.
        saved = {name: sys.modules.get(name) for name in ("src.config", "src.vision")}
        real_import = builtins.__import__
        def guarded_import(name, *args, **kwargs):
            if name == "src.config" or name.startswith("src.config.") or name == "src.vision" or name.startswith("src.vision."):
                raise ModuleNotFoundError("host-only import blocked in standalone agent: " + name)
            return real_import(name, *args, **kwargs)
        for name in saved: sys.modules.pop(name, None)
        try:
            with patch.object(builtins, "__import__", guarded_import):
                class OldWindow:
                    def configure(self, spec):
                        self.title = spec.get("title"); self.hwnd_class = spec.get("hwnd_class")
                        self.exe_names = [e.lower() for e in spec.get("exe", [])]
                    def _matches(self, hwnd):
                        return "old-upstream"
                class FakeServer:
                    GameWindow = OldWindow
                OldWindow.__module__ = "ok.child_session.agent_server"
                OldWindow.__name__ = "GameWindow"
                try:
                    wrapper._install_game_window_title(FakeServer)
                finally:
                    OldWindow.__module__ = __name__
                    OldWindow.__name__ = "OldWindow"
                window = OldWindow()
                window.configure({"title": None, "exe": [wrapper.GAME_EXE], "hwnd_class": wrapper.GAME_CLASS})
                gui = types.SimpleNamespace(GetWindowText=lambda hwnd: "SilverPalace Helper")
                with patch.dict(sys.modules, {"win32gui": gui}):
                    self.assertFalse(window._matches(7))
        finally:
            for name, mod in saved.items():
                if mod is not None: sys.modules[name] = mod

    def test_install_links_window_helper_and_preserves_upstream_protocol_and_input(self):
        Agent, server = self._install_stubbed()
        self.assertTrue(getattr(server.GameWindow.configure, "_oksp_strict_title", False))
        self.assertTrue(getattr(server.GameWindow._matches, "_oksp_strict_title", False))
        self.assertNotIn("exe", server.GameWindow.__dict__, "no replacement class is created")
        # Wrapper adds its existing guarded handle while delegating all other commands.
        agent = types.SimpleNamespace(_ok_stop_latch=False)
        reply, payload = server.Agent.handle(agent, "orig_command", {})
        self.assertEqual((reply, payload), ({"orig": "orig_command"}, None))
        self.assertEqual(server.Agent.handle.__name__, "handle")
        self.assertEqual(server.Agent.serve.__name__, "serve_worker")
        self.assertEqual(server.Agent.frame.__name__, "frame_worker")
        self.assertEqual(server.Agent.restart.__name__, "restart")


if __name__ == "__main__":
    unittest.main()
