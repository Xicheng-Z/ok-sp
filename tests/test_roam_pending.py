"""#143：重启后重新打开漫游页，核对上次没看清结果的足迹礼盒。

真的一键日常任务、总调度、漫游模块、读帧检查、网关和记录文件，只替换画面识别与键鼠。合成测试，不连接游戏。"""
import ast
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import cache
import importlib.util
import inspect
from pathlib import Path
import sys
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

try:
    import numpy as np
except ImportError:
    np = None
from src.daily_flow.daily_plan import TIERS
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import pc_ui, roam
from src.daily_flow.modules.reward_types import (
    CLOSE, ESC, HOME, MENU, OVERLAY, PC, ROAM, TODO_TRAINING,
)
from src.daily_flow.modules.reward_ui import Profile
from src.daily_flow.window_retry import INTERRUPTIONS, blocked
from tests.test_daily_flow_estate import load_task
from tests.test_pending_records import Fixture

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 26, 8, tzinfo=timezone(timedelta(hours=8)))
UID, OTHER = '100200300', '100200301'
SPOTS = {100: 342, 80: 429, 60: 515, 40: 601, 20: 688}
RECORD = 'daily-pending-roam.json'
LOST = object()     # 点击送达、游戏已发奖，助手没来得及核对
DROPPED = object()  # 点击没有生效


class Game:
    """假游戏。礼盒档位只由游戏自己改，助手只能打开页面、点按钮。"""

    def __init__(self, total=60, done=(20, 40), uid=UID):
        self.total, self.done, self.uid = total, set(done), uid
        self.page, self.landing, self.rows = HOME, ROAM, ()
        self.sent, self.shots, self.uids = [], 0, []
        self.uid_error = None              # 识别账号时抛出
        self.unreadable = self.covered = self.recovers = self.blank = False
        self.entry = 'shown'               # 主菜单的漫游入口：shown、missing、locked
        self.late, self.queue, self.gone = {}, [], []   # 第几次按键晚多少张画面才生效，None 是丢了
        self.native = None                 # 换成真的驱动时由用例给出
        self.refuse = self.fail = lambda number: None   # 第几次按键在按下前被拒、按下后出错
        self.on_shot = self.on_click = self.on_check = lambda *_: None

    def read_uid(self, frame):
        if not frame[0, 0, 0]:
            raise AssertionError('只能从漫游页的画面读账号')
        if self.uid_error:
            raise self.uid_error()
        return self.uids.pop(0) if self.uids else self.uid

    # 页面一律由真的 read_pc 和 read_roam 读出，这里只给模板命中、文字和像素。
    def hit(self, frame, features, spec, *_, **__):
        name = spec.name[len('sp_auto_'):]
        x, y, right, bottom = (round(v*n) for v, n in zip(spec.region, (1920, 1080)*2))
        center = (x+right)//2, (y+bottom)//2
        shown = {HOME: {'hud_h', 'hud_tab', 'hud_esc'}, MENU: {'menu_anchor', 'pass_entry', 'roam_entry'},
                 OVERLAY: {'obtained', 'close_text'}, ROAM: {'roam', 'foot'},
                 TODO_TRAINING: {'todo_training', 'training_on'} | (set() if self.unreadable else {'roam_off'}),
                 }.get(self.page, set())
        if self.blank:
            return None
        if self.page == MENU and self.entry != 'shown':
            shown = shown - {'roam_entry'}
            if name == 'menu_label' and self.entry == 'locked' and x == 720:
                return center
        if name in shown:
            return (559, 481) if name == 'roam_entry' else center
        if self.page != ROAM:
            return None
        if name == 'roam_claim':
            return (1542, 390) if self.rows and y <= 390 <= bottom else None
        tier = next((t for t, spot in SPOTS.items() if spot == center[1]), None)
        state = 'gift_locked' if tier and tier > self.total else 'gift_done' if tier in self.done else 'gift'
        return center if tier and name == state else None

    def look(self):
        """画面由什么决定。没有要画的内容时都算同一张。"""
        return self.page in (ROAM, TODO_TRAINING) and (
            self.page, self.covered, self.total, tuple(sorted(self.done)), bool(self.rows))

    def paint(self, frame):
        if self.page not in (ROAM, TODO_TRAINING):
            return
        light = 100 if self.covered else 200
        if self.page == TODO_TRAINING:
            frame[24:110, 26:222] = frame[205:276, 520:710] = light
            return
        frame[0, 0] = 1
        frame[191:281, 290:497] = light
        for tier, y in SPOTS.items():
            if tier <= self.total and tier not in self.done:
                frame[y-19:y+19, 309:347] = 200
                frame[y-27:y-15, 346:358] = 0, 0, 200
        if self.rows:
            frame[377:404, 1488:1503] = 200

    def number(self, crop, det):
        """足迹总数，单行识别。"""
        return [[(str(self.total), .5 if self.unreadable else .99)]]

    def words(self, frame, **_):
        """任务列表的文字，坐标换算回裁下来的那一块。"""
        height, width = frame.shape[:2]
        rows = self.rows or (('未完成', 20),)
        texts = [(rows[0][0], 700, 380), ('进度1/1' if self.rows else '进度0/1', 700, 432),
                 (f'+{rows[0][1]}', 1300, 390), ('领取' if self.rows else '前往', 1542, 390)]
        return [SimpleNamespace(name=text, x=(x-516)/1129*width, y=(y-285)/581*height, width=0, height=0)
                for text, x, y in texts]

    def press(self, key):
        self.sent.append(key)
        self.on_click(key)
        wait = self.late.get(len(self.sent), 0)
        if wait is None:
            self.gone.append(key)
        elif wait or self.queue:  # 按键按先后生效，后一下不会超过还没生效的前一下
            self.queue.append((max(self.shots + wait, self.queue[-1][0] + 3 if self.queue else 0), key))
        else:
            self.act(key)

    def arrive(self):
        due, self.queue = [k for n, k in self.queue if n <= self.shots], [q for q in self.queue if q[0] > self.shots]
        for key in due:
            self.act(key)

    def act(self, key):
        if key == ESC:
            self.page = {HOME: MENU, MENU: HOME, ROAM: MENU, TODO_TRAINING: MENU}.get(self.page, self.page)
        elif key == 'roam_entry':
            self.page = self.landing
        elif key == 'roam_tab':
            self.page = ROAM
        elif key == 'pass_entry':
            self.page = 'pass'
        elif key == 'footprint_claim':
            self.done.add(max(t for t in TIERS if t <= self.total and t not in self.done))
            self.page = OVERLAY
        elif key == CLOSE:
            self.page = ROAM

    @property
    def claims(self):
        return self.sent.count('footprint_claim')


PICTURES = OrderedDict()


def picture(game):
    """同样的画面只画一次。每次取图给独立的只读副本。"""
    key = game.look()
    if key not in PICTURES:
        frame = np.zeros((1080, 1920, 3), np.uint8)
        game.paint(frame)
        PICTURES[key] = frame
        if len(PICTURES) > 12:
            PICTURES.popitem(last=False)
    PICTURES.move_to_end(key)
    frame = PICTURES[key].copy()
    frame.flags.writeable = False
    return frame


@cache
def entry_class():
    """一键日常任务的源码只载入一次，每轮仍新建一个任务。"""
    return type(load_task()[0])


class Native:
    """方法名和参数与 LiveInput 一致，见 StandInTests。"""

    def __init__(self, game):
        self.game, self.target, self.size = game, 7, (1920, 1080)
        self.hwnd_window = SimpleNamespace(hwnd=7, visible_monitors=[])

    def check(self):
        self.game.on_check()
        return True

    def send_reward_esc(self, guard):
        self.send(ESC, guard)

    def send_reward_point(self, action, point, guard):
        self.send(action, guard)

    def send(self, key, guard):
        guard()
        self.game.refuse(len(self.game.sent)+1)
        self.game.press(key)
        self.game.fail(len(self.game.sent))


class Executor:
    """属性名与 OK TaskExecutor 一致，见 StandInTests。"""

    def __init__(self, game):
        native = game.native or Native(game)
        self.game, self._last_frame_time = game, 0
        self.interaction = SimpleNamespace(foreground_input=lambda: native)
        self.method = SimpleNamespace(hwnd_window=native.hwnd_window)
        titles = {f'sp_auto_{name}': SimpleNamespace(mat=np.full((40, 120, 3), 200, np.uint8))
                  for name in ('roam', 'todo_training')}
        self.feature_set = SimpleNamespace(check_size=lambda _: True, feature_exists=lambda _: True,
                                           get_feature_by_name=lambda frame, name: titles.get(name))
        self.ocr_lib = lambda name: SimpleNamespace(ocr=game.number)
        self.exit_event, self.check_enabled = SimpleNamespace(is_set=lambda: False), lambda: None

    def next_frame(self):
        self.game.shots += 1
        self.game.arrive()
        self.game.on_shot(self.game.shots)
        self._last_frame_time += 1
        return picture(self.game)


@contextmanager
def swapped(modules):
    """只换回自己放进去的模块。patch.dict 会把期间首次载入的模块一起清掉，每轮都要重新编译。"""
    kept = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)
    try:
        yield
    finally:
        for name, old in kept.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def stop_types():
    names = entry_class().run.__globals__
    return names['FinishedException'], names['TaskDisabledException']


def play(game, folder, now=lambda: NOW, *, fail_unchecked=False, **config):
    """从真的一键日常入口跑一轮，只开足迹。返回日报。"""
    task = entry_class()()
    task.config = dict(task.default_config)
    task.executor = Executor(game)
    task.config = {key: False if type(value) is bool else value for key, value in task.config.items()}
    task.config.update({'自动执行授权': True, '城中漫游/足迹': True, **config})
    task.show_results = Mock()
    task.ocr = game.words
    task.wait_window_ready = lambda *_: game.recovers
    clock = Mock(wraps=datetime)
    clock.now.side_effect = lambda *_: now()
    game.journal = journal = ActionJournal(folder / 'config.json')

    entry = {'ActionJournal': lambda: journal,
             'load_local_profiles': lambda: {k: Profile(execution_scope=PC) for k in ('reputation', 'achievement', 'roam', 'detective')}}
    errors = ModuleType('ok.task.exceptions')
    errors.FinishedException, errors.TaskDisabledException = stop_types()
    INTERRUPTIONS.clear()
    with patch.dict(type(task).run.__globals__, entry), \
            swapped({errors.__name__: errors}), \
            patch('src.daily_flow.daily_checkpoint_runtime.DEFAULT_CHECKPOINT_PATH', folder.parent / 'resume.json'), \
            patch('src.daily_flow.battle_mode.ensure_simple'), \
            patch('src.daily_flow.mode_prompt.next_frame', lambda task, take: take()), \
            patch.object(pc_ui, 'unique_hit', game.hit), patch.object(pc_ui, 'hud_key', lambda *_: None), \
            patch.object(pc_ui, '_estate_home', lambda *_: False), \
            patch.object(roam, 'uid', lambda frame, _: game.read_uid(frame), create=True):
        task.run()
    return task.show_results.call_args.args[0]


class Refused:
    """第 number 次按键第一次要按下时拒绝，之后窗口恢复。"""

    def __init__(self, number, error):
        self.number, self.error, self.hits = number, error, 0

    def __call__(self, number):
        if number == self.number and not self.hits:
            self.hits += 1
            raise self.error()


def lost_focus():
    return blocked('所选窗口不在前台，已停止输入。')


def released_badly():
    return OSError('松开按键失败')


class DriverCases:
    """按键和页面路线。用简单驱动和真的 LiveInput 各跑一遍。"""

    def setUp(self):
        super().setUp()
        self.addCleanup(INTERRUPTIONS.clear)
        self.path, self.now = self.dir / RECORD, NOW

    def play(self, game, **config):
        return play(game, self.dir, lambda: self.now, **config)

    def test_without_a_record_the_same_keys_are_sent_as_before(self):
        for start, keys in ((HOME, [ESC, 'roam_entry', 'footprint_claim', CLOSE, ESC]),
                            (MENU, ['roam_entry', 'footprint_claim', CLOSE, ESC]),
                            (ROAM, ['footprint_claim', CLOSE, ESC]),
                            (TODO_TRAINING, ['roam_tab', 'footprint_claim', CLOSE, ESC])):
            with self.subTest(start=start):
                game = Game()
                game.page = start
                self.play(game)
                self.assertEqual(game.sent, keys)

@unittest.skipIf(np is None, '需要 NumPy')
class RoamPendingTests(DriverCases, Fixture):
    pass


class Pad:
    """pynput 的键盘和鼠标。按下就交给假游戏，光标位置只记下来。"""
    spot = (0, 0)

    def __init__(self, game):
        self.game, self.down = game, []

    def modules(self):
        pad = self

        class Mouse:
            position = property(lambda _: pad.spot, lambda _, spot: setattr(pad, 'spot', tuple(spot)))
            press = staticmethod(lambda button: pad.press(pad.game.native.action))
            release = staticmethod(lambda button: pad.release())

        keyboard = ModuleType('pynput.keyboard')
        keyboard.Key, keyboard.Controller = {'esc': ESC}, lambda: SimpleNamespace(
            press=pad.press, release=lambda key: pad.release())
        mouse = ModuleType('pynput.mouse')
        mouse.Controller, mouse.Button = Mouse, SimpleNamespace(left='left')
        whole = ModuleType('pynput')
        whole.keyboard, whole.mouse = keyboard, mouse
        return {'pynput': whole, 'pynput.keyboard': keyboard, 'pynput.mouse': mouse}

    def press(self, key):
        self.down.append(key)
        self.game.press(key)

    def release(self):
        self.down.pop()
        self.game.fail(len(self.game.sent))


def load_live():
    """真的 estate_live 源码，只把系统接口换成替身。Linux 上没有 pywin32，也用这一份。"""
    try:
        import src.estate_live  # noqa: F401  Windows 上先载入真的依赖，别让它们记住替身
    except ImportError:
        pass
    names = ('psutil', 'pywintypes', 'win32api', 'win32con', 'win32gui', 'win32process', 'win32security',
             'ok.device.capture_methods.windows_graphics')
    stubs = {name: MagicMock() for name in names}
    stubs['pywintypes'].error = type('error', (Exception,), {})
    stubs[names[-1]].WindowsGraphicsCaptureMethod = object
    spec = importlib.util.spec_from_file_location('roam_pending_live', ROOT / 'src/estate_live.py')
    module = importlib.util.module_from_spec(spec)
    with swapped({**stubs, spec.name: module}):
        spec.loader.exec_module(module)
    return module


class RealDriver:
    """LiveInput 和 OK 的 PynputInteraction 都是真的，走到 pynput 才换成假游戏。"""

    @classmethod
    def setUpClass(cls):
        cls.live = load_live()

        class Driver(cls.live.LiveInput):
            def check(self):
                self.game.on_check()
                super().check()

            def click(self, *args, name=None, **kwargs):
                self.action = name  # 假游戏按动作名响应，不按坐标
                super().click(*args, name=name, **kwargs)
        cls.Driver = Driver

    def setUp(self):
        super().setUp()
        live = self.live
        self.checks, self.lose = [], lambda: False
        live.win32api.GetAsyncKeyState = lambda key: 0
        live.win32gui.GetForegroundWindow = self.foreground
        live.win32gui.WindowFromPoint = lambda spot: 7
        live.win32gui.ClientToScreen = lambda hwnd, spot: tuple(spot)
        live.win32gui.GetCursorPos = lambda: self.pad.spot
        self.enterContext(patch.object(live, 'host_input_ready', lambda _: True))
        self.enterContext(patch.object(live, '_reclaim_enabled', lambda: False))
        still = SimpleNamespace(sleep=lambda _: None, monotonic=time.monotonic)
        self.enterContext(patch.object(live, 'time', still))
        # OK 按下和松开之间也会等
        self.enterContext(patch.object(sys.modules[live.PynputInteraction.__module__], 'time', still))

    def foreground(self):
        return 999 if self.game.native.acting and self.lose() else 7

    def play(self, game, *modes, **config):
        native = object.__new__(self.Driver)
        native.target, native.size, native.identity = 7, (1920, 1080), 'game'
        native.is_background, native.acting, native.point, native._click_tol = False, False, None, 0
        native.hwnd_window = SimpleNamespace(hwnd=7, top_hwnd=7, top_offset_x=0, top_offset_y=0, visible_monitors=[])
        native.capture = SimpleNamespace(capture_hwnd=7, get_abs_cords=lambda x, y: (x, y))
        self.game, game.native, self.pad, native.game = game, native, Pad(game), game
        with swapped(self.pad.modules()), \
                patch.object(self.live.Window, 'identify', lambda _: 'game'):
            report = super().play(game, *modes, **config)
        self.assertEqual(self.pad.down, [])
        return report


@unittest.skipIf(np is None or not importlib.util.find_spec('ok'), '需要 NumPy 和 OK 输入库')
class RealDriverTests(RealDriver, DriverCases, Fixture):
    pass


class StandInTests(unittest.TestCase):
    def test_native_matches_live_input(self):
        tree = ast.parse((ROOT / 'src/estate_live.py').read_text(encoding='utf8'))
        live = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'LiveInput')
        real = {node.name: [a.arg for a in node.args.args] for node in live.body if isinstance(node, ast.FunctionDef)}
        for name in ('check', 'send_reward_esc', 'send_reward_point'):
            self.assertEqual(list(inspect.signature(getattr(Native, name)).parameters), real[name])
        kept = {node.attr for node in ast.walk(live) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'self' and isinstance(node.ctx, ast.Store)}
        self.assertLessEqual({'target', 'size'}, kept)

    @unittest.skipUnless(importlib.util.find_spec('ok'), '需要 OK 运行环境')
    def test_executor_matches_ok(self):
        from ok.task.TaskExecutor import TaskExecutor
        source = inspect.getsource(TaskExecutor)
        for name in ('_last_frame_time', 'interaction', 'method', 'feature_set', 'exit_event'):
            self.assertRegex(source, rf'self\.{name}\b')
        for name in ('next_frame', 'check_enabled', 'ocr_lib'):
            self.assertTrue(callable(getattr(TaskExecutor, name)))


if __name__ == '__main__':
    unittest.main()
