"""总开关、网络服务的开和关、现在是不是在等人，以及手机能做的几件事。

能做的只有 ACTIONS 里这几个，参数只能是任务的编号。运行和停止走电脑按钮用的入口，不发送游戏输入，不改设置。
"""
import errno
import logging
import socket
import threading
import time

from src.phone import addresses, picture
from src.phone.pairing import DEVICES, Pairing
from src.phone.runs import Runs
from src.phone.server import PhoneServer, problem, text_of
from src.phone.state import StateFeed, build, game_open, tasks_of

log = logging.getLogger('ok')
ON = '打开'
NAME, PORT = '手机远程', 5183
TICK, LOOK = .5, 5
RETRIES = 24  # 有地址没能打开时，每隔 LOOK 秒再试一次，最多这么多次，约 2 分钟
SLOW_LAUNCH = 25  # 打开游戏超过这么多秒，多半在等人登录或更新
LAUNCH_TITLE = '白银之城启动'
ACTIONS = 'run', 'cancel', 'stop', 'pause', 'resume'
STOP_WAIT = 3  # 点停止或取消时正好在启动，最多等这么多秒，把刚放进队列的也停掉。等不到就说没能确认
SEE_OUT = 2  # 助手退出时，最多等这么多秒，把刚停下的那一次记完。OK 自己最多等 3 秒
LOCKED = '电脑锁屏或者断开了远程桌面'


class PhoneService:
    def __init__(self, exit_event, config=None, find=addresses.find, allowed=addresses.allowed, port=PORT):
        from ok import Config
        self.exit_event, self.name = exit_event, socket.gethostname()
        self.config = config if config is not None else Config(NAME, {ON: False, DEVICES: []})
        self.pairing, self.runs = Pairing(self.config), None
        self.launch, self.launched_at = None, None
        self.needs, self.locked, self._acting = None, False, threading.Lock()
        self._find, self._allowed, self._port = find, allowed, port
        self.server, self.status, self._places, self._failed, self._tries = None, '', None, [], 0
        self._thread, self._starting, self._wake = None, threading.Lock(), threading.Event()
        self._recorded = threading.Event()  # 关的时候，刚停下的那一次已经记完
        self.feed = StateFeed(lambda: build(self))

    # ---- 总开关 ----
    @property
    def on(self):
        return self.config.get(ON) is True

    def set_on(self, on):
        self.config[ON] = bool(on)
        self.apply()

    def apply(self):
        """关着的时候，连线程都没有。"""
        self._wake.set()
        with self._starting:
            if self._goes_on() and self._thread is None:
                self._thread = threading.Thread(target=self._run, name='PhoneService', daemon=True)
                self._thread.start()

    def see_out(self):
        """助手要退出了。后台线程不会让它等，所以在这里等一下，时间有限。"""
        if self._thread is not None and not self._goes_on():
            self._wake.set()
            self._recorded.wait(SEE_OUT)

    def _goes_on(self):
        return self.on and not self.exit_event.is_set()

    def _run(self):
        while True:
            self._work()
            with self._starting:  # 收尾的时候又打开了，就接着做
                if not self._goes_on():
                    self._thread = None
                    return

    def _work(self):
        from ok.core.events import communicate
        self._recorded.clear()
        self.runs = Runs()  # 关着的时候跑过的不算
        signals = ((communicate.starting_emulator, self._on_starting), (communicate.notification, self._on_notification))
        for signal, act in signals:
            signal.connect(act)
        looked = self._places = None
        try:
            while self._goes_on():
                self._wake.clear()
                try:
                    if looked is None or time.monotonic() - looked > LOOK:
                        looked = time.monotonic()
                        self._follow_addresses()
                    self._tick()
                except Exception as error:
                    log.error('手机远程跟踪运行时出错：%s', type(error).__name__)
                self._wake.wait(TICK)
        finally:
            if self.server is not None:
                self.server.stop()  # 先不让人连，再等通知
            try:
                self.runs.finish(self.exit_event.is_set())
            except Exception as error:
                log.error('手机远程关闭时没有记完：%s', type(error).__name__)
            self._recorded.set()
            for signal, act in signals:
                signal.disconnect(act)
            self._close()
            self.status = ''

    def _follow_addresses(self):
        """Tailscale 断开再连上、换了帐号，地址都会变。没能打开的地址，过一会儿再试，次数有限。"""
        places = self._find()
        if places != self._places:
            self._places, self._tries = places, 0
            self._open()
        elif self._failed and self._tries < RETRIES:
            self._tries += 1
            # 先单独试一下，打得开才重开服务，正连着的网页不会白白断开。
            again = [(kind, address, problem(address, self._port)) for kind, address, _ in self._failed]
            if any(error is None for *_, error in again):
                self._open()
            else:
                self._failed = again
        else:
            return
        self.status = self._how()

    def _open(self):
        self._close()
        try:
            self.server = PhoneServer(self, self.pairing, self._places, self._port, self._allowed)
            self._failed = self.server.failed
        except OSError as error:
            self._failed = [(kind, address, error) for kind, address in self._places]

    def _how(self):
        """真正打开了哪些地址。没打开的写明原因，和还会不会再试。"""
        said = [f'{kind} {address} 没能打开：{why(error, self._port)}。' for kind, address, error in self._failed]
        if said:
            said.append('正在重试。' if self._tries < RETRIES else f'试了 {RETRIES} 次，不再重试。关掉再打开上面的开关，可以重新试。')
        if not any(kind == addresses.TAILSCALE for kind, _ in self._places):
            said.append('Tailscale 没有连接，现在只有这台电脑能打开。')
        return '\n'.join(said)

    def _close(self):
        server, self.server = self.server, None
        if server is not None:
            server.close()

    # ---- 跟着运行 ----
    def _on_starting(self, done, error=None, *_more):
        if done and error:
            self.runs.failed(str(error))
        self.feed.wake()

    def _on_notification(self, message, title=None, error=False, *_more):
        if title == LAUNCH_TITLE and not error:
            self.launch = str(message)
        self.runs.told(message, title, error)

    def _tick(self):
        self.runs.tick()
        if not self.runs.launching():
            self.launch, self.launched_at = None, None
        elif self.launched_at is None:
            self.launched_at = time.monotonic()
        self.locked = self._locked()
        self.needs = self._need()

    @staticmethod
    def _locked():
        """子会话有自己的桌面，外面锁屏不影响里面的游戏。"""
        from ok import og
        from src.config import child_selected
        return screen_locked() and not child_selected(og.device_manager)

    def _need(self):
        """现在是不是停下来等人。任务自己在画面上提醒的，用它的原话。"""
        from src import log_overlay
        running, launching = self.runs.running() is not None, self.launched_at is not None
        if self.locked and (running or launching):
            return {'title': LOCKED, 'text': '这时候点不了游戏。解锁或者重新连上，才能继续。'}
        lines = log_overlay.alerting()
        # 标红的是游戏尺寸不对，多半还没有任务在跑。标黄的是任务在等人，任务停了就不算。
        if any(grade == log_overlay.BAD or running and (grade == log_overlay.WARN or log_overlay.ASK in text) for grade, text in lines):
            return {'title': lines[0][1], 'text': '。'.join(text for _, text in lines[1:])}
        if launching and time.monotonic() - self.launched_at > SLOW_LAUNCH:
            if game_open():
                return {'title': '还没进入游戏', 'text': '可能要在电脑上登录，或者关掉挡住画面的窗口。'}
            return {'title': '游戏还没打开', 'text': self.launch or '可能要在电脑上登录、更新，或者关掉挡住启动器的窗口。'}
        return None

    # ---- server 要用的 ----
    def picture(self, run=''):
        """at 是截到这张画面的时刻，不是发出去的时刻。不知道时是 None。"""
        if run:
            return {'image': picture.data_uri(self.runs.picture(run))}
        at, frame = picture.grab(self.runs.running() is not None, self.runs.launching())
        return {'at': None if at is None else text_of(at), 'image': picture.data_uri(picture.jpeg(frame))}

    def act(self, command, allowed=lambda: True):
        """一次只做一件。两个设备同时点开始，后到的那个会看到它已经在排队。allowed() 说这个请求现在还算不算数。"""
        name = command.get('cmd')
        if name not in ACTIONS:
            raise ValueError('这个版本的助手不会做这件事，请先更新。')
        with self._acting:
            # 前面那件可能要做几秒，这时设备可能已经被移除，手机远程也可能关了。动手前再看一次。
            if not (self._goes_on() and allowed()):
                raise ValueError('手机远程已经关了，没有照做。')
            getattr(self, '_do_' + name)(*([self._task(command.get('id'))] if name in ('run', 'cancel') else ()))
        self.feed.wake()
        return {}

    @staticmethod
    def _task(name):
        from ok import og
        task = next((task for task, _, _ in tasks_of(og.executor) if type(task).__name__ == name), None)
        if task is None:
            raise ValueError('没有这个任务。')
        return task

    def _do_run(self, task):
        """和电脑上的「开始」一样，见 OK 的 tasks_page.start_task。第一次运行的说明要在电脑上看。"""
        from ok import og
        controller = og.app.start_controller
        if task.enabled and task.paused:
            task.unpause()
        if task.enabled or controller.is_task_pending(task):
            return
        if getattr(task, 'first_run_alert', None) and not task.config.get('_first_run_alert'):
            raise ValueError(f'「{task.name}」第一次运行有说明要看，请先在电脑上确认一次。')
        if self._locked():
            raise ValueError(f'{LOCKED}，现在点不了游戏。')
        controller.start(task)

    @staticmethod
    def _stop_one(task):
        """和电脑上的「停止」一样，见 OK 的 tasks_page.stop_task。返回它刚才是不是还在等游戏打开。"""
        from ok import og
        pending = og.app.start_controller.cancel_task(task)
        task.disable()
        if task.paused:
            task.unpause()
        return pending

    @staticmethod
    def _settle(again):
        """刚停过一次。手上要是有一次启动已经过了检查，它还会把任务放进队列：等它做完，再停一次才算停下。"""
        from ok import og
        done, end = threading.Event(), time.monotonic() + STOP_WAIT
        # 启动都在这条线程上做，停过以后再排进去的轮到了，停以前开始的就做完了。不看 starting：取消过的启动会让它一直亮着。
        og.app.start_controller.handler.post(done.set)
        while not done.wait(.05):
            again()
            if time.monotonic() > end:
                raise ValueError('电脑还在启动，没能确认已经停下，请过几秒再看一下。')
        again()

    def _do_cancel(self, task):
        from ok import og
        controller = og.app.start_controller
        before = vars(controller).get('_active_task')
        pending = self._stop_one(task)
        # 正在为别的任务打开游戏，这个还在名单里等：拿掉就不会再跑，不用等游戏打开。
        # before 是 None 时不算：OK 先查名单，再写 _active_task，中间那一刻启动的可能就是它。
        if pending and before is not None and before is not task and vars(controller).get('_active_task') is before:
            return

        def again():
            if task.enabled or task in og.executor.onetime_task_queue:
                self._stop_one(task)
        self._settle(again)

    def _do_stop(self):
        """全部停下，排队的和正在打开游戏的也一样。停下以后不会等游戏打开又自己跑起来。"""
        from ok import og

        def again():
            og.app.start_controller.cancel_start()  # 启动一开始会清掉取消标记，所以每次都要再说
            # 正在跑的最后停。先停它的话，排在后面的会马上接着跑，哪怕只有一瞬间。
            for task in sorted(og.executor.onetime_tasks, key=lambda one: bool(one.running)):
                if task.enabled or task in og.executor.onetime_task_queue:
                    self._stop_one(task)
        again()
        self._settle(again)

    def _do_pause(self):
        task = self.runs.running()
        if task is None:
            raise ValueError('现在没有任务在运行。')
        task.pause()

    def _do_resume(self):
        task = self.runs.running()
        if task is None:
            raise ValueError('现在没有任务在运行。')
        task.unpause()


def why(error, port):
    code = getattr(error, 'winerror', None) or error.errno
    if code in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
        return f'端口 {port} 被别的程序占用了'
    return '这个地址还没准备好' if code in (errno.EADDRNOTAVAIL, 10049) else f'系统返回错误 {code}'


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
