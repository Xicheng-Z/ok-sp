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
from tests.optional_deps import missing

# 真实 agent 模块导入时需要 winreg 等 Windows 运行库。
NATIVE_AGENT = missing('ok.child_session.agent_server', 'ok.child_session.agent_input',
                       'ok.child_session.host')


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

    @unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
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

    @unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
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

    @unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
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

    @unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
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

    @unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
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

    @unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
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


@unittest.skipIf(NATIVE_AGENT, NATIVE_AGENT)
class FocusGameWindowTests(unittest.TestCase):
    """Pure in-memory fake Win32 proving local Input subclass reuses native bring_to_front."""

    def _run(self, *, trusted=True, latch=False, down=(), rows=None, foreground=55,
             set_effect=None, exe="SilverPalaceClient-Win64-Shipping.exe", req=None, raise_enum=False):
        # Import the actual ok-script 3.0.26 Input solely for class/method identity;
        # no pynput controller is created because the policy subclass uses __new__.
        from ok.child_session.agent_input import Input as NativeInput
        import ok.child_session.agent_input as native_mod
        rows = rows if rows is not None else {7: {"title": "SilverPalace ", "cls": "UnrealWindow", "visible": True, "pid": 1007}}
        state = {"fg": foreground, "set_calls": [], "closed": [], "show": [], "topmost": [], "bring": [], "key": []}
        wrapper_self = self

        class Win:
            def __init__(self):
                self.hwnd = 7
            def _matches(self, h):
                r = rows.get(h)
                return bool(r) and r["visible"] and r["title"].startswith("SilverPalace") and r["cls"] == "UnrealWindow"

        def enum_windows(cb, _):
            for h in list(rows):
                keep = cb(h, None)
                if keep is False:
                    break
            return True

        def set_fg(h):
            state["set_calls"].append(h)
            if raise_enum:
                raise RuntimeError("foreground lock")
            if set_effect is not None:
                set_effect(state, h)
            else:
                state["fg"] = h

        gui = types.SimpleNamespace(
            EnumWindows=enum_windows, GetForegroundWindow=lambda: state["fg"], IsWindow=lambda h: h in rows,
            IsWindowVisible=lambda h: rows[h]["visible"], IsIconic=lambda h: False,
            GetClassName=lambda h: rows[h]["cls"], GetWindowText=lambda h: rows[h]["title"],
            SetForegroundWindow=set_fg, ShowWindow=lambda h, cmd: state["show"].append((h, cmd)),
            BringWindowToTop=lambda h: state["bring"].append(h),
            SetWindowPos=lambda h, after, *a: state["topmost"].append((h, after)),
            PostMessage=lambda h, *a: state["closed"].append(h),
            keybd_event=lambda *a: state["key"].append(a),
            WindowFromPoint=lambda point: 999,
            GetAncestor=lambda h, flag: h,
        )
        proc = types.SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, rows[h]["pid"]))
        class PS:
            def __init__(self, pid): self.pid = pid
            def exe(self): return "C:/Game/" + (exe if self.pid == 1007 else "other.exe")
        ps = types.SimpleNamespace(Process=PS)
        # The local subclass must inherit the real native method implementation.
        self.assertIs(wrapper._focus_policy_input(NativeInput).__class__.__mro__[1], NativeInput)
        agent = types.SimpleNamespace(window=Win(), session=24, elevated=True, _ok_stop_latch=latch)
        with patch.object(wrapper, "_guard_trusted_agent", return_value=object() if trusted else None), \
             patch.object(wrapper, "_manual_pressed", side_effect=lambda a: set(down)), \
             patch.dict(sys.modules, {"win32gui": gui, "win32process": proc, "psutil": ps, "win32con": types.SimpleNamespace(SW_RESTORE=9, GA_ROOT=2)}), \
             patch.object(native_mod.time, "sleep", side_effect=lambda s: wrapper_self.assertEqual(s, native_mod.FRONT_SETTLE)):
            reply = wrapper._focus_game_window(agent, input_base=NativeInput, req={} if req is None else req)
        return reply, state

    def test_trusted_unique_game_reuses_native_bring_to_front_with_no_side_effect_clear(self):
        reply, st = self._run(foreground=55)
        self.assertEqual(reply["ok"], True)
        self.assertEqual(reply["focused"], True)
        self.assertEqual(reply["hwnd"], 7)
        self.assertEqual(reply["game_pid"], 1007)
        self.assertEqual(reply["native"], "Input.bring_to_front")
        # Upstream bring_to_front native retry calls SetForegroundWindow via our _clear.
        self.assertEqual(st["set_calls"], [7])
        self.assertEqual(st["fg"], 7)
        self.assertEqual(st["closed"], [])
        self.assertEqual(st["show"], [])
        self.assertEqual(st["topmost"], [])
        self.assertEqual(st["bring"], [])
        self.assertEqual(st["key"], [])

    def test_untrusted_latched_manual_never_calls_native_or_set_foreground(self):
        for kwargs, reason in [({"trusted": False}, "untrusted_session"), ({"latch": True}, "safety_stop_latched"),
                               ({"down": (69,)}, "manual_input")]:
            with self.subTest(reason=reason):
                reply, st = self._run(**kwargs)
                self.assertFalse(reply["ok"]); self.assertFalse(reply["focused"])
                self.assertEqual(reply["reason"], reason)
                self.assertEqual(st["set_calls"], [])
                self.assertEqual(st["fg"], 55)

    def test_ambiguous_wrong_exe_title_or_req_never_calls_foreground(self):
        dup = {7: {"title": "SilverPalace ", "cls": "UnrealWindow", "visible": True, "pid": 1007},
               8: {"title": "SilverPalace", "cls": "UnrealWindow", "visible": True, "pid": 1007}}
        for kwargs, reason in [({"rows": dup}, "ambiguous_or_identity_changed"),
                               ({"exe": "Other.exe"}, "identity_changed"),
                               ({"req": {"hwnd": 8}}, "identity_changed"),
                               ({"req": {"session": 23}}, "identity_changed")]:
            with self.subTest(reason=reason, kwargs=kwargs):
                reply, st = self._run(foreground=55, **kwargs)
                self.assertFalse(reply["ok"]); self.assertEqual(reply["reason"], reason)
                self.assertEqual(st["set_calls"], []); self.assertEqual(st["fg"], 55)

    def test_native_retry_is_bounded_and_reports_honest_not_confirmed(self):
        reply, st = self._run(foreground=55, set_effect=lambda s, h: None)
        self.assertFalse(reply["ok"]); self.assertFalse(reply["focused"])
        self.assertEqual(reply["reason"], "native_front_not_confirmed")
        self.assertEqual(len(st["set_calls"]), 3)  # native FRONT_ATTEMPTS
        self.assertEqual(st["fg"], 55)
        self.assertEqual(st["closed"], []); self.assertEqual(st["topmost"], []); self.assertEqual(st["bring"], []); self.assertEqual(st["key"], [])
        reply2, st2 = self._run(foreground=55, raise_enum=True)
        self.assertFalse(reply2["ok"]); self.assertFalse(reply2["focused"])
        self.assertEqual(reply2["reason"], "native_front_not_confirmed")
        self.assertEqual(len(st2["set_calls"]), 3)

    def test_policy_clear_never_closes_or_synthesizes_even_if_real_upstream_clear_would(self):
        # Ensure the local subclass _clear is truly overridden and no pynput
        # keyboard/mouse object is needed by the native focus path.
        from ok.child_session.agent_input import Input as NativeInput
        policy = wrapper._focus_policy_input(NativeInput)
        self.assertIsInstance(policy, NativeInput)
        self.assertNotEqual(policy._clear, NativeInput._clear)
        self.assertFalse(hasattr(policy, "keyboard"))
        self.assertFalse(hasattr(policy, "mouse"))
        self.assertEqual(NativeInput._clear.__name__, "_clear")
        self.assertTrue(hasattr(NativeInput, "bring_to_front"))

    def test_installed_wrapper_front_capability_and_native_handler_delegate_safely(self):
        # Wrapper installs no global Input._clear replacement and advertises its
        # capability only to host side; handler routes native front through policy.
        helper = AgentWindowTitleTests(methodName="test_install_links_window_helper_and_preserves_upstream_protocol_and_input")
        self.addCleanup(helper.doCleanups)
        # Reuse the isolated stub installer from the existing wrapper test class.
        _Agent, server = AgentWindowTitleTests._install_stubbed(helper)
        from ok.child_session import agent_input as ai
        agent = types.SimpleNamespace(session=24, _ok_stop_latch=False, input=ai.Input(), window=types.SimpleNamespace(hwnd=7))
        reply, payload = server.Agent.handle(agent, "ok_focus_capabilities", {})
        self.assertEqual(payload, None)
        self.assertEqual(reply["ok"], True)
        self.assertEqual(reply["command"], "front")
        self.assertEqual(reply["focus_policy"], wrapper.FOCUS_POLICY)
        self.assertEqual(reply["session"], 24)
        with patch.object(wrapper, "_focus_game_window", return_value={"ok": False, "focused": False, "reason": "identity_changed"}) as focus:
            reply2, payload2 = server.Agent.handle(agent, "front", {"hwnd": 7, "session": 24})
        self.assertEqual((reply2, payload2), ({"ok": False, "focused": False, "reason": "identity_changed"}, None))
        self.assertEqual(focus.call_args.kwargs["req"], {"hwnd": 7, "session": 24})



if __name__ == "__main__":
    unittest.main()
