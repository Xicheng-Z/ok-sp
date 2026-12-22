"""Host-side adapter that lets ok-sp tasks drive the game in a Windows child session.

Every frame and input is forwarded to the project agent inside the child session.
This module never sends input from the host desktop. Before every action it asks
the agent for fresh window, foreground, pointer and manual-key state; unknown or
conflicting state raises RuntimeError before input is dispatched. The agent also
re-checks foreground/occlusion/manual keys under the same host call and refuses
with a not-sent error rather than reactivating a window. Explicit manual-Start
auto-entry may request a bounded, verified same-window foreground restore; it
never closes other windows, never simulates keyboard/mouse input and still
requires a fresh window_info/ok_probe and fresh frame before any click.
"""
from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
import json
import math
import os
import re
import threading
import time
from types import SimpleNamespace

from src.config import GAME_CLASS, GAME_EXE
from src.daily_flow.camera_turn import hotel_turn_delta
from src.daily_flow.journal import LEGACY_ESTATE_PENDING_PATH as LOCK
from src.estate_run import BONUS, ESC, INCOME, TARGETS, button
from src.resolution import client_point, normalize_frame, supported_size

REWARD_AREAS = {
    "training_tab": (547, 200, 775, 276),
    "settings_menu": (1519, 281, 1600, 359),
    "settings_settings": (1194, 31, 1256, 96),
    "settings_classic": (1544, 510, 1715, 587),
    "settings_fold": (1544, 510, 1715, 587),
    "settings_pick_simple": (1550, 680, 1715, 737),
    "settings_simple": (1793, 15, 1896, 111),
    "roam_entry": (501, 445, 619, 515), "roam_tab": (279, 201, 484, 277),
    "roam_claim": (1470, 342, 1601, 781), "footprint_claim": (291, 308, 365, 722),
    "pass_entry": (1395, 392, 1535, 516),
    "pass_tasks_tab": (850, 27, 931, 103), "pass_track_tab": (760, 25, 836, 102),
    "pass_track_claim": (1314, 950, 1498, 1025), "pass_tasks_claim": (1314, 950, 1498, 1025),
}

F10_VK = 0x79
_KEY_VK = {"space": 32, "w": 87, "a": 65, "d": 68, "s": 83, "q": 81, "e": 69, "f": 70,
           "shift": 16, "lshift": 160, "rshift": 161, "ctrl": 17, "alt": 18, "esc": 27}
_BUTTON_VK = {"left": 1, "right": 2, "middle": 4, "mouse4": 5, "mouse5": 6, "xbutton1": 5, "xbutton2": 6}
_MOUSE_NAMES = ("left", "right", "middle", "mouse4", "mouse5", "xbutton1", "xbutton2")


def _norm_key(key):
    if not isinstance(key, str):
        raise RuntimeError("不支持的按键")
    value = key.strip().lower()
    if value not in _KEY_VK and value not in _MOUSE_NAMES:
        raise RuntimeError(f"不支持的按键: {key}")
    return value


def _vk(key):
    key = _norm_key(key)
    return _KEY_VK.get(key, _BUTTON_VK.get(key, 0))


def _f10_pressed():
    """Host-side emergency stop, also covering RDP view-only input."""
    try:
        import win32api
        return bool(int(win32api.GetAsyncKeyState(F10_VK)) & 0x8000)
    except Exception:
        # If host key state cannot be read, never fake a stop key that is not there.
        return False


def _key_vks(key):
    if key == "shift":
        return {16, 160}
    if key == "ctrl":
        return {17, 162}
    if key == "alt":
        return {18, 164}
    return {_KEY_VK[key]}


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    pid: int
    agent_pid: int
    session: int
    exe: str
    title: str
    cls: str
    elevated: bool


class ChildInputBase:
    """Shared guarded primitives; mixin is used by plain and estate drivers."""
    is_child_session = True

    def __init__(self, adapter, *, estate=False):
        if not _ok_active_child_adapter(adapter):
            raise RuntimeError('当前未启用子会话截图或输入尚未就绪，未发送子会话输入。')
        from ok import og
        self._manager = getattr(og, "device_manager", None)
        self._switch_seq = getattr(self._manager, "_ok_switch_seq", 0)
        self.adapter = adapter
        self.capture = adapter.capture
        self.hwnd_window = adapter.capture.hwnd_window
        if LOCK.exists():
            raise RuntimeError("上次领取结果未核实，已阻止重复操作。请先人工核账，见 README。")
        self._estate = estate
        self._lock = threading.RLock()
        self._held_keys = set()
        self._held_buttons = set()
        self._closed = False
        self._training_scrolled = False
        self.point = None
        self.pending = None
        probe = self._probe()
        self._validate_basic(probe)
        size = (int(probe["width"]), int(probe["height"]))
        if not supported_size(size):
            raise RuntimeError(f"暂不支持子会话客户区 {size}，需要受支持的 16:9 无黑边尺寸。")
        self.size = size
        self.identity = WindowIdentity(int(probe["hwnd"]), int(probe["game_pid"]),
                                      int(probe["agent_pid"]), int(probe["session"]),
                                      str(probe["game_exe"]), str(probe["title"]).strip(),
                                      str(probe["game_class"]), bool(probe["elevated"]))
        if (self.identity.exe.casefold() != GAME_EXE.casefold() or self.identity.cls != GAME_CLASS
                or self.identity.title != "SilverPalace" or self.identity.pid <= 0):
            raise RuntimeError("子会话窗口身份与白银之城不匹配，未发送输入。")
        self._validate_probe(probe)
        self.target = self.hwnd_window.hwnd
        self.hwnd_window.visible_monitors.append(self)
        try:
            # A fresh task checks foreground without activating or moving the cursor.
            self.check()
        except BaseException:
            if self in self.hwnd_window.visible_monitors:
                self.hwnd_window.visible_monitors.remove(self)
            self.release_all(suppress=True)
            raise

    # ---- agent access ----
    def _call(self, cmd, **kwargs):
        try:
            # Serialize final validation and dispatch with switch enqueue.
            with getattr(self._manager, "_ok_switch_lock", self._lock):
                # Cleanup must still reach the original client after a mode change.
                if cmd not in ("key_up", "mouse_up"):
                    from ok import og
                    if (self._closed or self.capture is not self.adapter.capture
                            or self._manager is not getattr(og, "device_manager", None)
                            or self._switch_seq != getattr(self._manager, "_ok_switch_seq", 0)
                            or not _ok_active_child_adapter(self.adapter)):
                        raise RuntimeError("子会话输入驱动已失效，未发送输入。")
                reply = self.adapter.client.call(cmd, **kwargs)
        except Exception as exc:
            raise RuntimeError(f"子会话命令 {cmd} 失败: {exc}") from exc
        if not isinstance(reply, dict) or reply.get("error"):
            raise RuntimeError(f"子会话命令 {cmd} 被拒绝: {reply}")
        return reply

    def _probe(self, x=None, y=None):
        kwargs = {}
        if x is None and y is None and self.point is not None:
            # clickable()/check() re-probe after move() while self.point holds the
            # destination. The agent only returns point_clear/cursor_at_point when
            # given a target, so without this the destination is never checked.
            x, y = self.point
        if x is not None and y is not None:
            kwargs = {"x": int(x), "y": int(y)}
        return self._call("ok_probe", **kwargs)

    def _validate_basic(self, probe):
        if not isinstance(probe, dict):
            raise RuntimeError("子会话状态未知，停止输入。")
        if probe.get("error") or probe.get("match_count") != 1 or not probe.get("exists"):
            raise RuntimeError("子会话游戏窗口不存在、隐藏、最小化或匹配不唯一，停止输入。")
        hwnd = int(probe.get("hwnd") or 0)
        if (not hwnd or probe.get("target_matches_spec") is not True
                or hwnd not in (probe.get("match_hwnds") or [])):
            raise RuntimeError("子会话游戏窗口身份不明，停止输入。")
        if not probe.get("visible") or probe.get("iconic"):
            raise RuntimeError("子会话游戏窗口不可见，停止输入。")
        if int(probe.get("session") or -1) <= 0 or int(probe.get("agent_pid") or 0) <= 0:
            raise RuntimeError("子会话状态不明，停止输入。")
        if not probe.get("elevated"):
            raise RuntimeError("子会话 agent 未以管理员权限运行，无法可靠操作游戏。")

    def _validate_probe(self, probe):
        self._validate_basic(probe)
        if int(probe.get("session") or -1) != self.identity.session or int(probe.get("agent_pid") or 0) != self.identity.agent_pid:
            raise RuntimeError("子会话或 agent 已切换，请重启任务。")
        if (int(probe.get("hwnd") or 0) != self.identity.hwnd
                or int(probe.get("game_pid") or 0) != self.identity.pid
                or str(probe.get("game_exe") or "").casefold() != self.identity.exe.casefold()
                or str(probe.get("game_class") or "") != self.identity.cls
                or str(probe.get("title") or "").strip() != self.identity.title
                or (int(probe.get("width") or 0), int(probe.get("height") or 0)) != self.size):
            raise RuntimeError("子会话窗口身份或客户区已变化，停止输入。")

    def _forbid_manual(self, probe, allowed_vk=()):
        if F10_VK in (probe.get("down") or []):
            raise RuntimeError("按下 F10，停止本次子会话操作")
        allowed = set(allowed_vk)
        for vk in probe.get("down") or []:
            if vk not in allowed:
                raise RuntimeError("检测到手动按键或鼠标操作，停止子会话输入")

    def _require_front(self, probe, *, check_blocked=True, held=None):
        self._validate_probe(probe)
        if probe.get("safety_stop"):
            raise RuntimeError("子会话 agent 已触发安全停止（F10、失焦或人工输入），请重新启动任务")
        if _f10_pressed():
            raise RuntimeError("按下 F10，停止本次子会话操作")
        if not probe.get("foreground"):
            raise RuntimeError("子会话游戏窗口不在前台，已停止输入。")
        allowed = set()
        for key in (self._held_keys if held is None else held):
            allowed |= _key_vks(key)
        for button in self._held_buttons:
            allowed.add(_BUTTON_VK[button])
        # F10 is always an independent stop.
        if F10_VK in (probe.get("down") or []):
            raise RuntimeError("按下 F10，停止本次子会话操作")
        if check_blocked:
            self._forbid_manual(probe, allowed)

    def _needs_pointer(self):
        # Before an absolute move the pointer may legitimately be outside the game.
        return self.point is not None or bool(self._held_buttons)

    def _require_pointer(self, probe):
        if not probe.get("cursor_inside") or not probe.get("cursor_on_game"):
            raise RuntimeError("子会话鼠标不在游戏客户区或位置被遮挡，停止输入。")
        if self.point is not None and not probe.get("cursor_at_point"):
            raise RuntimeError("子会话光标偏移或目标被遮挡，停止点击。")
        if self._held_buttons and self.point is not None and not probe.get("point_clear"):
            raise RuntimeError("子会话拖拽目标被遮挡，停止输入。")

    def check(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("子会话输入驱动已关闭。")
            probe = self._probe()
            self._require_front(probe)
            if self._needs_pointer():
                self._require_pointer(probe)
            return True

    def clickable(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("子会话输入驱动已关闭。")
            probe = self._probe()
            self._require_front(probe)
            if self._needs_pointer():
                self._require_pointer(probe)
            return True

    def release_all(self, suppress=False):
        errors = []
        with self._lock:
            for key in sorted(self._held_keys):
                try:
                    self.adapter.client.call("key_up", key=key)
                except Exception as exc:
                    errors.append(exc)
                else:
                    self._held_keys.discard(key)
            for button in sorted(self._held_buttons):
                try:
                    self.adapter.client.call("mouse_up", key=button)
                except Exception as exc:
                    errors.append(exc)
                else:
                    self._held_buttons.discard(button)
        if not self._held_buttons:
            self.point = None
        if errors and not suppress:
            raise RuntimeError(f"子会话按键释放失败: {errors[0]}")
        return not errors

    def on_destroy(self):
        self._closed = True
        try:
            self.release_all(suppress=True)
        finally:
            self.point = None

    def _send_key_hold(self, key, done):
        key = _norm_key(key)
        if key in _BUTTON_VK:
            raise RuntimeError("鼠标按钮必须通过 mouse_down/mouse_up 发送")
        if key in self._held_keys:
            raise RuntimeError(f"按键 {key} 已按住，拒绝重复按下")
        with self._lock:
            self.check()
            self._held_keys.add(key)
            primary = None
            try:
                self._call("key_down", key=key)
                done()
            except BaseException as exc:
                primary = exc
                raise
            finally:
                try:
                    self._release_key_locked(key)
                except BaseException:
                    if primary is None:
                        raise

    def _release_key_locked(self, key):
        with self._lock:
            self._call("key_up", key=key)
            self._held_keys.discard(key)

    def send_key_down(self, key):
        key = _norm_key(key)
        if key in _BUTTON_VK:
            raise RuntimeError("鼠标按钮必须通过 mouse_down/mouse_up 发送")
        with self._lock:
            self.check()
            if key in self._held_keys:
                raise RuntimeError(f"按键 {key} 已按住，拒绝重复按下")
            self._held_keys.add(key)
            try:
                self._call("key_down", key=key)
            except BaseException:
                try:
                    self._release_key_locked(key)
                except Exception:
                    pass
                raise

    def send_key_up(self, key):
        key = _norm_key(key)
        if key in self._held_keys:
            self._release_key_locked(key)

    def back(self):
        self._press_key("esc", .06)

    def _press_key(self, key, down_time=.06):
        def hold():
            time.sleep(max(0, float(down_time)))
        self._send_key_hold(key, hold)

    def send_key(self, key, down_time=.06):
        self._press_key(key, down_time)

    def _button(self, key):
        if key not in _MOUSE_NAMES:
            raise RuntimeError(f"不支持的鼠标按钮: {key}")
        return {"xbutton1": "mouse4", "xbutton2": "mouse5"}.get(key, key)

    def _press_button(self, key, done, *, x=-1, y=-1):
        key = self._button(key)
        if key in self._held_buttons:
            raise RuntimeError(f"鼠标按钮 {key} 已按住，拒绝重复按下")
        with self._lock:
            self.check()
            if key in self._held_buttons:
                raise RuntimeError(f"鼠标按钮 {key} 已按住，拒绝重复按下")
            self._held_buttons.add(key)
            primary = None
            try:
                self._call("mouse_down", key=key, x=int(x), y=int(y))
                done()
            except BaseException as exc:
                primary = exc
                raise
            finally:
                try:
                    self._call("mouse_up", key=key)
                    self._held_buttons.discard(key)
                except BaseException:
                    if primary is None:
                        raise

    def _click_at(self, x, y, name=None, down_time=.06, key="left"):
        key = self._button(key)
        with self._lock:
            if not self._held_buttons:
                self.point = None
            try:
                self.check()
                self._call("move", x=int(x), y=int(y))
                self.point = (int(x), int(y))
                time.sleep(.09)
                probe = self._probe(x, y)
                self._require_front(probe)
                if not probe.get("cursor_at_point") or not probe.get("point_clear") or not probe.get("cursor_on_game"):
                    raise RuntimeError("子会话点击目标未确认或已被遮挡，停止点击。")
                self._call("click", x=int(x), y=int(y), key=key, down_time=float(down_time))
            finally:
                if not self._held_buttons:
                    self.point = None
        return True

    def move(self, x, y):
        with self._lock:
            if not self._held_buttons:
                # A new absolute move replaces a completed old target without
                # validating that stale coordinate. During a held drag the anchor
                # stays validated.
                self.point = None
            self.check()
            self._call("move", x=int(x), y=int(y))
            self.point = (int(x), int(y))

    def _move_for_action(self, x, y):
        w, h = self.size
        if not (0 <= x < w and 0 <= y < h):
            raise RuntimeError("鼠标目标超出子会话客户区")
        self._call("move", x=x, y=y)
        time.sleep(.09)
        probe = self._probe(x, y)
        self._require_front(probe)
        return probe

    def scroll(self, x, y, scroll_amount):
        with self._lock:
            if not self._held_buttons:
                self.point = None
            try:
                self.check()
                x, y = int(x), int(y)
                probe = self._move_for_action(x, y)
                self.point = (x, y)
                if not probe.get("cursor_at_point") or not probe.get("point_clear") or not probe.get("cursor_on_game"):
                    raise RuntimeError("子会话滚动目标未确认或已被遮挡，停止滚动。")
                self._call("scroll", x=x, y=y, amount=int(scroll_amount))
            finally:
                if not self._held_buttons:
                    self.point = None

    def swipe(self, from_x, from_y, to_x, to_y, duration, settle_time=0):
        with self._lock:
            if self._held_buttons:
                raise RuntimeError("鼠标按钮已按住，拒绝重复拖拽")
            self.point = None
            self.check()
            w, h = self.size
            src = (int(from_x), int(from_y))
            dst = (int(to_x), int(to_y))
            if not (0 <= src[0] < w and 0 <= src[1] < h and 0 <= dst[0] < w and 0 <= dst[1] < h):
                raise RuntimeError("拖拽目标超出子会话客户区")
            probe = self._move_for_action(*src)
            if not probe.get("cursor_at_point") or not probe.get("point_clear") or not probe.get("cursor_on_game"):
                raise RuntimeError("子会话拖拽起点未确认或已被遮挡")
            self.point = src
            try:
                self._call("swipe", from_x=src[0], from_y=src[1], to_x=dst[0], to_y=dst[1],
                           duration=float(duration) / 1000, settle_time=float(settle_time or 0))
            finally:
                self.point = None

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        key = self._button(key)
        with self._lock:
            try:
                if key in self._held_buttons:
                    raise RuntimeError(f"鼠标按钮 {key} 已按住，拒绝重复按下")
                ix, iy = int(x), int(y)
                if ix >= 0 and iy >= 0:
                    if not self._held_buttons:
                        self.point = None
                    self.check()
                    probe = self._move_for_action(ix, iy)
                    if not probe.get("cursor_at_point") or not probe.get("point_clear") or not probe.get("cursor_on_game"):
                        raise RuntimeError("子会话鼠标按下目标未确认或已被遮挡")
                    self.point = (ix, iy)
                else:
                    self.check()
                self._held_buttons.add(key)
                try:
                    self._call("mouse_down", key=key, x=ix, y=iy)
                except BaseException:
                    try:
                        self._call("mouse_up", key=key)
                        self._held_buttons.discard(key)
                    except Exception:
                        pass
                    raise
            finally:
                if not self._held_buttons:
                    self.point = None

    def mouse_up(self, key="left"):
        key = self._button(key)
        with self._lock:
            try:
                if key in self._held_buttons:
                    self._call("mouse_up", key=key)
                    self._held_buttons.discard(key)
            finally:
                if not self._held_buttons:
                    self.point = None

    def input_text(self, text):
        with self._lock:
            self.check()
            self._call("input_text", text=str(text))

    # ---- controls used by ok-sp tasks ----
    def _reward_areas(self, action):
        if action in REWARD_AREAS:
            l, t, r, b = REWARD_AREAS[action]
            return lambda x, y: l <= x < r and t <= y < b
        if action in {"events_entry", "sign_entry", "calendar_entry", "mail_entry",
                      "signin_claim", "mail_claim", "reward_close_overlay",
                      "calendar_claim", "mail_all"}:
            return lambda x, y: 0 <= x < 1920 and 0 <= y < 1080
        return None

    def send_reward_esc(self, guard):
        self.point = None
        guard()
        self.clickable()
        self._press_key("esc", .06)

    def send_reward_point(self, action, point, guard):
        allowed = self._reward_areas(action)
        if allowed is None:
            raise RuntimeError("不支持的日常输入")
        x, y = point
        if not allowed(x, y):
            raise RuntimeError("日常目标超出允许区域")
        self.click_client(action, point, guard)

    def _reserve_title_dispatch(self, action):
        # Only a guarded title click reserves the actual game window before RPC.
        # Check and reservation are atomic under the shared adapter lock: each
        # click builds a fresh driver whose own _lock is not shared. The caller
        # already holds self._lock; adapter._lock is the outer shared lock. No
        # RPC or sleep runs here, so a concurrent title dispatch cannot pass the
        # check and both drivers cannot dispatch for the same pid.
        if action not in ("title_entry", TITLE_WAKE_ACTION, AUTO_ENTRY_ACTION):
            return False
        adapter = self.adapter
        with adapter._lock:
            gate = getattr(self, '_ok_title_entry_gate', None)
            if gate is not None:
                bound = getattr(self, '_ok_title_entry_identity', None)
                if (not isinstance(bound, tuple) or len(bound) != 2
                        or (self.identity.pid, self.identity.hwnd) != bound):
                    trace = getattr(adapter, '_ok_title_last_prompt_trace', None)
                    if isinstance(trace, dict):
                        trace['code'] = 'safety_stop'
                        trace['target'] = None
                    raise _TitleEntryGateStop('标题进入核验绑定的游戏进程或窗口已变化，未发送点击。')
                # Same one-shot deadline, pause/F10/its bound PID+HWND, checked
                # atomically under the adapter lock immediately before reservation.
                gate('reserve')
            if action == TITLE_WAKE_ACTION:
                same_pid = int(self.identity.pid)
                same_hwnd = int(self.identity.hwnd)
                if (getattr(adapter, '_ok_title_prompt_seen_pid', None) == same_pid
                        and getattr(adapter, '_ok_title_prompt_seen_hwnd', None) == same_hwnd):
                    raise RuntimeError("该进程窗口已见有效 CLICKTOSTART 提示，拒绝回落唤醒。")
                if (getattr(adapter, '_ok_title_clicked_pid', None) == same_pid
                        or getattr(adapter, '_ok_title_entered_pid', None) == same_pid):
                    raise RuntimeError("标题确认已预留或已进入，拒绝唤醒点击。")
                previous_wake = getattr(adapter, "_ok_title_wake_clicked_pid", None)
                if previous_wake is not None and previous_wake == self.identity.pid:
                    raise RuntimeError("标题唤醒点击已预留，拒绝重复派发。")
                adapter._ok_title_wake_clicked_pid = self.identity.pid
                adapter._ok_title_wake_clicked_hwnd = self.identity.hwnd
                return True
            previous = getattr(adapter, "_ok_title_clicked_pid", None)
            # Only this worker may continue its acknowledged click rhythm.
            if (action == AUTO_ENTRY_ACTION and previous == self.identity.pid
                    and getattr(adapter, '_ok_title_clicked_hwnd', None) == self.identity.hwnd
                    and getattr(self, '_auto_center_ack', False)):
                self._auto_center_ack = False
                return True
            if previous is not None and previous == self.identity.pid:
                raise RuntimeError("标题点击已预留，拒绝重复派发。")
            adapter._ok_title_clicked_pid = self.identity.pid
            adapter._ok_title_clicked_hwnd = self.identity.hwnd
            adapter._ok_title_entered_pid = None
            return True

    def click_client(self, action, point, guard):
        x, y = point
        if not (0 <= x < 1920 and 0 <= y < 1080):
            raise RuntimeError("目标超出客户区")
        if self._held_buttons:
            raise RuntimeError("鼠标按钮已按住，拒绝同时点击")
        self.point = None
        try:
            return self._click_client_locked(action, x, y, guard)
        finally:
            if not self._held_buttons:
                # Completed/aborted absolute click no longer owns a pending target;
                # idle guards/screenshots may see the cursor drift during animations.
                self.point = None

    def _click_client_locked(self, action, x, y, guard):
        guard()
        self.clickable()
        w, h = self.size
        client = round(x * w / 1920), round(y * h / 1080)
        if not (0 <= client[0] < w and 0 <= client[1] < h):
            raise RuntimeError("目标超出实际客户区")
        with self._lock:
            self.check()
            self._call("move", x=client[0], y=client[1])
            self.point = client
            time.sleep(.045 if action == "activity_hand" and y in (780, 938, 965) else .09)
            guard()
            self.clickable()
            probe = self._probe(client[0], client[1])
            self._require_front(probe)
            if action in ("title_entry", TITLE_WAKE_ACTION, AUTO_ENTRY_ACTION):
                receipt = {"action": action, "requested_target": [int(x), int(y)],
                           "target": [int(client[0]), int(client[1])],
                           "cursor_at_point": bool(probe.get("cursor_at_point") is True),
                           "point_clear": bool(probe.get("point_clear") is True),
                           "cursor_on_game": bool(probe.get("cursor_on_game") is True),
                           "foreground": bool(probe.get("foreground") is True),
                           "stage": "guard_rejected", "rpc_reply_ok": False}
                adapter = self.adapter
                if action == TITLE_WAKE_ACTION:
                    adapter._ok_title_last_wake_receipt = receipt
                else:
                    adapter._ok_title_last_click_receipt = receipt
                if not (probe.get("cursor_at_point") and probe.get("point_clear") and probe.get("cursor_on_game")):
                    raise RuntimeError("子会话点击目标未确认或被遮挡，停止点击。")
                # The last guard passed. Reserve the actual identity (never
                # driver.target) before RPC: a lost or ambiguous reply must not replay.
                self._reserve_title_dispatch(action)
                receipt["stage"] = "rpc_pending"
                try:
                    reply = self._call("click", x=client[0], y=client[1], key="left", down_time=.06)
                    ok = isinstance(reply, dict) and reply.get("ok") is True and not reply.get("error")
                    receipt["rpc_reply_ok"] = bool(ok)
                    receipt["stage"] = "rpc_accepted" if ok else "rpc_not_confirmed"
                    if action == AUTO_ENTRY_ACTION:
                        self._auto_center_ack = ok
                        if not ok:
                            raise RuntimeError('自动进入点击未确认。')
                except BaseException:
                    receipt["rpc_reply_ok"] = False
                    receipt["stage"] = "rpc_failed"
                    raise
                return True
            if not (probe.get("cursor_at_point") and probe.get("point_clear") and probe.get("cursor_on_game")):
                raise RuntimeError("子会话点击目标未确认或被遮挡，停止点击。")
            self._call("click", x=client[0], y=client[1], key="left", down_time=.06)
        return True

    def _turn_relative(self, step, guard):
        if not supported_size(self.size):
            raise RuntimeError("视角调整尺寸不明")
        w, h = self.size
        step = round(step * w / 1920)
        self.point = None
        with self._lock:
            guard()
            self.clickable()
            probe = self._probe()
            self._require_front(probe)
            cursor = probe.get("cursor_client")
            if cursor is None or not probe.get("cursor_inside") or not probe.get("cursor_on_game"):
                raise RuntimeError("子会话鼠标不在游戏客户区，未调整视角")
            x = int(cursor[0])
            if not 0 <= x + step < w:
                launch = ((w - step) // 2 if abs(step) >= w // 2 else w // 2, h // 2)
                guard()
                self._call("move", x=int(launch[0]), y=int(launch[1]))
                time.sleep(.05)
                guard()
                after = self._probe(int(launch[0]), int(launch[1]))
                self._require_front(after)
                if (after.get("cursor_client") is None
                        or any(abs(int(a) - int(b)) > 5 for a, b in zip(after["cursor_client"][:2], launch))):
                    raise RuntimeError("子会话鼠标回中未确认，未调整视角")
                if not after.get("point_clear") or not after.get("cursor_at_point") or not after.get("cursor_on_game"):
                    raise RuntimeError("子会话鼠标回中被遮挡，未调整视角")
                return "recentered"
            if not 0 <= x + step < w:
                return "edge_retry"
            guard()
            probe = self._probe(int(x + step), int(cursor[1]))
            self._require_front(probe)
            if not probe.get("point_clear"):
                raise RuntimeError("子会话转向落点被遮挡，未调整视角")
            self._call("move_relative", dx=int(step), dy=0)
            guard()
            return "turned"

    def training_turn(self, direction, guard, *, divisor=1):
        step = {"left": -500, "right": 500, "left_small": -500, "right_small": 500,
                "left_edge": -1500, "right_edge": 1500,
                "left_far": -1500, "right_far": 1500}.get(direction)
        if step is None or divisor not in (1, 2, 4, 8, 16) or not supported_size(self.size):
            raise RuntimeError("历练视角方向、步长或尺寸不明")
        return self._turn_relative(round(step / divisor), guard)

    def hotel_turn(self, direction, guard):
        return self._turn_relative(hotel_turn_delta(direction), guard)

    def _scroll_once(self, point, guard, *, training=False, ticks=1, still_list=None):
        point = client_point(point, self.size)
        with self._lock:
            def check():
                guard()
                self.clickable()
                probe = self._probe(int(point[0]), int(point[1]))
                self._require_front(probe)
                if not probe.get("point_clear") or not probe.get("cursor_on_game"):
                    raise RuntimeError("子会话滚动目标被遮挡或状态变化")
                return probe
            self.point = None
            check()
            self._call("move", x=int(point[0]), y=int(point[1]))
            self.point = point
            try:
                for i in range(ticks):
                    time.sleep(.045 if i else .09)
                    if still_list and not still_list():
                        return i
                    check()
                    if training:
                        self._training_scrolled = True
                    self._call("scroll", x=int(point[0]), y=int(point[1]), amount=-1)
                return ticks
            finally:
                self.point = None

    def training_scroll(self, point, guard):
        if self._training_scrolled:
            raise RuntimeError("本次已下翻历练列表，不重复滚动")
        if (not supported_size(self.size) or not isinstance(point, tuple) or len(point) != 2
                or not all(type(n) is int for n in point)
                or not (1120 <= point[0] < 1190 and 650 <= point[1] < 690)):
            raise RuntimeError("历练滚动位置超出已确认区域")
        self._scroll_once(point, guard, training=True)

    def hotel_scroll(self, guard, ticks, still_list):
        if type(ticks) is not int or not 1 <= ticks <= 3 or not callable(still_list):
            raise RuntimeError("旅馆滚动范围或目录复核无效")
        return self._scroll_once((190, 740), guard, ticks=ticks, still_list=still_list)

    def _controller(self, key):
        """Return (device, code) with pynput-like press/release used by combat."""
        key = _norm_key(key)
        driver = self
        mouse = key in _BUTTON_VK
        button = {"xbutton1": "mouse4", "xbutton2": "mouse5"}.get(key, key)

        class _Device:
            def press(self, code):
                with driver._lock:
                    driver.clickable()
                    if mouse:
                        probe = driver._probe()
                        driver._require_front(probe)
                        driver._require_pointer(probe)
                        cursor = probe.get("cursor_client")
                        if not isinstance(cursor, (list, tuple)) or len(cursor) < 2:
                            raise RuntimeError("子会话鼠标按钮目标不明")
                        bx, by = int(cursor[0]), int(cursor[1])
                        probe = driver._probe(bx, by)
                        driver._require_front(probe)
                        if not probe.get("cursor_at_point") or not probe.get("point_clear") or not probe.get("cursor_on_game"):
                            raise RuntimeError("子会话鼠标按钮目标未确认或已被遮挡")
                        if button in driver._held_buttons:
                            raise RuntimeError(f"鼠标按钮 {button} 已按住，拒绝重复按下")
                        driver.point = (bx, by)
                        driver._held_buttons.add(button)
                        try:
                            driver._call("mouse_down", key=button, x=-1, y=-1)
                        except BaseException:
                            try:
                                driver._call("mouse_up", key=button)
                                driver._held_buttons.discard(button)
                                if not driver._held_buttons:
                                    driver.point = None
                            except Exception:
                                pass
                            raise
                    else:
                        if key in driver._held_keys:
                            raise RuntimeError(f"按键 {key} 已按住，拒绝重复按下")
                        driver._held_keys.add(key)
                        try:
                            driver._call("key_down", key=key)
                        except BaseException:
                            try:
                                driver._release_key_locked(key)
                            except Exception:
                                pass
                            raise

            def release(self, code):
                with driver._lock:
                    try:
                        if mouse:
                            if button in driver._held_buttons:
                                driver._call("mouse_up", key=button)
                                driver._held_buttons.discard(button)
                        elif key in driver._held_keys:
                            driver._release_key_locked(key)
                    finally:
                        if not driver._held_buttons:
                            driver.point = None

        return _Device(), key

    def _key_controller(self, key):
        return self._controller(key)

    def get_mouse_button(self, key):
        return self._button(key)

    def manual_keys_pressed(self):
        with self._lock:
            probe = self._probe()
            self._require_front(probe, check_blocked=True)
            return set(probe.get("down") or [])

    def hotel_reverse_step(self, guard):
        self._guarded_activity_keys(('s',), .12, guard, None)

    def activity_keys(self, keys, seconds, guard, release_when=None):
        if keys == ("space",):
            allowed = seconds in (.07, .95) or (seconds == 1.1 and release_when is not None)
        elif keys == ("f",):
            allowed = seconds == .06 and release_when is None
        elif keys in (("a",), ("d",)):
            allowed = seconds == .12 and release_when is None
        elif keys == ("w",) and release_when is not None:
            allowed = callable(release_when) and 0 < seconds <= 6.
        else:
            allowed = keys in (("w",), ("w", "a"), ("w", "d"), ("w", "shift")) and 0 < seconds <= .12
        if not allowed:
            raise RuntimeError("不支持的操作")
        self._guarded_activity_keys(keys, seconds, guard, release_when)

    def _guarded_activity_keys(self, keys, seconds, guard, release_when):
        self.point = None
        guard()
        self.clickable()
        self._hold_keys(tuple(_norm_key(k) for k in keys), seconds, guard, release_when)

    def _hold_keys(self, keys, seconds, guard, release_when=None):
        from time import monotonic
        with ExitStack() as held:
            for key in keys:
                guard()
                probe = self._probe()
                self._require_front(probe)
                with self._lock:
                    if key in self._held_keys:
                        raise RuntimeError(f"按键 {key} 已按住")
                    self._held_keys.add(key)
                    held.callback(self._release_key_locked, key)
                    self._call("key_down", key=key)
            end = monotonic() + float(seconds)
            while monotonic() < end:
                guard()
                with self._lock:
                    probe = self._probe()
                    self._require_front(probe)
                    if not probe.get("cursor_inside") or not probe.get("cursor_on_game"):
                        raise RuntimeError("子会话鼠标不在游戏客户区或位置被遮挡，停止输入。")
                if release_when and release_when():
                    break
                time.sleep(min(.005 if release_when else .025, max(0, end - monotonic())))


class ChildInput(ChildInputBase):
    pass


class ChildEstateInput(ChildInputBase):
    """Estate-only driver: same journal/lock contract as src.estate_input.EstateInput."""

    def send(self, action, boxes):
        with self._lock:
            if self._held_buttons:
                raise RuntimeError("鼠标按钮已按住，拒绝同时点击")
            self.point = None
            try:
                self.check()
                if action == ESC:
                    self._press_key("esc", .06)
                    return
                point = button(action, boxes)
                if point is None:
                    raise RuntimeError("缺少唯一的目标按钮，未点击。")
                x, y = point
                w, h = self.size
                client = round(x * w / 1920), round(y * h / 1080)
                self.check()
                self._call("move", x=client[0], y=client[1])
                self.point = client
                time.sleep(.09)
                self.clickable()
                probe = self._probe(client[0], client[1])
                self._require_front(probe)
                if not (probe.get("cursor_at_point") and probe.get("point_clear") and probe.get("cursor_on_game")):
                    raise RuntimeError("子会话地产目标被遮挡或位置变化，未点击。")
                if action in (BONUS, INCOME):
                    if self.pending is not None:
                        raise RuntimeError('上一笔提交尚未核验，未点击。')
                    # Must be on disk before the press. Any failure leaves the pending marker.
                    LOCK.parent.mkdir(exist_ok=True)
                    with LOCK.open("x", encoding="utf8") as f:
                        self.pending = action
                        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + action)
                        f.flush()
                        os.fsync(f.fileno())
                self._call("click", x=client[0], y=client[1], key="left", down_time=.06)
                return True
            finally:
                if not self._held_buttons:
                    self.point = None

    def confirmed(self, action):
        if self.pending != action:
            raise RuntimeError("提交与回执不匹配。")
        LOCK.unlink()
        self.pending = None


def _ok_active_child_adapter(adapter):
    """Only the adapter paired with the active ChildSession capture may send input."""
    from ok import og
    dm = getattr(og, 'device_manager', None)
    if dm is None:
        return True
    try:
        from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
        capture = getattr(dm, 'capture_method', None)
        if (getattr(dm, "_ok_switch_running", False) or getattr(dm, "_ok_switch_pending", False)
                or getattr(dm, "_ok_switch_failed", False)
                or getattr(dm, "_ok_switch_seq", 0) != getattr(dm, "_ok_switch_applied_seq", 0)):
            return False
        if getattr(dm, 'interaction', None) is not adapter:
            return False
        if not isinstance(capture, ChildSessionCaptureMethod):
            return False
        if getattr(adapter, 'capture', None) is not capture:
            return False
        return bool(dm.uses_child_session())
    except Exception:
        return False

def _child_probe_frame(capture, timeout):
    """Use OK’s exit, busy, geometry and BGRA handling for release probes."""
    try:
        return capture.get_frame(busy_wait=timeout)
    except Exception:
        return None


class ChildSessionAdapter:
    """The object installed as the win interaction for ChildSession."""

    def __init__(self, capture, hwnd_window=None, client=None):
        self._client = client
        self.hwnd_window = hwnd_window if hwnd_window is not None else getattr(capture, "hwnd_window", None)
        self.capture = capture
        self._fresh_task = False
        self._drivers = []
        self._lock = threading.RLock()
        # A title click is one-shot per game process: record it when sent, not
        # only when the following transition has been observed. Otherwise a
        # timeout would allow a second click on the same PID.
        self._ok_title_clicked_pid = None
        self._ok_title_entered_pid = None
        self._ok_title_wake_clicked_pid = None
        self._ok_title_wake_clicked_hwnd = None
        self._ok_title_prompt_seen_pid = None
        self._ok_title_prompt_seen_hwnd = None
        self._ok_title_last_wake_receipt = None
        self._ok_title_last_wake_trace = None
        self._ok_title_last_click_receipt = None
        self._ok_title_last_trace = None
        self._ok_title_last_prompt_trace = None
        self._ok_auto_entry_active = False
        self._ok_auto_entry_done = threading.Event()
        self._ok_auto_entry_done.set()
        self._ok_auto_entry_last_trace = None

    @property
    def capture(self):
        return self._capture

    @capture.setter
    def capture(self, value):
        self._capture = value
        window = getattr(value, "hwnd_window", None)
        if window is not None and not hasattr(window, "visible_monitors"):
            window.visible_monitors = []
        if callable(getattr(value, "get_frame", None)) and not hasattr(value, "get_frame_for_probe"):
            from types import MethodType
            value.get_frame_for_probe = MethodType(_child_probe_frame, value)
        if window is not None:
            self.hwnd_window = window

    @property
    def client(self):
        if self._client is None:
            self._client = getattr(self.capture, "client", None)
        if self._client is None:
            from ok.child_session.client import AgentClient
            from ok.child_session.host import project_dir
            self._client = AgentClient(project_dir())
        return self._client

    def on_run(self):
        # Only the executor thread may mark a fresh target for the next task.
        from ok import og
        try:
            if og.executor is not None and og.executor.is_executor_thread():
                self._fresh_task = True
                # Clear the previous task's F10/lost-focus latch; if F10 is still
                # down, the fresh driver check rejects it immediately.
                try:
                    self.client.call("ok_clear_stop")
                except Exception:
                    pass
        except Exception:
            pass

    def _new(self, estate=False):
        if not _ok_active_child_adapter(self):
            raise RuntimeError('当前未启用子会话截图或输入尚未就绪，未发送子会话输入。')
        self._fresh_task = False
        self.hwnd_window = getattr(self.capture, "hwnd_window", self.hwnd_window)
        driver = ChildEstateInput(self, estate=True) if estate else ChildInput(self)
        with self._lock:
            monitors = getattr(self.hwnd_window, "visible_monitors", ())
            self._drivers = [item for item in self._drivers if item in monitors]
            self._drivers.append(driver)
        return driver

    def foreground_input(self):
        return self._new(False)

    def estate_input(self):
        return self._new(True)

    def should_capture(self):
        return _ok_active_child_adapter(self)

    def on_destroy(self):
        with self._lock:
            drivers = list(self._drivers)
            self._drivers.clear()
        for driver in drivers:
            try:
                driver.on_destroy()
            except Exception:
                pass
            monitors = getattr(driver.hwnd_window, "visible_monitors", ())
            if driver in monitors:
                try:
                    monitors.remove(driver)
                except Exception:
                    pass
        if hasattr(self, "_client") and self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass

    def bring_to_front(self):
        # Never silently reactivate. The upstream tab/start controller may call this on its own.
        return bool(self.hwnd_window and self.hwnd_window.is_foreground())


_INSTALLED = False
LAUNCHER_NAMES = ("Launcher.exe", "SilverPalaceLauncherCN.exe")
LAUNCHER_ENV = "OK_SP_CHILD_LAUNCHER_PATH"
CHILD_START_TIMEOUT = 360


def find_launcher(game_path, env=None):
    """Locate the official launcher near the configured game executable.

    The client binary requires the launcher's short-lived -Key token; launching
    it directly is not equivalent. An explicit path can be supplied through
    OK_SP_CHILD_LAUNCHER_PATH; otherwise only a bounded ancestor scan runs.
    """
    source = os.environ if env is None else env
    override = (source.get(LAUNCHER_ENV) or "").strip()
    allowed = {name.casefold() for name in LAUNCHER_NAMES}
    if override:
        if not os.path.isfile(override) or os.path.basename(override).casefold() not in allowed:
            raise RuntimeError(
                f"{LAUNCHER_ENV} 必须是存在的官方启动器完整路径（" + " / ".join(LAUNCHER_NAMES) + "）")
        return os.path.abspath(override)
    if not game_path:
        return None
    folder = os.path.dirname(os.path.abspath(game_path))
    for _ in range(6):
        for name in LAUNCHER_NAMES:
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate):
                return candidate
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.is_dir():
                        candidate = os.path.join(entry.path, "SilverPalaceLauncherCN.exe")
                        if os.path.isfile(candidate):
                            return candidate
        except OSError:
            pass
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None


def _emit_start_error(controller, message):
    if getattr(controller, "_ok_silent_start", False):
        return
    try:
        from ok.core.events import communicate
        translate = getattr(controller, "tr", None)
        communicate.starting_emulator.emit(True, translate(message) if callable(translate) else message, 0)
    except Exception:
        pass


def _finite_float(value, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and number not in (float("inf"), float("-inf")) else default


def _wait_for_launcher(client, deadline, exit_event, cancelled):
    """Return the latest launcher info once its Start button is usable."""
    last = None
    while time.monotonic() < deadline:
        if exit_event.is_set() or cancelled():
            return None
        try:
            info = client.call("launcher_info") or {}
        except Exception as exc:
            last = {"ok": False, "launcher_found": False, "reason": str(exc)}
            info = last
        else:
            last = info
        if info.get("ambiguous"):
            # Ambiguity is not a transient "not ready" state: stop immediately
            # rather than waiting the full startup timeout or choosing a window.
            return info
        if info.get("launcher_found") and info.get("startable"):
            return info
        time.sleep(0.5)
    return last


def start_game_via_launcher(controller, client, device):
    """Start the game through the official launcher's guarded Start button.

    The launcher supplies the per-launch token and manages the client process.
    This only runs after the agent confirms the exact Chinese launcher window,
    its Start control and foreground/pointer/key state. The user's launcher is
    reused when already open instead of spawning duplicates.
    """
    from ok import og
    from ok.core.events import communicate
    from ok.util.logger import Logger
    logger = Logger.get_logger(__name__)
    exit_event = getattr(controller, "exit_event", None) or threading.Event()
    if exit_event.is_set() or controller._cancelled():
        return False
    timeout = _finite_float(getattr(controller, "start_timeout", CHILD_START_TIMEOUT),
                            CHILD_START_TIMEOUT)
    deadline = time.monotonic() + max(timeout, CHILD_START_TIMEOUT)
    game_path = og.device_manager.get_exe_path(device)
    launcher = find_launcher(game_path)
    if not launcher:
        _emit_start_error(controller, f"未找到白银之城官方启动器，请先打开启动器（或设置 {LAUNCHER_ENV}）")
        return False
    try:
        info = client.call("launcher_info") or {}
    except Exception as exc:
        logger.error(f"child session launcher_info failed: {exc}")
        _emit_start_error(controller, f"无法读取白银之城启动器：{exc}")
        return False
    if info.get("ambiguous"):
        _emit_start_error(controller, f"检测到多个白银之城启动器窗口，请先只保留一个：{info.get('reason') or '启动器目标不唯一'}")
        return False
    if not info.get("launcher_found"):
        logger.info(f"starting official launcher in child session: {launcher}")
        try:
            if exit_event.is_set() or controller._cancelled():
                return False
            client.call("launch", path=launcher, args="", cwd=os.path.dirname(launcher))
        except Exception as exc:
            logger.error(f"child session launcher launch failed: {exc}")
            _emit_start_error(controller, f"启动白银之城启动器失败：{exc}")
            return False
        info = _wait_for_launcher(client, deadline, exit_event, controller._cancelled)
        if info and info.get("ambiguous"):
            _emit_start_error(controller, f"检测到多个白银之城启动器窗口，请先只保留一个：{info.get('reason') or '启动器目标不唯一'}")
            return False
        if not info or not info.get("launcher_found") or not info.get("startable"):
            status = (info or {}).get("status") or (info or {}).get("reason") or "启动器未就绪"
            _emit_start_error(controller, f"白银之城启动器未就绪：{status}")
            return False
    if info.get("launcher_found") and not info.get("startable"):
        status = info.get("status") or ""
        if "运行中" not in status and "running" not in status.casefold():
            info = _wait_for_launcher(client, deadline, exit_event, controller._cancelled)
            if info and info.get("ambiguous"):
                _emit_start_error(controller, f"检测到多个白银之城启动器窗口，请先只保留一个：{info.get('reason') or '启动器目标不唯一'}")
                return False
            if not info or not info.get("startable"):
                status = (info or {}).get("status") or (info or {}).get("reason") or "启动按钮不可用"
                _emit_start_error(controller, f"白银之城启动器尚未就绪：{status}")
                return False
    if info.get("ambiguous"):
        _emit_start_error(controller, f"检测到多个白银之城启动器窗口，请先只保留一个：{info.get('reason') or '启动器目标不唯一'}")
        return False
    if info and info.get("startable"):
        try:
            if exit_event.is_set() or controller._cancelled():
                return False
            started = client.call("launcher_start") or {}
        except Exception as exc:
            logger.error(f"child session launcher_start failed: {exc}")
            _emit_start_error(controller, f"启动游戏失败：{exc}")
            return False
        if started.get("ambiguous"):
            reason = started.get("reason") or "启动器目标不唯一"
            logger.warning(f"child session launcher_start ambiguous: {reason}")
            _emit_start_error(controller, f"检测到多个白银之城启动器窗口，请先只保留一个：{reason}")
            return False
        if not started.get("invoked"):
            reason = started.get("reason") or "启动器未接受启动操作"
            logger.warning(f"child session launcher_start not invoked: {reason}")
            _emit_start_error(controller, f"启动游戏失败：{reason}")
            return False
        logger.info(f"child session launcher_start invoked point={started.get('point')}")
    remaining = max(1, int(deadline - time.monotonic()))
    if not getattr(controller, "_ok_silent_start", False):
        communicate.starting_emulator.emit(False, None, remaining)
    if not controller._wait_until_started_window_stable():
        return False
    return True


class _AutoLaunchController:
    """StartController-shaped facade for auto-starting the game after connect."""

    def __init__(self, tab, session_id, client, authorization=None):
        self.authorization = authorization
        self.tab = tab
        self.session_id = session_id
        self.client = client
        self.start_timeout = CHILD_START_TIMEOUT
        self.exit_event = threading.Event()
        self._ok_silent_start = True

    def tr(self, message):
        return message

    def _cancelled(self):
        return _auto_entry_cancelled(self.tab, self.session_id, self.authorization)

    def _wait_until_started_window_stable(self):
        stable = None
        since = None
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            if self._cancelled():
                return False
            try:
                info = self.client.call("window_info") or {}
            except Exception:
                info = {}
            width, height = int(info.get("width") or 0), int(info.get("height") or 0)
            if info.get("exists") and width >= 100 and height >= 100:
                now = time.monotonic()
                size = (width, height)
                if size != stable or since is None:
                    stable, since = size, now
                elif now - since >= 5.0:
                    return True
            else:
                stable, since = None, None
            time.sleep(0.25)
        return False


def _run_auto_launch_game(tab, session_id, client, device, game_path, authorization=None):
    def cancelled():
        return authorization is not None and _auto_entry_cancelled(tab, session_id, authorization)

    from ok.util.logger import Logger
    logger = Logger.get_logger(__name__)
    try:
        if cancelled():
            return
        info = {}
        try:
            info = client.call("window_info") or {}
        except Exception:
            info = {}
        if cancelled():
            return
        existing = bool(isinstance(info, dict) and info.get("exists"))
        if existing:
            # An inspection is not a launch. Keep repeat ready notifications
            # quiet until the agent actually reports that the game closed.
            if getattr(tab, "_ok_autostart_thread", None) is threading.current_thread():
                tab._ok_inspected_session = session_id
                tab._ok_autostart_session = None
            ok = True
            logger.info(f"child session existing game window session={session_id}; skip launcher, auto enter")
        else:
            controller = _AutoLaunchController(tab, session_id, client, authorization)
            ok = start_game_via_launcher(controller, client, device)
            logger.info(f"child session auto game start session={session_id} ok={ok} path={game_path}")
        if not ok:
            # One final read-only check: the launcher click may already have been
            # accepted and the cold client may appear just after the stable-window
            # wait expired. Recover only an already-existing elevated game window
            # in the same session; never click the launcher a second time.
            try:
                late_info = client.call("window_info") or {}
            except Exception:
                late_info = {}
            if (isinstance(late_info, dict) and late_info.get("exists") is True
                    and late_info.get("elevated") is True
                    and late_info.get("session") == session_id):
                ok = True
                logger.warning(f"child session auto launch window wait timed out session={session_id}; recovered existing window read-only")
        if ok and not cancelled():
            try:
                options = {} if authorization is None else {"authorization": authorization}
                entered = _run_auto_entry_for_session(tab, session_id, client, **options)
                logger.info(f"child session auto enter session={session_id} ok={entered}")
            except Exception as exc:
                logger.warning(f"child session auto enter session={session_id} failed: {exc}")
    except Exception as exc:
        logger.warning(f"child session auto game start session={session_id} failed: {exc}")
    finally:
        if getattr(tab, "_ok_autostart_thread", None) is threading.current_thread():
            tab._ok_autostart_running = False


def maybe_auto_start_child_game(tab, status):
    """Start the game once per ready child session after the user starts the child session or task.

    Merely opening ok-sp with --child-session must not sign in a child session.
    A user who explicitly connects the Child Session page (or explicitly starts
    a foreground task, which asks the Child Session page to connect) expects the
    game to run there too. Once the agent is ready and no game window exists,
    start the official launcher through the same guarded foreground-button flow.
    Never launches while an explicit StartController launch is in progress, nor
    twice for one session. Set auto_start_game=false to require the top bar
    Start button as well.
    """
    from ok import og
    from ok.util.logger import Logger
    logger = Logger.get_logger(__name__)
    if not isinstance(status, dict):
        return False
    if getattr(tab, "_disposed", False) or getattr(tab, "_starting", False):
        return False
    if getattr(tab, "_status", None) is not status:
        return False
    if not getattr(getattr(tab, "view", None), "is_connected", False):
        return False
    if not getattr(tab, "_agent_ready", False):
        return False
    settings = getattr(tab, "settings", None)
    auto_game = settings.get("auto_start_game", True) if settings is not None and hasattr(settings, "get") else True
    if auto_game is False:
        return False
    # Snapshot before device lookup: Stop/reconnect can reuse the Windows session ID.
    generation = getattr(tab, "_launch_generation", None)
    epoch = getattr(tab, "_ok_stop_epoch", 0)
    task_consent = bool(getattr(tab, "_ok_explicit_task_start", False))
    user_generation = getattr(tab, "_ok_consent_generation", None)
    manual_consent = bool(getattr(tab, "_ok_user_connect", False)
                          and user_generation == generation)
    authorization = (generation, epoch, manual_consent)
    if not manual_consent and not task_consent:
        return False
    tab._ok_explicit_task_start = False
    session_id = status.get("session")
    info = status.get("agent")
    if session_id is None or not isinstance(info, dict):
        return False
    # Existing windows are included: the same background worker skips launcher
    # start when window_info.exists and auto-enters the already-running game.
    if (getattr(tab, "_ok_inspected_session", None) == session_id
            and info.get("exists") is not False):
        return False
    if getattr(tab, "_ok_autostart_session", None) == session_id:
        return False
    if getattr(tab, "_ok_autostart_running", False):
        return False
    controller = getattr(getattr(og, "app", None), "start_controller", None)
    if controller is not None and getattr(controller, "starting", False):
        return False
    device_manager = getattr(tab, "device_manager", None) or getattr(og, "device_manager", None)
    if device_manager is None:
        return False
    try:
        device = device_manager.get_preferred_device()
        game_path = device_manager.get_exe_path(device) if device is not None else None
    except Exception as exc:
        logger.warning(f"child session auto game start path lookup failed: {exc}")
        return False
    if not game_path:
        path_error = getattr(device_manager, '_ok_child_game_path_error', None)
        logger.warning(f"child session {session_id} ready but game exe path is not configured"
                       + (f": {path_error}" if path_error else ""))
        return False
    client = device_manager.child_session_client()
    if _authorization_revoked(tab, authorization):
        return False
    tab._ok_autostart_session = session_id
    tab._ok_autostart_running = True
    thread = threading.Thread(
        target=lambda: _run_auto_launch_game(tab, session_id, client, device, game_path, authorization),
        name=f"ChildSessionAutoGame-{session_id}",
        daemon=True,
    )
    tab._ok_autostart_thread = thread
    thread.start()
    return True




AUTO_ENTRY_INTERVAL = 2.0
AUTO_ENTRY_POLL = 0.25
AUTO_ENTRY_TIMEOUT = 2400.0
AUTO_ENTRY_HUD_TIMEOUT = 360.0
AUTO_ENTRY_CENTER = (960, 540)
AUTO_ENTRY_ACTION = 'auto_center'
AUTO_ENTRY_DIAG_INTERVAL = 2.0
AUTO_ENTRY_READY_TIMEOUT = 360.0
AUTO_ENTRY_BRIGHTNESS_DELTA = 0.05
# Explicit-start focus backoff (seconds). No keyboard/mouse injection, no other-window close.
AUTO_ENTRY_FOCUS_BACKOFF = (2.0, 5.0, 10.0, 20.0, 30.0, 60.0)
AUTO_ENTRY_FOCUS_MAX_ATTEMPTS = 12
AUTO_ENTRY_RECOVERY_GRACE = 120.0
# Prefer ok-script native Input bring_to_front via local no-side-effect subclass.
AUTO_ENTRY_FOCUS_POLICY = 'native_no_side_effect_v1'
_AUTO_ENTRY_LOCK = threading.Lock()
_AUTO_ENTRY_ACTIVE_ADAPTER = None


class _AutoEntryAbort(RuntimeError):
    """Internal absolute-deadline/cancellation stop; carries only a sanitized code/stage."""
    def __init__(self, code, stage):
        super().__init__(code)
        self.code = code
        self.stage = stage


def _auto_entry_time_check(stop_fn, deadline, stage):
    """Recheck cancellation and absolute deadline after any possibly slow call."""
    if stop_fn is not None and stop_fn():
        raise _AutoEntryAbort('cancelled', stage)
    if deadline is not None and time.monotonic() >= deadline:
        raise _AutoEntryAbort('timeout_waiting_title', stage)


def _auto_entry_ocr(executor, frame):
    """Read-only OCR of one fresh frame using the existing OK engine, returning Box-like rows."""
    if executor is None or frame is None:
        return []
    result = executor.ocr_lib('default').ocr(frame)
    rows = (result[0] if result else None) or []
    boxes = []
    for pos, payload in rows:
        try:
            text, confidence = payload
            x = round(float(pos[0][0])); y = round(float(pos[0][1]))
            width = round(float(pos[2][0]) - float(pos[0][0]))
            height = round(float(pos[2][1]) - float(pos[0][1]))
            if width <= 0 or height <= 0 or not isinstance(text, str) or not text.strip():
                continue
            boxes.append(SimpleNamespace(name=text, confidence=float(confidence), x=x, y=y, width=width, height=height))
        except Exception:
            continue
    return boxes



def _auto_entry_frame_brightness(frame):
    """Return sanitized mean brightness in [0, 1], or None; never keeps pixels."""
    if frame is None:
        return None
    try:
        mean = frame.mean()
        value = float(mean)
        if not math.isfinite(value):
            return None
        if value > 1.5:
            value = value / 255.0
        return round(max(0.0, min(1.0, value)), 3)
    except Exception:
        try:
            import numpy as np
            array = np.asarray(frame)
            if array.ndim < 2 or array.size == 0:
                return None
            values = array[..., :3] if array.ndim == 3 and array.shape[-1] >= 3 else array
            value = float(values.mean())
            if not math.isfinite(value):
                return None
            if value > 1.5:
                value = value / 255.0
            return round(max(0.0, min(1.0, value)), 3)
        except Exception:
            return None


def _auto_entry_title_state(boxes):

    """Strict title-screen combination for startup auto-entry; prompt words are allowed but never click targets."""
    boxes = list(boxes or [])
    prompt = _title_prompt_evidence(boxes)
    categories = Counter()
    unknown = False
    invalid_prompt = False
    ignored_noise = 0
    left, top, right, bottom = (360.0, 280.0, 1440.0, 940.0)
    for item in boxes:
        name = getattr(item, 'name', None)
        if not isinstance(name, str) or not name.strip():
            continue
        text = ''.join(name.split()).upper()
        if text == TITLE_PROMPT_TEXT:
            if prompt.get('prompt_ready') is True and prompt.get('prompt_candidates') == 1:
                categories['prompt'] += 1
            else:
                # An invalid/low-confidence/ambiguous prompt word is not harmless
                # static title evidence and must never authorize a center click.
                invalid_prompt = True
                unknown = True
            continue
        geometry = [_title_number(getattr(item, key, None)) for key in ('x', 'y', 'width', 'height')]
        if any(value is None for value in geometry):
            unknown = True
            continue
        x, y, width, height = geometry
        if width <= 0 or height <= 0:
            unknown = True
            continue
        category = _title_wake_classify(name, x, y, width, height)
        if category is not None:
            categories[category] += 1
            continue
        # Ignore decorative OCR outside the central interaction area and any bottom
        # legal/version noise. Unknown text overlapping the centre is a popup/obstruction.
        if y >= bottom:
            ignored_noise += 1
            continue
        overlaps_center = (x < right and x + width > left and y < bottom and y + height > top)
        if overlaps_center:
            unknown = True
        else:
            ignored_noise += 1
    is_title = (not unknown and not invalid_prompt and categories['menu'] >= 2
                and (categories['title'] >= 1 or categories['menu'] >= 3))
    return {'is_title': bool(is_title), 'unknown': bool(unknown), 'popup': bool(unknown and not is_title),
            'invalid_prompt': bool(invalid_prompt),
            'prompt_ready': bool(is_title and prompt.get('prompt_ready') is True),
            'prompt_candidates': int(prompt.get('prompt_candidates', 0)),
            'categories': dict(categories), 'ignored_noise': ignored_noise}


def _auto_entry_world_hud_detail(frame, features):
    """Evaluate real project HUD templates and return sanitized diagnostics."""
    result = {'confirmed': False, 'status': 'evidence_insufficient', 'hits': {}, 'missing': [], 'error': None, 'error_type': None}
    if frame is None:
        result['status'] = 'empty_frame'; return result
    if features is None:
        result['status'] = 'feature_set_unavailable'; return result
    shape = getattr(frame, 'shape', None)
    if isinstance(shape, tuple) and (len(shape) < 2 or int(shape[0]) <= 0 or int(shape[1]) <= 0):
        result['status'] = 'invalid_frame'; return result
    try:
        from src.daily_flow.template_match import Feature, unique_hit
    except Exception as exc:
        result['status'] = 'template_interface_error'; result['error_type'] = type(exc).__name__; return result
    specs = (
        ('hud_h', (310, 25, 365, 88), .84),
        ('hud_tab', (1780, 1008, 1895, 1069), .84),
        ('hud_j', (38, 134, 108, 220), .81),
        ('hud_esc', (1780, 77, 1895, 135), .81),
        ('hud_alt', (1780, 77, 1895, 135), .81),
    )
    hits = {}
    had_error = False
    for key, box, threshold in specs:
        spec = Feature('sp_auto_' + key, tuple(value / size for value, size in zip(box, (1920, 1080, 1920, 1080))))
        try:
            hits[key] = bool(unique_hit(frame, features, spec, threshold))
        except Exception as exc:
            hits[key] = False; had_error = True; result['error_type'] = type(exc).__name__
    result['hits'] = hits
    result['confirmed'] = bool(hits.get('hud_h') and (hits.get('hud_tab') or hits.get('hud_j')) and (hits.get('hud_esc') or hits.get('hud_alt')))
    if result['confirmed']:
        result['status'] = 'template_confirmed'; return result
    if had_error:
        result['status'] = 'template_error'; result['error'] = 'match_error'; return result
    # Introspect registration only when the real FeatureSet API is available.
    if hasattr(features, 'feature_exists'):
        for key, _box, _threshold in specs:
            try:
                if not features.feature_exists('sp_auto_' + key):
                    result['missing'].append(key)
            except Exception as exc:
                result['missing'].append(key); result['error_type'] = type(exc).__name__
    if result['missing']:
        result['status'] = 'template_missing'
    elif any(hits.values()):
        result['status'] = 'template_partial'
    else:
        result['status'] = 'template_no_hit'
    return result


def _auto_entry_world_hud(frame, features):
    """Read-only world HUD verification: directional HUD + left/right world anchors."""
    return bool(_auto_entry_world_hud_detail(frame, features).get('confirmed'))


_AUTO_ENTRY_WORLD_HUD_ORIGINAL = _auto_entry_world_hud

AUTO_ENTRY_WORLD_OCR_MIN_TERMS = 3
AUTO_ENTRY_WORLD_OCR_TOKENS = (
    '召唤马匹', '召唤坐骑', '任务追踪', '任务列表', '主线任务', '支线任务', '每日任务', '追踪目标', '景观点',
    '抓取', '跳跃', '冲刺', '骑乘', '上马', '下马', '交互', '拾取', '采集', '攀爬', '滑翔', '闪避', '格挡', '瞄准', '拍照',
    '任务', '追踪', '主线', '支线', '委托', '日常', '周常', '活动', '探索', '地图', '背包', '角色', '队伍', '好友',
    '邮件', '邮箱', '聊天', '体力', '商城', '商店', '公会', '成就', '技能', '装备', '道具', '制作', '相机', '菜单',
)


def _auto_entry_world_ocr_terms(boxes):
    """Return canonical strong HUD terms, one per OCR box, excluding generic UI words."""
    terms = set()
    ordered = sorted(AUTO_ENTRY_WORLD_OCR_TOKENS, key=len, reverse=True)
    for item in boxes or ():
        name = getattr(item, 'name', None)
        if not isinstance(name, str) or not name.strip():
            continue
        text = ''.join(name.split()).upper()
        confidence = _title_number(getattr(item, 'confidence', 1.0))
        if confidence is not None and confidence < 0.5:
            continue
        for term in ordered:
            if term.upper() in text:
                terms.add(term)
                break
    return terms


def _auto_entry_world_hud_ocr(boxes):
    """Read-only multi-label world HUD fallback when template anchors are incomplete."""
    return len(_auto_entry_world_ocr_terms(boxes)) >= AUTO_ENTRY_WORLD_OCR_MIN_TERMS


def _auto_entry_world_probe(frame, features, ocr_fn=None):
    """Template-first, OCR-fallback confirmation with sanitized reason breakdown."""
    result = {'confirmed': False, 'via': None, 'frame_status': 'ok', 'template_status': 'not_checked',
              'template_hits': {}, 'template_missing': [], 'template_error_type': None,
              'ocr_status': 'not_checked', 'ocr_terms_count': 0, 'ocr_terms': [], 'ocr_boxes': 0, 'ocr_error_type': None,
              'reason': 'evidence_insufficient'}
    if frame is None:
        result['frame_status'] = 'empty_frame'; result['reason'] = 'empty_frame'; return result
    shape = getattr(frame, 'shape', None)
    if isinstance(shape, tuple) and (len(shape) < 2 or int(shape[0]) <= 0 or int(shape[1]) <= 0):
        result['frame_status'] = 'invalid_frame'; result['reason'] = 'invalid_frame'; return result
    if _auto_entry_world_hud is _AUTO_ENTRY_WORLD_HUD_ORIGINAL:
        detail = _auto_entry_world_hud_detail(frame, features)
        result['template_status'] = detail.get('status')
        result['template_hits'] = detail.get('hits') or {}
        result['template_missing'] = detail.get('missing') or []
        result['template_error_type'] = detail.get('error_type')
        if detail.get('confirmed'):
            result['confirmed'] = True; result['via'] = 'template'; result['reason'] = 'template_confirmed'; return result
    else:
        # Test seams patch _auto_entry_world_hud directly; honor that boolean seam.
        matched = bool(_auto_entry_world_hud(frame, features))
        result['template_status'] = 'template_confirmed' if matched else 'template_not_confirmed_stub'
        if matched:
            result['confirmed'] = True; result['via'] = 'template'; result['reason'] = 'template_confirmed'; return result
    if ocr_fn is None:
        result['ocr_status'] = 'ocr_unavailable'; result['reason'] = 'ocr_unavailable'; return result
    try:
        boxes = ocr_fn(frame)
    except Exception as exc:
        result['ocr_status'] = 'ocr_failed'; result['ocr_error_type'] = type(exc).__name__; result['reason'] = 'ocr_failed'; return result
    boxes = list(boxes or ())
    result['ocr_boxes'] = len(boxes)
    if not boxes:
        result['ocr_status'] = 'ocr_empty'; result['reason'] = 'evidence_insufficient'; return result
    terms = _auto_entry_world_ocr_terms(boxes)
    result['ocr_terms_count'] = len(terms); result['ocr_terms'] = sorted(terms)
    if len(terms) >= AUTO_ENTRY_WORLD_OCR_MIN_TERMS:
        result['ocr_status'] = 'ocr_confirmed'; result['confirmed'] = True; result['via'] = 'ocr'; result['reason'] = 'ocr_confirmed'; return result
    result['ocr_status'] = 'ocr_insufficient'
    if result['template_status'] in ('feature_set_unavailable', 'template_missing', 'template_interface_error', 'invalid_frame'):
        result['reason'] = 'template_unavailable'
    elif result['template_status'] == 'template_error':
        result['reason'] = 'template_error'
    else:
        result['reason'] = 'evidence_insufficient'
    return result


def _auto_entry_world_confirmed(frame, features, ocr_fn=None):
    return bool(_auto_entry_world_probe(frame, features, ocr_fn).get('confirmed'))


def _auto_entry_failure_detail(exc):
    """Sanitized failure classification for traces; never includes raw exception text."""
    try:
        text = str(exc)
    except Exception:
        text = ''
    if '上次领取结果未核实' in text:
        return 'claim_pending'
    if '暂不支持子会话客户区' in text:
        return 'unsupported_size'
    if '安全停止' in text:
        return 'safety_stop_latched'
    if '按下 F10' in text:
        return 'f10'
    if '手动按键或鼠标操作' in text:
        return 'manual_input'
    if '游戏窗口不在前台' in text:
        return 'foreground_lost'
    if '目标被遮挡' in text or '点击目标未确认' in text or '光标偏移' in text:
        return 'occlusion_or_foreground'
    if '窗口身份' in text or '窗口或客户区已变化' in text or '窗口或会话已变化' in text or '会话或 agent 已切换' in text:
        return 'identity_changed'
    if '游戏窗口不存在' in text or '状态未知' in text or '状态不明' in text or '未以管理员' in text:
        return 'window_or_agent_not_ready'
    if '输入驱动已关闭' in text:
        return 'driver_closed'
    if '命令' in text and ('失败' in text or '被拒绝' in text):
        return 'rpc_error'
    if isinstance(exc, (OSError, TimeoutError, ConnectionError)):
        return 'os_or_network_error'
    if isinstance(exc, (KeyError, AttributeError, TypeError, ValueError)):
        return 'driver_or_wiring_error'
    return 'runtime_error'


def _auto_entry_window_preflight(adapter, session_id, trace, *, return_info=False):
    """Non-latching readiness probe via window_info before ok_probe/driver creation."""
    def out(status, reason, payload=None):
        return (status, reason, payload) if return_info else (status, reason)
    try:
        info = adapter.client.call('window_info')
    except Exception:
        return out('stop', 'window_info_rpc_failure')
    if not isinstance(info, dict):
        return out('stop', 'window_info_invalid')
    error = info.get('error')
    if error:
        if 'unknown command window_info' in str(error).lower():
            return out('unsupported', 'window_info_unsupported')
        return out('stop', 'window_info_error', info)
    try:
        session = int(info.get('session') if info.get('session') is not None else -1)
        hwnd = int(info.get('hwnd') or 0)
        width, height = int(info.get('width') or 0), int(info.get('height') or 0)
    except (TypeError, ValueError, OverflowError):
        return out('stop', 'window_info_invalid')
    if session_id is not None and session != int(session_id):
        return out('stop', 'identity_changed')
    if hwnd <= 0 or info.get('exists') is not True:
        return out('not_ready', 'window_not_ready', info)
    if width <= 0 or height <= 0 or not supported_size((width, height)):
        return out('not_ready', 'size_not_ready', info)
    if info.get('foreground') is not True:
        return out('not_ready', 'foreground_not_ready', info)
    if info.get('elevated') is False:
        return out('stop', 'agent_not_elevated', info)
    return out('ready', info, info)


def _auto_entry_focus_request(adapter, info, session_id, *, state, now, trace, stop_fn=None, deadline=None):
    """Bounded native-front request for explicit startup; never input/window close.

    First negotiate ok_focus_capabilities; old/stock agents stop safely and native
    front is never sent to them because native _clear has destructive side effects.
    For our policy, send native protocol 'front' for the exact agent session/hwnd;
    the agent locally subclasses native Input, overrides only _clear to no-side-effect,
    and reuses native bring_to_front/retry. Acceptance is not recovery proof: fresh
    window_info/ok_probe and fresh frame are required.
    """
    if not state.get('enabled') or not isinstance(info, dict):
        return False
    _auto_entry_time_check(stop_fn, deadline, 'focus_request_before')
    hwnd = int(info.get('hwnd') or 0)
    if hwnd <= 0 or info.get('exists') is not True or info.get('session') != session_id:
        return False
    if state.get('hwnd') is not None and state['hwnd'] != hwnd:
        state['identity_changed'] = True
        raise _AutoEntryAbort('identity_changed', 'focus_identity')
    state['hwnd'] = hwnd
    if info.get('foreground') is True:
        return False
    last = state.get('last_rpc_at')
    if last is not None:
        backoff = AUTO_ENTRY_FOCUS_BACKOFF[min(max(state.get('requests', 0) - 1, 0),
                                               len(AUTO_ENTRY_FOCUS_BACKOFF) - 1)]
        if now - last < backoff:
            return False
    if state.get('requests', 0) >= AUTO_ENTRY_FOCUS_MAX_ATTEMPTS:
        return False
    state['requests'] = state.get('requests', 0) + 1
    state['last_rpc_at'] = now
    trace['focus_requests'] = state['requests']
    # Native-first: ask our wrapped agent which foreground policy is installed.
    # Stock/old agents return unknown-command here; never send them native 'front'
    # because their Input._clear may close dialogs or synthesize Alt input.
    if not state.get('native_ready'):
        try:
            caps = adapter.client.call('ok_focus_capabilities')
        except Exception:
            caps = None
        _auto_entry_time_check(stop_fn, deadline, 'focus_capability_after')
        if not (isinstance(caps, dict) and caps.get('ok') is True
                and caps.get('command') == 'front'
                and caps.get('focus_policy') == AUTO_ENTRY_FOCUS_POLICY
                and caps.get('session') == session_id):
            state['last_ok'] = False
            state['last_reason'] = 'native_front_unsupported'
            state['native_unsupported'] = True
            trace['focus_last_ok'] = False
            trace['focus_native_supported'] = False
            _title_event(adapter, 'auto_entry_focus_request', attempt=state['requests'],
                         accepted=False, reason='native_front_unsupported', foreground_ready=False)
            raise _AutoEntryAbort('stopped', 'native_front_unsupported')
        state['native_ready'] = True
        trace['focus_native_supported'] = True
    try:
        reply = adapter.client.call('front', hwnd=hwnd, session=session_id)
    except Exception:
        reply = None
    _auto_entry_time_check(stop_fn, deadline, 'focus_request_after')
    if not isinstance(reply, dict):
        state['last_ok'] = False
        state['last_reason'] = 'rpc_failed'
        trace['focus_last_ok'] = False
        _title_event(adapter, 'auto_entry_focus_request', attempt=state['requests'],
                     accepted=False, reason='rpc_failed', foreground_ready=False)
        return True
    reason = reply.get('reason')
    if reason in ('untrusted_session', 'safety_stop_latched', 'manual_input',
                  'manual_state_unknown', 'cancelled_or_latched'):
        state['last_ok'] = False
        state['last_reason'] = reason
        trace['focus_last_ok'] = False
        _title_event(adapter, 'auto_entry_focus_request', attempt=state['requests'],
                     accepted=False, reason=reason, foreground_ready=False)
        raise _AutoEntryAbort('stopped', 'focus_request')
    if reason in ('ambiguous_or_identity_changed', 'identity_changed', 'identity_unknown',
                  'window_not_ready', 'native_front_unsupported'):
        state['last_ok'] = False
        state['last_reason'] = reason
        trace['focus_last_ok'] = False
        _title_event(adapter, 'auto_entry_focus_request', attempt=state['requests'],
                     accepted=False, reason=reason, foreground_ready=False)
        raise _AutoEntryAbort('identity_changed', 'focus_identity')
    raw_pid, raw_hwnd = reply.get('game_pid'), reply.get('hwnd')
    try:
        game_pid = int(raw_pid) if not isinstance(raw_pid, bool) and raw_pid is not None else 0
        reply_hwnd = int(raw_hwnd) if not isinstance(raw_hwnd, bool) and raw_hwnd is not None else 0
    except (TypeError, ValueError, OverflowError):
        game_pid = reply_hwnd = 0
    if reply.get('focused') is True and reply_hwnd != hwnd:
        raise _AutoEntryAbort('identity_changed', 'focus_identity')
    if game_pid > 0:
        previous_pid = state.get('game_pid')
        if previous_pid is not None and previous_pid != game_pid:
            raise _AutoEntryAbort('identity_changed', 'focus_identity')
        state['game_pid'] = game_pid
    accepted = bool(reply.get('ok') is True and reply.get('focused') is True
                    and reply_hwnd == hwnd and game_pid > 0)
    state['last_ok'] = accepted
    state['last_reason'] = None if accepted else (reason or 'foreground_request_not_confirmed')
    trace['focus_last_ok'] = accepted
    _title_event(adapter, 'auto_entry_focus_request', attempt=state['requests'],
                 accepted=accepted, reason=state.get('last_reason'), foreground_ready=False)
    return True


def _auto_entry_guard(adapter, bound, session_id, stop_fn, *, deadline=None):
    _auto_entry_time_check(stop_fn, deadline, 'guard_before_probe')
    if stop_fn is not None and stop_fn():
        raise RuntimeError('子会话自动进入已取消。')
    try:
        probe = adapter.client.call('ok_probe')
    except Exception:
        raise RuntimeError('子会话自动进入探针失败。') from None
    # A slow probe must not authorize a click/continue after the absolute deadline or cancel.
    _auto_entry_time_check(stop_fn, deadline, 'guard_after_probe')
    if not isinstance(probe, dict) or probe.get('error'):
        raise RuntimeError('子会话自动进入状态未知。')
    try:
        pid, hwnd, session = int(probe.get('game_pid') or 0), int(probe.get('hwnd') or 0), int(probe.get('session') or -1)
    except (TypeError, ValueError, OverflowError):
        raise RuntimeError('子会话自动进入身份未知。') from None
    if bound is None or (pid, hwnd) != bound or (session_id is not None and session != session_id):
        raise RuntimeError('子会话自动进入窗口或会话已变化。')
    _auto_entry_time_check(stop_fn, deadline, 'guard_after_identity')
    return probe


def _run_auto_enter_world(adapter, frame_reader, ocr_fn, features, stop_fn=None, *,
                          session_id=None, interval=AUTO_ENTRY_INTERVAL, poll=AUTO_ENTRY_POLL,
                          timeout=AUTO_ENTRY_TIMEOUT, hud_timeout=AUTO_ENTRY_HUD_TIMEOUT,
                          focus_enabled=False):
    """Startup entry with absolute caps; explicit-start focus and fresh-frame recovery.

    focus_enabled is passed only by the explicit manual-Start/task auto-entry worker.
    Direct callers and ordinary task input never request focus.
    """
    global _AUTO_ENTRY_ACTIVE_ADAPTER
    trace = {'code': 'starting', 'clicks': [], 'target_center': None, 'prompt_seen': False,
             'title_frames': 0, 'frames': 0, 'zero_input_world': False, 'diag_samples': 0,
             'focus_enabled': bool(focus_enabled), 'focus_requests': 0, 'focus_native_supported': None}
    with _AUTO_ENTRY_LOCK:
        if _AUTO_ENTRY_ACTIVE_ADAPTER is not None or getattr(adapter, '_ok_auto_entry_active', False):
            trace['code'] = 'busy'
            return False
        _AUTO_ENTRY_ACTIVE_ADAPTER = adapter
        adapter._ok_auto_entry_active = True
        done_event = getattr(adapter, '_ok_auto_entry_done', None)
        if done_event is not None:
            done_event.clear()
        adapter._ok_auto_entry_last_trace = trace
    started = time.monotonic()
    deadline = started + timeout
    driver = None
    bound = None
    last_click_at = None
    input_stopped = False
    last_diag_at = None
    last_diag_sig = None
    ready_wait_started = None
    ready_wait_reason = None
    ready_wait_logged_at = None
    brightness_last = None
    brightness_samples = 0
    recovery_prompt_gate = False
    ready_timeout_reported = False
    ready_recovery_until = None
    # Bounded foreground restore is opt-in only for the explicit startup worker.
    focus_state = {'enabled': bool(focus_enabled), 'hwnd': None, 'requests': 0, 'last_rpc_at': None,
                   'game_pid': None, 'native_ready': False, 'last_ok': False, 'last_reason': None}

    frame_identity = None

    def ready_wait_expired(now, *, reason=None, brightness=None, is_title=None, prompt_ready=False, stage='ready_wait'):
        """Absolute ready cap with one bounded read-only recovery grace for explicit startup.

        Returns True only when the caller must give up. A timeout is reported
        once; explicit startup may continue for AUTO_ENTRY_RECOVERY_GRACE to
        observe a fresh foreground + probe + frame, then final timeout stops.
        No OCR/prompt latch from before recovery may authorize input.
        """
        nonlocal ready_timeout_reported, ready_recovery_until
        if ready_wait_started is None:
            return False
        elapsed = now - ready_wait_started
        if elapsed < AUTO_ENTRY_READY_TIMEOUT:
            return False
        timed_reason = reason or ready_wait_reason or 'foreground_not_ready'
        if focus_enabled and not ready_timeout_reported:
            ready_timeout_reported = True
            ready_recovery_until = now + AUTO_ENTRY_RECOVERY_GRACE
            trace.update(ready_wait_timed_out=True, ready_wait_s=round(elapsed, 3), detail=timed_reason,
                         deadline_stage=stage, timeout_recovery_bounded=True)
            _title_event(adapter, 'auto_entry_not_ready_timeout', reason=timed_reason,
                         waited_s=round(elapsed, 3), timeout_s=float(AUTO_ENTRY_READY_TIMEOUT),
                         brightness=brightness, is_title=is_title, prompt_ready=bool(prompt_ready),
                         foreground_ready=False, elapsed_s=round(now - started, 3))
            return False
        if focus_enabled and ready_recovery_until is not None and now < ready_recovery_until:
            return False
        if focus_enabled:
            trace.update(ready_wait_timed_out=True, ready_wait_s=round(elapsed, 3), detail=timed_reason,
                         deadline_stage=stage, recovery_timed_out=True)
            _title_event(adapter, 'auto_entry_not_ready_timeout', reason=timed_reason,
                         waited_s=round(elapsed, 3), timeout_s=float(AUTO_ENTRY_READY_TIMEOUT),
                         brightness=brightness, is_title=is_title, prompt_ready=bool(prompt_ready),
                         foreground_ready=False, elapsed_s=round(now - started, 3))
            return True
        # Direct/legacy callers without explicit-start focus keep original strict timeout.
        trace.update(ready_wait_timed_out=True, ready_wait_s=round(elapsed, 3), detail=timed_reason,
                     deadline_stage=stage, timeout_recovery_bounded=False)
        _title_event(adapter, 'auto_entry_not_ready_timeout', reason=timed_reason,
                     waited_s=round(elapsed, 3), timeout_s=float(AUTO_ENTRY_READY_TIMEOUT),
                     brightness=brightness, is_title=is_title, prompt_ready=bool(prompt_ready),
                     foreground_ready=False, elapsed_s=round(now - started, 3))
        return True

    def check_probe_stop(stage, sample):
        detail = None
        if sample.get('safety_stop'):
            detail = 'safety_stop_latched'
        elif F10_VK in (sample.get('down') or ()) or _f10_pressed():
            detail = 'f10'
        if detail:
            trace.update(fail_stage=stage, detail=detail, error_type='probe_state')
            raise _AutoEntryAbort('stopped', stage)

    def verify_frame_identity(stage, *, readonly_hud=False):
        nonlocal frame_identity, ready_timeout_reported
        # window_info is non-latching. Never call ok_probe on an occluded
        # window: such samples are diagnostics only until fresh recovery.
        status, info, raw_info = _auto_entry_window_preflight(adapter, session_id, trace, return_info=True)
        _auto_entry_time_check(stop_fn, deadline, 'preflight')
        if (focus_enabled and isinstance(raw_info, dict)
                and raw_info.get('session') == session_id):
            observed_hwnd = int(raw_info.get('hwnd') or 0)
            if observed_hwnd > 0 and focus_state.get('hwnd') not in (None, observed_hwnd):
                raise _AutoEntryAbort('identity_changed', 'preflight_identity')
        wait_now = time.monotonic()
        if ready_wait_expired(wait_now, reason=ready_wait_reason, stage='ready_wait_after_preflight'):
            raise _AutoEntryAbort('driver_not_ready_readonly', 'ready_wait_after_preflight')
        check_probe_stop(stage, raw_info or {})
        if (readonly_hud and status == 'not_ready' and info == 'foreground_not_ready'
                and frame_identity is not None and raw_info.get('elevated') is True):
            if (int(raw_info['hwnd']) != frame_identity[1]
                    or int(raw_info.get('game_pid', frame_identity[0])) != frame_identity[0]):
                raise _AutoEntryAbort('identity_changed', stage)
            # Discard the sample. Only a fresh foreground frame may prove success.
            trace['hud_foreground_wait_stage'] = stage
            return False
        if status == 'not_ready' and frame_identity is None:
            trace['driver_not_ready_reason'] = info
            if (focus_enabled and info == 'foreground_not_ready'
                    and isinstance(raw_info, dict) and raw_info.get('elevated') is True
                    and session_id is not None and raw_info.get('session') == session_id):
                _auto_entry_focus_request(adapter, raw_info, session_id, state=focus_state,
                                          now=time.monotonic(), trace=trace, stop_fn=stop_fn, deadline=deadline)
            return False
        if status in ('stop', 'not_ready'):
            trace.update(fail_stage='preflight', detail=info)
            _title_event(adapter, 'auto_entry_error', stage='preflight', error_type='preflight', detail=info)
            raise _AutoEntryAbort('identity_changed' if frame_identity or info == 'identity_changed' else 'stopped', stage)
        trace['stage'] = 'identity_probe'
        probe = adapter.client.call('ok_probe')
        _auto_entry_time_check(stop_fn, deadline, 'identity_probe')
        try:
            current = (int(probe['game_pid']), int(probe['hwnd']))
            session = int(probe['session'])
        except (TypeError, KeyError, ValueError, OverflowError):
            raise _AutoEntryAbort('identity_unknown', stage) from None
        if probe.get('error') or min(current) <= 0:
            raise _AutoEntryAbort('identity_unknown', stage)
        if ((session_id is not None and session != session_id)
                or (status == 'ready' and int(info['hwnd']) != current[1])
                or (frame_identity is not None and current != frame_identity)):
            raise _AutoEntryAbort('identity_changed', stage)
        if focus_enabled and frame_identity is None:
            # Restored foreground is only accepted for the exact identity the
            # bounded request named; never switch to another game/PID/window.
            if focus_state.get('hwnd') is not None and current[1] != focus_state['hwnd']:
                raise _AutoEntryAbort('identity_changed', stage)
            if focus_state.get('game_pid') is not None and current[0] != focus_state['game_pid']:
                raise _AutoEntryAbort('identity_changed', stage)
            focus_state['hwnd'] = current[1]
            focus_state['game_pid'] = current[0]
        check_probe_stop(stage, probe)
        if probe.get('foreground') is False or probe.get('occluded'):
            trace.update(fail_stage=stage, detail='foreground_lost', error_type='probe_state')
            raise _AutoEntryAbort('stopped', stage)
        frame_identity = current
        return True
    def world_confirmed_strict(frame, stage):
        _auto_entry_time_check(stop_fn, deadline, stage)
        confirmed = _auto_entry_world_confirmed(frame, features, ocr_fn)
        _auto_entry_time_check(stop_fn, deadline, stage + '_result')
        return verify_frame_identity(stage, readonly_hud=True) and confirmed

    try:
        while time.monotonic() < deadline:
            if stop_fn is not None and stop_fn():
                trace['code'] = 'cancelled'
                return False
            if not verify_frame_identity('before_frame'):
                now = time.monotonic()
                reason = trace['driver_not_ready_reason']
                if ready_wait_started is None:
                    ready_wait_started = now
                    trace['ready_wait_seen'] = True
                    event = 'auto_entry_foreground_wait'
                elif reason != ready_wait_reason:
                    event = 'auto_entry_foreground_wait'
                elif now - ready_wait_logged_at >= 15.0:
                    event = 'auto_entry_foreground_waiting'
                else:
                    event = None
                if event:
                    _title_event(adapter, event, reason=reason, waited_s=round(now - ready_wait_started, 3),
                                 timeout_s=float(AUTO_ENTRY_READY_TIMEOUT), foreground_ready=False,
                                 prompt_ready=False, elapsed_s=round(now - started, 3))
                    ready_wait_logged_at = now
                    ready_wait_reason = reason
                trace['code'] = 'driver_not_ready_readonly'
                time.sleep(poll)
                continue
            frame = normalize_frame(frame_reader())
            _auto_entry_time_check(stop_fn, deadline, 'frame_reader')
            verify_frame_identity('after_frame')
            if frame is None:
                if input_stopped:
                    time.sleep(poll); continue
                if last_click_at is not None or trace['prompt_seen']:
                    input_stopped = True
                    trace['code'] = 'no_frame_hud_verify_readonly'
                    break
                time.sleep(poll); continue
            trace['frames'] += 1
            if input_stopped:
                if world_confirmed_strict(frame, 'input_stopped_world'):
                    trace['code'] = 'world_hud_confirmed'
                    return True
                time.sleep(poll); continue
            try:
                boxes = ocr_fn(frame)
            except Exception:
                _auto_entry_time_check(stop_fn, deadline, 'ocr_error')
                verify_frame_identity('ocr_error')
                trace['code'] = 'auto_entry_ocr_error'
                time.sleep(poll)
                continue
            _auto_entry_time_check(stop_fn, deadline, 'ocr')
            state = _auto_entry_title_state(boxes)
            verify_frame_identity('after_ocr')
            diag_now = time.monotonic()
            brightness = _auto_entry_frame_brightness(frame)
            if (brightness is not None and brightness_samples < 32
                    and (brightness_last is None or abs(brightness - brightness_last) >= AUTO_ENTRY_BRIGHTNESS_DELTA)):
                _title_event(adapter, 'auto_entry_brightness_diag', brightness=brightness,
                             delta=None if brightness_last is None else round(brightness - brightness_last, 3),
                             shape=list(getattr(frame, 'shape', ()) or ()), is_title=state['is_title'],
                             prompt_ready=state['prompt_ready'], unknown=state['unknown'],
                             elapsed_s=round(diag_now - started, 3))
                trace['brightness_last'] = brightness
                trace['brightness_samples'] = brightness_samples + 1
                brightness_last = brightness
                brightness_samples += 1
            diag_sig = (state['is_title'], state['prompt_ready'], state['invalid_prompt'], state['unknown'],
                        state['ignored_noise'] > 0, tuple(sorted(state['categories'].items())))
            if ((last_diag_at is None or diag_now - last_diag_at >= AUTO_ENTRY_DIAG_INTERVAL or diag_sig != last_diag_sig)
                    and trace['diag_samples'] < 60):
                reason = ('title_prompt_ready' if state['is_title'] and state['prompt_ready'] else
                          'title_static' if state['is_title'] else
                          'invalid_prompt' if state['invalid_prompt'] else
                          'central_unknown_or_popup' if state['unknown'] else 'waiting_or_non_title')
                diag = {'shape': list(getattr(frame, 'shape', ()) or ()), 'boxes': len(boxes),
                        'categories': state['categories'], 'ignored_noise': state['ignored_noise'],
                        'is_title': state['is_title'], 'prompt_ready': state['prompt_ready'],
                        'invalid_prompt': state['invalid_prompt'], 'unknown': state['unknown'], 'reason': reason,
                        'brightness': brightness}
                trace['diag'] = diag
                trace['diag_samples'] += 1
                _title_event(adapter, 'auto_entry_frame_diag', **diag)
                last_diag_at = diag_now
                last_diag_sig = diag_sig
            if state['prompt_ready']:
                trace['prompt_seen'] = True
            _auto_entry_time_check(stop_fn, deadline, 'state_diag')
            if state['is_title']:
                trace['title_frames'] += 1
                if recovery_prompt_gate and not state['prompt_ready']:
                    trace['code'] = 'awaiting_prompt_after_recovery'
                    trace['recovery_gate'] = 'prompt_not_ready'
                    time.sleep(poll)
                    continue
                if recovery_prompt_gate and state['prompt_ready']:
                    recovery_prompt_gate = False
                    trace['recovery_gate'] = 'fresh_prompt_ready'
                if trace['prompt_seen'] and not state['prompt_ready'] and ready_wait_started is None:
                    # While a readiness wait is active the latch belongs to an old/stale
                    # frame; only recovery preflight may decide whether prompt vanished.
                    input_stopped = True
                    trace['code'] = 'prompt_disappeared_hud_verify'
                    break
                now = time.monotonic()
                if last_click_at is None or now - last_click_at >= interval:
                    if stop_fn is not None and stop_fn():
                        trace['code'] = 'cancelled'; return False
                    if bound is None:
                        trace['stage'] = 'preflight'
                        ready_status, ready_info, ready_raw = _auto_entry_window_preflight(adapter, session_id, trace, return_info=True)
                        _auto_entry_time_check(stop_fn, deadline, 'preflight')
                        wait_now = time.monotonic()
                        # Absolute ready-wait deadline applies after any slow window_info.
                        timed_reason = ready_info if ready_status == 'not_ready' else (ready_wait_reason or ready_info)
                        if ready_wait_expired(wait_now, reason=timed_reason, brightness=brightness,
                                              is_title=bool(state['is_title']), prompt_ready=bool(state['prompt_ready']),
                                              stage='ready_wait_after_preflight'):
                            trace['code'] = 'driver_not_ready_readonly'
                            trace['driver_not_ready_reason'] = timed_reason
                            return False
                        if (ready_status == 'not_ready' and focus_enabled
                                and isinstance(ready_raw, dict) and ready_raw.get('elevated') is True
                                and session_id is not None and ready_raw.get('session') == session_id):
                            _auto_entry_focus_request(adapter, ready_raw, session_id, state=focus_state,
                                                      now=wait_now, trace=trace, stop_fn=stop_fn, deadline=deadline)
                        if ready_status == 'not_ready':
                            wait_now = time.monotonic()
                            if ready_wait_started is None:
                                ready_wait_started = wait_now
                                ready_wait_reason = ready_info
                                ready_wait_logged_at = wait_now
                                trace['ready_wait_seen'] = True
                                _title_event(adapter, 'auto_entry_foreground_wait', reason=ready_info,
                                             waited_s=0.0, timeout_s=float(AUTO_ENTRY_READY_TIMEOUT),
                                             brightness=brightness, is_title=True,
                                             prompt_ready=bool(state['prompt_ready']), foreground_ready=False,
                                             elapsed_s=round(wait_now - started, 3))
                            elif ready_info != ready_wait_reason:
                                _title_event(adapter, 'auto_entry_foreground_wait', reason=ready_info,
                                             previous_reason=ready_wait_reason,
                                             waited_s=round(wait_now - ready_wait_started, 3),
                                             timeout_s=float(AUTO_ENTRY_READY_TIMEOUT), brightness=brightness,
                                             is_title=True, prompt_ready=bool(state['prompt_ready']),
                                             foreground_ready=False, elapsed_s=round(wait_now - started, 3))
                                ready_wait_reason = ready_info
                                ready_wait_logged_at = wait_now
                            elif ready_wait_logged_at is None or wait_now - ready_wait_logged_at >= 15.0:
                                _title_event(adapter, 'auto_entry_foreground_waiting', reason=ready_info,
                                             waited_s=round(wait_now - ready_wait_started, 3),
                                             remaining_s=round(max(0.0, AUTO_ENTRY_READY_TIMEOUT - (wait_now - ready_wait_started)), 3),
                                             timeout_s=float(AUTO_ENTRY_READY_TIMEOUT), brightness=brightness,
                                             is_title=True, prompt_ready=bool(state['prompt_ready']),
                                             foreground_ready=False, elapsed_s=round(wait_now - started, 3))
                                ready_wait_logged_at = wait_now
                            trace['code'] = 'driver_not_ready_readonly'
                            trace['driver_not_ready_reason'] = ready_info
                            trace['ready_wait_s'] = round(wait_now - ready_wait_started, 3)
                            trace['brightness_last'] = brightness if brightness is not None else trace.get('brightness_last')
                            if ready_wait_expired(wait_now, reason=ready_info, brightness=brightness,
                                                  is_title=True, prompt_ready=bool(state['prompt_ready']),
                                                  stage='ready_wait_after_preflight'):
                                trace['code'] = 'driver_not_ready_readonly'
                                trace['driver_not_ready_reason'] = ready_info
                                return False
                            time.sleep(poll)
                            continue
                        if ready_status == 'stop':
                            trace['code'] = 'identity_changed' if ready_info == 'identity_changed' else 'stopped'
                            trace['fail_stage'] = 'preflight'
                            trace['detail'] = ready_info
                            _title_event(adapter, 'auto_entry_error', stage='preflight', error_type='preflight', detail=ready_info)
                            return False
                        if ready_wait_started is not None:
                            recovered_after = round(wait_now - ready_wait_started, 3)
                            stale_prompt = bool(state['prompt_ready'])
                            trace['ready_wait_total_s'] = round(float(trace.get('ready_wait_total_s') or 0.0) + recovered_after, 3)
                            trace['recovered_prompt_ready'] = stale_prompt
                            trace['recovery_frame_discarded'] = True
                            # R2: the frame that was already parsed before/while readiness was
                            # being confirmed is stale even if OCR says prompt_ready. Discard it,
                            # reset any prompt latch from it, and require a newly collected frame.
                            _title_event(adapter, 'auto_entry_foreground_recovered', waited_s=recovered_after,
                                         previous_reason=ready_wait_reason, timeout_s=float(AUTO_ENTRY_READY_TIMEOUT),
                                         brightness=brightness, is_title=bool(state['is_title']),
                                         prompt_ready=stale_prompt, foreground_ready=True,
                                         fresh_frame=False, click_allowed=False, discarded=True,
                                         elapsed_s=round(time.monotonic() - started, 3))
                            trace['prompt_seen'] = False
                            ready_wait_started = None
                            ready_wait_reason = None
                            recovery_prompt_gate = True
                            trace['code'] = 'awaiting_fresh_frame_after_recovery'
                            trace['recovery_gate'] = 'frame_discarded'
                            time.sleep(poll)
                            continue
                        trace['stage'] = 'identity_probe'
                        probe = adapter.client.call('ok_probe')
                        _auto_entry_time_check(stop_fn, deadline, 'identity_probe')
                        if not isinstance(probe, dict) or probe.get('error'):
                            trace['code'] = 'identity_unknown'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'probe_rejected'; trace['error_type'] = 'probe_state'; return False
                        try:
                            pid, hwnd, session = int(probe.get('game_pid') or 0), int(probe.get('hwnd') or 0), int(probe.get('session') or -1)
                        except Exception:
                            trace['code'] = 'identity_unknown'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'identity_invalid'; trace['error_type'] = 'probe_state'; return False
                        if pid <= 0 or hwnd <= 0 or (session_id is not None and session != session_id):
                            trace['code'] = 'identity_unknown'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'identity_invalid'; trace['error_type'] = 'probe_state'; return False
                        down = probe.get('down') or []
                        if probe.get('safety_stop'):
                            trace['code'] = 'stopped'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'safety_stop_latched'; trace['error_type'] = 'probe_state'
                            _title_event(adapter, 'auto_entry_error', stage='identity_probe', error_type='probe', detail='safety_stop_latched')
                            return False
                        if F10_VK in down:
                            trace['code'] = 'stopped'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'f10'; trace['error_type'] = 'probe_state'; return False
                        if down:
                            trace['code'] = 'stopped'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'manual_input'; trace['error_type'] = 'probe_state'; return False
                        if probe.get('foreground') is not True:
                            trace['code'] = 'stopped'; trace['fail_stage'] = 'identity_probe'; trace['detail'] = 'foreground_lost'; trace['error_type'] = 'probe_state'; return False
                        if (pid, hwnd) != frame_identity:
                            raise _AutoEntryAbort('identity_changed', 'identity_probe')
                        bound = (pid, hwnd)
                        if driver is None:
                            trace['stage'] = 'driver_init'
                            driver = adapter._new(False)
                            _auto_entry_time_check(stop_fn, deadline, 'driver_init')
                        trace['stage'] = 'identity_verify'
                        identity = getattr(driver, 'identity', None)
                        if identity is None or (identity.pid, identity.hwnd) != bound:
                            trace['code'] = 'identity_changed'; trace['fail_stage'] = 'identity_verify'; trace['detail'] = 'identity_changed'; return False
                        width, height = getattr(driver, 'size', (0, 0))
                        if width <= 0 or height <= 0:
                            trace['code'] = 'invalid_size'; trace['fail_stage'] = 'identity_verify'; trace['detail'] = 'invalid_size'; return False
                        trace['target_center'] = [round(AUTO_ENTRY_CENTER[0] * width / 1920), round(AUTO_ENTRY_CENTER[1] * height / 1080)]
                        _auto_entry_time_check(stop_fn, deadline, 'identity_verify')
                    trace['stage'] = 'click'
                    _auto_entry_guard(adapter, bound, session_id, stop_fn, deadline=deadline)
                    guard = lambda: _auto_entry_guard(adapter, bound, session_id, stop_fn, deadline=deadline)
                    driver.click_client(AUTO_ENTRY_ACTION, AUTO_ENTRY_CENTER, guard)
                    _auto_entry_time_check(stop_fn, deadline, 'after_click')
                    last_click_at = time.monotonic()
                    trace['clicks'].append({'at': round(last_click_at - started, 3), 'center': list(trace['target_center']),
                                            'prompt': bool(state['prompt_ready'])})
                time.sleep(min(poll, max(0.0, interval - (time.monotonic() - last_click_at)) if last_click_at is not None else poll))
                continue
            # Non-title frames while readiness wait is active: preflight read-only.
            # If ready, discard this frame too and require a newly read frame.
            if ready_wait_started is not None and not state['is_title']:
                trace['stage'] = 'recovery_preflight_nontitle'
                ready_status, ready_info, ready_raw = _auto_entry_window_preflight(adapter, session_id, trace, return_info=True)
                _auto_entry_time_check(stop_fn, deadline, 'preflight_nontitle')
                wait_now = time.monotonic()
                timed_reason = ready_info if ready_status == 'not_ready' else (ready_wait_reason or ready_info)
                if ready_wait_expired(wait_now, reason=timed_reason, brightness=brightness,
                                      is_title=False, prompt_ready=bool(state['prompt_ready']),
                                      stage='ready_wait_after_preflight_nontitle'):
                    trace['code'] = 'driver_not_ready_readonly'
                    trace['driver_not_ready_reason'] = timed_reason
                    return False
                if ready_status == 'stop':
                    trace['code'] = 'identity_changed' if ready_info == 'identity_changed' else 'stopped'
                    trace['fail_stage'] = 'preflight_nontitle'
                    trace['detail'] = ready_info
                    _title_event(adapter, 'auto_entry_error', stage='preflight_nontitle', error_type='preflight', detail=ready_info)
                    return False
                if ready_status == 'ready':
                    recovered_after = round(wait_now - ready_wait_started, 3)
                    trace['ready_wait_total_s'] = round(float(trace.get('ready_wait_total_s') or 0.0) + recovered_after, 3)
                    trace['recovered_prompt_ready'] = bool(state['prompt_ready'])
                    trace['recovery_frame_discarded'] = True
                    _title_event(adapter, 'auto_entry_foreground_recovered', waited_s=recovered_after,
                                 previous_reason=ready_wait_reason, timeout_s=float(AUTO_ENTRY_READY_TIMEOUT),
                                 brightness=brightness, is_title=False, prompt_ready=bool(state['prompt_ready']),
                                 foreground_ready=True, fresh_frame=False, click_allowed=False, discarded=True,
                                 elapsed_s=round(time.monotonic() - started, 3))
                    trace['prompt_seen'] = False
                    ready_wait_started = None
                    ready_wait_reason = None
                    recovery_prompt_gate = True
                    trace['code'] = 'awaiting_fresh_frame_after_recovery'
                    trace['recovery_gate'] = 'frame_discarded'
                    time.sleep(poll)
                    continue
                if (ready_status == 'not_ready' and focus_enabled
                        and isinstance(ready_raw, dict) and ready_raw.get('elevated') is True
                        and session_id is not None and ready_raw.get('session') == session_id):
                    _auto_entry_focus_request(adapter, ready_raw, session_id, state=focus_state,
                                              now=wait_now, trace=trace, stop_fn=stop_fn, deadline=deadline)
                trace['code'] = 'driver_not_ready_readonly'
                trace['driver_not_ready_reason'] = ready_info
                trace['ready_wait_s'] = round(wait_now - ready_wait_started, 3)
                time.sleep(poll)
                continue
            # Non-title frames.
            if last_click_at is not None or trace['prompt_seen'] or input_stopped:

                input_stopped = True
                trace['code'] = 'transition_or_unknown_hud_verify' if state['unknown'] else 'prompt_disappeared_hud_verify'
                if state['unknown']:
                    trace['code'] = 'transition_unknown_readonly'
                if world_confirmed_strict(frame, 'transition_world'):
                    trace['code'] = 'world_hud_confirmed'
                    return True
                break
            # Before any input: already-world needs zero input; shader/loading/unknown just wait read-only.
            if world_confirmed_strict(frame, 'already_world'):
                trace['code'] = 'already_world_zero_input'; trace['zero_input_world'] = True
                return True
            time.sleep(poll)
        else:
            trace['code'] = 'timeout_waiting_title'
            return False
        # Input is now permanently stopped. Independent read-only HUD confirmation; never click again.
        hud_started = time.monotonic()
        hud_deadline = min(deadline, hud_started + min(hud_timeout, AUTO_ENTRY_HUD_TIMEOUT))
        hud_timeout = max(0.0, hud_deadline - hud_started)
        hud_stats = {'frames': 0, 'empty_frames': 0, 'invalid_frames': 0, 'read_errors': 0,
                     'template_confirmed': 0, 'ocr_confirmed': 0, 'template_unavailable': 0,
                     'template_error': 0, 'ocr_failed': 0, 'evidence_insufficient': 0}
        hud_last_diag = None
        hud_last_logged_at = None
        hud_last_sig = None
        hud_diag_samples = 0
        trace['hud_budget_s'] = float(hud_timeout)

        def hud_ready(stage):
            if verify_frame_identity(stage, readonly_hud=True):
                return True
            time.sleep(min(poll, max(0.0, hud_deadline - time.monotonic())))
            return False

        while time.monotonic() < hud_deadline:
            if stop_fn is not None and stop_fn():
                trace['code'] = 'cancelled'
                trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
                trace['hud_summary'] = {'outcome': 'cancelled', 'stats': dict(hud_stats), 'last': hud_last_diag,
                                        'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
                _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
                return False
            if not hud_ready('before_hud_frame'):
                continue
            if time.monotonic() >= hud_deadline:
                break
            try:
                frame = normalize_frame(frame_reader())
            except Exception as exc:
                if time.monotonic() < hud_deadline:
                    if not hud_ready('hud_read_error'):
                        continue
                hud_stats['read_errors'] += 1
                diag = {'reason': 'frame_read_error', 'error_type': type(exc).__name__,
                        'elapsed_s': round(time.monotonic() - hud_started, 3), 'budget_s': float(hud_timeout)}
                hud_last_diag = diag
                trace['hud_diag'] = diag
                if hud_last_logged_at is None or time.monotonic() - hud_last_logged_at >= AUTO_ENTRY_DIAG_INTERVAL:
                    _title_event(adapter, 'auto_entry_hud_diag', **diag)
                    hud_last_logged_at = time.monotonic(); hud_diag_samples += 1
                if stop_fn is not None and stop_fn():
                    trace['code'] = 'cancelled'
                    trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
                    trace['hud_summary'] = {'outcome': 'cancelled', 'stats': dict(hud_stats), 'last': hud_last_diag,
                                            'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
                    _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
                    return False
                if time.monotonic() >= hud_deadline:
                    trace['hud_deadline_stage'] = 'read_error'
                    break
                time.sleep(min(poll, max(0.0, hud_deadline - time.monotonic())))
                continue
            if time.monotonic() < hud_deadline:
                if not hud_ready('after_hud_frame'):
                    continue
            if frame_reader is not None and stop_fn is not None and stop_fn():
                trace['code'] = 'cancelled'
                trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
                trace['hud_summary'] = {'outcome': 'cancelled', 'stats': dict(hud_stats), 'last': hud_last_diag,
                                        'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
                _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
                return False
            if time.monotonic() >= hud_deadline:
                trace['hud_deadline_stage'] = 'frame_reader'
                break
            elapsed = round(time.monotonic() - hud_started, 3)
            hud_deadline_expired = False
            if frame is None:
                hud_stats['empty_frames'] += 1
                probe = {'confirmed': False, 'via': None, 'frame_status': 'empty_frame', 'template_status': 'not_checked',
                         'template_hits': {}, 'template_missing': [], 'template_error_type': None,
                         'ocr_status': 'not_checked', 'ocr_terms_count': 0, 'ocr_terms': [], 'ocr_boxes': 0,
                         'ocr_error_type': None, 'reason': 'empty_frame'}
            else:
                probe = _auto_entry_world_probe(frame, features, ocr_fn)
                if stop_fn is not None and stop_fn():
                    trace['code'] = 'cancelled'
                    trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
                    trace['hud_summary'] = {'outcome': 'cancelled', 'stats': dict(hud_stats), 'last': hud_last_diag,
                                            'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
                    _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
                    return False
                if time.monotonic() < hud_deadline and not hud_ready('after_hud_probe'):
                    continue
                if time.monotonic() >= hud_deadline:
                    trace['hud_deadline_stage'] = 'probe'
                    probe = dict(probe)
                    probe['confirmed'] = False
                    probe['reason'] = 'deadline_exceeded_after_probe'
                    hud_deadline_expired = True
                if probe.get('frame_status') == 'invalid_frame':
                    hud_stats['invalid_frames'] += 1
                else:
                    hud_stats['frames'] += 1
                if probe.get('confirmed'):
                    hud_stats['template_confirmed' if probe.get('via') == 'template' else 'ocr_confirmed'] += 1
                elif probe.get('reason') in ('template_unavailable', 'template_error', 'ocr_failed'):
                    hud_stats[probe['reason']] += 1
                else:
                    hud_stats['evidence_insufficient'] += 1
            diag = {'elapsed_s': elapsed, 'budget_s': float(hud_timeout), 'frame_status': probe.get('frame_status'),
                    'template_status': probe.get('template_status'), 'template_hits': probe.get('template_hits'),
                    'template_missing': probe.get('template_missing'), 'template_error_type': probe.get('template_error_type'),
                    'ocr_status': probe.get('ocr_status'), 'ocr_terms_count': probe.get('ocr_terms_count'),
                    'ocr_terms': probe.get('ocr_terms'), 'ocr_boxes': probe.get('ocr_boxes'),
                    'ocr_error_type': probe.get('ocr_error_type'), 'reason': probe.get('reason'),
                    'frames': hud_stats['frames'], 'empty_frames': hud_stats['empty_frames'],
                    'invalid_frames': hud_stats['invalid_frames'], 'read_errors': hud_stats['read_errors']}
            hud_last_diag = diag
            trace['hud_diag'] = diag
            sig = (diag['reason'], diag['template_status'], diag['ocr_status'], diag['frame_status'])
            if ((hud_last_logged_at is None or time.monotonic() - hud_last_logged_at >= AUTO_ENTRY_DIAG_INTERVAL or sig != hud_last_sig)
                    and hud_diag_samples < 80):
                _title_event(adapter, 'auto_entry_hud_diag', **diag)
                hud_last_logged_at = time.monotonic(); hud_last_sig = sig; hud_diag_samples += 1
            if hud_deadline_expired:
                break
            if probe.get('confirmed'):
                if stop_fn is not None and stop_fn():
                    trace['code'] = 'cancelled'
                    trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
                    trace['hud_summary'] = {'outcome': 'cancelled', 'stats': dict(hud_stats), 'last': hud_last_diag,
                                            'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
                    _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
                    return False
                if time.monotonic() >= hud_deadline:
                    trace['hud_deadline_stage'] = 'confirm'
                    break
                trace['code'] = 'world_hud_confirmed'
                trace['hud_confirmed_via'] = probe.get('via')
                trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
                trace['hud_summary'] = {'outcome': 'confirmed', 'via': probe.get('via'), 'stats': dict(hud_stats),
                                        'last': hud_last_diag, 'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
                _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
                return True
            time.sleep(min(poll, max(0.0, hud_deadline - time.monotonic())))
        trace['hud_elapsed_s'] = round(time.monotonic() - hud_started, 3)
        trace['hud_summary'] = {'outcome': 'timeout', 'stats': dict(hud_stats), 'last': hud_last_diag,
                                'budget_s': float(hud_timeout), 'elapsed_s': trace['hud_elapsed_s']}
        _title_event(adapter, 'auto_entry_hud_summary', **trace['hud_summary'])
        trace['code'] = 'hud_unconfirmed_readonly'
        return False
    except _AutoEntryAbort as exc:
        trace['code'] = exc.code
        trace['deadline_stage'] = exc.stage
        if exc.code == 'cancelled':
            trace['cancelled_stage'] = exc.stage
        return False
    except Exception as exc:
        trace['code'] = 'stopped'
        trace['reason'] = 'auto_entry_stopped'
        trace['fail_stage'] = trace.get('stage', 'unknown')
        trace['error_type'] = type(exc).__name__
        trace['detail'] = _auto_entry_failure_detail(exc)
        _title_event(adapter, 'auto_entry_error', stage=trace['fail_stage'], error_type=trace['error_type'], detail=trace['detail'])
        return False
    finally:
        if driver is not None:
            try: driver.on_destroy()
            except Exception: pass
        with _AUTO_ENTRY_LOCK:
            if _AUTO_ENTRY_ACTIVE_ADAPTER is adapter:
                _AUTO_ENTRY_ACTIVE_ADAPTER = None
            adapter._ok_auto_entry_active = False
            done_event = getattr(adapter, '_ok_auto_entry_done', None)
            if done_event is not None:
                done_event.set()
        _title_event(adapter, 'auto_entry_trace', trace=trace)


def _authorization_revoked(tab, authorization):
    generation, epoch, manual = authorization
    return (generation != getattr(tab, "_launch_generation", None)
            or epoch != getattr(tab, "_ok_stop_epoch", 0)
            or (manual and (not getattr(tab, "_ok_user_connect", False)
                            or generation != getattr(tab, "_ok_consent_generation", None))))


def _auto_entry_cancelled(tab, session_id, authorization=None):
    if getattr(tab, '_disposed', False):
        return True
    if not getattr(getattr(tab, 'view', None), 'is_connected', False):
        return True
    try:
        from ok.child_session import win_api
        return (win_api.child_session_id() != session_id
                or (authorization is not None and _authorization_revoked(tab, authorization)))
    except Exception:
        return True


def _run_auto_entry_for_session(tab, session_id, client, device_manager=None, executor=None, authorization=None):
    """Resolve the existing child-session adapter/register engines and run the worker read-only/guarded."""
    from ok import og
    dm = device_manager or getattr(tab, 'device_manager', None) or getattr(og, 'device_manager', None)
    if dm is None or client is None:
        return False
    from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
    adapter = getattr(dm, 'interaction', None)
    capture = getattr(dm, 'capture_method', None)
    # Reuse the live adapter: a temporary one would lose click reservations.
    if (not isinstance(adapter, ChildSessionAdapter)
            or not isinstance(capture, ChildSessionCaptureMethod)
            or adapter.capture is not capture or capture.client is not client
            or adapter.client is not client or not dm.uses_child_session()
            or getattr(dm, "_ok_switch_failed", False)):
        return False
    executor = executor or getattr(dm, 'executor', None)
    features = getattr(executor, 'feature_set', None)
    return _run_auto_enter_world(adapter, capture.get_frame,
                                 lambda frame: _auto_entry_ocr(executor, frame), features,
                                 stop_fn=lambda: _auto_entry_cancelled(tab, session_id, authorization), session_id=session_id,
                                 focus_enabled=True)


TITLE_OCR_THRESHOLD = 0.8
TITLE_ENTRY_CENTER = (960, 660)
TITLE_LOAD_TIMEOUT = 300.0
TITLE_STILL_TIMEOUT = 8.0
TITLE_STILL_MIN_FRAMES = 3
TITLE_PENDING_TIMEOUT_MESSAGE = '此前已发送过进入游戏的点击，但等待后仍未确认进入大世界或主菜单；本次没有重复点击，也不会开始任务。请确认游戏已经进入后再运行任务。'
TITLE_PENDING_UNKNOWN_PID_MESSAGE = '此前已发送过进入游戏的点击，但无法确认当前游戏进程；本次没有重复点击，也不会开始任务。请稍后重新运行任务。'
TITLE_WAKE_RETRY_UNKNOWN_PID_MESSAGE = '此前已发送过标题唤醒点击，但无法确认当前游戏进程；本次没有点击，也不会开始任务。请稍后重新运行任务。'
TITLE_WAKE_RETRY_NOT_CONFIRMED_MESSAGE = '此前的标题唤醒点击未确认完成：等待大世界或主菜单超时，或画面仍停留在标题；本次未发送新输入，也不会开始任务。请确认游戏状态后重新运行。'
CHILD_GAME_PATH_ERROR = ('OK_SP_CHILD_GAME_PATH 必须是存在的 ' + GAME_EXE + ' 完整路径；已忽略该设置。'
                         '本机模式不受影响，ChildSession 不会按此路径自动启动游戏。')
TITLE_RPC_ACK_NOT_ACCEPTANCE_MESSAGE = '子会话标题点击 RPC 成功返回不等于已进入游戏；未在限定时间内确认大世界或主菜单，任务已停止，避免在加载画面盲点。'
TITLE_STILL_ON_TITLE_MESSAGE = '子会话标题点击 RPC 成功不等于已进入游戏；画面持续停留在标题，本次不会重复点击，也不会开始任务。'
TITLE_RETURNED_TO_TITLE_MESSAGE = '子会话已短暂出现起始页候选，随后又连续停留在标题；本次不会重复点击，也不会开始任务。'
TITLE_BUTTON_TEXT = ('公告', '设置', '登出', '退出', '修复', '注销')
TITLE_ENTRY_TASKS = ('src.tasks.DailyUnifiedTask', 'src.tasks.ActivityTask',
                     'src.tasks.CombatTask', 'src.tasks.TrainingTask',
                     'src.tasks.HotelTask', 'src.tasks.AutoEstateTask')

TITLE_PROMPT_TEXT = 'CLICKTOSTART'
TITLE_PROMPT_MIN_CONFIDENCE = 0.9
TITLE_PROMPT_WAIT_TIMEOUT = 8.0
TITLE_PROMPT_POLL_SECONDS = 0.25
TITLE_PROMPT_CENTER_TOLERANCE = 8.0
TITLE_PROMPT_MIN_WIDTH = 32.0
TITLE_PROMPT_MIN_HEIGHT = 12.0
TITLE_PROMPT_INTERFERENCE_MARGIN = 4.0
TITLE_PROMPT_REGION = (320.0, 580.0, 1600.0, 940.0)
TITLE_PROMPT_CENTER_REGION = (400.0, 600.0, 1520.0, 930.0)
TITLE_PROMPT_TIMEOUT_MESSAGE = '子会话标题画面尚未确认可交互的 CLICKTOSTART 提示（需连续两张新鲜稳定画面），本次未发送点击，也不会开始任务。'
TITLE_PROMPT_CANCELLED_MESSAGE = '任务已暂停，取消标题进入点击，本次未发送输入。'
TITLE_WAKE_ACTION = 'title_wake'
TITLE_WAKE_TRANSITION = '__title_wake_transition__'
TITLE_WAKE_CONTEXT_MESSAGE = '子会话标题画面已发送一次唤醒点击，但随后仍未确认可交互提示或进入大世界/主菜单；本次不会重复唤醒，也不会追加点击。'
TITLE_WAKE_MENU_TEXTS = ('公告', '设置', '登出', '退出', '修复', '注销')
TITLE_WAKE_TITLE_TEXTS = ('白银之城', '白钱之城', '银之城', '白银城', '钱之城', '银城', 'I之城', 'i之城')
TITLE_WAKE_MENU_REGION = (1760.0, 0.0, 1920.0, 1080.0)
TITLE_WAKE_TITLE_REGION = (600.0, 360.0, 1320.0, 640.0)
TITLE_WAKE_AGE_REGION = (1400.0, 0.0, 1920.0, 260.0)
TITLE_WAKE_LEGAL_REGION = (480.0, 970.0, 1440.0, 1080.0)
TITLE_WAKE_VERSION_REGION = (500.0, 900.0, 1900.0, 1080.0)


def _title_wake_norm(text):
    return ''.join(text.split()).upper().replace('：', ':').replace('（', '(').replace('）', ')')


def _title_wake_classify(name, x, y, width, height):
    """Return an allowed category only for complete copy in its real layout region."""
    text = _title_wake_norm(name)
    def inside(region, wmin, hmin, wmax, hmax):
        left, top, right, bottom = region
        return (x >= left and y >= top and x + width <= right and y + height <= bottom
                and wmin <= width <= wmax and hmin <= height <= hmax)
    if text in TITLE_WAKE_MENU_TEXTS and inside(TITLE_WAKE_MENU_REGION, 24.0, 18.0, 120.0, 80.0):
        return 'menu'
    if text in TITLE_WAKE_TITLE_TEXTS and inside(TITLE_WAKE_TITLE_REGION, 120.0, 50.0, 650.0, 280.0):
        return 'title'
    if inside(TITLE_WAKE_AGE_REGION, 20.0, 14.0, 200.0, 120.0):
        if text == '适龄提示' or re.fullmatch(r'(?:12|16|18)[+-]', text):
            return 'age'
    if inside(TITLE_WAKE_LEGAL_REGION, 200.0, 15.0, 1000.0, 70.0):
        if re.fullmatch(r'批准文号:国新出审\(2025\)2489号出版物号:ISBN978-7-498-16063-8', text):
            return 'legal'
        if re.fullmatch(r'著作权人:上海乐元素世界科技有限公司出版单位:?上海双盟网络科技有限公司', text):
            return 'legal'
    if inside(TITLE_WAKE_VERSION_REGION, 100.0, 15.0, 700.0, 80.0) and re.fullmatch(r'版本号:?1\.0\.0\.36', text):
        return 'version'
    return None


def _title_wake_ready(evidence):
    """True only for an explicit, safe, unwoken static title frame (no prompt candidate)."""
    if not isinstance(evidence, dict) or not evidence.get('recognized'):
        return False
    if evidence.get('prompt_ready') or evidence.get('prompt_candidates', 0) != 0:
        return False
    if evidence.get('popup') or evidence.get('occluded') or evidence.get('unknown_ui'):
        return False
    if evidence.get('wake_target_clear') is False:
        return False
    if 'wake_ready' in evidence:
        return evidence.get('wake_ready') is True
    right, diagnostics = _title_number(evidence.get('right_edge')), _title_number(evidence.get('diagnostics'))
    title = _title_number(evidence.get('title_hits', 0)) or 0
    if right is None or diagnostics is None:
        return False
    return right >= 2 and diagnostics >= 1 and (title >= 1 or right >= 3)


def _title_wake_from_boxes(boxes, prompt, target):
    result = {'wake_ready': False, 'wake_reason': 'not_static_title', 'wake_target_clear': False}
    tx, ty = target
    categories = Counter()
    for item in boxes:
        name = getattr(item, 'name', None)
        if not isinstance(name, str) or not name.strip():
            continue
        geometry = [_title_number(getattr(item, key, None)) for key in ('x', 'y', 'width', 'height')]
        if any(value is None for value in geometry):
            result['wake_reason'] = 'geometry_unknown'
            return result
        x, y, width, height = geometry
        if width <= 0 or height <= 0:
            result['wake_reason'] = 'geometry_invalid'
            return result
        category = _title_wake_classify(name, x, y, width, height)
        if category is None:
            result['wake_reason'] = 'unexpected_ui_or_region'
            return result
        categories[category] += 1
        if x - 12 <= tx <= x + width + 12 and y - 12 <= ty <= y + height + 12:
            result['wake_reason'] = 'wake_point_over_text'
            return result
    if prompt.get('prompt_ready') or prompt.get('prompt_candidates', 0) != 0:
        result['wake_reason'] = 'prompt_candidate_present'
        return result
    if categories['menu'] < 2 or categories['legal'] < 1 or not (categories['title'] >= 1 or categories['menu'] >= 3):
        result['wake_reason'] = 'explicit_anchors_missing'
        return result
    result.update(wake_ready=True, wake_reason='ready', wake_target_clear=True)
    return result


def _title_wake_point_clear(adapter, expected_pid, expected_hwnd, target):
    try:
        probe = adapter.client.call('ok_probe', x=int(target[0]), y=int(target[1]))
    except Exception:
        return False
    if not isinstance(probe, dict) or probe.get('error'):
        return False
    try:
        if int(probe.get('game_pid') or 0) != int(expected_pid) or int(probe.get('hwnd') or 0) != int(expected_hwnd):
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    if (probe.get('safety_stop') or not probe.get('foreground') or probe.get('occluded')
            or probe.get('occluded_destination') or probe.get('manual') or probe.get('down')):
        return False
    return probe.get('point_clear') is True


class _TitleEntryGateStop(RuntimeError):
    pass


def _title_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def _title_prompt_evidence(boxes):
    """Sanitized readiness evidence for the exact interactive start prompt.

    Static title recognition remains separate; this only decides whether the
    latest frame shows one high-confidence, well-formed CLICKTOSTART box in the
    central safe area, clear of edge menus, bottom legal text and overlapping
    OCR interference. Raw OCR text is never returned.
    """
    result = {'prompt_ready': False, 'prompt_candidates': 0, 'prompt_target': None,
              'prompt_confidence': 0.0, 'prompt_box': None, 'prompt_reason': 'missing'}
    def normalized(item):
        raw = getattr(item, 'name', None)
        return ''.join(raw.split()).upper() if isinstance(raw, str) else ''
    matches = [item for item in boxes if normalized(item) == TITLE_PROMPT_TEXT]
    result['prompt_candidates'] = len(matches)
    if not matches:
        return result
    if len(matches) != 1:
        result['prompt_reason'] = 'ambiguous'
        return result
    item = matches[0]
    confidence = _title_number(getattr(item, 'confidence', None))
    if confidence is None or confidence < TITLE_PROMPT_MIN_CONFIDENCE:
        result['prompt_reason'] = 'low_confidence'
        return result
    geometry = [_title_number(getattr(item, key, None)) for key in ('x', 'y', 'width', 'height')]
    if any(value is None for value in geometry):
        result['prompt_reason'] = 'invalid_geometry'
        return result
    x, y, width, height = geometry
    if (width < TITLE_PROMPT_MIN_WIDTH or height < TITLE_PROMPT_MIN_HEIGHT
            or x < 0 or y < 0 or x + width > 1920 or y + height > 1080):
        result['prompt_reason'] = 'invalid_geometry'
        return result
    left, top, right, bottom = TITLE_PROMPT_REGION
    if x < left or y < top or x + width > right or y + height > bottom:
        result['prompt_reason'] = 'outside_safe_region'
        return result
    cx, cy = x + width / 2.0, y + height / 2.0
    cl, ct, cr, cb = TITLE_PROMPT_CENTER_REGION
    if not (cl <= cx <= cr and ct <= cy <= cb):
        result['prompt_reason'] = 'center_outside_safe_region'
        return result
    margin = TITLE_PROMPT_INTERFERENCE_MARGIN
    for other in boxes:
        if other is item:
            continue
        name = normalized(other)
        if not name:
            continue
        if TITLE_PROMPT_TEXT in name or '点击开始' in name:
            result['prompt_reason'] = 'interference'
            return result
        geometry_other = [_title_number(getattr(other, key, None)) for key in ('x', 'y', 'width', 'height')]
        if any(value is None for value in geometry_other):
            continue
        ox, oy, ow, oh = geometry_other
        if ow <= 0 or oh <= 0:
            continue
        if not (ox + ow <= x - margin or ox >= x + width + margin
                or oy + oh <= y - margin or oy >= y + height + margin):
            result['prompt_reason'] = 'interference'
            return result
    result.update(prompt_ready=True, prompt_target=[int(round(cx)), int(round(cy))],
                  prompt_confidence=confidence, prompt_box=[x, y, width, height], prompt_reason='ready')
    return result



def _task_needs_title_entry(task):
    """Only foreground game tasks; read-only preview/diagnostic tasks never click."""
    cls = type(task)
    if cls.__name__ == 'AutoEstateTask':
        return False
    return getattr(cls, '__module__', '') in TITLE_ENTRY_TASKS


def _title_screen_evidence(frame, task):
    """Inspect one fresh title frame, returning sanitized diagnostics only."""
    evidence = {'state': 'invalid_frame', 'recognized': False, 'mean': 0.0, 'std': 0.0,
                'ocr_boxes': 0, 'right_edge': 0, 'diagnostics': 0, 'title_hits': 0,
                'prompt_ready': False, 'prompt_candidates': 0, 'prompt_target': None,
                'prompt_confidence': 0.0, 'prompt_box': None, 'prompt_reason': 'missing',
                'wake_ready': False, 'wake_reason': 'not_static_title', 'wake_target_clear': False}
    if frame is None:
        evidence['state'] = 'no_frame'
        return evidence
    shape = getattr(frame, 'shape', None)
    if not (isinstance(shape, tuple) and len(shape) >= 3 and tuple(shape[:2]) == (1080, 1920) and int(shape[2]) >= 3):
        evidence['state'] = 'invalid_frame'
        return evidence
    import numpy as np
    pixels = frame[..., :3]
    try:
        mean = float(np.mean(pixels))
        std = float(np.std(pixels))
    except Exception:
        evidence['state'] = 'invalid_frame'
        return evidence
    evidence['mean'], evidence['std'] = mean, std
    if not np.isfinite(mean) or not np.isfinite(std):
        evidence['state'] = 'invalid_frame'
        return evidence
    if std < 8.0 or mean < 8.0:
        evidence['state'] = 'dark_or_flat'
        return evidence
    from ok.task.exceptions import FinishedException, TaskDisabledException
    features = getattr(getattr(task, 'executor', None), 'feature_set', None)
    if features is not None:
        from src.daily_flow.template_match import Feature, unique_hit
        for key, box in (('hud_h', (310, 25, 365, 88)), ('hud_esc', (1780, 77, 1895, 135)),
                         ('menu_anchor', (250, 255, 475, 355)),
                         ('menu_label', (490, 568, 632, 644)),
                         ('hud_tab', (1780, 1008, 1895, 1069)),
                         ('obtained', (874, 182, 1046, 284)),
                         ('close_text', (814, 932, 1106, 1030))):
            spec = Feature('sp_auto_' + key, tuple(value / size for value, size in zip(box, (1920, 1080, 1920, 1080))))
            try:
                if unique_hit(pixels, features, spec, 0.82):
                    evidence['state'] = 'gameplay_guard'
                    return evidence
            except (FinishedException, TaskDisabledException):
                raise
            except Exception:
                evidence['state'] = 'gameplay_guard_error'
                return evidence
    try:
        boxes = task.ocr(frame=pixels, threshold=TITLE_OCR_THRESHOLD, log=False, screenshot=False)
    except (FinishedException, TaskDisabledException):
        raise
    except Exception:
        evidence['state'] = 'ocr_error'
        return evidence
    boxes = list(boxes or ())
    evidence['ocr_boxes'] = len(boxes)
    evidence.update(_title_prompt_evidence(boxes))
    texts = []
    for item in boxes:
        name = getattr(item, 'name', None)
        if isinstance(name, str) and name.strip():
            texts.append(name.strip())
    if not texts:
        evidence['state'] = 'not_title'
        return evidence
    diagnostics = sum(1 for text in texts if any(token in text for token in ('批准文号', '出版物号', '著作权人', '适龄提示')))
    title = sum(1 for text in texts if '白银之城' in text)
    right_edge = 0
    for item in boxes:
        name = getattr(item, 'name', '')
        name = name.strip() if isinstance(name, str) else ''
        left = int(getattr(item, 'x', 0) or 0)
        width = int(getattr(item, 'width', 0) or 0)
        if any(name.startswith(label) for label in TITLE_BUTTON_TEXT):
            if left >= 1700 or left + width >= 1750:
                right_edge += 1
    evidence['diagnostics'] = diagnostics
    evidence['title_hits'] = title
    evidence['right_edge'] = right_edge
    recognized = right_edge >= 2 and diagnostics >= 1 and (title >= 1 or right_edge >= 3)
    evidence['state'] = 'title' if recognized else 'not_title'
    evidence['recognized'] = bool(recognized)
    prompt = {'prompt_ready': evidence.get('prompt_ready', False),
              'prompt_candidates': evidence.get('prompt_candidates', 0)}
    wake = _title_wake_from_boxes(boxes, prompt, TITLE_ENTRY_CENTER)
    evidence['wake_target_clear'] = bool(wake.get('wake_target_clear'))
    if not recognized:
        evidence['wake_reason'] = 'not_static_title'
    elif prompt['prompt_ready'] or prompt['prompt_candidates'] != 0:
        evidence['wake_reason'] = 'prompt_candidate_present'
    else:
        evidence['wake_ready'] = bool(wake.get('wake_ready'))
        evidence['wake_reason'] = wake.get('wake_reason', 'not_eligible')
    return evidence


def _title_entry_snapshot(frame, task):
    """Compatibility boolean snapshot used by older callers and tests; never clicks."""
    if frame is None or getattr(frame, 'shape', (0, 0))[:2] != (1080, 1920):
        return False
    if getattr(frame, 'ndim', 0) != 3 or frame.shape[2] < 3:
        return False
    return bool(_title_screen_evidence(frame, task).get('recognized'))


_ORIGINAL_TITLE_SCREEN_EVIDENCE = _title_screen_evidence
_ORIGINAL_TITLE_ENTRY_SNAPSHOT = _title_entry_snapshot


def _observe_title(frame, task):
    """Route to replacement evidence, while honoring legacy snapshot mocks."""
    if _title_screen_evidence is not _ORIGINAL_TITLE_SCREEN_EVIDENCE:
        return _title_screen_evidence(frame, task)
    if _title_entry_snapshot is not _ORIGINAL_TITLE_ENTRY_SNAPSHOT:
        recognized = bool(_title_entry_snapshot(frame, task))
        return {'state': 'title' if recognized else 'not_title', 'recognized': recognized,
                '_legacy_snapshot_mock': True}
    return _title_screen_evidence(frame, task)


def _title_event(adapter, event, **fields):
    """Emit sanitized structured title diagnostics; no raw OCR/frames/RPC text."""
    payload = {'event': event}
    payload.update(fields)
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    except Exception:
        return
    if adapter is not None:
        adapter._ok_title_last_event = text
    try:
        from ok.util.logger import Logger
        Logger.get_logger(__name__).info('child_session_title_event ' + text)
    except Exception:
        pass


def _task_start_page(frame, task):
    """Return the project page constant (reward_home/reward_menu/overlay) or None."""
    features = getattr(getattr(task, 'executor', None), 'feature_set', None)
    if features is None or frame is None:
        return None
    from src.daily_flow.modules.pc_ui import read_pc
    view = read_pc(frame, task, features, 'roam')
    from src.daily_flow.modules.reward_ui import HOME, MENU, OVERLAY
    return view.page if view.page in (HOME, MENU, OVERLAY) else None


def _title_safety_check(adapter, expected_pid=None, expected_hwnd=None, *, need_probe=False):
    """Recheck stop/identity/size/foreground before a title wait starts or confirms."""
    if _f10_pressed():
        raise RuntimeError('按下 F10，停止等待进入游戏。')
    if getattr(adapter, '_disposed', False):
        raise RuntimeError('子会话连接已关闭，停止等待进入游戏。')
    if not (need_probe or expected_pid):
        return None
    probe = None
    try:
        probe = adapter.client.call('ok_probe')
    except Exception:
        probe = None
    if not isinstance(probe, dict):
        raise RuntimeError('等待期间无法确认子会话状态，任务未启动。')
    try:
        probe_pid = int(probe.get('game_pid') or 0)
        probe_hwnd = int(probe.get('hwnd') or 0)
        dims = (int(probe.get('width') or 0), int(probe.get('height') or 0))
    except (TypeError, ValueError, OverflowError):
        raise RuntimeError('等待期间无法确认子会话状态，任务未启动。') from None
    if expected_pid and (bool(probe.get('game_pid') is None) or probe_pid != int(expected_pid)
                         or not expected_hwnd or probe_hwnd != int(expected_hwnd)):
        raise RuntimeError('等待期间子会话游戏窗口已变化，任务未启动。')
    if dims != (1920, 1080):
        raise RuntimeError('等待期间子会话游戏窗口尺寸已变化，任务未启动。')
    if probe.get('safety_stop') or F10_VK in (probe.get('down') or ()) or _f10_pressed():
        raise RuntimeError('子会话已安全停止，任务未启动。')
    if not probe.get('foreground'):
        raise RuntimeError('等待期间子会话游戏窗口不在前台，任务未启动。')
    return probe



def _title_frame_stamp(task):
    """Return (present, valid, value) for executor._last_frame_time.

    Missing executor/field keeps legacy object-identity behavior for test stubs.
    When the field exists it must be a finite positive non-bool number; the
    caller additionally enforces strictly increasing timestamps.
    """
    executor = getattr(task, 'executor', None)
    if executor is None:
        return False, False, None
    missing = object()
    try:
        stamp = getattr(executor, '_last_frame_time', missing)
    except Exception:
        return True, False, None
    if stamp is missing:
        return False, False, None
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return True, False, None
    try:
        numeric = float(stamp)
    except (OverflowError, TypeError, ValueError):
        return True, False, None
    if not math.isfinite(numeric) or numeric <= 0:
        return True, False, None
    return True, True, stamp


def _wait_after_title_click(adapter, task, timeout=TITLE_LOAD_TIMEOUT, error_message=None, *,
                            expected_pid=None, expected_hwnd=None):
    """Wait for two fresh consecutive frames of the same real task-start page.

    Missing, duplicate, errored, overlay, dark and mismatched frames break the run.
    A fresh dispatch (the default) can stop early only when the title persists for
    at least TITLE_STILL_TIMEOUT across TITLE_STILL_MIN_FRAMES title frames. A
    legacy pending wait is a full wait without per-frame probing and never clicks.
    """
    fresh_click = not bool(getattr(adapter, '_ok_title_wait_pending', False))
    started = time.monotonic()
    deadline = started + timeout
    error_message = error_message or TITLE_RPC_ACK_NOT_ACCEPTANCE_MESSAGE
    counts = Counter()
    pages_seen = Counter()
    trace = {'code': 'running', 'counts': {}, 'pages_seen': {}, 'elapsed_s': 0.0}
    adapter._ok_title_last_trace = trace
    previous_page = None
    previous_frame = None
    if expected_pid is None:
        expected_pid = getattr(adapter, '_ok_title_clicked_pid', None)
        expected_hwnd = getattr(adapter, '_ok_title_clicked_hwnd', None)
    start_candidate_seen = False
    title_streak = 0
    title_frames = 0
    title_first_seen = None
    frame_stamp_high = None
    last_notice = started

    def finish(code, *, message=None, page=None):
        elapsed = round(max(0.0, time.monotonic() - started), 3)
        trace['code'] = code
        trace['counts'] = dict(counts)
        trace['pages_seen'] = dict(pages_seen)
        trace['elapsed_s'] = elapsed
        fields = {'code': code, 'counts': dict(counts), 'elapsed_s': elapsed}
        if page is not None:
            trace['page'] = page
            fields['page'] = page
        if pages_seen:
            fields['pages_seen'] = dict(pages_seen)
        _title_event(adapter, 'wait_finished', **fields)
        if message is not None:
            raise RuntimeError(message)
        return page

    def safety_code(text):
        if getattr(adapter, '_disposed', False):
            return 'disposed'
        if '窗口已变化' in text or '尺寸已变化' in text:
            return 'window_changed'
        if 'F10' in text or '安全停止' in text:
            return 'safety_stop'
        return 'safety_check_failed'

    while time.monotonic() < deadline:
        now = time.monotonic()
        if now >= deadline:
            break
        # Pending waits only check their initial PID; probing every frame would
        # be noisy. Fresh dispatch waits check identity/foreground throughout.
        try:
            _title_safety_check(adapter, expected_pid if fresh_click else None,
                                expected_hwnd if fresh_click else None,
                                need_probe=bool(fresh_click and expected_pid))
        except RuntimeError as exc:
            code = safety_code(str(exc))
            trace['code'] = code
            trace['counts'] = dict(counts)
            trace['pages_seen'] = dict(pages_seen)
            trace['elapsed_s'] = round(max(0.0, now - started), 3)
            _title_event(adapter, 'wait_finished', code=code, counts=dict(counts), elapsed_s=trace['elapsed_s'])
            raise
        from ok.task.exceptions import FinishedException, TaskDisabledException
        frame = None
        evidence = None
        page = None
        try:
            frame = normalize_frame(task.next_frame())
        except (FinishedException, TaskDisabledException):
            counts['frame_error'] += 1
            trace['counts'] = dict(counts)
            raise
        except Exception:
            counts['frame_error'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            previous_frame = None
            title_streak = title_frames = 0
            title_first_seen = None
            time.sleep(.4)
            continue
        if frame is None:
            counts['no_frame'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            previous_frame = None
            title_streak = title_frames = 0
            title_first_seen = None
            _title_event(adapter, 'frame_state', screen_state='no_frame', elapsed_s=round(max(0.0, time.monotonic() - started), 3))
            time.sleep(.4)
            continue
        present, valid, stamp = _title_frame_stamp(task)
        if present:
            if not valid or (frame_stamp_high is not None and stamp <= frame_stamp_high):
                reason = 'invalid_frame_time' if not valid else 'stale_frame_time'
                counts[reason] += 1
                trace['counts'] = dict(counts)
                # Never let stale/invalid frames contribute to continuity or lower
                # the high-water mark. A later genuinely newer stamp may recover.
                previous_page = None
                previous_frame = None
                title_streak = title_frames = 0
                title_first_seen = None
                _title_event(adapter, 'frame_state', screen_state=reason, elapsed_s=round(max(0.0, time.monotonic() - started), 3))
                time.sleep(.4)
                continue
            frame_stamp_high = stamp
        if frame is previous_frame:
            counts['repeated_frame'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            title_streak = title_frames = 0
            title_first_seen = None
            _title_event(adapter, 'frame_state', screen_state='repeated_frame', elapsed_s=round(max(0.0, time.monotonic() - started), 3))
            time.sleep(.4)
            continue
        previous_frame = frame
        try:
            evidence = _observe_title(frame, task)
        except (FinishedException, TaskDisabledException):
            raise
        except Exception:
            evidence = {'state': 'evidence_error', 'recognized': False}
        state = evidence.get('state', 'not_title')
        recognized = bool(evidence.get('recognized'))
        if recognized:
            counts['title'] += 1
            title_streak += 1
            title_frames += 1
            now_t = time.monotonic()
            if title_first_seen is None:
                title_first_seen = now_t
            previous_page = None
            trace['counts'] = dict(counts)
            elapsed = max(0.0, now_t - started)
            if fresh_click and title_streak >= 2 and start_candidate_seen:
                _title_event(adapter, 'frame_state', screen_state='title', elapsed_s=round(elapsed, 3), title=evidence, after_start_candidate=True)
                finish('returned_to_title', message=TITLE_RETURNED_TO_TITLE_MESSAGE)
            still_elapsed = max(0.0, now_t - title_first_seen)
            if fresh_click and title_frames >= TITLE_STILL_MIN_FRAMES and still_elapsed >= TITLE_STILL_TIMEOUT:
                _title_event(adapter, 'frame_state', screen_state='title', elapsed_s=round(elapsed, 3), title=evidence)
                finish('title_persisted', message=TITLE_STILL_ON_TITLE_MESSAGE)
            if now_t - last_notice >= 4.0:
                _title_event(adapter, 'heartbeat', elapsed_s=round(elapsed, 3), title=evidence, screen_state='title')
                last_notice = now_t
            elif counts['title'] == 1:
                _title_event(adapter, 'frame_state', screen_state='title', elapsed_s=round(elapsed, 3), title=evidence)
            time.sleep(.4)
            continue
        title_streak = title_frames = 0
        title_first_seen = None
        if state in ('invalid_frame', 'dark_or_flat', 'ocr_error', 'gameplay_guard_error', 'evidence_error'):
            counts['rejected_start_page'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            elapsed = max(0.0, time.monotonic() - started)
            if counts['rejected_start_page'] <= 2 or time.monotonic() - last_notice >= 4.0:
                _title_event(adapter, 'frame_state', screen_state='other_page', elapsed_s=round(elapsed, 3), title=evidence)
                last_notice = time.monotonic()
            time.sleep(.4)
            continue
        try:
            page = _task_start_page(frame, task)
        except (FinishedException, TaskDisabledException):
            raise
        except Exception:
            counts['read_pc_error'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            time.sleep(.4)
            continue
        elapsed = max(0.0, time.monotonic() - started)
        from src.daily_flow.modules.reward_ui import HOME, MENU, OVERLAY
        valid_pages = (HOME, MENU, 'home', 'menu')
        if page == OVERLAY or page == 'overlay':
            counts['overlay_candidate'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            time.sleep(.4)
            continue
        if page is None or page not in valid_pages:
            counts['other_page'] += 1
            trace['counts'] = dict(counts)
            previous_page = None
            if time.monotonic() - last_notice >= 4.0:
                _title_event(adapter, 'heartbeat', elapsed_s=round(elapsed, 3), screen_state='other_page', title=evidence)
                last_notice = time.monotonic()
            elif counts['other_page'] <= 2:
                _title_event(adapter, 'frame_state', screen_state='other_page', elapsed_s=round(elapsed, 3), title=evidence)
            time.sleep(.4)
            continue
        pages_seen[page] += 1
        counts['start_page'] += 1
        trace['counts'] = dict(counts)
        trace['pages_seen'] = dict(pages_seen)
        if page == previous_page:
            try:
                _title_safety_check(adapter, expected_pid, expected_hwnd, need_probe=bool(expected_pid))
            except RuntimeError as exc:
                code = safety_code(str(exc))
                finish(code)
                raise
            if time.monotonic() >= deadline:
                finish('timeout', message=error_message)
            return finish('confirmed', page=page)
        previous_page = page
        start_candidate_seen = True
        _title_event(adapter, 'frame_state', screen_state='start_page', elapsed_s=round(elapsed, 3), title=evidence, read_pc={'status': 'start_page', 'raw_page': page})
        time.sleep(.4)
    finish('timeout', message=error_message)


def _wait_pending_title_click(adapter, task, error_message):
    """Full wait after an earlier click; no new dispatch and no per-frame probes."""
    previous = getattr(adapter, '_ok_title_wait_pending', False)
    adapter._ok_title_wait_pending = True
    try:
        return _wait_after_title_click(adapter, task, error_message=error_message)
    finally:
        adapter._ok_title_wait_pending = previous




def _title_prompt_target(evidence):
    """Validate the sanitized target returned by a mocked/replacement evidence source."""
    target = evidence.get('prompt_target')
    if not isinstance(target, (list, tuple)) or len(target) != 2:
        return None
    x, y = _title_number(target[0]), _title_number(target[1])
    if x is None or y is None or x != int(x) or y != int(y):
        return None
    if not (0 <= x < 1920 and 0 <= y < 1080):
        return None
    cl, ct, cr, cb = TITLE_PROMPT_CENTER_REGION
    if not (cl <= x <= cr and ct <= y <= cb):
        return None
    return int(x), int(y)


def _title_gate_abort(adapter, code, message, started, stage):
    trace = getattr(adapter, '_ok_title_last_prompt_trace', None)
    if isinstance(trace, dict):
        trace['code'] = code
        trace['counts'] = dict(trace.get('counts') or {})
        trace['elapsed_s'] = round(max(0.0, time.monotonic() - started), 3)
        trace['target'] = None
        trace['stable_frames'] = 0
        if isinstance(trace.get('criteria'), dict):
            trace['criteria']['center_stable'] = False
        trace['aborted_stage'] = stage
    _title_event(adapter, 'prompt_aborted', code=code, stage=stage, target=None, message=message)
    raise _TitleEntryGateStop(message)


def _title_entry_gate_check(adapter, task, expected_pid, expected_hwnd, started, deadline, *, stage='gate'):
    """Recheck one absolute deadline, pause cancellation, F10 and bound PID/HWND."""
    now = time.monotonic()
    if now >= deadline:
        _title_gate_abort(adapter, 'timeout', TITLE_PROMPT_TIMEOUT_MESSAGE, started, stage)
    executor = getattr(task, 'executor', None)
    if executor is not None and getattr(executor, 'blocked_by_pause', lambda: False)():
        _title_gate_abort(adapter, 'cancelled', TITLE_PROMPT_CANCELLED_MESSAGE, started, stage)
    try:
        _title_safety_check(adapter, expected_pid, expected_hwnd, need_probe=True)
    except RuntimeError as exc:
        _title_gate_abort(adapter, 'safety_stop', str(exc), started, stage)
    now = time.monotonic()
    if now >= deadline:
        _title_gate_abort(adapter, 'timeout', TITLE_PROMPT_TIMEOUT_MESSAGE, started, stage)
    if executor is not None and getattr(executor, 'blocked_by_pause', lambda: False)():
        _title_gate_abort(adapter, 'cancelled', TITLE_PROMPT_CANCELLED_MESSAGE, started, stage)
    return True


def _title_wake_block_reason(adapter, expected_pid, expected_hwnd):
    if (getattr(adapter, '_ok_title_prompt_seen_pid', None) == expected_pid
            and getattr(adapter, '_ok_title_prompt_seen_hwnd', None) == expected_hwnd):
        return '该进程窗口已见有效 CLICKTOSTART 提示，禁止回落唤醒。'
    if (getattr(adapter, '_ok_title_clicked_pid', None) == expected_pid
            or getattr(adapter, '_ok_title_entered_pid', None) == expected_pid):
        return '标题确认已预留或已进入，禁止唤醒点击。'
    return None


def _dispatch_title_wake(adapter, task, target, bound_pid, bound_hwnd, started, deadline):
    """One guarded, separately reserved wake click after two eligible static-title frames."""
    driver = None
    def gate(stage):
        blocked = _title_wake_block_reason(adapter, bound_pid, bound_hwnd)
        if blocked:
            trace = getattr(adapter, '_ok_title_last_prompt_trace', None)
            if isinstance(trace, dict):
                trace['code'] = 'safety_stop'
                trace['target'] = None
                trace['aborted_stage'] = 'wake_' + stage
            raise _TitleEntryGateStop(blocked)
        return _title_entry_gate_check(adapter, task, bound_pid, bound_hwnd, started, deadline, stage='wake_' + stage)
    try:
        gate('before_driver')
        driver = adapter._new(False)
        identity = getattr(driver, 'identity', None)
        if (identity is None or (identity.pid, identity.hwnd) != (bound_pid, bound_hwnd)
                or getattr(driver, 'size', None) != (1920, 1080)):
            _title_gate_abort(adapter, 'safety_stop',
                              '标题唤醒绑定的游戏进程或窗口与输入驱动不一致，未发送唤醒点击。',
                              started, 'wake_driver_identity')
        driver._ok_title_entry_gate = gate
        driver._ok_title_entry_identity = (bound_pid, bound_hwnd)
        gate('after_driver')
        driver.click_client(TITLE_WAKE_ACTION, target, lambda: gate('click_guard'))
    except _TitleEntryGateStop:
        if driver is not None:
            try:
                driver.release_all(suppress=True)
            except Exception:
                pass
        receipt = getattr(adapter, '_ok_title_last_wake_receipt', None)
        _title_event(adapter, 'wake_attempt_finished', pid=getattr(getattr(driver, 'identity', None), 'pid', None), receipt=receipt or {})
        raise
    except Exception:
        if driver is not None:
            try:
                driver.release_all(suppress=True)
            except Exception:
                pass
        receipt = getattr(adapter, '_ok_title_last_wake_receipt', None)
        _title_event(adapter, 'wake_attempt_finished', pid=getattr(getattr(driver, 'identity', None), 'pid', None), receipt=receipt or {})
        stage = (receipt or {}).get('stage') or 'wake_failed'
        adapter._ok_title_last_wake_trace = {'code': stage, 'counts': {}, 'elapsed_s': 0.0}
        raise RuntimeError('子会话标题唤醒点击失败；不会重复唤醒，也不会追加提示点击。') from None
    finally:
        if driver is not None:
            try:
                driver.on_destroy()
            except Exception:
                pass
            monitors = getattr(driver.hwnd_window, 'visible_monitors', ())
            if driver in monitors:
                monitors.remove(driver)
            with adapter._lock:
                if driver in adapter._drivers:
                    adapter._drivers.remove(driver)
    receipt = getattr(adapter, '_ok_title_last_wake_receipt', None) or {}
    _title_event(adapter, 'wake_attempt_finished', pid=getattr(adapter, '_ok_title_wake_clicked_pid', None), receipt=receipt)
    if receipt.get('stage') != 'rpc_accepted':
        adapter._ok_title_last_wake_trace = {'code': str(receipt.get('stage') or 'wake_not_confirmed'), 'counts': {}, 'elapsed_s': 0.0}
        raise RuntimeError('子会话标题唤醒点击回执未确认；不会重复唤醒，也不会追加点击。')
    return True

def _wait_title_prompt_ready(adapter, task, frame=None, evidence=None, *, expected_pid, expected_hwnd,
                             seed_frame=None, seed_evidence=None):
    """First-click gate: wait bounded for two strictly newer, stable ready title frames.

    Only returns an actual prompt-box centre (the latest frame's). Never uses a
    fixed fallback point. Any missing/duplicate/stale/errored/interfering frame
    resets consecutive evidence; timeout raises with zero input dispatched.
    """
    def _bound_int(value):
        return isinstance(value, int) and not isinstance(value, bool) and value > 0
    if not (_bound_int(expected_pid) and _bound_int(expected_hwnd)):
        raise RuntimeError('标题提示核验缺少已绑定的有效游戏进程或窗口，未发送点击。')
    started = time.monotonic()
    deadline = started + TITLE_PROMPT_WAIT_TIMEOUT
    counts = Counter()
    counts['deadline_checks'] = 0
    trace = {'code': 'running', 'counts': counts, 'elapsed_s': 0.0, 'stable_frames': 0,
             'started_at': started, 'deadline': deadline, 'target': None, 'criteria': {'static_title': False, 'exact_prompt': False,
                                          'high_confidence': False, 'geometry_ok': False,
                                          'center_stable': False}}
    adapter._ok_title_last_prompt_trace = trace
    # t39: a pre-binding initial frame is never a candidate. It only seeds object
    # and timestamp de-duplication; two fresh strictly increasing stable ready
    # frames must still be acquired after PID/HWND binding.
    seed_frame = frame if seed_frame is None else seed_frame
    seed_evidence = evidence if seed_evidence is None else seed_evidence
    previous_frame = seed_frame
    high_stamp = None
    if seed_evidence:
        if not seed_evidence.get('recognized'):
            counts['seed_not_title'] += 1
        elif not seed_evidence.get('prompt_ready'):
            counts['prompt_not_ready'] += 1
            counts['seed_ready_ignored'] += 0
        elif _title_prompt_target(seed_evidence) is not None:
            counts['seed_prompt_ignored'] += 1
        else:
            counts['seed_ready_ignored'] += 1
        seed_present, seed_valid, seed_stamp = _title_frame_stamp(task)
        if seed_present and seed_valid:
            high_stamp = seed_stamp
    trace['seed_ignored'] = True
    first_center = None
    first_stamp = None
    first_frame_number = None
    first_evidence = None
    counts['frames'] = 0
    wake_already_reserved = getattr(adapter, '_ok_title_wake_clicked_pid', None) == expected_pid
    wake_dispatched = bool(wake_already_reserved)
    # Only a valid prompt actually observed after PID/HWND binding latches. A pre-binding
    # seed may belong to another window and is never clickable/latching evidence here.
    latched_prompt = (getattr(adapter, '_ok_title_prompt_seen_pid', None) == expected_pid
                      and getattr(adapter, '_ok_title_prompt_seen_hwnd', None) == expected_hwnd)
    prompt_seen = bool(latched_prompt)
    wake_allowed = (not wake_dispatched and not prompt_seen
                    and _title_wake_block_reason(adapter, expected_pid, expected_hwnd) is None)
    wake_candidate = None
    wake_candidates_seen = []
    counts['wake_frames'] = 0
    counts['wake_candidates'] = 0

    def reset_wake(reason=None):
        nonlocal wake_candidate
        wake_candidate = None
        if reason:
            counts[reason] += 1

    def reset(reason):
        nonlocal first_center, first_stamp, first_frame_number, first_evidence
        first_center = first_stamp = first_frame_number = first_evidence = None
        trace['stable_frames'] = 0
        trace['criteria']['center_stable'] = False
        if reason:
            counts[reason] += 1

    def finish(code, message=None):
        trace['code'] = code
        trace['counts'] = dict(counts)
        trace['elapsed_s'] = round(max(0.0, time.monotonic() - started), 3)
        if code != 'ready':
            trace['stable_frames'] = 0
            trace['target'] = None
            trace['criteria']['center_stable'] = False
        _title_event(adapter, 'prompt_wait_finished', code=code, counts=dict(counts),
                     elapsed_s=trace['elapsed_s'], target=trace.get('target'),
                     criteria=trace.get('criteria'), message=message)

    from ok.task.exceptions import FinishedException, TaskDisabledException

    def bounded(stage):
        counts['deadline_checks'] += 1
        now = time.monotonic()
        if now >= deadline:
            finish('timeout')
            raise _TitleEntryGateStop(TITLE_PROMPT_TIMEOUT_MESSAGE)
        executor = getattr(task, 'executor', None)
        if executor is not None and getattr(executor, 'blocked_by_pause', lambda: False)():
            finish('cancelled')
            return False
        return True

    def safe(stage):
        if not bounded(stage):
            return False
        try:
            _title_safety_check(adapter, expected_pid, expected_hwnd, need_probe=True)
        except RuntimeError as exc:
            finish('safety_stop', str(exc))
            raise _TitleEntryGateStop(str(exc)) from None
        return bounded(stage + '_post_probe')

    while True:
        if not safe('loop_start'):
            return None
        next_evidence = None
        try:
            next_frame = normalize_frame(task.next_frame())
        except (FinishedException, TaskDisabledException):
            finish('cancelled')
            raise
        except Exception:
            reset('frame_error')
            reset_wake('wake_candidate_reset')
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        if not bounded('after_frame_read'):
            return None
        counts['frames'] += 1
        frame = next_frame
        if frame is None:
            reset('no_frame')
            reset_wake('wake_candidate_reset')
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        present, valid, stamp = _title_frame_stamp(task)
        # First click requires real, strictly increasing capture stamps; no
        # legacy object-identity fallback is accepted by this prompt gate.
        if not present or not valid:
            reset('invalid_stamp')
            reset_wake('wake_candidate_reset')
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        if high_stamp is not None and stamp <= high_stamp:
            reset('duplicate_or_stale')
            reset_wake('wake_candidate_reset')
            # Never lower the high-water stamp.
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        # Every valid capture stamp advances the high-water mark before the
        # repeated-object check: A@10 -> A@20 -> B@11 -> C@12 must not reuse B/C.
        high_stamp = stamp
        if frame is previous_frame:
            reset('repeated_frame')
            reset_wake('wake_candidate_reset')
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        previous_frame = frame
        if next_evidence is None:
            evidence_error = False
            try:
                next_evidence = _observe_title(frame, task)
            except (FinishedException, TaskDisabledException):
                finish('cancelled')
                raise
            except Exception:
                evidence_error = True
            if not bounded('after_evidence'):
                return None
            if evidence_error:
                reset('evidence_error')
                reset_wake('wake_candidate_reset')
                time.sleep(TITLE_PROMPT_POLL_SECONDS)
                continue
        evidence = next_evidence
        if not evidence.get('recognized'):
            reset('not_title')
            reset_wake('wake_candidate_reset')
            _title_event(adapter, 'prompt_frame', frame_no=counts['frames'], ready=False,
                         reason=evidence.get('state') or 'not_title', stamp=stamp)
            if wake_dispatched:
                # Wake click was sent and the title is now gone: use the original
                # enter verification only, never append a confirmation click.
                finish('wake_transition')
                return TITLE_WAKE_TRANSITION
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        if not evidence.get('prompt_ready'):
            reason = evidence.get('prompt_reason') or 'prompt_missing'
            reset('prompt_not_ready')
            _title_event(adapter, 'prompt_frame', frame_no=counts['frames'], ready=False,
                         reason=str(reason), stamp=stamp)
            if wake_allowed and _title_wake_ready(evidence):
                if not _title_wake_point_clear(adapter, expected_pid, expected_hwnd, TITLE_ENTRY_CENTER):
                    reset_wake('wake_occluded')
                    if not bounded('after_wake_probe'):
                        return None
                    time.sleep(TITLE_PROMPT_POLL_SECONDS)
                    continue
                if not bounded('after_wake_probe'):
                    return None
                counts['wake_frames'] += 1
                if wake_candidate is None:
                    wake_candidate = {'stamp': stamp, 'frame': counts['frames']}
                    counts['wake_candidates'] += 1
                    _title_event(adapter, 'wake_frame', frame_no=counts['frames'], candidate=1,
                                 target=list(TITLE_ENTRY_CENTER), stamp=stamp)
                else:
                    wake_stamps = [wake_candidate['stamp'], stamp]
                    wake_frames = [wake_candidate['frame'], counts['frames']]
                    wake_evidence = evidence
                    reset_wake(None)
                    if _title_wake_block_reason(adapter, expected_pid, expected_hwnd) is not None:
                        wake_allowed = False
                        reset_wake('wake_blocked_by_seen_prompt_or_confirm')
                        time.sleep(TITLE_PROMPT_POLL_SECONDS)
                        continue
                    if not safe('before_wake'):
                        return None
                    _title_event(adapter, 'wake_confirmed', target=list(TITLE_ENTRY_CENTER),
                                 frame_no=counts['frames'], stamp=stamp,
                                 previous_stamp=wake_stamps[0], criteria='static_title_anchors_only')
                    _dispatch_title_wake(adapter, task, TITLE_ENTRY_CENTER, expected_pid, expected_hwnd,
                                         started, deadline)
                    wake_dispatched = True
                    wake_allowed = False
                    counts['wake_dispatched'] += 1
                    wake_started, wake_deadline = started, deadline
                    # Prompt confirmation gets a fresh bounded phase, but keeps the
                    # same object/timestamp high-water mark and bound identity.
                    started = time.monotonic()
                    deadline = started + TITLE_PROMPT_WAIT_TIMEOUT
                    trace['started_at'] = started
                    trace['deadline'] = deadline
                    trace['wake'] = {'sent': True, 'target': list(TITLE_ENTRY_CENTER),
                                     'stamps': wake_stamps, 'frames': wake_frames,
                                     'started_at': wake_started, 'deadline': wake_deadline,
                                     'confidence': wake_evidence.get('prompt_confidence'),
                                     'reason': wake_evidence.get('wake_reason'),
                                     'criteria': {'static_title': True, 'anchors': True,
                                                  'prompt_candidates': 0,
                                                  'wake_target_clear': True}}
                    adapter._ok_title_last_wake_trace = dict(trace['wake'])
                    _title_event(adapter, 'wake_dispatched', target=list(TITLE_ENTRY_CENTER),
                                 stamps=wake_stamps, pid=expected_pid)
                time.sleep(TITLE_PROMPT_POLL_SECONDS)
                continue
            reset_wake('wake_candidate_reset')
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        # A visible valid prompt means direct confirmation; never wake. A valid prompt
        # after binding is latched by PID+HWND across calls and timeouts.
        wake_allowed = False
        reset_wake(None)
        target = _title_prompt_target(evidence)
        if target is not None:
            prompt_seen = True
            adapter._ok_title_prompt_seen_pid = expected_pid
            adapter._ok_title_prompt_seen_hwnd = expected_hwnd
            counts['prompt_seen_latched'] += 1
            _title_event(adapter, 'prompt_seen_latched', pid=expected_pid, hwnd=expected_hwnd,
                         stamp=stamp, target=list(target))
        else:
            reset('invalid_target')
            _title_event(adapter, 'prompt_frame', frame_no=counts['frames'], ready=False,
                         reason='invalid_target', stamp=stamp)
            time.sleep(TITLE_PROMPT_POLL_SECONDS)
            continue
        cx, cy = float(target[0]), float(target[1])
        if first_center is None:
            first_center, first_stamp = (cx, cy), stamp
            first_frame_number = counts['frames']
            first_evidence = evidence
            trace['stable_frames'] = 1
            trace['criteria'].update(static_title=True, exact_prompt=True,
                                     high_confidence=True, geometry_ok=True)
            _title_event(adapter, 'prompt_frame', frame_no=counts['frames'], ready=True,
                         candidate=1, target=list(target), stamp=stamp,
                         confidence=evidence.get('prompt_confidence'))
        else:
            if max(abs(cx - first_center[0]), abs(cy - first_center[1])) > TITLE_PROMPT_CENTER_TOLERANCE:
                reset('center_moved')
                first_center, first_stamp = (cx, cy), stamp
                first_frame_number = counts['frames']
                first_evidence = evidence
                trace['stable_frames'] = 1
                trace['criteria'].update(static_title=True, exact_prompt=True,
                                         high_confidence=True, geometry_ok=True)
                _title_event(adapter, 'prompt_frame', frame_no=counts['frames'], ready=True,
                             candidate=1, target=list(target), stamp=stamp,
                             confidence=evidence.get('prompt_confidence'))
            else:
                # Re-check the same absolute deadline, pause cancellation, F10
                # and bound identity after evidence/read and again after the final
                # probe. Only then publish the latest actual centre as ready.
                if not safe('before_commit'):
                    return None
                trace.update(stable_frames=2, target=[int(target[0]), int(target[1])],
                             stamps=[first_stamp, stamp], frames=[first_frame_number, counts['frames']],
                             center_delta=[abs(cx - first_center[0]), abs(cy - first_center[1])],
                             confidence=evidence.get('prompt_confidence'), box=evidence.get('prompt_box'))
                trace['criteria']['center_stable'] = True
                finish('ready')
                _title_event(adapter, 'prompt_confirmed', target=list(target), frame_no=counts['frames'],
                             stamp=stamp, previous_stamp=first_stamp, confidence=evidence.get('prompt_confidence'),
                             box=evidence.get('prompt_box'), center_delta=trace['center_delta'],
                             criteria=trace['criteria'])
                return int(target[0]), int(target[1])
        time.sleep(TITLE_PROMPT_POLL_SECONDS)


def _confirm_after_wake_retry(adapter, task, wake_pid, entered_pid, logger, *, wait=True):
    """A retry after an interrupted wake-only click, on a non-title (e.g. loading) frame.

    The wake may already be leading into the game. Without this, the retry would
    start the task on an unconfirmed frame; require the same two-frame start-page
    confirmation as the wake transition. No input is sent here.
    """
    executor = getattr(task, 'executor', None)
    if executor is not None and getattr(executor, 'blocked_by_pause', lambda: False)():
        return False
    try:
        probe = adapter.client.call('ok_probe')
    except Exception:
        probe = None
    pid = hwnd = 0
    if isinstance(probe, dict) and not probe.get('error'):
        try:
            raw_pid, raw_hwnd = probe.get('game_pid'), probe.get('hwnd')
            if not isinstance(raw_pid, bool) and not isinstance(raw_hwnd, bool):
                pid, hwnd = int(raw_pid or 0), int(raw_hwnd or 0)
        except (TypeError, ValueError, OverflowError):
            pid = hwnd = 0
    if pid <= 0 or hwnd <= 0:
        adapter._ok_title_entered_pid = None
        raise RuntimeError(TITLE_WAKE_RETRY_UNKNOWN_PID_MESSAGE)
    if pid != wake_pid:
        # The reservation belongs to another game process; this frame is not ours to judge.
        return False
    if entered_pid == pid:
        return False
    if not wait:
        return True
    previous_pending = getattr(adapter, '_ok_title_wait_pending', False)
    adapter._ok_title_wait_pending = False
    try:
        page = _wait_after_title_click(adapter, task, expected_pid=pid, expected_hwnd=hwnd)
    except RuntimeError:
        adapter._ok_title_entered_pid = None
        code = (getattr(adapter, '_ok_title_last_trace', None) or {}).get('code')
        if code in ('timeout', 'title_persisted', 'returned_to_title'):
            # The generic messages speak of a title-click RPC; this run sent nothing.
            raise RuntimeError(TITLE_WAKE_RETRY_NOT_CONFIRMED_MESSAGE) from None
        raise
    finally:
        adapter._ok_title_wait_pending = previous_pending
    logger.info('child session entered task start page=' + str(page) + ' after earlier wake-only click')
    adapter._ok_title_entered_pid = pid
    _title_event(adapter, 'visual_confirmed', page=page, pid=pid, after='wake_only_retry')
    return True


def ensure_title_entered(adapter, task=None, *, wait=True):
    """Enter the game once from its title screen, then wait for a task start page.

    No input is sent unless a fresh frame positively identifies the title screen.
    RPC acknowledgement is never visual acceptance; the click is reserved against
    the real game identity before RPC and is never replayed for that PID.
    """
    if task is None or not _task_needs_title_entry(task):
        return False
    from ok.util.logger import Logger
    logger = Logger.get_logger(__name__)
    driver = None
    clicked_pid = getattr(adapter, '_ok_title_clicked_pid', None)
    entered_pid = getattr(adapter, '_ok_title_entered_pid', None)
    if clicked_pid:
        probe = None
        try:
            probe = adapter.client.call('ok_probe')
        except Exception:
            pass
        pid = int((probe or {}).get('game_pid') or 0) if isinstance(probe, dict) else 0
        if pid > 0 and entered_pid == pid:
            return False
        if pid > 0 and clicked_pid == pid:
            adapter._ok_title_entered_pid = None
            page = _wait_pending_title_click(adapter, task, TITLE_PENDING_TIMEOUT_MESSAGE)
            adapter._ok_title_entered_pid = pid
            _title_event(adapter, 'visual_confirmed', page=page, pid=pid)
            logger.info('child session title entry confirmed after earlier click')
            return True
        if pid <= 0:
            adapter._ok_title_entered_pid = None
            raise RuntimeError(TITLE_PENDING_UNKNOWN_PID_MESSAGE)
    frame = normalize_frame(task.next_frame())
    evidence = _observe_title(frame, task)
    _title_event(adapter, 'initial_frame', title=evidence)
    if not evidence.get('recognized'):
        wake_pid = getattr(adapter, '_ok_title_wake_clicked_pid', None)
        if wake_pid:
            return _confirm_after_wake_retry(adapter, task, wake_pid, entered_pid, logger, wait=wait)
        return False
    executor = getattr(task, 'executor', None)
    if executor is not None and getattr(executor, 'blocked_by_pause', lambda: False)():
        return False
    probe_error = False
    try:
        probe = adapter.client.call('ok_probe')
    except Exception:
        probe = None
        probe_error = True
    pid = 0
    if isinstance(probe, dict) and not probe.get('error'):
        try:
            pid = int(probe.get('game_pid') or 0)
        except (TypeError, ValueError, OverflowError):
            pid = 0
    if pid > 0 and entered_pid == pid:
        return False
    if pid > 0 and clicked_pid == pid:
        adapter._ok_title_entered_pid = None
        page = _wait_pending_title_click(adapter, task, TITLE_PENDING_TIMEOUT_MESSAGE)
        adapter._ok_title_entered_pid = pid
        _title_event(adapter, 'visual_confirmed', page=page, pid=pid)
        return True
    legacy_mock = bool(evidence.get('_legacy_snapshot_mock'))
    gate_check = None
    bound_pid = bound_hwnd = 0
    if legacy_mock:
        # Compatibility seam only for old unit stubs that monkeypatch the boolean
        # snapshot without OCR boxes or capture stamps. Real evidence never sets this.
        target = TITLE_ENTRY_CENTER
    else:
        # Bind a real positive PID and HWND before accepting the first candidate.
        # Probe failure/unknown values stop here; None is never passed as a disable.
        if isinstance(probe, dict) and not probe.get('error'):
            try:
                raw_pid, raw_hwnd = probe.get('game_pid'), probe.get('hwnd')
                if not isinstance(raw_pid, bool) and not isinstance(raw_hwnd, bool):
                    bound_pid = int(raw_pid or 0)
                    bound_hwnd = int(raw_hwnd or 0)
            except (TypeError, ValueError, OverflowError):
                bound_pid = bound_hwnd = 0
        if probe_error or bound_pid <= 0 or bound_hwnd <= 0:
            raise RuntimeError('标题提示核验前无法确认子会话有效游戏进程与窗口，任务未启动，未发送点击。')
        try:
            _title_safety_check(adapter, bound_pid, bound_hwnd, need_probe=True)
        except RuntimeError as exc:
            _title_event(adapter, 'prompt_aborted', code='safety_stop', stage='initial_bind', target=None, message=str(exc))
            raise
        target = _wait_title_prompt_ready(adapter, task, expected_pid=bound_pid, expected_hwnd=bound_hwnd,
                                          seed_frame=frame, seed_evidence=evidence)
        if target is None:
            return False
        if target == TITLE_WAKE_TRANSITION:
            adapter._ok_title_last_trace = {'code': 'wake_transition', 'counts': {}, 'elapsed_s': 0.0}
            if not wait:
                return True
            previous_pending = getattr(adapter, '_ok_title_wait_pending', False)
            adapter._ok_title_wait_pending = False
            try:
                page = _wait_after_title_click(adapter, task, expected_pid=bound_pid, expected_hwnd=bound_hwnd)
            except RuntimeError:
                adapter._ok_title_entered_pid = None
                raise
            finally:
                adapter._ok_title_wait_pending = previous_pending
            logger.info('child session entered task start page=' + str(page) + ' after wake-only transition')
            adapter._ok_title_entered_pid = bound_pid
            _title_event(adapter, 'visual_confirmed', page=page, pid=bound_pid, after='wake_only')
            return True
        prompt_trace = getattr(adapter, '_ok_title_last_prompt_trace', {}) or {}
        started = prompt_trace.get('started_at')
        deadline = prompt_trace.get('deadline')
        if not isinstance(started, (int, float)) or not isinstance(deadline, (int, float)):
            raise RuntimeError('标题提示核验缺少有效截止状态，未发送点击。')

        def gate_check(stage='gate'):
            return _title_entry_gate_check(adapter, task, bound_pid, bound_hwnd, started, deadline, stage=stage)
    try:
        if not legacy_mock:
            gate_check('after_prompt_ready')
        driver = adapter._new(False)
        if not legacy_mock:
            identity = getattr(driver, 'identity', None)
            if (identity is None or (identity.pid, identity.hwnd) != (bound_pid, bound_hwnd)
                    or getattr(driver, 'size', None) != (1920, 1080)):
                _title_gate_abort(adapter, 'safety_stop',
                                  '标题进入核验绑定的游戏进程或窗口与最终输入驱动不一致，未发送点击。',
                                  started, 'driver_identity')
            driver._ok_title_entry_gate = gate_check
            driver._ok_title_entry_identity = (bound_pid, bound_hwnd)
            gate_check('after_driver')
            driver.click_client('title_entry', target, lambda: gate_check('click_guard'))
        else:
            driver.click_client('title_entry', target, lambda: True)
    except _TitleEntryGateStop:
        if driver is not None:
            try:
                driver.release_all(suppress=True)
            except Exception:
                pass
        receipt = getattr(adapter, '_ok_title_last_click_receipt', None)
        _title_event(adapter, 'click_attempt_finished', pid=getattr(getattr(driver, 'identity', None), 'pid', None), receipt=receipt or {})
        raise
    except Exception as exc:
        if driver is not None:
            try:
                driver.release_all(suppress=True)
            except Exception:
                pass
        receipt = getattr(adapter, '_ok_title_last_click_receipt', None)
        _title_event(adapter, 'click_attempt_finished', pid=getattr(getattr(driver, 'identity', None), 'pid', None), receipt=receipt or {})
        stage = (receipt or {}).get('stage') or 'click_failed'
        adapter._ok_title_last_trace = {'code': stage, 'counts': {}, 'elapsed_s': 0.0}
        # Keep raw RPC/OS exception text (and its chained traceback) out of user-visible logs.
        raise RuntimeError('子会话标题画面点击失败，请检查子会话窗口状态；本次不会重复点击。') from None
    finally:
        if driver is not None:
            try:
                driver.on_destroy()
            except Exception:
                pass
            monitors = getattr(driver.hwnd_window, 'visible_monitors', ())
            if driver in monitors:
                monitors.remove(driver)
            with adapter._lock:
                if driver in adapter._drivers:
                    adapter._drivers.remove(driver)
    receipt = getattr(adapter, '_ok_title_last_click_receipt', None) or {}
    _title_event(adapter, 'click_attempt_finished', pid=adapter._ok_title_clicked_pid, receipt=receipt)
    if receipt.get('stage') != 'rpc_accepted':
        adapter._ok_title_last_trace = {'code': str(receipt.get('stage') or 'rpc_not_confirmed'), 'counts': {}, 'elapsed_s': 0.0}
        raise RuntimeError('子会话标题画面点击回执未确认；不会重复点击，也不会开始任务。')
    logger.info('child session title click RPC accepted by agent; awaiting visual confirmation')
    adapter._ok_title_entered_pid = None
    _title_event(adapter, 'wait_started', fresh_click=True, pid=adapter._ok_title_clicked_pid, timeout_s=float(TITLE_LOAD_TIMEOUT))
    if wait:
        previous = getattr(adapter, '_ok_title_wait_pending', False)
        adapter._ok_title_wait_pending = False
        try:
            page = _wait_after_title_click(adapter, task)
        except RuntimeError:
            adapter._ok_title_entered_pid = None
            raise
        finally:
            adapter._ok_title_wait_pending = previous
        logger.info('child session entered task start page=' + str(page))
        adapter._ok_title_entered_pid = adapter._ok_title_clicked_pid
        _title_event(adapter, 'visual_confirmed', page=page, pid=adapter._ok_title_entered_pid)
    return True


def maybe_enter_title_for_executor(executor):
    """Runs before a one-time task requests its first frame, on the executor thread."""
    task = getattr(executor, 'current_task', None)
    interaction = getattr(executor, 'interaction', None)
    if task is None or not isinstance(interaction, ChildSessionAdapter):
        return False
    if getattr(interaction, '_ok_auto_entry_active', False):
        # Never skip title preparation while the startup worker is still driving.
        # Wait boundedly for it to finish, then run the normal task guard/preparation.
        _title_event(interaction, 'auto_entry_task_hook_waiting', reason='auto_entry_active')
        done_event = getattr(interaction, '_ok_auto_entry_done', None)
        if done_event is not None:
            from ok.task.exceptions import FinishedException, TaskDisabledException
            deadline = time.monotonic() + AUTO_ENTRY_TIMEOUT + 5.0
            exit_event = getattr(executor, 'exit_event', None)
            check_enabled = getattr(executor, 'check_enabled', None)
            while True:
                if exit_event is not None and exit_event.is_set():
                    raise FinishedException()
                if executor.current_task is not task:
                    raise TaskDisabledException()
                if callable(check_enabled):
                    check_enabled(check_pause=False)
                _title_safety_check(interaction)
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not interaction._ok_auto_entry_active:
                    break
                if done_event.wait(timeout=min(.1, remaining)) and interaction._ok_auto_entry_active:
                    break
        if getattr(interaction, '_ok_auto_entry_active', False):
            _title_event(interaction, 'auto_entry_task_hook_deferred', reason='still_active')
            raise RuntimeError('子会话启动自动进入尚未完成，普通任务未开始，未跳过标题准备，请稍后重试。')
        _title_event(interaction, 'auto_entry_task_hook_resumed', reason='worker_finished')
    return ensure_title_entered(interaction, task)


def _wrap_prepare_task_for_run(original):
    def _prepare_task_for_run(self, is_trigger_task):
        result = original(self, is_trigger_task)
        if not is_trigger_task:
            maybe_enter_title_for_executor(self)
        return result
    _prepare_task_for_run.__wrapped__ = original
    return _prepare_task_for_run


def _wrap_start_child_session(original):
    """Wrap upstream child-session start with the launcher-aware path."""
    def start_child_session(self, device, initial_refresh_done=False):
        from ok import og
        previous_timeout = getattr(self, "start_timeout", None)
        if isinstance(previous_timeout, (int, float)) and previous_timeout < CHILD_START_TIMEOUT:
            self.start_timeout = CHILD_START_TIMEOUT
        try:
            client = og.device_manager.child_session_client()
            if client.try_call("ping") is not None:
                og.device_manager.do_refresh(True)
                window = og.device_manager.hwnd_window
                if window is None or not window.exists:
                    if not start_game_via_launcher(self, client, device):
                        return False
            return original(self, device, initial_refresh_done)
        finally:
            if previous_timeout is not None:
                self.start_timeout = previous_timeout
    start_child_session.__wrapped__ = original
    return start_child_session


def prepare_child_app(app):
    """Bind before OK.start(), after OK has created this app’s executor and controller."""
    from types import MethodType
    executor = app.task_executor
    ui = app.headless_app if app.should_init_task_manager_headless() else app.app
    controller = ui.start_controller
    if not getattr(controller, "_oksp_child_start", False):
        start = _wrap_start_child_session(controller._start_child_session.__func__)
        controller._start_child_session = MethodType(start, controller)
        controller._oksp_child_start = True
    # on_run also fires on enqueue and inside HotelTask.run. Only this seam
    # runs once on the executor before the first frame of a one-time task.
    if not getattr(executor, "_oksp_child_prepare", False):
        prepare = _wrap_prepare_task_for_run(executor._prepare_task_for_run.__func__)
        executor._prepare_task_for_run = MethodType(prepare, executor)
        executor._oksp_child_prepare = True

def agent_script():
    return os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "child_session_agent.py"))


def install():
    """Install project child-session hooks in-process (no upstream files are changed)."""
    global _INSTALLED
    if _INSTALLED:
        return
    from ok.child_session import host
    from ok.device import DeviceManager as device_manager_module

    host.agent_script = agent_script
    from ok.child_session.host import project_dir as child_project_dir
    from src.child_session_paths import configure as configure_child_state
    configure_child_state(child_project_dir())

    # MainWindow imports this factory lazily. Keep the native QWidget, signals,
    # login and status handling; never overwrite methods on the framework class.
    from ok.ui.qt.child_session import child_session_tab
    NativeTab = child_session_tab.ChildSessionTab

    class ProjectChildSessionTab(NativeTab):
        def _maybe_auto_start(self):
            # Opening or refreshing the page must not log in to Windows.
            self._auto_start_checked = True

        def start_session(self, ask_password=False):
            self._ok_user_connect = True
            try:
                result = NativeTab.start_session(self, ask_password)
            except BaseException:
                self._ok_user_connect = False
                self._ok_consent_generation = None
                raise
            self._ok_consent_generation = self._launch_generation
            return result

        def _on_start_requested(self):
            self._ok_explicit_task_start = True
            try:
                return NativeTab._on_start_requested(self)
            except BaseException:
                self._ok_explicit_task_start = False
                raise

        def _apply_status(self, status):
            dm = self.device_manager
            if not hasattr(dm, "_ok_child_tabs"):
                dm._ok_child_tabs = []
            if self not in dm._ok_child_tabs:
                dm._ok_child_tabs.append(self)
            result = NativeTab._apply_status(self, status)
            try:
                maybe_auto_start_child_game(self, status)
            except Exception as exc:
                from ok.util.logger import Logger
                Logger.get_logger(__name__).warning(f"child session auto game start hook failed: {exc}")
            return result

        def toggle_session(self):
            if self.view.is_connected or self._starting:
                clear_consent(self)
            return NativeTab.toggle_session(self)

        def _on_disconnected(self, reason):
            clear_consent(self)
            return NativeTab._on_disconnected(self, reason)

    def clear_consent(tab):
        tab._ok_stop_epoch = getattr(tab, "_ok_stop_epoch", 0) + 1
        tab._ok_autostart_session = None
        tab._ok_inspected_session = None
        tab._ok_user_connect = False
        tab._ok_explicit_task_start = False
        tab._ok_consent_generation = None

    child_session_tab.ChildSessionTab = ProjectChildSessionTab


    device_manager_module.ChildSessionInteraction = ChildSessionAdapter
    _INSTALLED = True


def _ok_switch_busy(dm):
    """True while a task/job/auto-entry could still be using the current capture or input."""
    from ok import og
    executor = getattr(og, 'executor', None) or getattr(dm, 'executor', None)
    if executor is not None:
        if getattr(executor, 'current_task', None) is not None:
            return '任务运行中'
        if getattr(executor, 'current_job', None) is not None:
            return '执行器任务运行中'
        if getattr(executor, '_exclusive_owner', None) is not None:
            return '执行器被独占占用'
    interaction = getattr(dm, 'interaction', None)
    if getattr(interaction, '_ok_auto_entry_active', False):
        return '子会话自动进入运行中'
    if getattr(interaction, '_ok_autostart_running', False):
        return '子会话自动启动运行中'
    for tab in getattr(dm, '_ok_child_tabs', ()):
        if getattr(tab, '_ok_autostart_running', False) or getattr(tab, '_starting', False):
            return '子会话启动或自动进入运行中'
    return None


def _ok_switch_close_capture(dm):
    """Close and detach a capture backend that must never be reused."""
    capture = getattr(dm, 'capture_method', None)
    try:
        dm.capture_method = None
    except Exception:
        pass
    if capture is not None:
        try:
            capture.close()
        except Exception:
            pass
    # Drop any interaction object holding the closed/stale capture. A later
    # successful do_start creates a fresh interaction via win_interaction_class.
    try:
        dm.interaction = None
    except Exception:
        pass
    return capture


def _ok_switch_record_failure(dm, exc=None, *, stage):
    """Explicitly report a switch failure; old closed backends are never reused."""
    target_capture = dm.config.get('capture') if getattr(dm, 'config', None) is not None else None
    error = {'stage': stage, 'capture': target_capture,
             'interaction': dm.config.get('interaction') if getattr(dm, 'config', None) is not None else None,
             'error_type': type(exc).__name__ if exc is not None else 'capture_unavailable'}
    with dm._ok_switch_lock:
        dm._ok_switch_failed = True
        dm._ok_switch_error = dict(error)
        dm._ok_switch_pending = False
        dm._ok_switch_running = False
        _ok_switch_close_capture(dm)
    try:
        from ok.util.logger import Logger
        Logger.get_logger(__name__).warning(f'capture/interaction switch failed; direct retry required: {error}')
    except Exception:
        pass
    return error


def _title_owner(adapter):
    """(session, agent_pid) reported by the adapter's agent; None when unknown."""
    try:
        probe = adapter.client.call('ok_probe')
    except Exception:
        return None
    if not isinstance(probe, dict) or probe.get('error'):
        return None
    session, agent_pid = probe.get('session'), probe.get('agent_pid')
    if any(isinstance(value, bool) for value in (session, agent_pid)):
        return None
    try:
        session, agent_pid = int(session), int(agent_pid)
    except (TypeError, ValueError, OverflowError):
        return None
    if session <= 0 or agent_pid <= 0:
        return None
    return session, agent_pid


def _switch_user_message(message):
    """Log and show a message in OK's UI; never raises into a Qt slot."""
    try:
        from ok.util.logger import Logger
        Logger.get_logger(__name__).warning(message)
    except Exception:
        pass
    try:
        from ok.core.notifications import alert_error
        alert_error(message)
    except Exception:
        pass


def _runtime_log(message):
    try:
        from ok.util.logger import Logger
        Logger.get_logger(__name__).warning(message)
    except Exception:
        pass


def _child_game_path_notice(dm):
    """First ChildSession activation with a bad OK_SP_CHILD_GAME_PATH, e.g. a saved mode.

    The UI pick already alerts in set_capture; a saved active ChildSession is restored
    by do_start without it. Native captures are left alone.
    """
    error = getattr(dm, '_ok_child_game_path_error', None)
    if not error or getattr(dm, '_ok_child_game_path_alerted', False):
        return
    try:
        uses_child = dm.uses_child_session() is True
    except Exception:
        return
    if not uses_child:
        return
    dm._ok_child_game_path_alerted = True
    try:
        device = dm.get_preferred_device()
        own_path = dm.get_exe_path(device) if device is not None else None
    except Exception:
        own_path = None
    if own_path:
        _runtime_log('使用 OK 设备配置中的游戏路径；无效的 OK_SP_CHILD_GAME_PATH 已忽略。')
    _switch_user_message(error)


def _switch_refresh_ui():
    """Ask OK's connection popover to re-read the active capture/interaction."""
    try:
        from ok.core.events import communicate
        communicate.adb_devices.emit(True)
    except Exception:
        pass


def _switch_rejected(message):
    """A refused switch from the UI: tell the user and revert the picked option."""
    _switch_user_message(message)
    _switch_refresh_ui()


def _install_switch_guards(dm):
    if getattr(dm, '_ok_switch_guards', False):
        return
    import threading as _threading
    original_set_capture = getattr(dm, 'set_capture', None)
    original_set_interaction = getattr(dm, 'set_interaction', None)
    dm._ok_switch_lock = _threading.RLock()
    dm._ok_switch_seq = 0
    dm._ok_switch_running = False
    dm._ok_switch_pending = False
    dm._ok_switch_failed = False
    dm._ok_switch_error = None
    dm._ok_switch_restarts = 0
    dm._ok_switch_applied_seq = 0
    dm._ok_switch_stale_failures = 0
    dm._ok_switch_stale_error = None

    # Keep one-shot reservations across host mode and failed factory attempts.
    # Blocking fields (clicked/wake/prompt_seen/receipts) are always restored: at
    # worst a reused PID ends in a pending-wait timeout, a safe stop. Only
    # entered_pid permits action, so it needs the same (session, agent_pid); a
    # restarted agent can reuse a game PID number and must not skip title preparation.
    title_state = {}
    title_owner = [None]
    title_fields = ("clicked_pid", "clicked_hwnd", "entered_pid", "wake_clicked_pid",
                    "wake_clicked_hwnd", "prompt_seen_pid", "prompt_seen_hwnd",
                    "last_click_receipt", "last_wake_receipt")

    def title_snapshot(adapter):
        """Read title state and its (session, agent_pid) owner outside the switch lock."""
        if not isinstance(adapter, ChildSessionAdapter):
            return None
        with adapter._lock:
            state = {"_ok_title_" + field: getattr(adapter, "_ok_title_" + field, None)
                     for field in title_fields}
        if state.get("_ok_title_entered_pid") is None:
            return state, None
        return state, _title_owner(adapter)

    def remember_title(adapter, snapshot):
        if snapshot is None or getattr(dm, "interaction", None) is not adapter:
            return
        state, owner = snapshot
        title_state.clear()
        title_state.update(state)
        title_owner[0] = owner

    def late_request():
        # Handler still drops duplicate posts after our final sequence check
        # until it clears executing. Coalesce once without skip_if_running.
        return (not dm._ok_switch_running and getattr(dm, 'handler', None) is not None
                and getattr(dm, 'do_start', None) is not None
                and getattr(dm.handler, 'executing', None) == dm.do_start)

    def requeue_late():
        if dm.handler.post(dm.do_start, remove_existing=True) is False:
            _ok_switch_record_failure(dm, stage='reschedule_rejected')

    if callable(original_set_capture):
        def guarded_set_capture(capture, *args, **kwargs):
            reason = _ok_switch_busy(dm)
            if reason:
                # Called from OK's Qt slot, which has no try/except: do not raise.
                # Keep the current capture and let the popover re-read it.
                _switch_rejected(f'{reason}，不能切换截图方式；请先停止任务。')
                return False
            path_error = getattr(dm, '_ok_child_game_path_error', None)
            if capture == 'ChildSession' and path_error:
                dm._ok_child_game_path_alerted = True
                _switch_user_message(path_error)
            with dm._ok_switch_lock:
                before = dm.config.get('capture')
                retry_after_failure = bool(dm._ok_switch_failed and before == capture)
                if getattr(dm, "in_child_session", False):
                    before = dm._active_capture()
                changed = before != capture and not (
                    capture == "ChildSession" and not getattr(dm, "child_session_config", True))
                late = (changed or retry_after_failure) and late_request()
                if changed or retry_after_failure:
                    dm._ok_switch_seq += 1
            result = original_set_capture(capture, *args, **kwargs)
            # Upstream set_capture is a no-op when the saved target already equals
            # the requested one. After a failed attempt that target is still saved;
            # an explicit retry must restart do_start instead of staying dead.
            if retry_after_failure and dm.config.get('capture') == capture:
                starter = getattr(dm, 'start', None)
                if callable(starter):
                    starter()
            if late:
                requeue_late()
            return result
        guarded_set_capture._ok_wrapped = original_set_capture
        dm.set_capture = guarded_set_capture
    if callable(original_set_interaction):
        def guarded_set_interaction(interaction, *args, **kwargs):
            reason = _ok_switch_busy(dm)
            if reason:
                _switch_rejected(f'{reason}，不能切换输入方式；请先停止任务。')
                return False
            with dm._ok_switch_lock:
                name = interaction.__name__ if isinstance(interaction, type) else interaction
                active = getattr(dm, "_active_interaction", None)
                changed = not callable(active) or active() != name
                if name == "ChildSession" and not getattr(dm, "child_session_config", True):
                    changed = False
                if (changed and callable(active) and dm._active_capture() == "ChildSession"
                        and dm.child_session_config
                        and name not in dm.available_interaction_methods({"device": "windows"})):
                    changed = False
                if changed:
                    dm._ok_switch_seq += 1
                late = changed and late_request()
            result = original_set_interaction(interaction, *args, **kwargs)
            if late:
                requeue_late()
            return result
        guarded_set_interaction._ok_wrapped = original_set_interaction
        dm.set_interaction = guarded_set_interaction
    original_do_start = getattr(dm, 'do_start', None)
    handler = getattr(dm, 'handler', None)
    if callable(original_do_start) and handler is not None and callable(getattr(handler, 'post', None)):
        def controlled_do_start(*args, **kwargs):
            leaving = getattr(dm, "interaction", None)
            snapshot = None if dm._ok_switch_running else title_snapshot(leaving)
            with dm._ok_switch_lock:
                if dm._ok_switch_running:
                    # One shared do_start may already be applying an older target.
                    # Never run two mode transitions concurrently; coalesce to latest.
                    dm._ok_switch_pending = True
                    return None
                dm._ok_switch_running = True
                remember_title(leaving, snapshot)
                seq_before = dm._ok_switch_seq
                attempt_capture = dm.config.get('capture') if getattr(dm, 'config', None) is not None else None
                attempt_interaction = dm.config.get('interaction') if getattr(dm, 'config', None) is not None else None
                dm._ok_switch_pending = False
            try:
                result = original_do_start(*args, **kwargs)
            except BaseException as exc:
                with dm._ok_switch_lock:
                    seq_after = dm._ok_switch_seq
                    superseded = bool(dm._ok_switch_pending or seq_after != seq_before)
                    dm._ok_switch_pending = False
                    if not superseded:
                        dm._ok_switch_running = False
                if not superseded:
                    _ok_switch_record_failure(dm, exc, stage='do_start_exception')
                    raise
                # The old attempt failed, but a newer target was requested while it
                # was running. Its failure must not overwrite the newer request:
                # keep propagating the original exception, detach any partial
                # backend, and schedule exactly one fresh attempt for the latest
                # sequence. A failure of that fresh attempt is reported normally
                # and is not retried again here (no retry loop).
                stale = {'stage': 'do_start_exception', 'capture': attempt_capture,
                         'interaction': attempt_interaction, 'error_type': type(exc).__name__}
                post_exc = None
                post_failed = None
                with dm._ok_switch_lock:
                    dm._ok_switch_stale_failures = int(getattr(dm, '_ok_switch_stale_failures', 0) or 0) + 1
                    dm._ok_switch_stale_error = dict(stale)
                    _ok_switch_close_capture(dm)
                    dm._ok_switch_restarts += 1
                    try:
                        posted = handler.post(dm.do_start, remove_existing=True)
                    except Exception as err:
                        post_exc = err
                        post_failed = 'reschedule_exception'
                    else:
                        if posted is False:
                            post_failed = 'reschedule_rejected'
                    if post_failed:
                        dm._ok_switch_running = False
                    else:
                        dm._ok_switch_pending = True
                        dm._ok_switch_running = False
                if post_failed:
                    # The newer request itself could not be queued. Report that
                    # current failure, without hiding the original exception below.
                    _ok_switch_record_failure(dm, post_exc, stage=post_failed)
                raise
            adapter = getattr(dm, "interaction", None)
            expected_owner = title_owner[0]
            new_owner = (_title_owner(adapter) if expected_owner is not None
                         and isinstance(adapter, ChildSessionAdapter) else None)
            with dm._ok_switch_lock:
                seq_after = dm._ok_switch_seq
                pending = bool(dm._ok_switch_pending or seq_after != seq_before)
                if (not pending and isinstance(adapter, ChildSessionAdapter) and title_state
                        and getattr(dm, "interaction", None) is adapter):
                    same_owner = expected_owner is not None and new_owner == expected_owner
                    with adapter._lock:
                        for name, value in title_state.items():
                            if name == "_ok_title_entered_pid" and not same_owner:
                                continue
                            setattr(adapter, name, value)
                dm._ok_switch_pending = False
                dm._ok_switch_running = False
            if pending:
                # The framework call began for an older target. Its result is stale
                # even if the factory returned one; close/invalidate it and coalesce
                # one fresh do_start for the latest saved target.
                with dm._ok_switch_lock:
                    _ok_switch_close_capture(dm)
                    dm._ok_switch_restarts += 1
                    dm._ok_switch_pending = True
                try:
                    posted = handler.post(dm.do_start, remove_existing=True)
                except Exception as exc:
                    _ok_switch_record_failure(dm, exc, stage='reschedule_exception')
                    return result
                if posted is False:
                    _ok_switch_record_failure(dm, None, stage='reschedule_rejected')
                return result
            preferred = dm.get_preferred_device() if callable(getattr(dm, 'get_preferred_device', None)) else None
            if preferred is not None and getattr(dm, 'capture_method', None) is None:
                _ok_switch_record_failure(dm, None, stage='capture_unavailable')
                return result
            with dm._ok_switch_lock:
                dm._ok_switch_failed = False
                dm._ok_switch_error = None
                dm._ok_switch_applied_seq = seq_before
                dm._ok_switch_pending = False
            _child_game_path_notice(dm)
            return result
        controlled_do_start._ok_wrapped = original_do_start
        dm.do_start = controlled_do_start
    dm._ok_switch_guards = True


def activate_initial_capture(device_manager, capture):
    """Apply an explicit CLI preference once; the ordinary GUI keeps OK's saved active mode."""
    if not capture or device_manager is None:
        return False
    install()
    _install_switch_guards(device_manager)
    error = getattr(device_manager, '_ok_child_game_path_error', None)
    if capture == 'ChildSession' and error:
        raise RuntimeError(error)
    if device_manager.get_preferred_capture() == capture:
        return False
    setter = getattr(device_manager, 'set_capture', None)
    if not callable(setter):
        return False
    setter(capture)
    return True


def prepare_device_manager(device_manager):
    """Install per-app dynamic guards; never force temp/saved active mode or global adapter binding."""
    install()
    dm = device_manager
    _install_switch_guards(dm)
    tabs = getattr(dm, '_ok_child_tabs', None)
    if tabs is None:
        dm._ok_child_tabs = []
    configured = dm.child_session_config or {}
    game_path = configured.get("game_path") or os.getenv("OK_SP_CHILD_GAME_PATH", "").strip()
    dm._ok_child_game_path_error = None
    if game_path:
        if not os.path.isfile(game_path) or os.path.basename(game_path).casefold() != GAME_EXE.casefold():
            # The child runtime is installed for every GUI start, so a bad child-only
            # setting must not abort native mode. It is reported when ChildSession is used.
            dm._ok_child_game_path_error = CHILD_GAME_PATH_ERROR
            try:
                from ok.util.logger import Logger
                Logger.get_logger(__name__).warning(CHILD_GAME_PATH_ERROR)
            except Exception:
                pass
            return
        original = dm.get_exe_path
        def with_fallback(device):
            return original(device) or game_path
        dm.get_exe_path = with_fallback
