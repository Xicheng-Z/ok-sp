"""每次运行怎么结束的：谁启动的都记，带原因和最后的画面。

ok-sp 只给一键日常存报告，其他任务做完只留一行字。这里在任务结束时记下 ok-sp 自己给出的结论，不另作判断。
"""
import json
import logging
import secrets
import threading
import time
from pathlib import Path

from src.phone.server import now_text, text_of

log = logging.getLogger('ok')
FOLDER = Path('reports/phone')
KEPT = 80
SETTLES = 1.2  # 任务结束后，相关的通知在这么多秒里陆续到
QUIET = ('LauncherTask',)
DAILY = 'DailyUnifiedTask'
OVERALL = {'completed': 'done', 'no_work': 'done', 'partial': 'partial', 'not_returned': 'partial', 'timed_out': 'partial',
           'uncertain': 'partial', 'unconfirmed': 'partial'}


def latest_frame():
    """任务自己最近取到的画面，只读引用。OK 每次睡眠都会清掉当前帧，另留这一张给出错截图用。"""
    from ok import og
    return getattr(og.executor, '_last_frame', None)


def name_of(task):
    return str(task.name or type(task).__name__)


class History:
    def __init__(self, folder=FOLDER):
        self.folder, self.rev, self.runs, self._open, self._lock = Path(folder), 0, [], {}, threading.RLock()
        try:
            self.runs = json.loads((self.folder / 'runs.json').read_text(encoding='utf-8'))['runs']
        except (OSError, ValueError, KeyError, TypeError):
            self.runs = []

    def connect(self, events):
        for signal, callback in self._signals(events):
            signal.connect(callback)

    def disconnect(self, events):
        for signal, callback in self._signals(events):
            signal.disconnect(callback)

    def _signals(self, events):
        return (events.task_done, self._done), (events.notification, self._told), (events.screenshot, self._pictured)

    # ---- 事件只在这里记一笔。刚开始就失败的任务，可能在下一次 tick 之前就结束了 ----
    def _entry(self, task):
        return self._open.setdefault(task, {'start': task.start_time, 'outcome': getattr(task, 'outcome', None), 'over': None, 'frame': None})

    @staticmethod
    def _by(what):
        from ok import og
        return next((task for task in getattr(og.executor, 'onetime_tasks', ()) if what(task)), None)

    def _done(self, task):
        with self._lock:
            self._entry(task)['done'] = True

    def _told(self, message, title=None, error=False, *_more):
        task = self._by(lambda one: one.name == title)
        if task is not None and (error or message == 'Stopped') and not task.running:
            with self._lock:
                self._entry(task)['error' if error else 'stopped'] = str(message or '')

    def _pictured(self, frame, name=None, *_more):
        parts = str(name).split('_')  # error/error_<任务>_<异常>
        task = self._by(lambda one: type(one).__name__ == parts[1]) if parts[0] == 'error/error' and len(parts) > 2 else None
        if task is not None:
            with self._lock:
                self._entry(task)['frame'] = frame

    # ---- 跟着运行 ----
    @staticmethod
    def running():
        from ok import og
        task = getattr(og.executor, 'current_task', None)
        return task if task is not None and task in og.executor.onetime_tasks and task.running else None

    def tick(self):
        """约半秒一次。返回这段时间里结束的运行。"""
        running, ended, now = self.running(), [], time.monotonic()
        with self._lock:
            if running is not None:
                entry = self._entry(running)
                if entry['start'] != running.start_time:  # 结束以后马上又开始了
                    ended.append(self._finish(running, self._open.pop(running)))
                    entry = self._entry(running)
                frame = latest_frame()
                if frame is not None:
                    entry['frame'] = frame
            for task, entry in list(self._open.items()):
                if task is not running:
                    entry['over'] = entry['over'] or now
                    if now - entry['over'] > SETTLES:
                        ended.append(self._finish(task, self._open.pop(task)))
        return ended

    def _finish(self, task, entry):
        state, text, advice, detail = conclusion(task, entry)
        record = {'id': secrets.token_hex(6), 'task': type(task).__name__, 'name': name_of(task), 'startedAt': text_of(entry['start']),
                  'endedAt': now_text(), 'state': state, 'text': text, 'advice': advice, 'detail': detail, 'items': [], 'picture': False,
                  'told': 'error' in entry}
        if type(task).__name__ in QUIET:
            return record
        if type(task).__name__ == DAILY:
            record['items'] = daily_rows(task)
        if entry['frame'] is not None:
            record['picture'] = self._keep(record['id'], entry['frame'])
        self.add(record)
        return record

    def failed_start(self, task, reason):
        """游戏没打开，任务根本没跑起来，也要留一笔。"""
        moment = now_text()
        self.add({'id': secrets.token_hex(6), 'task': type(task).__name__, 'name': name_of(task), 'startedAt': moment, 'endedAt': moment,
                  'state': 'failed', 'text': reason, 'advice': '', 'detail': '', 'items': [], 'picture': False, 'told': True})

    def add(self, record):
        with self._lock:
            self.runs = [record, *self.runs][:KEPT]
            known = {run['id'] for run in self.runs}
            for path in self.folder.glob('*.jpg'):
                if path.stem not in known:
                    path.unlink(missing_ok=True)
            self._save()
            self.rev += 1

    def _keep(self, run_id, frame):
        from src.phone import picture
        try:
            data = picture.jpeg(frame)
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f'{run_id}.jpg').write_bytes(data)
            return True
        except Exception as error:
            log.warning('最后的画面没有存下来：%s', type(error).__name__)
            return False

    def picture(self, run_id):
        if not any(run['id'] == run_id and run['picture'] for run in self.runs):
            raise ValueError('这次运行没有留下画面。')
        try:
            return (self.folder / f'{run_id}.jpg').read_bytes()
        except OSError:
            raise ValueError('这张画面已经不在了。') from None

    def _save(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            temporary = self.folder / 'runs.tmp'
            temporary.write_text(json.dumps({'runs': self.runs}, ensure_ascii=False), encoding='utf-8')
            temporary.replace(self.folder / 'runs.json')
        except OSError as error:
            log.warning('运行记录没有存下来：%s', type(error).__name__)


def daily_rows(task):
    from src.phone.daily import ITEMS, progress
    try:
        return [{'name': ITEMS[key][1], **row} for key, row in progress(task).items() if key in ITEMS]
    except Exception:  # 逐项结果写不出来，总的结论照样留下
        return []


def conclusion(task, entry):
    """(状态, 一句话, 建议, 详情)。状态：done 做完，partial 部分完成，unclear 结果不明，failed 失败，stopped 停下。"""
    from src.daily_flow.failure import PENDING_KINDS, Kind
    from src.daily_flow.report import HEADLINE, report_detail, report_failure
    info = dict(getattr(task, 'info', None) or {})
    if type(task).__name__ == DAILY:
        report = getattr(task, 'daily_report', None)
        if report is not None and report.finished_at:
            found = report_failure(report)
            # 没看清、但也没有点领取的，没有东西可核对，只算没做完。
            doubt = report.pending or found is not None and (found.pending or found.kind in PENDING_KINDS)
            state = 'unclear' if doubt else OVERALL.get(report.overall_status, 'failed')
            if 'stopped' in entry and state != 'unclear':
                state = 'stopped'
            text = '全部做完' if state == 'done' else found.brief() if found is not None else str(info.get(HEADLINE, ''))
            return state, text, '' if state == 'done' else found.suggestion(), report_detail(report)
    found = getattr(task, 'outcome', None)
    if found is not None and found is not entry['outcome']:
        state = ('unclear' if found.pending or found.kind in PENDING_KINDS else 'done' if found.quiet else 'partial' if found.kind is Kind.PARTIAL
                 else 'stopped' if 'stopped' in entry or found.kind is Kind.TAKEOVER else 'failed')
        return state, found.reason if found.quiet else found.brief(), '' if found.quiet else found.suggestion(), found.report()
    if 'error' in entry:
        return 'failed', entry['error'] or '任务出错，停了下来。', '', ''
    if entry.get('done') and 'stopped' not in entry:
        return 'done', str(info.get('结果') or ''), '', ''
    return 'stopped', '', '', ''
