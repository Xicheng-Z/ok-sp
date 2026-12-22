"""Fully isolated fake-only tests for the exact child-session startup guard.

No real process API, psutil enumeration, task scheduler, UI, socket, or agent
launch is invoked. The wrapper binding tests use temporary in-memory modules
for ok.child_session and restored globals.
"""
from __future__ import annotations
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from tests.optional_deps import missing

from src import child_session_guard as guard
from src import child_session_agent as wrapper

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WRAPPER_SOURCE = PROJECT_ROOT / "src" / "child_session_agent.py"

# Synthetic manifest for the in-memory Agent; never read this machine's config.
# It mixes ordinary startup names with guarded-family roots and near-name helpers.
CFG = [
    "TranslucentTB.exe", "clash-verge.exe", "PowerToys.exe",
    "PowerToys.QuickAccess.exe", "Microsoft.CmdPal.UI.exe", "msedge.exe",
    "msedgewebview2.exe", "OneDrive.exe", "Weixin.exe", "WeChatAppEx.exe",
    "QQ.exe", "Discord.exe",
]


class FakeHost:
    """In-memory processes shared by snapshot and fresh identity re-open."""
    def __init__(self):
        self.lock = threading.Lock()
        self.rows = {}
        self.opened = []
        self.killed = []
        self.enum_threads = []
        self.next_id = 500
        self.after_iter = None
        self.on_open = None

    def add(self, pid, name, created, session=16):
        with self.lock:
            self.rows[int(pid)] = {"pid": int(pid), "name": name, "created": float(created),
                                   "session": session, "alive": True}
        return pid

    def process_iter(self, attrs):
        with self.lock:
            snap = [types.SimpleNamespace(info={"pid": r["pid"], "name": r["name"],
                                                "create_time": r["created"]})
                    for r in self.rows.values() if r["alive"]]
            self.enum_threads.append(threading.current_thread().name)
            hook = self.after_iter
        if hook is not None:
            hook(self)
        return iter(snap)

    def session(self, pid):
        with self.lock:
            r = self.rows.get(int(pid))
            return r["session"] if r is not None and r["alive"] else None

    def Process(self, pid):
        host = self
        class P:
            def __init__(self, pid):
                self.pid = int(pid)
                with host.lock:
                    host.opened.append(self.pid)
                    hook = host.on_open
                if hook is not None:
                    hook(self.pid)
            def _row(self):
                with host.lock:
                    r = host.rows.get(self.pid)
                    if r is None or not r["alive"]:
                        raise RuntimeError("NoSuchProcess")
                    return r
            def name(self):
                return self._row()["name"]
            def create_time(self):
                return self._row()["created"]
            def kill(self):
                with host.lock:
                    host.rows[self.pid]["alive"] = False
                    host.killed.append(self.pid)
            def children(self, recursive=False):
                raise AssertionError("descendants must never be enumerated")
            def wait(self, timeout=None):
                return 0
        return P(pid)

    def api(self):
        return types.SimpleNamespace(process_iter=self.process_iter, Process=self.Process)


class Base(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost()
        self.self_pid = os.getpid()
        self.host.add(self.self_pid, "python.exe", 1.0, 16)
        self.logs = []
        self.agent = types.SimpleNamespace(session=16, close_apps=list(CFG),
                                           exit_event=threading.Event(), log=self.logs.append)

    def close(self, names=None, *, child=None, current=None, console=None, host=None, cancel=None, pid=None):
        host = host or self.host
        names = self.agent.close_apps if names is None else names
        return guard._close_exact_snapshot(
            self.agent, names, process_iter=host.process_iter, process_cls=host.Process,
            session_of=host.session, in_child_session=child or (lambda: True),
            current_session=current or (lambda: 16), console_session=console or (lambda: 1),
            current_pid=self.self_pid if pid is None else pid, cancel=cancel)


class ExactSnapshotTests(Base):
    def test_synthetic_manifest_lists_only_exact_names_and_covers_two_requested_apps(self):
        for i, name in enumerate(CFG):
            self.host.add(100 + i, name, 1000.0 + i, 16)
        self.host.add(900, "TranslucentTB.exe.helper.exe", 2000.0, 16)
        self.host.add(901, "clash-verge-helper.exe", 2001.0, 16)
        closed, ok = self.close()
        self.assertTrue(ok)
        expected = sorted(n.lower() for n in CFG if not guard.is_protected_name(n))
        self.assertEqual(sorted(n.lower() for _, n in closed), expected)
        names = [n.lower() for _, n in closed]
        self.assertIn("translucenttb.exe", names)
        self.assertIn("clash-verge.exe", names)
        self.assertNotIn(900, self.host.killed)
        self.assertNotIn(901, self.host.killed)
        self.assertEqual(len(set(self.host.killed)), len(self.host.killed))

    def test_protected_and_self_are_exempt_and_unlisted_family_not_expanded(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        self.host.add(11, "msedge.exe", 11.0, 16)
        self.host.add(12, "PowerToys.exe", 12.0, 16)
        self.host.add(13, "Microsoft.CmdPal.UI.exe", 13.0, 16)
        self.host.add(14, "explorer.exe", 14.0, 16)
        self.host.add(15, "msedge.exe.helper.exe", 15.0, 16)
        self.host.rows[self.self_pid]["name"] = "TranslucentTB.exe"
        # all listed exact names in session 16 are eligible; unlisted helpers/family are not.
        closed, ok = self.close(names=["TranslucentTB.exe", "msedge.exe", "explorer.exe", "PowerToys.exe"])
        self.assertTrue(ok)
        self.assertEqual([pid for pid, _ in closed], [10, 11, 12])
        self.assertEqual(self.host.killed, [10, 11, 12])
        self.assertNotIn(15, self.host.killed)
        self.assertNotIn(self.self_pid, self.host.opened)
        # Without explicit PowerToys name or unlisted family helpers, only exact listed names apply.
        closed2, _ = self.close(names=["PowerToys.exe"])
        self.assertEqual(closed2, [])
        for unlisted in ("Microsoft.CmdPal.UI.exe", "msedge.exe.helper.exe"):
            self.host.after_iter = None
            self.host.add(20 if unlisted.startswith("Microsoft") else 21, unlisted, 20.0, 16)
        closed3, _ = self.close(names=["TranslucentTB.exe"])
        self.assertEqual(closed3, [])
        self.assertNotIn(13, self.host.killed); self.assertNotIn(14, self.host.killed)

    def test_host_console_and_other_session_same_names_untouched(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 1)
        self.host.add(11, "clash-verge.exe", 11.0, 17)
        self.host.add(12, "TranslucentTB.exe", 12.0, 16)
        self.host.add(13, "clash-verge.exe", 13.0, 16)
        closed, ok = self.close(names=["TranslucentTB.exe", "clash-verge.exe"])
        self.assertTrue(ok)
        self.assertEqual(closed, [(12, "TranslucentTB.exe"), (13, "clash-verge.exe")])
        self.assertEqual(self.host.killed, [12, 13])

    def test_trust_unavailable_or_false_or_mismatch_zero_enumeration_zero_open_zero_kill(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        def bad_child(): return False
        for children in (False, None, "yes"):
            with self.subTest(child=children):
                self.host.killed.clear(); self.host.opened.clear(); self.host.enum_threads.clear()
                got = guard._close_exact_snapshot(self.agent, ["TranslucentTB.exe"], process_iter=self.host.process_iter,
                    process_cls=self.host.Process, session_of=self.host.session,
                    in_child_session=lambda: children, current_session=lambda: 16,
                    console_session=lambda: 1, current_pid=self.self_pid)
                self.assertEqual(got, ([], False))
                self.assertEqual(self.host.killed, [])
                self.assertEqual(self.host.opened, [])
                self.assertEqual(self.host.enum_threads, [])
        for current, console, session in ((1, 1, 16), (16, 16, 16), (17, 1, 16)):
            self.host.killed.clear(); self.host.opened.clear(); self.host.enum_threads.clear()
            self.agent.session = session
            got = guard._close_exact_snapshot(self.agent, ["TranslucentTB.exe"], process_iter=self.host.process_iter,
                process_cls=self.host.Process, session_of=self.host.session,
                in_child_session=lambda: True, current_session=lambda: current,
                console_session=lambda: console, current_pid=self.self_pid)
            self.assertEqual(got, ([], False)); self.assertEqual(self.host.killed, []); self.assertEqual(self.host.opened, [])
        self.agent.session = 16

    def test_pid_reuse_new_create_time_or_name_or_session_before_reopen_no_kill(self):
        for attr, new_value in (("created", 99.0), ("name", "Notepady.exe"), ("session", 1)):
            with self.subTest(attr=attr):
                self.setUp()
                self.host.add(10, "TranslucentTB.exe", 10.0, 16)
                def corrupt(host, a=attr, v=new_value):
                    host.rows[10][a] = v
                self.host.after_iter = corrupt
                closed, ok = self.close(names=["TranslucentTB.exe"])
                self.assertEqual(closed, [])
                self.assertEqual(self.host.killed, [])
                if attr != "session":
                    self.assertIn(10, self.host.opened)

    def test_pid_reuse_after_fresh_identity_check_before_kill_no_kill(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        opened_once = {"n": 0}
        def mutate(pid):
            if pid == 10:
                opened_once["n"] += 1
                if opened_once["n"] == 2:
                    self.host.rows[10]["created"] = 99.0
        self.host.on_open = mutate
        closed, ok = self.close(names=["TranslucentTB.exe"])
        self.assertEqual(closed, [])
        self.assertEqual(self.host.killed, [])

    def test_trust_loss_after_snapshot_before_kill_zero_kill(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        verdict = {"ok": True}
        def opened(pid):
            if pid == 10:
                verdict["ok"] = False
        self.host.on_open = opened
        got = guard._close_exact_snapshot(self.agent, ["TranslucentTB.exe"], process_iter=self.host.process_iter,
            process_cls=self.host.Process, session_of=self.host.session,
            in_child_session=lambda: verdict["ok"], current_session=lambda: 16,
            console_session=lambda: 1, current_pid=self.self_pid)
        self.assertEqual(got, ([], False))
        self.assertEqual(self.host.killed, [])

    def test_trust_loss_on_each_tick_stops_bounded_cleanup_without_fallback(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        self.agent.close_apps = ["TranslucentTB.exe"]
        state = guard.arm_startup_cleanup(self.agent)
        fail = {"n": 0}
        def no_child():
            fail["n"] += 1
            return False
        with patch.object(guard, "trusted_child_session", side_effect=lambda *a, **k: None):
            first = guard.run_startup_cleanup(self.agent, process_iter=self.host.process_iter, process_cls=self.host.Process,
                session_of=self.host.session, interval=0.01, duration=0.05, in_child_session=no_child,
                current_session=lambda: 16, console_session=lambda: 1)
            self.assertEqual(first, 0)
            self.assertTrue(state.cleanup_done.is_set())
            # Revoked persistent-watcher APIs must be absent; trust loss stops bounded cleanup only.
            self.assertFalse(hasattr(guard, "run_session_watcher"))
            self.assertFalse(hasattr(guard, "start_session_watcher"))
        self.assertEqual(self.host.opened, [])
        self.assertEqual(self.host.killed, [])

    @unittest.skipIf(missing('psutil'), '需要 psutil：process_cls=None 时使用真实 psutil.Process')
    def test_empty_manifest_never_enumerates(self):
        got = guard._close_exact_snapshot(self.agent, [], process_iter=lambda *a: (_ for _ in ()).throw(AssertionError("enum")),
            process_cls=None, session_of=lambda pid: 16, in_child_session=lambda: True,
            current_session=lambda: 16, console_session=lambda: 1, current_pid=self.self_pid)
        self.assertEqual(got, ([], True))
        self.assertEqual(self.host.enum_threads, [])

    def test_snapshot_is_immutable_for_lifetime_and_new_agent_can_take_new_snapshot(self):
        agent = types.SimpleNamespace(session=16, close_apps=["TranslucentTB.exe"], exit_event=threading.Event(), log=self.logs.append)
        state = guard.arm_startup_cleanup(agent)
        agent.close_apps.append("clash-verge.exe")
        self.assertEqual(guard._startup_close_names(agent, state), frozenset({"translucenttb.exe"}))
        fresh = types.SimpleNamespace(session=16, close_apps=["TranslucentTB.exe", "clash-verge.exe"], exit_event=threading.Event(), log=self.logs.append)
        self.assertEqual(guard._startup_close_names(fresh), frozenset({"translucenttb.exe", "clash-verge.exe"}))
        self.assertNotEqual(fresh._ok_guard_state.close_names, state.close_names)


    def test_final_verify_transient_trust_loss_stops_remaining_candidates(self):
        self.host.add(10, "TranslucentTB.exe", 10.0)
        self.host.add(11, "clash-verge.exe", 11.0)
        lost = False

        def child():
            nonlocal lost
            if not lost and self.host.opened.count(10) == 2:
                lost = True
                return False
            return True

        self.assertEqual(self.close(child=child), ([], False))
        self.assertTrue(lost)
        self.assertEqual(self.host.killed, [])
        self.assertEqual(self.host.opened, [10, 11, 10])

    def test_kill_verify_rechecks_trust_and_cancel_immediately_before_kill(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        record = (10, "TranslucentTB.exe", 10.0)
        for verify in (lambda: False, lambda: None):
            got = guard._reverify_and_kill(record, 16, self.host.Process, self.host.session, verify=verify)
            self.assertIsNone(got)
            self.assertEqual(self.host.killed, [])
        got = guard._reverify_and_kill(record, 16, self.host.Process, self.host.session, verify=lambda: True)
        self.assertEqual(got, "TranslucentTB.exe")
        self.assertEqual(self.host.killed, [10])

    def test_cleanup_cancelled_mid_snapshot_does_not_kill(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        self.host.add(11, "clash-verge.exe", 11.0, 16)
        self.agent.close_apps = ["TranslucentTB.exe", "clash-verge.exe"]
        state = guard.arm_startup_cleanup(self.agent)
        seen = {"n": 0}
        def cancel():
            seen["n"] += 1
            return seen["n"] >= 2
        got = guard._close_exact_snapshot(self.agent, state.close_names, process_iter=self.host.process_iter,
            process_cls=self.host.Process, session_of=self.host.session, in_child_session=lambda: True,
            current_session=lambda: 16, console_session=lambda: 1, current_pid=self.self_pid, cancel=cancel)
        self.assertEqual(got, ([], True))
        self.assertEqual(self.host.killed, [])


class BoundedStartupCleanupTests(Base):
    def _bounds(self, agent):
        return dict(process_iter=self.host.process_iter, process_cls=self.host.Process,
                    session_of=self.host.session, in_child_session=lambda: True,
                    current_session=lambda: 16, console_session=lambda: 1)

    def test_single_claimed_first_cleanup_blocks_second_concurrent_call(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        self.agent.close_apps=["TranslucentTB.exe"]
        guard.arm_startup_cleanup(self.agent)
        entered = threading.Event(); release = threading.Event()
        def blocking_iter(attrs):
            entered.set(); release.wait(1.0)
            return self.host.process_iter(attrs)
        api = types.SimpleNamespace(process_iter=blocking_iter, Process=self.host.Process)
        with patch.object(guard, "_runtime_psutil", return_value=api), \
             patch.object(guard, "_default_in_child_session", lambda: True), \
             patch.object(guard, "_default_session_of", self.host.session), \
             patch.object(guard, "_default_current_session_id", lambda: 16), \
             patch.object(guard, "_default_console_session_id", lambda: 1):
            first = threading.Thread(target=guard.run_startup_cleanup, args=(self.agent,), kwargs=dict(interval=0.01, duration=0.08), name="cleanup-first", daemon=True)
            first.start(); self.assertTrue(entered.wait(1.0))
            self.assertEqual(guard.run_startup_cleanup(self.agent, interval=0.01, duration=0.08), 0)
            release.set(); first.join(1.5)
            self.assertFalse(first.is_alive())
            self.assertTrue(self.agent._ok_guard_state.cleanup_done.is_set())

    def test_bounded_startup_window_180s_every_2s_closes_only_during_window_and_expires_quiet(self):
        # Fake clock + fake process API; verify exact 2s rhythm and 180s expiry stops all action.
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        self.agent.close_apps = ["TranslucentTB.exe", "clash-verge.exe"]
        now = {"t": 0.0}
        sleeps = []
        def mono(): return now["t"]
        def sleep(seconds):
            sleeps.append(seconds); now["t"] += seconds
        # Offline fake event delegates the 2s tick wait to the virtual sleep.
        self.agent.exit_event = types.SimpleNamespace(is_set=lambda: False, wait=sleep)
        state = guard.arm_startup_cleanup(self.agent)
        self.assertEqual(guard.STARTUP_CLEANUP_SECONDS, 180)
        self.assertEqual(guard.STARTUP_CLEANUP_INTERVAL, 2.0)
        with patch.object(guard, "_runtime_psutil", return_value=self.host.api()), \
             patch.object(guard, "_default_in_child_session", lambda: True), \
             patch.object(guard, "_default_session_of", self.host.session), \
             patch.object(guard, "_default_current_session_id", lambda: 16), \
             patch.object(guard, "_default_console_session_id", lambda: 1):
            closed = guard.run_startup_cleanup(self.agent, sleep=sleep, monotonic=mono)
        self.assertEqual(closed, 1)
        self.assertEqual(self.host.killed, [10])
        # 90 ticks at 0,2,...178 then final wait to 180 exits; every wait interval exactly 2s.
        self.assertEqual(len(sleeps), 90)
        self.assertTrue(all(s == 2.0 for s in sleeps))
        self.assertEqual(now["t"], 180.0)
        # Late exact-manifest process after 180s must never be enumerated or touched.
        self.host.add(60, "TranslucentTB.exe", 60.0, 16)
        self.host.add(61, "clash-verge.exe", 61.0, 16)
        before_enum = len(self.host.enum_threads); before_opened = list(self.host.opened); before_killed = list(self.host.killed)
        sleeps2 = []
        def sleep2(seconds): sleeps2.append(seconds)
        closed2 = guard.run_startup_cleanup(self.agent, sleep=sleep2, monotonic=lambda: 180.0)
        self.assertEqual(closed2, 0)
        self.assertEqual(self.host.enum_threads, self.host.enum_threads[:before_enum])
        self.assertEqual(self.host.opened, before_opened)
        self.assertEqual(self.host.killed, before_killed); self.assertNotIn(60, self.host.killed); self.assertNotIn(61, self.host.killed)
        self.assertEqual(sleeps2, [])
        self.assertTrue(state.cleanup_done.is_set()); self.assertFalse(state.cleanup_running); self.assertIsNone(state.cleanup_thread)
        # Revoked persistent-watcher APIs/attributes are absent; only bounded startup cleanup remains.
        for removed in ("run_session_watcher", "start_session_watcher", "stop_session_watcher", "WATCH_INTERVAL", "arm_startup_handoff"):
            self.assertFalse(hasattr(guard, removed), removed)
        self.assertFalse(any(getattr(state, name, None) is not None for name in ("watcher", "watcher_stopped")))
        self.assertEqual([t.name for t in threading.enumerate() if "GuardWatcher" in t.name], [])

    def _clock_fixture(self):
        self.agent.close_apps = ["TranslucentTB.exe"]
        now = {"t": 0.0}
        sleeps = []
        def mono(): return now["t"]
        def sleep(seconds):
            sleeps.append(seconds); now["t"] += seconds
        # A non-threading fake exit_event routes tick waits through the virtual sleep.
        self.agent.exit_event = types.SimpleNamespace(is_set=lambda: False, wait=sleep)
        return now, sleeps, mono, sleep

    def _run_secured_clock(self, now, mono, sleep, *, process_iter=None, process_cls=None, interval=2.0, duration=180.0):
        state = guard.arm_startup_cleanup(self.agent)
        with patch.object(guard, "_default_in_child_session", lambda: True), \
             patch.object(guard, "_default_session_of", self.host.session), \
             patch.object(guard, "_default_current_session_id", lambda: 16), \
             patch.object(guard, "_default_console_session_id", lambda: 1):
            closed = guard.run_startup_cleanup(self.agent, sleep=sleep, monotonic=mono,
                process_iter=process_iter or self.host.process_iter, process_cls=process_cls or self.host.Process,
                session_of=self.host.session, interval=interval, duration=duration)
        return state, closed

    def test_slow_enumeration_crossing_deadline_opens_and_kills_nothing(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        now, sleeps, mono, sleep = self._clock_fixture()
        started = []
        def slow_iter(attrs):
            started.append(now["t"])
            rows = self.host.process_iter(attrs)
            now["t"] = 181.0  # the snapshot call returns only after the 180 s budget
            return rows
        state, closed = self._run_secured_clock(now, mono, sleep, process_iter=slow_iter)
        self.assertEqual(started, [0.0])
        self.assertEqual(now["t"], 181.0)
        self.assertEqual(self.host.opened, [])
        self.assertEqual(self.host.killed, [])
        self.assertEqual(sleeps, [])
        self.assertEqual(closed, 0)
        self.assertTrue(state.cleanup_done.is_set()); self.assertFalse(state.cleanup_running); self.assertIsNone(state.cleanup_thread)

    def test_slow_process_identity_crossing_deadline_does_not_kill(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        now, sleeps, mono, sleep = self._clock_fixture()
        def slow_open(pid):
            if pid == 10:
                now["t"] = 181.0  # Process construction/name read crosses the budget before any kill
        self.host.on_open = slow_open
        state, closed = self._run_secured_clock(now, mono, sleep)
        self.assertEqual(self.host.opened, [10])
        self.assertEqual(self.host.killed, [])
        self.assertEqual(sleeps, [])
        self.assertEqual(closed, 0)
        self.assertTrue(state.cleanup_done.is_set()); self.assertFalse(state.cleanup_running)

    def test_slow_kill_crossing_deadline_leaves_other_candidates_untouched_and_stops(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        self.host.add(11, "clash-verge.exe", 11.0, 16)
        now, sleeps, mono, sleep = self._clock_fixture()
        self.agent.close_apps = ["TranslucentTB.exe", "clash-verge.exe"]
        real_process = self.host.Process
        def slow_kill_process(pid):
            proc = real_process(pid)
            original_kill = proc.kill
            def slow_kill():
                original_kill()
                now["t"] = 181.0  # the already-started synchronous kill returns after expiry
            proc.kill = slow_kill
            return proc
        state, closed = self._run_secured_clock(now, mono, sleep, process_cls=slow_kill_process)
        self.assertEqual(self.host.killed, [10])
        # Both qualify during snapshot; only the first reaches final verification.
        self.assertEqual(self.host.opened, [10, 11, 10])
        self.assertEqual(self.host.rows[11]["alive"], True)
        self.assertEqual(len(sleeps), 0)
        self.assertEqual(closed, 1)
        self.assertEqual(now["t"], 181.0)
        self.assertTrue(state.cleanup_done.is_set()); self.assertFalse(state.cleanup_running)

    def test_final_wait_is_capped_to_remaining_absolute_budget(self):
        self.host.add(10, "TranslucentTB.exe", 10.0, 16)
        now, sleeps, mono, sleep = self._clock_fixture()
        ticks = []
        def counted_iter(attrs):
            ticks.append(now["t"])
            return self.host.process_iter(attrs)
        state, closed = self._run_secured_clock(now, mono, sleep, process_iter=counted_iter, interval=2.0, duration=5.0)
        self.assertEqual(ticks, [0.0, 2.0, 4.0])
        self.assertEqual(sleeps, [2.0, 2.0, 1.0])
        self.assertEqual(now["t"], 5.0)
        self.assertEqual(closed, 1)
        self.assertTrue(state.cleanup_done.is_set()); self.assertFalse(state.cleanup_running)

    def test_stop_startup_cleanup_cancels_only_cleanup_and_is_idempotent(self):
        guard.arm_startup_cleanup(self.agent)
        with patch.object(guard, "_runtime_psutil", return_value=self.host.api()), \
             patch.object(guard, "_default_in_child_session", lambda: True), \
             patch.object(guard, "_default_session_of", self.host.session), \
             patch.object(guard, "_default_current_session_id", lambda: 16), \
             patch.object(guard, "_default_console_session_id", lambda: 1):
            t = threading.Thread(target=guard.run_startup_cleanup, args=(self.agent,), kwargs=dict(interval=0.05, duration=5.0), name="cleanup-only", daemon=True)
            t.start(); self.assertTrue(t.is_alive())
            self.assertEqual([x.name for x in threading.enumerate() if "GuardWatcher" in x.name], [])
            start=time.monotonic()
            self.assertTrue(guard.stop_startup_cleanup(self.agent, timeout=1.0))
            self.assertLess(time.monotonic()-start, 1.0)
            self.assertFalse(t.is_alive())
            self.assertTrue(guard.stop_startup_cleanup(self.agent, timeout=1.0))
            self.assertTrue(self.agent._ok_guard_state.cleanup_done.is_set())


class FakeOKFixture:
    """Create disposable fake ok.child_session modules and a minimal Agent."""
    def __init__(self, host):
        self.host = host
        self.saves = {}
        self.module_names = ["ok", "ok.child_session", "ok.child_session.agent_input",
                             "ok.child_session.agent_server", "ok.child_session.host"]
        self.popen = []
        self.grow_after_serve = None
        fixture = self
        class InputBase:
            def __init__(self): pass
            def key_down(self,*a,**k): return True
            def key_up(self,*a,**k): return True
            def mouse_down(self,*a,**k): return True
            def mouse_up(self,*a,**k): return True
            def click(self,*a,**k): return True
            def send_key(self,*a,**k): return True
            def move(self,*a,**k): return True
            def move_relative(self,*a,**k): return True
            def scroll(self,*a,**k): return True
            def swipe(self,*a,**k): return True
            def input_text(self,*a,**k): return True
        class MainAgent:
            def __init__(self, project_dir, log):
                self.project_dir=project_dir; self.log=log
                self.exit_event=threading.Event(); self.session=16; self.elevated=True
                self.close_apps=list(fixture.initial_close_apps)
                self.input=InputBase(); self.serve_started=threading.Event(); self.serve_release=threading.Event()
                self.thread_name=threading.current_thread().name
            def frame(self): return None
            def handle(self, cmd, req):
                if cmd=="restart": self.restart(); return {"ok":True},None
                if cmd=="quit": self.exit_event.set(); return {"ok":True},None
                return {"orig":cmd},None
            def serve(self):
                self.serve_started.set(); self.serve_release.wait(2.0); return "served"
            def restart(self): raise AssertionError("original restart should not run")
        self.InputBase=InputBase
        self.MainAgent=MainAgent
        class GameWindow:
            # Only a passive fake for wrapper title-hook installation; no window API is called.
            def configure(self, spec): self.spec = spec
            def _matches(self, hwnd): return False
        self.GameWindow=GameWindow
        self.initial_close_apps=["TranslucentTB.exe","clash-verge.exe"]
        self.modules={}
        for name in self.module_names:
            mod=types.ModuleType(name); mod.__path__=[]
            self.modules[name]=mod
        okmod=self.modules["ok"]; cs=self.modules["ok.child_session"]
        okmod.child_session=cs
        cs.agent_input=self.modules["ok.child_session.agent_input"]
        cs.agent_server=self.modules["ok.child_session.agent_server"]
        cs.host=self.modules["ok.child_session.host"]
        ai=cs.agent_input; ai.Input=InputBase; ai.NotInFront=type("NotInFront",(Exception,),{})
        asvr=cs.agent_server; asvr.Agent=MainAgent; asvr.GameWindow=self.GameWindow; asvr._relaunch_elevated=None
        cs.host.agent_script=lambda:"orig"
        self.saved_patched=wrapper._PATCHED
    def __enter__(self):
        for name in self.module_names:
            self.saves[name]=sys.modules.get(name)
            sys.modules[name]=self.modules[name]
        wrapper._PATCHED=False
        return self
    def __exit__(self,*exc):
        wrapper._PATCHED=self.saved_patched
        for name,val in self.saves.items():
            if val is None: sys.modules.pop(name,None)
            else: sys.modules[name]=val


class WrapperWiringTests(unittest.TestCase):
    def setUp(self):
        self.host=FakeHost(); self.self_pid=os.getpid()
        self.host.add(self.self_pid,"python.exe",1.0,16)
        self.host.add(10,"TranslucentTB.exe",10.0,16)
        self.host.add(11,"clash-verge.exe",11.0,1)  # host same-name, never kill
        self.host.add(12,"PowerToys.exe",12.0,16) # unlisted by snapshot
        self.host.add(13,"msedge.exe",13.0,16)    # unlisted by snapshot
        self.fixture=FakeOKFixture(self.host)
        self.fixture.initial_close_apps=["TranslucentTB.exe","clash-verge.exe"]
        self.patches=None

    def _setup_modules(self, trusted=True):
        fx=self.fixture
        fx.__enter__()
        self.addCleanup(fx.__exit__,None,None,None)
        self.patches = [
            patch("src.child_session_paths.configure", lambda p: "<isolated-state>"),
            patch.object(guard, "_runtime_psutil", return_value=self.host.api()),
            patch.object(guard, "_default_in_child_session", lambda: (trusted,"fake")),
            patch.object(guard, "_default_session_of", self.host.session),
            patch.object(guard, "_default_current_session_id", lambda: 16),
            patch.object(guard, "_default_console_session_id", lambda: 1),
            patch.object(guard, "STARTUP_CLEANUP_SECONDS", 30.0),
            patch.object(guard, "STARTUP_CLEANUP_INTERVAL", 0.005),
            patch.object(wrapper.subprocess, "Popen", side_effect=lambda *a, **k: fx.popen.append((a,k)) or None),
        ]
        for p in self.patches: p.start()
        for p in self.patches: self.addCleanup(p.stop)
        wrapper._install()
        return fx

    def test_actual_install_agent_init_untrusted_disables_upstream_and_starts_nothing(self):
        fx=self._setup_modules(trusted=False)
        a=fx.MainAgent("project", lambda *a:None)
        self.assertEqual(a.close_startup_apps(),0)
        self.assertIsNone(a._ok_guard_cleanup_callable)
        self.assertIsNone(getattr(a,"_ok_guard_state",None))
        before=len([t for t in threading.enumerate() if "Guard" in t.name or "ExactCleanup" in t.name])
        self.assertEqual(a.serve(),"served")
        after=len([t for t in threading.enumerate() if "Guard" in t.name or "ExactCleanup" in t.name])
        self.assertEqual(before,after)
        self.assertEqual(self.host.enum_threads,[]); self.assertEqual(self.host.opened,[]); self.assertEqual(self.host.killed,[])

    def test_wrapper_source_keeps_single_bounded_cleanup_without_persistent_watcher(self):
        # Project-relative wrapper source only; no machine paths, installed package or upstream file dependency.
        # Upstream's single scheduled cleanup target is exercised with fakes in _run_serve_lifecycle.
        wrapper_src = WRAPPER_SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("guard.start_session_watcher(self)", wrapper_src)
        self.assertNotIn("guard.run_session_watcher", wrapper_src)
        self.assertNotIn("guard.arm_startup_handoff", wrapper_src)
        self.assertNotIn("OkSpChildSessionExactCleanup", wrapper_src)
        self.assertNotIn("agent.close_startup_apps = exact_cleanup", wrapper_src.split("def _install():")[1])
        self.assertIn("agent.close_startup_apps = exact_cleanup", wrapper_src.split("def _install_guard_on_agent")[1].split("def _install():")[0])

    def _run_serve_lifecycle(self, ending):
        fx=self._setup_modules(trusted=True)
        a=fx.MainAgent("project", lambda *a:None)
        self.assertEqual(a.close_apps,["TranslucentTB.exe","clash-verge.exe"])
        self.assertTrue(callable(a._ok_guard_cleanup_callable))
        self.assertIsNone(a._ok_guard_watcher_callable)
        # Upstream run() schedules this bounded target exactly once before serve().
        cleanup=threading.Thread(target=a.close_startup_apps,name="OkSpChildSessionExactCleanup",daemon=True)
        cleanup.start()
        serve=threading.Thread(target=a.serve,name="FakeServeEntry",daemon=True)
        serve.start()
        self.assertTrue(a.serve_started.wait(1.0))
        state=a._ok_guard_state
        self.assertFalse(hasattr(state, "watcher"))
        self.assertTrue(cleanup.is_alive())
        self.assertEqual([t.name for t in threading.enumerate() if "GuardWatcher" in t.name], [])
        deadline=time.monotonic()+1.0
        while time.monotonic()<deadline and 10 not in self.host.killed: time.sleep(0.005)
        self.assertEqual(self.host.killed,[10])
        if ending=="quit":
            reply,payload=a.handle("quit",{})
            self.assertEqual(reply,{"ok":True}); self.assertTrue(a.exit_event.is_set())
            a.serve_release.set()
        elif ending=="restart":
            # CREATE_NO_WINDOW 只在 Windows 的 subprocess 中存在；Popen 已由 fixture 替换。
            with patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True):
                reply,payload=a.handle("restart",{})
            self.assertEqual(reply,{"ok":True}); self.assertTrue(a.exit_event.is_set())
            self.assertEqual(len(fx.popen),1)
            cmd=fx.popen[0][0][0]
            self.assertIn("child_session_agent.py",cmd); self.assertIn("--elevated",cmd)
            a.serve_release.set()
        else:  # serve unexpectedly returning still cleans guard in finally
            a.serve_release.set()
        serve.join(2.0); cleanup.join(2.0)
        self.assertFalse(serve.is_alive()); self.assertFalse(cleanup.is_alive())
        self.assertTrue(state.stop_event.is_set())
        self.assertTrue(state.cleanup_done.is_set())
        self.assertEqual(self.host.killed,[10])
        self.assertNotIn(11,self.host.killed); self.assertNotIn(12,self.host.killed); self.assertNotIn(13,self.host.killed)
        # no persistent watcher and no second cleanup thread was launched by serve hook
        self.assertEqual([t.name for t in threading.enumerate() if "GuardWatcher" in t.name], [])
        self.assertEqual(len([t for t in threading.enumerate() if t.name=="OkSpChildSessionExactCleanup"]),0)
        # No persistent inspection can occur after the bounded cleanup/service had ended.
        self.host.add(60,"clash-verge.exe",60.0,16)
        enum_before=len(self.host.enum_threads); killed_before=list(self.host.killed)
        time.sleep(0.05)
        self.assertEqual(len(self.host.enum_threads),enum_before)
        self.assertEqual(self.host.killed,killed_before)

    def test_install_wires_real_trusted_agent_init_cleanup_for_quit(self):
        self._run_serve_lifecycle("quit")

    def test_install_wires_restart_to_stop_guard_and_launch_wrapper_again(self):
        self._run_serve_lifecycle("restart")

    def test_install_serve_return_finally_stops_guard_without_explicit_exit_event(self):
        self._run_serve_lifecycle("return")


if __name__=="__main__":
    unittest.main()
