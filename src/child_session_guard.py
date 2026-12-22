r"""Child-session guard for host-level resident apps that hold machine-global locks.

PowerToys installs "\PowerToys\Autorun for <user>" as an InteractiveToken
LogonTrigger task. Windows therefore starts PowerToys in every session that
signs in as this user, including ok-sp Windows child sessions. The child copy
takes the global general-settings mutex; a host-side PowerToys started while the
child copy is alive then waits on that mutex and eventually shows
"Timed out waiting for the general settings lock".

A child session must not run host-level resident apps or user startup apps that
ok-sp configured to close. Startup entries such as Weixin.exe -autorun and
OneDrive use explorer/delayed launch and can appear minutes AFTER the agent
startup cleanup window ends (observed session 8: Weixin at 22:54:25, OneDrive at
23:00:45 while cleanup had finished 22:53:49). The project agent wrapper wires
this module for its own live Agent instance; no persistent task is modified.
  1. it only acts for an agent provably inside its own trusted, non-console
     Windows child session. Failed trust means no enumeration and no fallback;
  2. it closes only the immutable startup snapshot of exact close_apps names.
     No family prefixes, descendants, wildcard or expanded list are used;
  3. protection and self-PID exemptions come first. Every target is matched by
     exact name and re-verified by PID, name, creation time and session both
     when snapshotting and immediately before kill; unknown entries are skipped;
  4. the wired wrapper replaces upstream's 180 s cleanup with one bounded
     first-round cleanup only. The persistent post-cleanup watcher and delayed
     takeover were revoked: after the 180 s startup window no further
     enumeration, action, or watcher thread is started. The separate sweep()
     helper below belongs to the optional early logon sentinel and is not
     called by the live agent path.

A protected-name list keeps explorer/shell/IME/driver/security/game/ok-sp
processes alive even if a config lists them or they appear below a guarded
root. Fully idempotent: with nothing to close a tick only enumerates processes,
and a second concurrent first-round cleanup is refused. No persistent watcher
is started; cleanup stops at the 180 s startup deadline.
"""
from __future__ import annotations

import math
import os
import threading
import time

# Executable-name prefixes (case-insensitive) of host-only resident apps that
# must not keep running in a child session. "powertoys" covers PowerToys.exe and
# every module; CmdPal/Command Palette helpers are covered by the rest.
GUARDED_NAME_PREFIXES = ("powertoys", "microsoft.cmdpal", "microsoft.commandpalette")

# Never terminate these even if a caller puts them in close_apps or they appear
# below a guarded root: Windows core, session shell, security/input stacks,
# drivers/GPU containers and the game/launcher/ok-sp itself. Case-insensitive
# exact names and prefixes. Protection is checked before every kill path.
PROTECTED_NAMES = frozenset(name.lower() for name in (
    # Windows core / session / shell
    "system", "system idle process", "registry", "memory compression", "secure system",
    "smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "lsaiso.exe",
    "winlogon.exe", "dwm.exe", "fontdrvhost.exe", "sihost.exe", "shellhost.exe",
    "explorer.exe", "ctfmon.exe", "taskhostw.exe", "runtimebroker.exe",
    "startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe", "searchui.exe",
    "textinputhost.exe", "applicationframehost.exe", "shellexperiencehost.exe",
    "lockapp.exe", "smartscreen.exe", "wmiprvse.exe", "audiodg.exe", "spoolsv.exe",
    # security software / HIPS
    "securityhealthsystray.exe", "securityhealthservice.exe", "securityhealthhost.exe",
    "msmpeng.exe", "nissrv.exe", "mpdefendercoreservice.exe", "windefend.exe",
    "mssense.exe", "sgrmbroker.exe", "hipsdaemon.exe", "hipstray.exe", "hips.exe",
    "wsctrl.exe", "usysdiag.exe", "360tray.exe", "360safe.exe", "zhudongfangyu.exe",
    # input methods
    "sogouimebroker.exe", "sgtool.exe", "sogoucloud.exe", "tabtip.exe", "chsf.exe",
    "qqpctray.exe", "qmpersonal.exe", "baidupinyin.exe",
    # drivers / GPU containers / session helpers
    "rtkauduservice64.exe", "rtkauduservice.exe", "nvdisplay.container.exe",
    "nvcontainer.exe", "nvsphelper64.exe", "conhost.exe", "dllhost.exe",
    # game / launcher / ok-sp itself
    "silverpalaceclient-win64-shipping.exe", "silverpalacelaunchercn.exe",
    "silverpalaceclient.exe", "silverpalacemonitorcn.exe", "epicwebhelper.exe",
    "ok-sp.exe",
))
PROTECTED_PREFIXES = ("silverpalace", "ok-sp")

# Keep in step with ok.child_session.agent_server.STARTUP_CLEANUP_SECONDS.
STARTUP_CLEANUP_SECONDS = 180
STARTUP_CLEANUP_INTERVAL = 2.0
# Persistent post-cleanup watcher was revoked: no WATCH_INTERVAL / watcher.
_CLEANUP_LOCK = threading.RLock()
_CREATE_TIME_TOLERANCE = 1e-4


def is_protected_name(name):
    """True for processes the guard must never terminate."""
    lowered = str(name or "").strip().lower()
    if not lowered:
        return False
    return lowered in PROTECTED_NAMES or any(lowered.startswith(prefix) for prefix in PROTECTED_PREFIXES)


def is_guarded_name(name):
    """True for PowerToys/CmdPal family executable names (protection is separate)."""
    lowered = str(name or "").strip().lower()
    if not lowered or is_protected_name(lowered):
        return False
    return any(lowered.startswith(prefix) for prefix in GUARDED_NAME_PREFIXES)


def _valid_create_time(value):
    if value is None or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except Exception:
        return False


def _same_create_time(left, right):
    if not _valid_create_time(left) or not _valid_create_time(right):
        return False
    return abs(float(left) - float(right)) <= _CREATE_TIME_TOLERANCE


def _event_is_set(event):
    if event is None:
        return False
    try:
        return bool(event.is_set())
    except Exception:
        return False


def _log_safe(agent, message):
    try:
        logger = getattr(agent, "log", None)
        if logger is not None:
            logger(message)
    except Exception:
        pass


def _default_session_of(pid):
    from ok.child_session import win_api
    return win_api.process_session_id(int(pid))


def _default_in_child_session():
    from ok.child_session import win_api
    return win_api.in_child_session()


def _default_current_session_id():
    from ok.child_session import win_api
    return win_api.current_session_id()


def _default_console_session_id():
    import ctypes
    return int(ctypes.windll.kernel32.WTSGetActiveConsoleSessionId())


def trusted_child_session(agent, *, in_child_session=None, current_session=None, session_of=None,
                          console_session=None, current_pid=None):
    """Return the agent's session id only when it is proven to be a child session.

    Requires: agent.session is an integer >= 2 (session 0/1 are never child
    sessions); win_api.in_child_session() says True for this process; the
    process' current session equals agent.session; it is not the active console
    session; and this process' PID really lives in that session. Any missing,
    mismatching or unreadable value returns None, which callers treat as
    "do not touch anything".
    """
    try:
        session = getattr(agent, "session", None)
        if isinstance(session, bool) or not isinstance(session, int) or session < 2:
            return None
        in_child_session = in_child_session or _default_in_child_session
        current_session = current_session or _default_current_session_id
        session_of = session_of or _default_session_of
        console_session = console_session or _default_console_session_id
        verdict = in_child_session()
        if isinstance(verdict, tuple):
            is_child = verdict[0] if verdict else False
        else:
            is_child = verdict
        if is_child is not True:
            return None
        if current_session() != session:
            return None
        console = console_session()
        if console is None or int(console) == session:
            return None
        self_pid = os.getpid() if current_pid is None else int(current_pid)
        if session_of(self_pid) != session:
            return None
        return session
    except Exception:
        return None


def _snapshot(process_iter):
    """Return raw process_iter snapshot objects, or [] when enumeration failed."""
    try:
        return list(process_iter(["pid", "name", "create_time"]))
    except Exception:
        return []


def _snapshot_fields(proc):
    """Extract (pid, name, create_time) from one snapshot object; None if unknown."""
    try:
        info = proc.info
        pid = int(info["pid"])
        name = info.get("name")
        created = info.get("create_time")
    except Exception:
        return None
    if pid <= 4 or not isinstance(name, str) or not name.strip():
        return None
    return pid, name.strip(), created


def _identity_from_snapshot(process_cls, pid, snap_name, snap_created, trusted_session, session_of):
    """Re-open pid and prove it is still the same process; return (pid, name, ct) or None."""
    if not _valid_create_time(snap_created):
        return None
    try:
        proc = process_cls(pid)
        fresh_name = proc.name()
        fresh_created = proc.create_time()
    except Exception:
        return None
    if not isinstance(fresh_name, str) or not fresh_name.strip():
        return None
    if is_protected_name(fresh_name) or is_protected_name(snap_name):
        return None
    if fresh_name.strip().lower() != snap_name.strip().lower():
        return None
    if not _same_create_time(snap_created, fresh_created):
        return None
    try:
        if session_of(pid) != trusted_session:
            return None
    except Exception:
        return None
    return pid, fresh_name.strip(), float(fresh_created)


def _guarded_records(session_id, *, process_iter=None, process_cls=None, session_of=None, current_pid=None):
    """Return identity records [(pid, name, create_time), ...] for the guarded family.

    Roots are PowerToys*/Microsoft.CmdPal*/Microsoft.CommandPalette* executables
    whose snapshot identity, fresh identity and session all verify inside
    session_id. Descendants are included only while they still live in the same
    session, are not protected and have a readable identity. Parents appear
    before their descendants; callers terminate in reverse order.
    """
    import psutil
    process_iter = process_iter or psutil.process_iter
    process_cls = process_cls or psutil.Process
    session_of = session_of or _default_session_of
    if session_id is None:
        return []
    self_pid = os.getpid() if current_pid is None else int(current_pid)
    roots = []
    for raw in _snapshot(process_iter):
        fields = _snapshot_fields(raw)
        if fields is None:
            continue
        pid, name, created = fields
        if pid == self_pid:
            continue
        # Protection first: a protected name is never a root, even if it has a
        # PowerToys-like prefix or a config lists it.
        if is_protected_name(name) or not is_guarded_name(name):
            continue
        try:
            if session_of(pid) != session_id:
                continue
        except Exception:
            continue
        record = _identity_from_snapshot(process_cls, pid, name, created, session_id, session_of)
        if record is not None:
            roots.append(record)
    targets = {}
    for pid, name, created in roots:
        targets.setdefault(pid, (pid, name, created))
    for pid, _name, _created in roots:
        try:
            children = process_cls(pid).children(recursive=True)
        except Exception:
            children = []
        for child in children:
            try:
                cpid = int(child.pid)
                cname = child.name()
                ccreated = child.create_time()
            except Exception:
                continue
            if cpid <= 4 or cpid == self_pid or cpid in targets:
                continue
            if not isinstance(cname, str) or not cname.strip():
                continue
            if is_protected_name(cname) or not _valid_create_time(ccreated):
                continue
            try:
                if session_of(cpid) != session_id:
                    continue
            except Exception:
                continue
            targets[cpid] = (cpid, cname.strip(), float(ccreated))
    return list(targets.values())


def _reverify_and_kill(record, trusted_session, process_cls, session_of, verify=None):
    """Re-open pid, prove name+creation time+session still match, then kill it.

    Returns the process name when killed, or None when it vanished, changed
    identity (PID reuse), became protected, or anything could not be read.
    """
    pid, name, recorded_created = record
    if pid <= 4 or is_protected_name(name):
        return None
    try:
        proc = process_cls(pid)
        fresh_name = proc.name()
        if not isinstance(fresh_name, str) or not fresh_name.strip():
            return None
        if is_protected_name(fresh_name):
            return None
        if fresh_name.strip().lower() != str(name).strip().lower():
            return None
        fresh_created = proc.create_time()
        if not _same_create_time(recorded_created, fresh_created):
            return None
        if session_of(pid) != trusted_session:
            return None
        if verify is not None and not verify():
            return None
        proc.kill()
        return fresh_name.strip()
    except Exception as exc:
        if type(exc).__name__ == "NoSuchProcess":
            return None
        return None


def guarded_targets(session_id, *, process_iter=None, process_cls=None, session_of=None, current_pid=None):
    """Return [(pid, name), ...] for verified guarded processes/descendants in session_id."""
    return [(pid, name) for pid, name, _created in _guarded_records(
        session_id, process_iter=process_iter, process_cls=process_cls, session_of=session_of, current_pid=current_pid)]


def sweep(session_id, log=None, *, process_iter=None, process_cls=None, session_of=None,
          current_pid=None, wait_seconds=0.0, in_child_session=None, current_session=None,
          console_session=None):
    """Terminate guarded family processes in the caller's own trusted child session only.

    Used by the logon sentinel and startup_sweep. Returns [(pid, name), ...] killed.
    """
    import psutil
    process_cls = process_cls or psutil.Process
    session_of = session_of or _default_session_of
    self_pid = os.getpid() if current_pid is None else int(current_pid)
    if session_id is None:
        return []
    agent_view = type("_GuardAgentView", (), {"session": session_id})()
    trusted = trusted_child_session(agent_view, in_child_session=in_child_session,
                                    current_session=current_session, session_of=session_of,
                                    console_session=console_session, current_pid=self_pid)
    if trusted is None:
        return []
    killed = []
    with _CLEANUP_LOCK:
        records = _guarded_records(trusted, process_iter=process_iter, process_cls=process_cls,
                                   session_of=session_of, current_pid=self_pid)
        for record in reversed(records):
            pid, name, _created = record
            if pid == self_pid:
                continue
            closed_name = _reverify_and_kill(record, trusted, process_cls, session_of)
            if closed_name is None:
                continue
            killed.append((pid, closed_name))
            if log is not None:
                try:
                    log("closed guarded child-session app %s pid=%s" % (closed_name, pid))
                except Exception:
                    pass
        if killed and wait_seconds:
            for pid, _name in killed:
                try:
                    process_cls(pid).wait(timeout=wait_seconds)
                except Exception:
                    pass
    return killed


def startup_sweep(log=None):
    """Sweep only when the calling process is really inside a Windows child session."""
    try:
        from ok.child_session import win_api
        is_child, _reason = win_api.in_child_session()
        if not is_child:
            return []
        return sweep(win_api.current_session_id(), log)
    except Exception as exc:
        if log is not None:
            try:
                log("guarded startup sweep failed: %r" % (exc,))
            except Exception:
                pass
        return []


def _clean_close_names(close_names):
    names = set()
    for raw in close_names or []:
        name = str(raw).strip().lower()
        if not name or is_protected_name(name):
            continue
        names.add(name)
    return names


def _close_configured(agent, close_names, *, process_iter=None, session_of=None, process_cls=None,
                      in_child_session=None, current_session=None, console_session=None):
    """Close configured startup apps and the guarded family in agent's own child session only.

    Returns [(pid, name), ...] actually signalled. Trust is established first;
    protected names, the agent itself and every other session are never
    targeted. Every PID is re-verified (name + creation time + session) right
    before kill; unknown/unreadable processes are skipped. The family tree is
    computed before killing any root so differently-named helpers are covered.
    """
    import psutil
    process_iter = process_iter or psutil.process_iter
    process_cls = process_cls or psutil.Process
    session_of = session_of or _default_session_of
    self_pid = os.getpid()
    if getattr(agent, "session", None) is None:
        return []
    names = _clean_close_names(close_names)
    trusted = trusted_child_session(agent, in_child_session=in_child_session, current_session=current_session,
                                    session_of=session_of, console_session=console_session, current_pid=self_pid)
    if trusted is None:
        return []
    with _CLEANUP_LOCK:
        # Snapshot the guarded family first, while PowerToys roots are still alive.
        family = _guarded_records(trusted, process_iter=process_iter, process_cls=process_cls,
                                  session_of=session_of, current_pid=self_pid)
        exact = []
        for raw in _snapshot(process_iter):
            fields = _snapshot_fields(raw)
            if fields is None:
                continue
            pid, name, created = fields
            if pid == self_pid:
                continue
            lowered = name.lower()
            # Protection first: even an explicitly configured shell/IME/security/
            # driver/game/ok-sp name is refused before any identity work.
            if is_protected_name(name):
                continue
            if lowered not in names:
                continue
            try:
                if session_of(pid) != trusted:
                    continue
            except Exception:
                continue
            record = _identity_from_snapshot(process_cls, pid, name, created, trusted, session_of)
            if record is not None:
                exact.append(record)
        closed = []
        seen = set()
        # Exact configured apps (Weixin, WeChatAppEx, OneDrive, PowerToys.exe, ...)
        # first; then guarded family descendants in reverse so children go before
        # their roots. Exact entries that are already family members are not
        # signalled twice.
        ordered = exact + list(reversed(family))
        exact_pids = {record[0] for record in exact}
        for record in ordered:
            pid, name, _created = record
            if pid in seen or pid == self_pid:
                continue
            if is_protected_name(name):
                continue
            closed_name = _reverify_and_kill(record, trusted, process_cls, session_of)
            if closed_name is None:
                continue
            seen.add(pid)
            closed.append((pid, closed_name))
            # Configured exact-name apps keep the upstream "closed startup app"
            # wording; guarded-family members and their differently-named
            # descendants are logged as guarded child-session apps.
            guarded = pid not in exact_pids
            _log_safe(agent, ("closed guarded child-session app %s pid=%s" if guarded else "closed startup app %s pid=%s") % (closed_name, pid))
        return closed


def _runtime_psutil():
    """Late import for offline tests; production uses the installed psutil."""
    import psutil
    return psutil


def _close_exact_snapshot(agent, close_names, *, process_iter=None, session_of=None, process_cls=None,
                          in_child_session=None, current_session=None, console_session=None,
                          current_pid=None, cancel=None, deadline=None, monotonic=None):
    """Close only exact names from the immutable snapshot in the agent's own child session.

    Returns (closed, trusted). trusted is False when identity or trust cannot be
    proved; callers must stop that bounded cleanup cycle, with no legacy fallback.
    No descendants or prefix families are discovered. Protection and self-PID
    are excluded before opening a process; each target is re-opened and checked
    again for exact name, creation time and session immediately before kill.
    With a deadline, the same absolute monotonic cutoff is checked after slow
    enumeration, before each candidate open, and again immediately before kill.
    Expiry stops further cleanup without marking trust lost.
    """
    proc_api = _runtime_psutil() if (process_iter is None or process_cls is None) else None
    process_iter = process_iter or proc_api.process_iter
    process_cls = process_cls or proc_api.Process
    session_of = session_of or _default_session_of
    self_pid = os.getpid() if current_pid is None else int(current_pid)
    names = _clean_close_names(close_names)
    current_session = current_session or _default_current_session_id
    console_session = console_session or _default_console_session_id
    in_child_session = in_child_session or _default_in_child_session
    clock = monotonic or time.monotonic

    def out_of_time():
        return deadline is not None and clock() >= deadline

    def stopped():
        return out_of_time() or (cancel is not None and cancel())

    def still_trusted():
        return trusted_child_session(agent, in_child_session=in_child_session, current_session=current_session,
                                     session_of=session_of, console_session=console_session, current_pid=self_pid)
    trusted = still_trusted()
    if trusted is None or stopped():
        return [], trusted is not None
    # An empty configured snapshot is valid; it must neither enumerate nor fall back.
    if not names:
        return [], True

    exact = []
    with _CLEANUP_LOCK:
        try:
            snapshot = list(process_iter(["pid", "name", "create_time"]))
        except Exception:
            snapshot = []
        if stopped():
            return [], True
        for raw in snapshot:
            if stopped():
                return [], True
            fields = _snapshot_fields(raw)
            if fields is None:
                continue
            pid, name, created = fields
            if pid == self_pid or is_protected_name(name) or name.strip().lower() not in names:
                continue
            if still_trusted() != trusted:
                return [], False
            if stopped():
                return [], True
            try:
                if session_of(pid) != trusted:
                    continue
            except Exception:
                continue
            if stopped():
                return [], True
            record = _identity_from_snapshot(process_cls, pid, name, created, trusted, session_of)
            if stopped():
                return [], True
            if record is not None and record[1].strip().lower() in names and record[0] != self_pid:
                exact.append((pid, record[1].strip(), record[2]))
        closed = []
        seen = set()
        for record in exact:
            if stopped():
                return closed, True
            pid, name, _created = record
            if pid in seen or pid == self_pid or is_protected_name(name) or name.strip().lower() not in names:
                continue
            if still_trusted() != trusted:
                return closed, False
            if stopped():
                return closed, True
            trust_lost = False
            def can_kill():
                nonlocal trust_lost
                if stopped():
                    return False
                trust_lost = still_trusted() != trusted
                return not trust_lost and not stopped()
            closed_name = _reverify_and_kill(record, trusted, process_cls, session_of, verify=can_kill)
            if trust_lost:
                return closed, False
            if closed_name is None or closed_name.strip().lower() not in names:
                continue
            seen.add(pid)
            closed.append((pid, closed_name))
            _log_safe(agent, "closed startup app %s pid=%s" % (closed_name, pid))
        return closed, True


def _count_closed(result):
    if result is None:
        return 0
    if isinstance(result, (list, tuple, set)):
        return len(result)
    try:
        return int(result)
    except Exception:
        return 0


class _GuardState:
    """Per-agent state for the one bounded startup cleanup window only."""

    __slots__ = ("lock", "stop_event", "cleanup_running", "cleanup_claimed", "cleanup_done",
                 "cleanup_thread", "armed_for_cleanup", "close_names")

    def __init__(self):
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.cleanup_running = False
        self.cleanup_claimed = False
        self.cleanup_done = threading.Event()
        self.cleanup_done.set()
        self.cleanup_thread = None
        self.armed_for_cleanup = False
        self.close_names = None


def _state_of(agent):
    state = getattr(agent, "_ok_guard_state", None)
    if isinstance(state, _GuardState):
        return state
    state = _GuardState()
    try:
        setattr(agent, "_ok_guard_state", state)
    except Exception:
        pass
    return state


def _startup_close_names(agent, state=None):
    """Return the immutable exact-name snapshot; capture it once per Agent."""
    state = state or _state_of(agent)
    with state.lock:
        if state.close_names is None:
            state.close_names = frozenset(_clean_close_names(getattr(agent, "close_apps", None) or []))
        return state.close_names


def arm_startup_cleanup(agent):
    """Arm one wrapped trusted Agent and snapshot its already-loaded close_apps.

    Only the single bounded startup cleanup uses this snapshot and its Events.
    No persistent watcher or delayed takeover is armed. A new Agent gets new
    state; later list mutations do not change the snapshot.
    """
    state = _state_of(agent)
    with state.lock:
        state.close_names = frozenset(_clean_close_names(getattr(agent, "close_apps", None) or []))
        state.cleanup_done.clear()
        state.cleanup_claimed = False
        state.cleanup_running = False
        state.cleanup_thread = None
        state.armed_for_cleanup = True
        state.stop_event.clear()
    return state


def _wait_tick(exit_event, stop_event, timeout, sleep=None):
    """Wait up to timeout (already capped to remaining budget), waking on exit/stop."""
    timeout = max(0.0, float(timeout))
    if timeout <= 0.0 or _event_is_set(stop_event):
        return
    if exit_event is not None and hasattr(exit_event, "wait"):
        if isinstance(exit_event, threading.Event) and isinstance(stop_event, threading.Event):
            deadline = time.monotonic() + max(0.0, float(timeout))
            while True:
                if exit_event.is_set() or stop_event.is_set():
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                stop_event.wait(min(remaining, 0.1))
        else:
            exit_event.wait(timeout)
        return


def stop_startup_cleanup(agent, timeout=5.0):
    """Stop and join only the bounded startup cleanup thread; no watcher exists."""
    state = getattr(agent, "_ok_guard_state", None)
    if not isinstance(state, _GuardState):
        return True
    state.stop_event.set()
    with state.lock:
        cleanup = state.cleanup_thread
    if cleanup is None:
        return True
    if cleanup is threading.current_thread():
        return False
    remaining = max(0.0, float(timeout))
    try:
        cleanup.join(remaining)
    except Exception:
        return False
    return not cleanup.is_alive()




def run_startup_cleanup(agent, *, sleep=None, monotonic=None, process_iter=None, process_cls=None,
                        session_of=None, interval=None, duration=None,
                        in_child_session=None, current_session=None, console_session=None):
    """One bounded startup-window exact-manifest cleanup only; no persistent watcher.

    Wired on the trusted agent instance, replacing upstream's 180 s cleanup.
    Uses only this agent's immutable exact-name snapshot. No descendants or
    prefix families are enumerated. Trust loss or cancellation stops promptly
    without touching any process. The budget is one absolute monotonic deadline
    (default 180 s, tick interval 2 s): the same deadline is passed to snapshot,
    open and kill checks, and each wait is capped at the remaining budget. On
    expiry no further enumeration, termination or wait occurs; no persistent
    watcher or delayed takeover exists. On every return cleanup_done is signalled.
    """
    monotonic = monotonic or time.monotonic
    interval = STARTUP_CLEANUP_INTERVAL if interval is None else interval
    duration = STARTUP_CLEANUP_SECONDS if duration is None else duration
    state = _state_of(agent)
    exit_event = getattr(agent, "exit_event", None)
    close_names = _startup_close_names(agent, state)
    with state.lock:
        if state.cleanup_claimed:
            return 0
        state.cleanup_claimed = True
        state.cleanup_running = True
        state.cleanup_thread = threading.current_thread()
        state.cleanup_done.clear()
    closed = 0
    trusted = None
    try:
        deadline = monotonic() + duration
        while monotonic() < deadline:
            if _event_is_set(exit_event) or _event_is_set(state.stop_event):
                break
            def cancelled():
                return _event_is_set(exit_event) or _event_is_set(state.stop_event)
            try:
                result, trusted_ok = _close_exact_snapshot(
                    agent, close_names, process_iter=process_iter, process_cls=process_cls,
                    session_of=session_of, in_child_session=in_child_session,
                    current_session=current_session, console_session=console_session,
                    cancel=cancelled, deadline=deadline, monotonic=monotonic)
                closed += _count_closed(result)
                if not trusted_ok:
                    _log_safe(agent, "exact startup cleanup stopped: child-session trust lost or unavailable")
                    break
                trusted = True
            except Exception as exc:
                _log_safe(agent, "startup cleanup tick failed: %s" % (exc,))
                trusted = None
                break
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            _wait_tick(exit_event, state.stop_event, min(interval, remaining), sleep=sleep)
    finally:
        with state.lock:
            state.cleanup_running = False
            if state.cleanup_thread is threading.current_thread():
                state.cleanup_thread = None
            state.cleanup_done.set()
        if trusted is not None:
            _log_safe(agent, "startup app cleanup finished, closed %d" % closed)
    return closed
