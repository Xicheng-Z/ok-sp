"""手机和网页看到的全部内容：一份完整的状态，变了才再发一次。"""
import json
import secrets
import threading
import time

from src.phone.server import text_of

HIDDEN = ('LauncherTask', 'GachaTask')
QUIET = {'Log', 'Error', 'Warning', '结论', '结果', '任务结果', '执行报告', '结果统计'}


def task_state(task, controller):
    if controller.is_task_pending(task):
        return 'starting'
    if not task.enabled:
        return 'idle'
    return 'paused' if task.paused else 'running' if task.running else 'queued'


def tasks_of(executor):
    """能单独运行的任务。只打一场的自动战斗在电脑上藏在常驻开关里，这里一样列出来。"""
    from src import task_registry as registry
    found = []
    for task in list(executor.onetime_tasks):
        item, name = registry.definition(task), type(task).__name__
        if name in HIDDEN or not (getattr(task, 'visible', True) or task.enabled or name == 'CombatTask'):
            continue
        group = (item.group if item and item.group else registry.LIVE if name == 'CombatTask' else registry.REST)
        found.append((task, group, item.icon if item else 'dots'))
    return found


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


def game(launching=False):
    from ok import og
    method = og.device_manager.capture_method
    try:
        here = method is not None and bool(method.connected())
    except Exception:  # 窗口正在关闭
        here = False
    return {'state': 'open' if here else 'opening' if launching else 'closed',
            'size': f'{method.width}×{method.height}' if here and method.width else None}


def build(service):
    from ok import og
    from src.phone import daily, words
    executor, controller = og.executor, og.app.start_controller
    tasks, run, queue = [], None, []
    for task, group, icon in tasks_of(executor):
        state = task_state(task, controller)
        name = type(task).__name__
        tasks.append({'id': name, 'name': str(task.name), 'icon': icon, 'group': group, 'state': state, 'set': words.brief(task)})
        if state in ('running', 'paused'):
            run = {'id': name, 'name': str(task.name), 'paused': state == 'paused', 'info': _info(task), 'lines': _lines(),
                   'startedAt': text_of(task.start_time) if task.start_time else None}
        elif state != 'idle':
            queue.append(name)
    order = [type(task).__name__ for task in list(executor.onetime_task_queue)]
    queue.sort(key=lambda one: order.index(one) if one in order else -1)
    main = service.daily_task()
    return {
        'pc': {'name': service.name, 'version': str(og.config.get('version')), 'locked': service.locked, 'can': service.can},
        'game': game(service.launching), 'launch': service.launch if service.launching else None,
        'run': run, 'queue': queue, 'paused': bool(executor.paused),
        'daily': None if main is None else {
            'items': daily.items(main), 'progress': daily.progress(main), 'costs': daily.spending(main), 'canOrder': daily.can_order(),
            'busy': service.active(main), 'preset': service.preset()},
        'tasks': tasks,
        'assists': [{'id': type(task).__name__, 'name': str(task.name), 'icon': _icon(task), 'on': bool(task.enabled), 'set': words.brief(task),
                     'status': _text((task.info or {}).get('状态') or '') if task.enabled else ''}
                    for task in list(executor.trigger_tasks) if getattr(task, 'visible', True)],
        'pages': service.global_list(), 'needs': service.needs, 'pending': service.pending_count(), 'blocked': service.blocked,
        'notice': service.notice, 'runsRev': service.history.rev, 'gacha': service.gacha.state, 'gachaRev': service.gacha.rev,
    }


def _icon(task):
    from src import task_registry as registry
    item = registry.definition(task)
    return item.icon if item else 'dots'


class StateFeed:
    """给状态编号，让设备等下一次变化。"""

    def __init__(self, make, again=.4):
        self._make, self._again = make, again
        self._changed, self._building = threading.Condition(), threading.Lock()
        self._start, self._number, self._json, self._state, self._made_at = secrets.token_hex(4), 0, None, None, 0

    def wake(self):
        with self._changed:
            self._made_at = 0
            self._changed.notify_all()

    def current(self, fresh=False):
        with self._building:
            if fresh or self._state is None or time.monotonic() - self._made_at > self._again:
                state = self._make()
                text = json.dumps(state, ensure_ascii=False, sort_keys=True, default=str)
                if text != self._json:
                    self._json, self._state = text, state
                    self._number += 1
                self._made_at = time.monotonic()
            return f'{self._start}.{self._number}', self._state

    def wait(self, after, patience, closing):
        """和 after 不同就马上返回 (编号, 状态)；到时间还没变化，状态是 None。"""
        end = time.monotonic() + patience
        while True:
            rev, state = self.current()
            if rev != after:
                return rev, state
            left = end - time.monotonic()
            if left <= 0 or closing.is_set():
                return rev, None
            with self._changed:
                self._changed.wait(min(left, self._again))
