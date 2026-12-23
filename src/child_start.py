"""子会话里的游戏启动：启动命令只发一次、等游戏窗口出现，以及启动后自动进入游戏。

怎样找启动器、什么时候可以点「开始游戏」仍在 src/child_session_runtime.py。
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from src import child_session_runtime as rt

WINDOW_TIMEOUT = 600.0   # 发出启动后等游戏窗口的总上限，与本机启动相同
LAUNCH_CHECK = 60.0      # 过了这么久还没有窗口时，开始看启动器是否又回到「开始游戏」
STABLE_SECONDS = 5.0     # 窗口尺寸保持这么久才算就绪，与 OK 相同
RESEND_AFTER = 30.0      # 上一次启动刚发出时，新的请求先等它生效，不再点一次


class GameStart:
    """一个设备管理器的启动记录，不随适配器重建丢失。lock 保证手动开始和连接后自动启动不同时进行。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.session, self.sent_at = None, None

    @classmethod
    def of(cls, dm):
        return dm.__dict__.setdefault('_ok_game_start', cls())

    def recent(self, session):
        return (self.session == session and self.sent_at is not None
                and time.monotonic() - self.sent_at < RESEND_AFTER)


class StartRequest:
    """一次启动请求。同一条命令最多发送一次；没有收到结果也算已发送。"""

    def __init__(self, record, client):
        info = client.agent_info() or {}
        self.record, self.client, self.sent = record, client, set()
        self.identity = SimpleNamespace(agent_pid=info.get('pid'), session=info.get('session'))

    def send(self, cmd, **kwargs):
        """返回 agent 的应答；结果不明时返回 None。确定没有发出时抛出 InputNotSent。"""
        if cmd in self.sent:
            raise rt.InputNotSent('这次启动已经发送过同一条命令，没有重复发送。')
        self.sent.add(cmd)
        if cmd == 'launcher_start':
            self.record.session, self.record.sent_at = self.identity.session, time.monotonic()
        try:
            reply = rt._send_once(self.client, self.identity, cmd, kwargs)
        except rt.InputUnclear as error:
            _log(f'{cmd} 结果不明，只等待，不重发：{error}')
            return None
        except rt.InputNotSent:
            if cmd == 'launcher_start':
                self.record.sent_at = None
            raise
        return reply if isinstance(reply, dict) else None


def wait_for_window(client, stopped, timeout=WINDOW_TIMEOUT):
    """等游戏窗口出现并稳定。返回 (是否就绪, 原因)；stopped 为真时原因为空，由它自己提示。

    不按固定的短时限放弃：只要启动器没有回到「开始游戏」，就等到总时限。
    """
    started = checked = time.monotonic()
    size = since = None
    while not stopped():
        now = time.monotonic()
        info = client.try_call('window_info') or {}
        current = (int(info.get('width') or 0), int(info.get('height') or 0))
        if not info.get('exists') or min(current) < 100:
            size = since = None
        elif current != size:
            size, since = current, now
        elif now - since >= STABLE_SECONDS:
            return True, None
        if now - started >= timeout:
            return False, f'已等待 {timeout / 60:.0f} 分钟，仍没有看到游戏窗口'
        if size is None and now - started >= LAUNCH_CHECK and now - checked >= STABLE_SECONDS:
            checked = now
            if (client.try_call('launcher_info') or {}).get('startable'):
                return False, '游戏没有启动成功，启动器又回到了「开始游戏」'
        time.sleep(.5)
    return False, None


def request_entry(dm):
    """游戏由这里启动后，在 OK 的执行器线程上自动从标题画面进入游戏。不等结果。"""
    from ok import og
    executor = getattr(og, 'executor', None)
    if executor is None:
        return None
    try:
        return executor.submit(lambda: enter_after_start(dm, executor), name='child-title-entry')
    except Exception as error:  # 执行器被独占
        _log(f'没有自动进入游戏：{error}')
        return None


def enter_after_start(dm, executor):
    from src.child_title import TitleEntry
    adapter = dm.interaction
    if not isinstance(adapter, rt.ChildSessionAdapter):
        return False  # 已经断开或切换
    entry = TitleEntry(adapter, _entry_task(executor), started=True)
    window = adapter.hwnd_window
    if not window.is_foreground():
        window.bring_to_front()  # 启动器可能还在前面。与 OK 开始任务前的做法相同，只做一次
    adapter.on_run()
    try:
        return entry.run()
    except RuntimeError as error:
        if adapter.client.try_call('ping') is not None:  # 用户断开子会话时不提示
            rt._switch_user_message(f'自动进入游戏已停止：{error}')
        return False


def _entry_task(executor):
    """标题进入用到的识别和等待方法来自 OK 的 BaseTask；这个任务不登记，界面上看不到。"""
    from ok import BaseTask
    from ok.task.exceptions import TaskDisabledException

    class EntryTask(BaseTask):
        was_paused = executor.paused  # 还没开始过任务时，执行器本来就是暂停状态

        def sleep(self, seconds):
            super().sleep(seconds)
            self.was_paused = self.was_paused and executor.paused
            # 有任务在等时让给它：它会接着同一份记录进入，界面上也能停止和看到进度。
            if rt._onetime_tasks(executor) or executor.paused and not self.was_paused:
                raise TaskDisabledException()
    task = EntryTask(executor=executor, app=None)
    task.name = '自动进入游戏'
    return task


def _log(text):
    from ok.util.logger import Logger
    Logger.get_logger(__name__).info(f'子会话启动游戏：{text}')
