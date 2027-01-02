"""手机远程的运行和停止：用 OK 真的启动控制器，任务和游戏窗口是替身。停下以后不能等游戏打开又自己跑起来。"""
import importlib.util
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

HAS_OK = importlib.util.find_spec('ok') is not None


class Job:
    """只有启动控制器和手机远程用到的那几样。"""
    first_run_alert, visible, enable_after_start, paused, running, start_time = None, True, False, False, False, 0

    def __init__(self, name, executor):
        self.name, self.executor, self._enabled, self.config, self.info = name, executor, False, {}, {}

    enabled = property(lambda self: self._enabled)

    def info_clear(self):
        self.info.clear()

    def disable(self):
        self._enabled = False
        self.executor.onetime_task_queue = [one for one in self.executor.onetime_task_queue if one is not self]

    def pause(self):
        self.paused = True

    def unpause(self):
        self.paused = False


class HotelTask(Job):
    pass


class LauncherTask(Job):
    enable_after_start, visible = True, False


class Executor:
    current_task = exclusive_owner = None

    def __init__(self):
        self.onetime_task_queue, self.put, self.reached, self.gate, self.paused = [], 0, threading.Event(), None, True
        self.hotel, self.launcher = HotelTask('希尔伯特旅馆（实验）', self), LauncherTask('启动白银之城', self)
        self.onetime_tasks = [self.launcher, self.hotel]

    def get_all_tasks(self):
        return self.onetime_tasks

    def enqueue_onetime_task(self, task):
        self.pass_gate('enqueue')
        self.put += 1
        self.onetime_task_queue.append(task)

    def pass_gate(self, name):
        """测试让它停在这一步，看这时点停止会怎样。"""
        if self.gate == name:
            self.reached.set()
            time.sleep(.3)

    def start(self):
        self.paused = False


@unittest.skipUnless(HAS_OK, '需要 OK')
class RunAndStopTests(unittest.TestCase):
    def setUp(self):
        from ok.core.start_controller import StartController
        from ok.util.handler import ExitEvent
        from src.phone.runs import Runs
        from src.phone.service import ON, PhoneService
        from src.start_queue import install_full_start
        self.executor, over = Executor(), ExitEvent()
        self.addCleanup(over.set)
        self.hotel, self.launcher = self.executor.hotel, self.executor.launcher
        self.controller = StartController({'windows': {'start_exe': False}}, over)
        for step in ('resize_to_requested_size', 'check_auto_hdr', '_start_gpu_driver_post_processing_check'):
            setattr(self.controller, step, lambda: None)
        install_full_start(self.controller)  # ok-sp 平时也这样接
        for name, value in (('executor', self.executor), ('app', NS(start_controller=self.controller, tr=str)),
                            ('device_manager', NS(do_refresh=lambda _all: self.executor.pass_gate('refresh')))):
            self.enterContext(patch(f'ok.og.{name}', value, create=True))
        self.service = PhoneService.__new__(PhoneService)
        vars(self.service).update(config={ON: True}, exit_event=over, runs=Runs.__new__(Runs),
                                  feed=NS(wake=lambda: None), _acting=threading.Lock())
        self.enterContext(patch.object(PhoneService, '_locked', staticmethod(lambda: self.locked)))
        self.locked = False

    def run_hotel(self):
        self.service.act({'cmd': 'run', 'id': 'HotelTask'})

    def settled(self):
        """启动控制器把手上的事都做完。"""
        end = time.monotonic() + 5
        while (self.controller.starting or self.controller.is_task_pending(self.hotel)) and time.monotonic() < end:
            time.sleep(.01)
        done = threading.Event()
        self.controller.handler.post(done.set)
        self.assertTrue(done.wait(5))

    def test_a_task_goes_behind_the_opening_of_the_game_and_only_once(self):
        self.run_hotel()
        self.assertTrue(self.service.runs.launching())
        self.run_hotel()
        self.settled()
        self.run_hotel()
        self.settled()
        self.assertEqual(self.executor.onetime_task_queue, [self.launcher, self.hotel])

    def test_stopping_while_the_game_opens_drops_what_waits(self):
        self.run_hotel()
        self.settled()
        self.launcher.running = True
        self.service.act({'cmd': 'stop'})
        self.assertEqual((self.executor.onetime_task_queue, self.hotel.enabled, self.launcher.enabled), ([], False, False))
        self.assertTrue(self.controller._cancel_requested.is_set())  # 等游戏窗口的那一步也听得到
        self.assertFalse(self.service.runs.launching())

    def test_stopping_in_the_middle_of_a_start_leaves_nothing_behind(self):
        for gate in ('refresh', 'enqueue'):  # 还没入队，和正在入队的那一刻
            with self.subTest(gate):
                self.executor.gate = gate
                self.executor.reached.clear()
                self.run_hotel()
                self.assertTrue(self.executor.reached.wait(5))
                self.service.act({'cmd': 'stop'})
                self.settled()
                self.assertEqual((self.executor.onetime_task_queue, self.hotel.enabled, self.launcher.enabled), ([], False, False))

    def test_what_waits_goes_before_what_runs(self):
        self.run_hotel()
        self.settled()
        self.launcher.running, still = True, []  # 它排在列表最前面

        def disable(task):
            still.append((task, self.hotel.enabled))
            Job.disable(task)
        with patch.object(LauncherTask, 'disable', disable):
            self.service.act({'cmd': 'stop'})
        self.assertEqual(still, [(self.launcher, False)])  # 停下正在跑的那一刻，后面已经没有能接着跑的

    def test_a_start_after_a_stop_works_again(self):
        self.service.act({'cmd': 'stop'})
        self.run_hotel()
        self.settled()
        self.assertIn(self.hotel, self.executor.onetime_task_queue)

    def test_one_task_is_taken_out_and_the_rest_goes_on(self):
        self.run_hotel()
        self.settled()
        self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
        self.assertEqual(self.executor.onetime_task_queue, [self.launcher])

    def test_cancelling_while_another_task_runs_waits_for_the_in_flight_queueing(self):
        other = type('VineTask', (Job,), {})('红藤秘弈', self.executor)
        vars(other).update(_enabled=True, running=True)
        self.executor.onetime_tasks.append(other)
        self.executor.current_task = other
        for point in ('after_pending', 'before_enable'):
            with self.subTest(point):
                reached, proceed = threading.Event(), threading.Event()
                self.addCleanup(proceed.set)
                pending = self.controller.is_task_pending
                mark = self.controller._mark_task_enabled
                cancel = self.controller.cancel_task

                def pause_after_pending(task):
                    result = pending(task)
                    if result and task is self.hotel and threading.current_thread() is self.controller.handler.thread:
                        reached.set()
                        proceed.wait(5)
                    return result

                def pause_before_enable(task):
                    if task is self.hotel:
                        reached.set()
                        proceed.wait(5)
                    return mark(task)

                def cancel_then_go(task):
                    result = cancel(task)
                    proceed.set()
                    return result

                target = ('is_task_pending', pause_after_pending) if point == 'after_pending' else ('_mark_task_enabled', pause_before_enable)
                with patch.object(self.controller, *target), patch.object(self.controller, 'cancel_task', cancel_then_go):
                    self.run_hotel()
                    self.assertTrue(reached.wait(5))
                    self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
                self.settled()
                self.assertFalse(self.hotel.enabled)
                self.assertNotIn(self.hotel, self.executor.onetime_task_queue)
                self.assertTrue(other.enabled)

    def test_cancelling_while_a_full_start_enables_tasks_leaves_it_out(self):
        reached, proceed = threading.Event(), threading.Event()
        self.addCleanup(proceed.set)
        enqueue, disable = self.executor.enqueue_onetime_task, self.hotel.disable

        def pause_on_launcher(task):
            enqueue(task)
            if task is self.launcher:
                reached.set()
                proceed.wait(5)

        def disable_then_go():
            disable()
            proceed.set()

        with (patch.object(self.executor, 'enqueue_onetime_task', pause_on_launcher),
              patch.object(self.hotel, 'disable', disable_then_go)):
            self.run_hotel()
            self.assertTrue(reached.wait(5))
            self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
        self.settled()
        self.assertFalse(self.hotel.enabled)
        self.assertNotIn(self.hotel, self.executor.onetime_task_queue)
        self.assertEqual(self.executor.onetime_task_queue, [self.launcher])

    def test_cancelling_what_the_start_of_another_task_has_picked_up_leaves_it_out(self):
        """为别的任务打开游戏时，排在后面的会一起启用。名单已经取走，就不能当它还在等。"""
        other = type('VineTask', (Job,), {})('红藤秘弈', self.executor)
        self.executor.onetime_tasks.append(other)
        opening, asked, reached, proceed = (threading.Event() for _ in range(4))
        for one in (asked, proceed):
            self.addCleanup(one.set)
        enqueue, disable = self.executor.enqueue_onetime_task, self.hotel.disable

        def pause_on_other(task):
            enqueue(task)
            if task is other:
                reached.set()
                proceed.wait(5)

        with (patch('ok.og.device_manager.do_refresh', lambda _all: (opening.set(), asked.wait(5))),
              patch.object(self.executor, 'enqueue_onetime_task', pause_on_other),
              patch.object(self.hotel, 'disable', lambda: (disable(), proceed.set()))):
            self.service.act({'cmd': 'run', 'id': 'VineTask'})
            self.assertTrue(opening.wait(5))
            self.run_hotel()
            asked.set()
            self.assertTrue(reached.wait(5))
            self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
        self.settled()
        self.assertEqual((self.executor.onetime_task_queue, self.hotel.enabled), ([self.launcher, other], False))

    def test_cancelling_raises_when_a_start_does_not_finish(self):
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        with (patch('ok.og.device_manager.do_refresh', lambda _all: (reached.set(), release.wait(5))),
              patch('src.phone.service.STOP_WAIT', .05)):
            self.run_hotel()
            self.assertTrue(reached.wait(5))
            with self.assertRaises(ValueError):
                self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
        release.set()
        self.settled()

    def test_stopping_raises_when_a_start_does_not_finish(self):
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        with (patch('ok.og.device_manager.do_refresh', lambda _all: (reached.set(), release.wait(5))),
              patch('src.phone.service.STOP_WAIT', .05)):
            self.run_hotel()
            self.assertTrue(reached.wait(5))
            with self.assertRaises(ValueError):
                self.service.act({'cmd': 'stop'})
        release.set()
        self.settled()

    def test_cancelling_a_waiting_task_while_another_opens_the_game_returns_at_once(self):
        other = type('VineTask', (Job,), {})('红藤秘弈', self.executor)
        self.executor.onetime_tasks.append(other)
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        with patch('ok.og.device_manager.do_refresh', lambda _all: (reached.set(), release.wait(5))):
            self.service.act({'cmd': 'run', 'id': 'VineTask'})
            self.assertTrue(reached.wait(5))
            self.run_hotel()
            began = time.monotonic()
            self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
            self.assertLess(time.monotonic() - began, .5)
            self.assertFalse(self.controller.is_task_pending(self.hotel))
            release.set()
            self.settled()
        self.assertEqual(self.executor.onetime_task_queue, [self.launcher, other])
        self.assertFalse(self.hotel.enabled)

    def test_cancelling_before_a_start_runs_returns_at_once_even_when_starting_stays_true(self):
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.controller.handler.post(lambda: (reached.set(), release.wait(5)))
        self.assertTrue(reached.wait(5))
        cancel = self.controller.cancel_task

        def cancel_then_go(task):
            result = cancel(task)
            release.set()
            return result

        with patch.object(self.controller, 'cancel_task', cancel_then_go):
            self.run_hotel()
            began = time.monotonic()
            self.service.act({'cmd': 'cancel', 'id': 'HotelTask'})
        self.assertLess(time.monotonic() - began, .5)
        self.assertTrue(self.controller.starting)  # OK 跳过时不会清掉这个标记
        self.assertFalse(self.hotel.enabled)
        began = time.monotonic()
        self.service.act({'cmd': 'stop'})
        self.assertLess(time.monotonic() - began, .5)

    def test_stopping_still_cancels_when_do_start_clears_the_flag(self):
        reached, proceed = threading.Event(), threading.Event()
        self.addCleanup(proceed.set)
        pending, cancel_start, finished_launch = self.controller.is_task_pending, self.controller.cancel_start, []

        def pause_before_clear(task):
            result = pending(task)
            if result and task is self.hotel and threading.current_thread() is self.controller.handler.thread:
                reached.set()
                proceed.wait(5)
            return result

        def cancel_once_then_go():
            cancel_start()
            proceed.set()

        def wait_game(initial_refresh_done=False):
            end = time.monotonic() + 2
            while not self.controller._cancelled() and time.monotonic() < end:
                time.sleep(.01)
            ok = not self.controller._cancelled()
            finished_launch.append(ok)
            return ok

        self.controller.start_exe = True
        with (patch.object(self.controller, 'is_task_pending', pause_before_clear),
              patch.object(self.controller, 'cancel_start', cancel_once_then_go),
              patch.object(self.controller, 'start_device', wait_game)):
            self.run_hotel()
            self.assertTrue(reached.wait(5))
            self.service.act({'cmd': 'stop'})
        self.settled()
        self.assertEqual((finished_launch, self.executor.onetime_task_queue, self.hotel.enabled, self.launcher.enabled),
                         ([False], [], False, False))

    def test_a_first_run_has_to_be_confirmed_on_the_pc(self):
        self.hotel.first_run_alert = '先看说明'
        with self.assertRaisesRegex(ValueError, '请先在电脑上确认一次'):
            self.run_hotel()
        self.settled()
        self.assertFalse(self.executor.onetime_task_queue)
        self.assertNotIn('_first_run_alert', self.hotel.config)  # 不替用户确认
        self.hotel.config['_first_run_alert'] = '先看说明'  # 电脑上点过「确认」以后
        self.run_hotel()
        self.settled()
        self.assertIn(self.hotel, self.executor.onetime_task_queue)

    def test_nothing_starts_on_a_locked_pc_but_it_can_be_stopped(self):
        self.locked = True
        with self.assertRaisesRegex(ValueError, '锁屏'):
            self.run_hotel()
        self.service.act({'cmd': 'stop'})
        self.assertFalse(self.executor.put)

    def test_pausing_and_going_on(self):
        for name in ('pause', 'resume'):
            with self.assertRaises(ValueError):
                self.service.act({'cmd': name})
        vars(self.hotel).update(_enabled=True, running=True)
        self.executor.current_task = self.hotel
        self.service.act({'cmd': 'pause'})
        self.assertTrue(self.hotel.paused)
        self.service.act({'cmd': 'resume'})
        self.assertFalse(self.hotel.paused)
        self.service.act({'cmd': 'pause'})
        self.run_hotel()  # 对暂停着的任务点开始，就是继续
        self.assertFalse(self.hotel.paused)
        self.assertFalse(self.executor.put)

    def test_only_known_things_are_done(self):
        for wrong in ({}, {'cmd': 'work'}, {'cmd': '__init__'}, {'cmd': ['run']}, {'cmd': 'run'}, {'cmd': 'run', 'id': 'LauncherTask'}, {'cmd': 'cancel', 'id': {}}):
            with self.assertRaises(ValueError, msg=wrong):
                self.service.act(wrong)
        self.assertFalse(self.executor.put)


class NoInputTests(unittest.TestCase):
    def test_nothing_here_touches_keyboard_or_mouse(self):
        for path in (Path(__file__).parents[1] / 'src/phone').glob('*.py'):
            code = path.read_text(encoding='utf-8')
            for word in ('pynput', 'pyautogui', 'key_runtime', 'estate_input', 'estate_live', 'interaction', 'send_key', '.click('):
                self.assertNotIn(word, code, path.name)


if __name__ == '__main__':
    unittest.main()
