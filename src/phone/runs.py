"""正在跑的任务，和每一次是怎么停下的：谁启动的都记。说明用 ok-sp 自己写的那一句，不另作判断。"""
import json
import logging
import secrets
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from src.phone.server import text_of

log = logging.getLogger('ok')
DAILY, LAUNCHER = 'DailyUnifiedTask', 'LauncherTask'
NOT_IN = '没有进入游戏，任务没有开始。'
SAME = 3  # 打不开游戏时，OK 先给出原因，紧接着又发一条「已停止」。那只是同一件事
FOLDER, KEPT = Path('reports/phone'), 60
SETTLES = 1.2  # 任务结束后，相关的通知在这么多秒里陆续到
FIELDS = {'id', 'name', 'startedAt', 'endedAt', 'state', 'text', 'steps', 'picture'}


class Runs:
    _known = ()

    def __init__(self, folder=FOLDER):
        self.folder, self._failed_at, self._lock = Path(folder), 0, threading.Lock()
        self._seen, self._ends, self._ending, self._frame = None, {}, [], None
        self._before, self._blocked = None, ()  # 开始启动时画面上已有的提醒，和这次启动被什么挡住
        try:
            kept = json.loads((self.folder / 'runs.json').read_text(encoding='utf-8'))['runs']
            self.list = [one for one in kept if FIELDS <= one.keys()]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.list = []

    def _tasks(self):
        """助手退出时，OK 会先清空任务表。那时用清空以前的，最后停下的才认得出来。"""
        from ok import og
        self._known = list(getattr(og.executor, 'onetime_tasks', None) or self._known)
        return self._known

    def running(self):
        from ok import og
        task = getattr(og.executor, 'current_task', None)
        return task if task is not None and task.running and task in self._tasks() and type(task).__name__ != LAUNCHER else None

    def launching(self):
        """正在打开游戏或登录。不看 OK 的启动通知：等游戏窗口时取消，有的入口不发「结束」。"""
        from ok import og
        return any(og.app.start_controller.is_task_pending(task) or type(task).__name__ == LAUNCHER and task.enabled for task in self._tasks())

    # ---- 跟着运行 ----
    def told(self, message, title=None, error=False, *_more):
        """OK 在任务出错或被停下时发的通知。登录没有成功时，OK 会把排着的任务都取消。"""
        if not error and message != 'Stopped':
            return
        task = next((one for one in self._tasks() if one.name == title), None)
        if task is None:
            return
        if type(task).__name__ == LAUNCHER:
            if error:
                self.failed(str(message))
            else:
                self._look()
                self._not_in()
        else:
            said = str(message or '任务出错，停了下来。') if error else None
            # 通知停下以后才到，这时可能已经又跑起来了。还在跑的没有停，说的是上一次。
            before = [started for one, started, *_ in list(self._ending) if one is task]
            if before and (task.running or task.enabled):
                self._ends[task, before[-1]] = said
            elif not task.running:
                self._ends[task, task.start_time] = said

    def failed(self, *reasons, state='bad'):
        """游戏没有打开，任务根本没跑起来。几句话之间的「｜」和「结论」里的一样，网页按它分行。"""
        from src.daily_flow.failure import redact
        now = self._failed_at = time.time()
        self._add('打开游戏', now, now, state, '｜'.join(redact(one, 200) for one in reasons), [], None)

    def _look(self):
        """游戏尺寸不对时，ok-sp 只在画面上方提醒，时间到了就收起来，不另外报错。启动的时候记下它的原话。"""
        from src import log_overlay
        lines = log_overlay.alerting()
        if self._before is None:
            self._before = lines
        if lines and lines is not self._before:
            self._blocked = tuple(text for _, text in lines) if lines[0][0] == log_overlay.BAD else ()

    def _not_in(self):
        """没有进入游戏就停下了。刚记下的原因不盖掉。"""
        from src.startup_resize import AGAIN
        if time.time() - self._failed_at <= SAME:
            return
        if any(AGAIN in text for text in self._blocked):  # 等到了时间
            self.failed(*self._blocked)
        else:  # 自己取消的，不能再说「改好会自动继续」
            self.failed(*self._blocked[:1], NOT_IN, state='stopped')

    def _follow_launch(self):
        launching = self.launching()
        if launching or self._before is not None:
            self._look()
        if not launching:
            if self._blocked:
                self._not_in()
            self._before, self._blocked = None, ()

    def finish(self, leaving):
        """手机远程要关了。刚停下的照样等通知到齐再记，最多等 SETTLES 秒，到时候有什么记什么。

        leaving 是助手要退出：正在收尾的那一个也等一下，它马上就停。只是关掉开关的话，正在跑的不等。
        """
        end = time.monotonic() + SETTLES
        while True:
            last = time.monotonic() >= end
            self.tick(last)
            if last or not self._ending and not (leaving and self.running()):
                return
            time.sleep(.05)

    def tick(self, last=False):
        """约半秒一次。打开「手机远程」以前跑完的不算。last 是以后不会再来了，不再等通知。"""
        from src.phone import picture
        self._follow_launch()
        tasks, running, now = self._tasks(), self.running(), time.time()
        if self._seen is None:
            self._seen = {task: task.start_time for task in tasks if not task.running}
        for task in sorted(tasks, key=lambda one: one.start_time or 0):
            # 刚开始的那一瞬间，开始时间已经写了，running 还没有。这时它仍是启用的。
            if task.start_time and not task.running and not task.enabled and self._seen.get(task) != task.start_time:
                self._seen[task] = task.start_time
                if type(task).__name__ != LAUNCHER:
                    frame = self._frame[2] if self._frame and self._frame[:2] == (task, task.start_time) else None
                    # 再排队时 OK 会清空任务信息，又跑起来时报告也会换掉，所以先留一份。
                    kept = SimpleNamespace(info=dict(task.info or {}), daily_report=getattr(task, 'daily_report', None), outcome=getattr(task, 'outcome', None))
                    self._ending.append((task, task.start_time, now, kept, steps_of(task), frame))
        # 放在后面：排着的任务会马上接着跑，不能先盖掉上一个停下时的画面。
        if running is not None and (frame := picture.latest()[1]) is not None:
            self._frame = running, running.start_time, frame
        for one in list(self._ending):
            task, started, ended, kept, steps, frame = one
            if last or now - ended > SETTLES:  # 又排了队也照样等，不然晚到的「已停止」就没记上
                self._ending.remove(one)
                error = self._ends.pop((task, started), '')
                if task.start_time == started:  # 还没有再跑，收尾时后写的也算
                    state, text, steps = *ending(task, error, kept.info), steps_of(task)
                else:
                    state, text = ending(kept, error)
                self._add(str(task.name), started, ended, state, text, steps, frame)

    # ---- 记录 ----
    def _add(self, name, started, ended, state, text, steps, frame):
        record = {'id': secrets.token_hex(6), 'name': name, 'startedAt': text_of(started), 'endedAt': text_of(ended),
                  'state': state, 'text': text, 'steps': steps, 'picture': False}
        with self._lock:
            record['picture'] = self._keep(record['id'], frame)
            self.list = [record, *self.list][:KEPT]  # 只在这里加。存不下来也留着，下次一起存
            try:
                self._save()
            except OSError as error:
                log.warning('运行记录没有存下来：%s', type(error).__name__)

    def _keep(self, name, frame):
        """停下时的画面。和发给手机的一样先遮住 UID，没遮成就不留。"""
        from src.phone import picture
        if frame is None:
            return False
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f'{name}.jpg').write_bytes(picture.jpeg(frame))
            return True
        except Exception as error:
            log.warning('停下时的画面没有存下来：%s', type(error).__name__)
            return False

    def _save(self):
        temporary, known = self.folder / 'runs.tmp', {one['id'] for one in self.list}
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps({'runs': self.list}, ensure_ascii=False), encoding='utf-8')
        temporary.replace(self.folder / 'runs.json')
        for path in self.folder.glob('*.jpg'):
            if path.stem not in known:
                path.unlink(missing_ok=True)

    def picture(self, name):
        if not any(one['id'] == name and one['picture'] for one in self.list):
            raise ValueError('这次运行没有留下画面。')
        try:
            return (self.folder / f'{name}.jpg').read_bytes()
        except OSError:
            raise ValueError('这张画面已经不在了。') from None


def steps_of(task):
    """一键日常做到第几项，和电脑任务页上的一样。"""
    from src.daily_flow import daily_order
    if type(task).__name__ != DAILY:
        return []
    return [{'name': key, 'state': state, 'text': text, 'seconds': int(seconds)}
            for key, (state, text, seconds) in daily_order.progress(task).items()]


def ending(task, error='', info=None):
    """(状态, 说明)。说明是电脑上「结论」那一行，没写出来就出错停下的，用错误本身。error 为 None 表示被停下。

    状态：done 做完，check 有一笔结果要人核对，stopped 停下，bad 没做完。
    """
    from src.daily_flow.failure import Kind, redact
    from src.daily_flow.report import HEADLINE, report_failure
    info, report = dict(getattr(task, 'info', None) or info or {}), getattr(task, 'daily_report', None)
    said = str(info.get(HEADLINE) or info.get('结果') or '')
    if '｜' in said:
        found = report_failure(report) if report is not None else getattr(task, 'outcome', None)
        if found is None:
            return 'bad' if error else 'stopped' if error is None else 'done', said
        later = getattr(report, 'waiting_review', False)  # 下次运行时自动核对，不用人来
        return ('done' if found.quiet else 'check' if found.pending and not later
                else 'stopped' if error is None or found.kind is Kind.TAKEOVER else 'bad'), said
    if error:
        return 'bad', redact(error, 200)
    return ('stopped', '停下了。' + said) if error is None else ('done', said or '做完了。')
