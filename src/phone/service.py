"""总开关、网络服务的开和关，以及手机和网页能做的全部操作。

操作只有下面 _do_ 开头的这些，参数只能是这里给出去的编号和选项。启动、停止走电脑按钮用的入口；改设置交给界面线程，
和电脑上的改动排在一起，不会两边同时写坏文件。
"""
import errno
import logging
import socket
import threading
import time

from src.phone import addresses, daily, settings, words
from src.phone.asking import Ask, confirm
from src.phone.axes import Axes
from src.phone.checks import Checks
from src.phone.gacha import Gacha
from src.phone.history import History, latest_frame
from src.phone.pairing import DEVICES, Pairing
from src.phone.records import Pending
from src.phone.server import PhoneServer, now_text, text_of
from src.phone.state import StateFeed, build, game, tasks_of
from src.phone.works import Works

log = logging.getLogger('ok')
ON, LAN, TELL, AGREED = '打开', '局域网也能打开', '用助手的通知渠道告诉我', '同意过的消耗'
DEFAULTS = {ON: False, LAN: False, TELL: True, DEVICES: [], AGREED: {}}
NAME = '手机远程'
PORT = 5183
TICK, LOOK = .5, 5
CAN = ['daily', 'settings', 'presets', 'training', 'pending', 'resume', 'gacha', 'axes', 'works', 'checks', 'log', 'shots', 'update']
SLOW_LAUNCH = 25  # 打开游戏超过这么多秒，多半在等人登录或更新
LAUNCH_TITLE = '白银之城启动'
LOCKED = '电脑锁屏或者断开了远程桌面'


class Hooks:
    """由界面传进来的几个动作。测试里直接用这一份。"""
    ui = staticmethod(lambda work: work())             # 交给界面线程做，做完返回
    refresh = staticmethod(lambda what: None)          # 让打开着的电脑页面重新读取
    switch = staticmethod(lambda task, on: task.enable() if on else task.disable())
    notify = staticmethod(lambda title, text: None)    # 走助手自己的通知渠道
    gacha_import = staticmethod(lambda *args: None)    # 抽卡的执行入口只允许抽卡页引用，由界面传入
    delete_plugin = staticmethod(lambda name: None)
    update = staticmethod(lambda version: None)


class PhoneService:
    can = CAN

    def __init__(self, exit_event, config=None, hooks=None, find=addresses.find, allowed=addresses.allowed, port=PORT):
        from ok import Config
        self.exit_event, self.hooks, self.name = exit_event, hooks or Hooks(), socket.gethostname()
        self.config = config if config is not None else Config(NAME, dict(DEFAULTS))
        self.pairing = Pairing(self.config)
        self.history, self.pending, self.gacha = History(), Pending(), Gacha(self)
        self.axes, self.works, self.checks = Axes(self), Works(self), Checks(self)
        self.launching, self.launch, self.launched_at = False, None, 0
        self.notice, self.blocked, self.needs, self.locked = None, None, None, False
        self._asked, self._start_failed, self._undo, self._need_since, self._preset = (), None, {}, {}, (None, '')
        self._find, self._allowed, self._port = find, allowed, port
        self.server, self.status, self._thread, self._wake = None, '', None, threading.Event()
        self.feed = StateFeed(lambda: build(self))

    # ---- 总开关 ----
    @property
    def on(self):
        return self.config.get(ON) is True

    def set_on(self, on):
        self.config[ON] = bool(on)
        self.apply()

    def set_lan(self, on):
        self.config[LAN] = bool(on)
        self._wake.set()

    def apply(self):
        """关着的时候，连线程都没有。"""
        self._wake.set()
        if self.on and (self._thread is None or not self._thread.is_alive()):
            self._wake.clear()
            self._thread = threading.Thread(target=self._run, name='PhoneService', daemon=True)
            self._thread.start()

    def _goes_on(self):
        return self.on and not self.exit_event.is_set()

    def _run(self):
        from ok.core.events import communicate
        self.history.connect(communicate)
        communicate.starting_emulator.connect(self._on_starting)
        communicate.notification.connect(self._on_notification)
        looked = None
        try:
            while self._goes_on():
                if looked is None or time.monotonic() - looked > LOOK or self._wake.is_set():
                    looked = time.monotonic()
                    self._follow_addresses()
                self._wake.clear()
                try:
                    self._tick()
                except Exception as error:
                    log.error('手机远程跟踪运行时出错：%s', type(error).__name__)
                self._wake.wait(TICK)
        finally:
            communicate.starting_emulator.disconnect(self._on_starting)
            communicate.notification.disconnect(self._on_notification)
            self.history.disconnect(communicate)
            self._close()
            self.status = ''

    def _follow_addresses(self):
        """Tailscale 断开再连上、换了帐号，地址都会变。"""
        places = self._find(self.config.get(LAN) is True)
        if self.server is not None and places == self._places:
            return
        self._close()
        self._places = places
        try:
            self.server = PhoneServer(self, self.pairing, places, self._port, self._allowed)
            self.status = '' if any(kind == addresses.TAILSCALE for kind, _ in places) else 'Tailscale 没有连接，现在只有这台电脑能打开。'
        except OSError as error:
            used = error.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(error, 'winerror', None) in (10048, 10013)
            self.status = f'端口 {self._port} 被别的程序占用了。' if used else '没能打开网络服务。'

    _places = None

    def _close(self):
        server, self.server = self.server, None
        if server is not None:
            server.close()

    # ---- 跟着运行 ----
    def _on_starting(self, done, error=None, *_more):
        if not done and not self.launching:
            self.launched_at, self.launch = time.monotonic(), None
        self.launching = not done
        if done and error:
            self._start_failed = str(error)
        elif done:
            self._asked = ()
        self._wake_tick()

    def _on_notification(self, message, title=None, error=False, *_more):
        from src.daily_flow.journal import is_pending_block
        if title == LAUNCH_TITLE and not error:
            self.launch = str(message)
        if error and is_pending_block(str(message)):
            self.blocked = {'at': now_text(), 'text': str(message)[:300], 'task': title if isinstance(title, str) else ''}
            self.tell('有一笔记录要核对', '核对之前，相关的任务不会继续。')

    def _wake_tick(self):
        self.feed.wake()

    def tell(self, title, text):
        if self.config.get(TELL) is True:
            try:
                self.hooks.notify(title, text)
            except Exception as error:
                log.warning('通知没有发出去：%s', type(error).__name__)

    def _tick(self):
        ended = self.history.tick()
        self.locked = self._locked()
        self._look_for_needs()
        if self._start_failed:
            reason, self._start_failed = self._start_failed, None
            asked, self._asked = self._asked, ()
            self.notice = {'at': now_text(), 'text': reason}
            for task in asked:
                self.history.failed_start(task, reason)
        for record in ended:
            self._ended(record)
        if ended:
            self.feed.wake()

    def _ended(self, record):
        state = record['state']
        if record['task'] == 'LauncherTask':  # 登录没有成功，OK 会把排着的任务都取消
            if state != 'done':
                self.notice = {'at': now_text(), 'text': record['text'] or '没能进入游戏，任务没有开始。'}
            return
        if not record['told'] and state != 'stopped':
            self.tell(f'{record["name"]}{ {"done": "做完了", "partial": "没有全部做完", "unclear": "有结果要核对"}.get(state, "停下来了")}', self._said(record))

    @staticmethod
    def _locked():
        """子会话有自己的桌面，外面锁屏不影响里面的游戏。"""
        from ok import og
        from src.config import child_selected
        return screen_locked() and not child_selected(og.device_manager)

    @staticmethod
    def _said(record):
        """跑完只提示，从不替用户关游戏，所以顺带说一声它还开着。"""
        text = record['text'].rstrip('。')
        parts = [text, '游戏还开着' if game()['state'] == 'open' else '']
        return '。'.join(part for part in parts if part)

    def _look_for_needs(self):
        """现在是不是在等人。每一种从看到它的那一刻开始计时。"""
        found = self._need()
        key = found and found['id']
        self._need_since = {key: self._need_since.get(key) or time.time()} if key else {}
        if found:
            since, patience = self._need_since[key], found.pop('seconds', None)
            found = {**found, 'since': text_of(since), 'until': text_of(since + patience) if patience else None}
        if found and (not self.needs or self.needs['id'] != key):
            self.tell(found['title'], found['text'])
        if found != self.needs:
            self.needs = found
            self.feed.wake()

    def _need(self):
        from src import log_overlay
        from src.daily_flow.modules.hotel import HAND_NOTE
        from src.daily_flow.modules.hotel_wait import HAND_SECONDS
        if self.launching:
            if self.locked:
                return {'id': 'locked', 'title': LOCKED, 'text': '解锁或者重新连上，才能打开游戏、开始任务。'}
            if time.monotonic() - self.launched_at > SLOW_LAUNCH:
                return {'id': 'launch', 'title': '游戏还没打开', 'text': self.launch or '可能要在电脑上登录、更新，或者关掉挡住启动器的窗口。'}
        if self.history.running() is None:
            return None
        if self.locked:
            return {'id': 'locked', 'title': LOCKED, 'text': '这时候点不了游戏，任务做不下去。'}
        hotel = self.find_task('HotelTask')
        if hotel is not None and (hotel.info or {}).get('旅馆寻路') == '，'.join(HAND_NOTE):
            return {'id': 'door', 'title': '旅馆走不进门', 'text': '到电脑前，走进任意一扇门，松手以后会自动接着打。', 'seconds': HAND_SECONDS}
        lines = log_overlay.alerting()
        if any(grade == log_overlay.WARN or log_overlay.ASK in text for grade, text in lines):
            return {'id': 'alert', 'title': lines[0][1], 'text': '。'.join(text for _, text in lines[1:])}
        return None

    # ---- 状态要用的 ----
    @staticmethod
    def find_task(name):
        from ok import og
        return next((task for task in og.executor.get_all_tasks() if type(task).__name__ == name), None)

    def daily_task(self):
        return self.find_task(daily.TASK)

    @staticmethod
    def active(task):
        from ok import og
        return bool(task.enabled or og.app.start_controller.is_task_pending(task))

    def active_tasks(self):
        from ok import og
        return [task for task in og.executor.onetime_tasks if self.active(task)]

    def pending_count(self):
        return self.pending.count()

    def global_list(self):
        from ok import og
        return settings.global_list(og.executor)

    def preset(self):
        """方案文件或日常设置变了才重新比对。"""
        task = self.daily_task()
        try:
            stamp = daily._store(task).path.stat().st_mtime_ns
        except OSError:
            return ''
        now = stamp, repr(dict(task.config))
        if self._preset[0] != now:
            self._preset = now, daily.current_preset(task)
        return self._preset[1]

    # ---- 操作 ----
    def execute(self, command, device):
        name = command.get('cmd')
        action = getattr(self, f'_do_{name}', None) if isinstance(name, str) else None
        if action is None:
            return {'ok': False, 'error': '这个版本的助手还不会做这件事，请先更新。'}
        try:
            reply = action(command, device) or {}
        except Ask as question:
            return question.reply()
        except (ValueError, OSError) as error:
            return {'ok': False, 'error': str(error) or '没有做成。'}
        except Exception as error:
            from src.daily_flow.failure import redact
            log.error('手机远程的操作 %s 出错：%s', name, type(error).__name__)
            return {'ok': False, 'error': f'没有做成：{redact(str(error), 120) or type(error).__name__}'}
        if not name.startswith('get'):
            reply['rev'] = self.feed.current(fresh=True)[0]
        return {'ok': True, **reply}

    def _runnable(self, command):
        from ok import og
        task = next((task for task, _, _ in tasks_of(og.executor) if type(task).__name__ == command.get('id')), None)
        if task is None:
            raise ValueError('没有这个任务。')
        return task

    def _agree(self, command, device, task):
        """会消耗的先说清楚。同样的消耗，在这个设备上同意过一次就不再问。"""
        lines = daily.spending(task) if type(task).__name__ == daily.TASK else words.costs(task)
        if not lines:
            return
        name, agreed = type(task).__name__, self.config.get(AGREED) or {}
        question = Ask(f'开始{task.name.split("（")[0]}？', lines, '开始')
        if (agreed.get(device['id']) or {}).get(name) == question.id:
            return
        confirm(command, question.title, question.lines, question.yes)
        known = {one['id'] for one in self.pairing.devices}
        self.config[AGREED] = {**{key: value for key, value in agreed.items() if key in known},
                               device['id']: {**(agreed.get(device['id']) or {}), name: question.id}}

    def _do_run(self, command, device):
        from ok import og
        task, controller = self._runnable(command), og.app.start_controller
        if task.enabled and task.paused:
            task.unpause()
            return
        if self.active(task):
            return
        if self.locked:
            raise ValueError(f'{LOCKED}，现在点不了游戏。')
        self._agree(command, device, task)
        self.notice = self.blocked = None
        self._asked = (*[one for one in self._asked if one is not task], task)
        controller.start(task)

    def _do_stop(self, _command, _device):
        self._asked = ()
        for task in self.active_tasks():
            self._end(task)

    def _do_cancel(self, command, _device):
        self._end(self._runnable(command))

    @staticmethod
    def _end(task):
        """和电脑上的停止按钮一样。正在录采集路线时，这样停也会存下来。"""
        from ok import og
        if og.app.start_controller.is_task_pending(task):
            og.app.start_controller.cancel_task(task)
        task.disable()
        if task.paused:
            task.unpause()

    def _do_pause(self, _command, _device):
        task = self.history.running()
        if task is None:
            raise ValueError('现在没有任务在运行。')
        task.pause()

    def _do_resume(self, _command, _device):
        for task in self.active_tasks():
            if task.paused:
                task.unpause()

    def _do_setWatching(self, command, _device):
        """助手的总开关。实时辅助开着，也要它在看画面才起作用。"""
        from ok import og
        if command.get('on') is not True:
            og.executor.pause()
        elif og.executor.connected():
            og.executor.start()
        else:
            og.app.start_controller.start()

    def _do_openGame(self, _command, _device):
        from ok import og
        if self.locked:
            raise ValueError(f'{LOCKED}，现在打不开游戏。')
        self.notice = None
        og.app.start_controller.start()

    def _do_closeGame(self, command, device):
        from ok import og
        running = [str(task.name).split('（')[0] for task in self.active_tasks()]
        leaves = og.global_config.get_config('Basic Options').get('Exit App when Game Exits') is True
        confirm(command, '关闭白银之城？', [f'「{"、".join(running)}」会先停下来。' if running else '游戏会马上关闭。',
                                      '电脑上开着「游戏关闭后退出助手」，关掉以后这里就连不上了。' if leaves else ''], '关闭游戏', '不关')
        self._do_stop(command, device)
        og.app.start_controller.cancel_start()
        self._close_game()

    def _close_game(self):
        from ok import og
        from src.config import child_selected
        if child_selected(og.device_manager):
            raise ValueError('子会话里的游戏，请在电脑上关闭。')
        og.device_manager.stop_hwnd()
        og.device_manager.refresh()
        self.feed.wake()

    def _do_setAssist(self, command, _device):
        from ok import og
        task = next((task for task in og.executor.trigger_tasks if type(task).__name__ == command.get('id') and getattr(task, 'visible', True)), None)
        if task is None:
            raise ValueError('没有这一项。')
        on = command.get('on') is True
        self.hooks.ui(lambda: self.hooks.switch(task, on))
        for _ in range(20):  # OK 在另一个线程里打开它
            if bool(task.enabled) == on:
                break
            time.sleep(.05)
        self.hooks.ui(lambda: self.hooks.refresh('tasks'))

    # ---- 设置 ----
    def _page(self, command):
        from ok import og
        page_id = str(command.get('page'))
        if page_id.startswith(settings.GLOBAL):
            found = next((page for page in settings.global_pages(og.executor) if page.id == page_id), None)
        else:
            name, _, item = page_id.partition('/')
            task = self.find_task(name)
            only = daily.item_keys(task, item) if item and name == daily.TASK and task is not None else None
            found = None if task is None or item and not only else settings.task_page(task, page_id, only)
        if found is None:
            raise ValueError('没有这一页设置。')
        return found

    def _reply(self, page):
        return {'page': {'id': page.id, 'settings': page.settings(), 'undo': page.id in self._undo}}

    def _unlocked(self, task):
        if type(task).__name__ == daily.TASK and self.active(task):
            raise ValueError('一键日常正在跑，先停下来再改。')

    def _write(self, task_or_none, work, what='settings'):
        """在界面线程里改，再让打开着的页面重新读取。"""
        def run():
            if task_or_none is not None:
                self._unlocked(task_or_none)
            result = work()
            self.hooks.refresh(what)
            return result
        return self.hooks.ui(run)

    def _do_getPage(self, command, _device):
        return self._reply(self._page(command))

    def _do_setSetting(self, command, _device):
        page = self._page(command)
        key, value = page.change(command.get('key'), command.get('value'), command)

        def work():
            page.config[key] = value
            if page.config.get(key) != value:
                raise ValueError('助手没有接受这个值。')
        self._write(page.task, work)
        self._undo.pop(page.id, None)
        return self._reply(self._page(command))

    def _do_resetPage(self, command, _device):
        page = self._page(command)
        if page.only is not None:
            raise ValueError('请在日常清单里恢复默认。')
        confirm(command, '全部恢复默认？', ['这一页的设置会回到刚装好时的样子。可以马上撤销。'], '恢复默认')
        before = {key: value for key, value in dict(page.config).items() if key != '高级设置'}
        enabled = page.config.get('_enabled')

        def work():
            page.config.reset_to_default()
            if enabled is not None:  # 实时辅助的开关不跟着设置一起变
                page.config['_enabled'] = enabled
        self._write(page.task, work)
        self._undo[page.id] = before
        return self._reply(self._page(command))

    def _do_undoReset(self, command, _device):
        page = self._page(command)
        before = self._undo.pop(page.id, None)
        if before is None:
            raise ValueError('没有可以撤销的内容。')

        def work():
            for key, value in before.items():
                if page.config.get(key) != value:
                    page.config[key] = value
        self._write(page.task, work)
        return self._reply(self._page(command))

    # ---- 一键日常 ----
    def _main(self):
        task = self.daily_task()
        if task is None:
            raise ValueError('这次启动的助手里没有一键日常。')
        return task

    def _do_setDaily(self, command, _device):
        task = self._main()
        changes = daily.set_items(task, command.get('items'), command)

        def work():
            for key, on in changes.items():
                task.config[key] = on
        self._write(task, work, 'daily')

    def _do_setOrder(self, command, _device):
        task = self._main()
        self._write(task, lambda: daily.set_order(task, command.get('order')), 'daily')

    def _do_getTraining(self, _command, _device):
        return {'training': daily.training(self._main())}

    def _do_setTraining(self, command, _device):
        task = self._main()
        key, value = daily.set_training(task, command.get('mode'), command.get('rows'), command)
        self._write(task, lambda: task.config.__setitem__(key, value))
        return {'training': daily.training(task)}

    def _do_getTrial(self, command, _device):
        task = self.find_task('WeeklyReviewTask') if command.get('task') == 'WeeklyReviewTask' else self._main()
        return {'text': daily.trial(task, command.get('kind'), command.get('energy'))}

    def _do_getLedger(self, _command, _device):
        return {'text': daily.ledger()}

    def _do_clearLedger(self, command, _device):
        return {'text': daily.clear_ledger(command)}

    def _do_getPresets(self, _command, _device):
        return {'presets': daily.presets(self._main())}

    def _do_editPreset(self, command, _device):
        task = self._main()
        daily.edit_preset(task, command.get('do'), command.get('name'), command, command.get('new'))
        return {'presets': daily.presets(task)}

    def _do_applyPreset(self, command, _device):
        task = self._main()
        self._unlocked(task)
        self._write(task, lambda: daily.apply_preset(task, command.get('name'), command), 'daily')

    def _do_getResume(self, _command, _device):
        return {'resume': daily.resume(self._main())}

    def _do_getIdentity(self, _command, _device):
        return {'resume': daily.check_identity(self._main())}

    def _do_clearResume(self, command, _device):
        task = self._main()
        daily.clear_resume(task, command)
        return {'resume': daily.resume(task)}

    # ---- 待核验记录 ----
    def _do_getPending(self, _command, _device):
        return {'records': self.pending.list()}

    def _do_archivePending(self, command, _device):
        text = self.pending.archive(command)
        self.blocked = None
        self.hooks.ui(lambda: self.hooks.refresh('pending'))
        return {'records': self.pending.list(), 'text': text}

    # ---- 画面、运行记录 ----
    def _do_getPicture(self, command, _device):
        from src.phone import picture
        frame = latest_frame() if self.history.running() is not None else None  # 用任务自己取到的画面，不去抢截图
        frame = picture.grab() if frame is None else frame
        return {'at': now_text(), 'image': picture.data_uri(picture.jpeg(frame, command.get('size')))}

    def _do_getRuns(self, _command, _device):
        return {'runs': self.history.runs}

    def _do_getRunPicture(self, command, _device):
        from src.phone import picture
        return {'image': picture.data_uri(self.history.picture(command.get('run')))}


def screen_locked():
    """锁屏，或者远程桌面断开时，打不开正在接收输入的桌面。只读，不影响任何东西。"""
    import ctypes
    try:
        user32 = ctypes.windll.user32
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        desktop = user32.OpenInputDesktop(0, False, 0x0100)
    except (AttributeError, OSError):
        return False
    if not desktop:
        return True
    user32.CloseDesktop(ctypes.c_void_p(desktop))
    return False


def _add(kind, names):
    """把各模块里的操作接到 service 上：getAxis → self.axes.getAxis(command)。"""
    for name in names:
        def act(self, command, _device, name=name):
            return getattr(getattr(self, kind), name)(command)
        setattr(PhoneService, f'_do_{name}', act)


_add('gacha', Gacha.actions)
_add('axes', Axes.actions)
_add('works', Works.actions)
_add('checks', Checks.actions)
