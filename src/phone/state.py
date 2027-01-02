"""手机和网页看到的全部内容：一份完整的状态，变了才再发一次。"""
import json
import secrets
import threading
import time

from src.phone.runs import LAUNCHER, steps_of
from src.phone.server import text_of

HIDDEN = (LAUNCHER, 'GachaTask')
QUIET = {'Log', 'Error', 'Warning', '结论', '结果', '任务结果', '执行报告', '结果统计'}


def _text(value):
    return '、'.join(map(str, value)) if isinstance(value, (list, tuple, set)) else str(value)


def _info(task):
    from src.daily_flow.report import RESULT_PREFIX
    return [[str(key), _text(value)[:300]] for key, value in dict(getattr(task, 'info', None) or {}).items()
            if key not in QUIET and not str(key).startswith(RESULT_PREFIX) and value not in (None, '')]


def _lines():
    """日志小窗里的短句，最近几条。"""
    from src import log_overlay
    with log_overlay._lock:
        return [{'at': time.strftime('%H:%M:%S', time.localtime(at)), 'tone': grade, 'text': text}
                for at, grade, text in list(log_overlay._lines)[-8:]]


def tasks_of(executor):
    """能单独运行的任务，分组和电脑任务页一样。只打一场的自动战斗在电脑上藏在常驻开关里，这里一样列出来。"""
    from src import task_registry as registry
    found = []
    for task in list(executor.onetime_tasks):
        item, name = registry.definition(task), type(task).__name__
        if name in HIDDEN or not (getattr(task, 'visible', True) or task.enabled or name == 'CombatTask'):
            continue
        found.append((task, item.group if item and item.group else registry.LIVE if name == 'CombatTask' else registry.REST, item.icon if item else 'dots'))
    return found


def _state(task, controller, paused=False):
    if controller.is_task_pending(task):
        return 'queued'
    if not task.enabled:
        return 'idle'
    if task.paused or (task.running and paused):
        return 'paused'
    return 'running' if task.running else 'queued'


def game_open():
    from ok import og
    method = og.device_manager.capture_method
    try:
        return method is not None and bool(method.connected())
    except Exception:  # 窗口正在关闭
        return False


def build(service):
    from ok import og
    executor, controller = og.executor, og.app.start_controller
    run, launching = service.runs.running(), service.runs.launching()
    waiting = [task for task in list(executor.onetime_tasks) if task is not run and type(task).__name__ != LAUNCHER
               and (task.enabled or controller.is_task_pending(task))]
    order = list(executor.onetime_task_queue)
    waiting.sort(key=lambda task: order.index(task) if task in order else -1)
    return {
        'pc': {'name': service.name, 'version': str(og.config.get('version')), 'locked': service.locked},
        'game': 'open' if game_open() else 'closed', 'launching': launching, 'launch': service.launch if launching else None,
        'run': None if run is None else {
            'name': str(run.name), 'paused': bool(run.paused or executor.paused), 'startedAt': text_of(run.start_time),
            'info': _info(run), 'lines': _lines(), 'steps': steps_of(run)},
        'queue': [str(task.name) for task in waiting], 'needs': service.needs,
        'last': next(iter(service.runs.list), None),
        'tasks': [{'id': type(task).__name__, 'name': str(task.name), 'group': group, 'icon': icon,
                   'state': _state(task, controller, executor.paused)}
                  for task, group, icon in tasks_of(executor)],
    }


class StateFeed:
    """给状态编号，让设备等下一次变化。"""

    def __init__(self, make, again=.4):
        self._make, self._again = make, again
        self._changed, self._building = threading.Condition(), threading.Lock()
        self._wake_count = 0
        self._start, self._number, self._json, self._state, self._made_at = secrets.token_hex(4), 0, None, None, 0

    def wake(self):
        with self._changed:
            self._wake_count += 1
            self._made_at = None
            self._changed.notify_all()

    def current(self):
        with self._building:
            with self._changed:
                before = self._wake_count
                made_at = self._made_at
            if self._state is None or made_at is None or time.monotonic() - made_at > self._again:
                state = self._make()
                text = json.dumps(state, ensure_ascii=False, sort_keys=True, default=str)
                if text != self._json:
                    self._json, self._state = text, state
                    self._number += 1
                # 构建期间仍可收到启动或关闭通知，旧快照不能覆盖这次失效。
                with self._changed:
                    if before == self._wake_count:
                        self._made_at = time.monotonic()
            return f'{self._start}.{self._number}', self._state

    def wait(self, after, patience, over):
        """和 after 不同就马上返回 (编号, 状态)；到时间还没变化，或者 over() 说不用等了，状态是 None。"""
        end = time.monotonic() + patience
        while True:
            with self._changed:
                before = self._wake_count
            rev, state = self.current()
            if rev != after:
                return rev, state
            left = end - time.monotonic()
            if left <= 0 or over():
                return rev, None
            with self._changed:
                # 检查状态到进入等待之间已经收到通知时，直接重读。
                if before == self._wake_count:
                    self._changed.wait(min(left, self._again))
