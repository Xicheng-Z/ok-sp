"""常驻任务在轮转时点「开始」：真实的 OK 启动控制器和执行器循环，只替换启动游戏这一步。"""
import hashlib
import inspect
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import start_queue
from src.daily_flow.actions import acquire_window_lease
from tests import test_child_switch as base

if base.HAS_OK:
    from ok.core.start_controller import StartController
    from ok.util import blur as ok_blur
    from src.tasks import FramePumpTask as pump_module

OK_CHANGED = ('OK 的启动流程有变化。核对 src/start_queue.py 的假设仍然成立：任务先进入待启动列表；_do_start(None) 执行完整启动，'
              '最后用 _mark_task_enabled 启用列表里的任务。确认后更新这里的值。')


class StartQueueTests(base.ExecutorLoopTests):
    def setUp(self):
        super().setUp()
        signals = Mock()
        for mocker in (patch('ok.core.start_controller.og', self.og), patch('ok.core.start_controller.communicate', signals),
                       patch.object(StartController, 'check_auto_hdr'),
                       patch.object(StartController, '_start_gpu_driver_post_processing_check')):
            mocker.start()
            self.addCleanup(mocker.stop)
        self.controller = StartController({'windows': {'start_exe': True}}, self.executor.exit_event)
        self.og.app = SimpleNamespace(start_controller=self.controller, tr=str)
        self.starts, self.during, self.launched = [], lambda: None, True
        self.controller.start_device = self.start_device
        self.dm.do_refresh = self.refresh = Mock()
        start_queue.install_full_start(self.controller)
        self.other = self.task(type(self.manual), '第二个任务', enabled=False)
        self.ran = []
        for task in (self.manual, self.other):
            task.run = lambda task=task: self.run_until_disabled(task)
        self.executor.onetime_tasks.append(self.other)

    def run_until_disabled(self, task):
        self.ran.append(task)
        while True:
            task.sleep(.005)

    def start_device(self, initial_refresh_done=False):
        """代替启动游戏、调整窗口和核对身份。"""
        self.starts.append(initial_refresh_done)
        self.during()
        return self.launched and not self.controller._cancelled()

    def press(self, task=None, **kwargs):
        self.controller.start(task, **kwargs)
        handler = self.controller.handler
        self.until(lambda: not (self.controller.starting or handler.task_queue or handler.executing))

    def stop(self, task):
        task.disable()
        self.until(lambda: self.executor.current_task is not task)

    def test_task_start_is_a_full_start_whatever_the_triggers_do(self):
        self.until(lambda: self.executor.current_task is self.pump)
        for count in range(1, 21):
            self.press(self.manual)
            self.assertEqual((len(self.starts), self.refresh.call_count), (count, count))
            self.until(lambda: len(self.ran) == count)
            self.stop(self.manual)
        self.assert_frames()

    def test_start_while_a_helper_is_fighting(self):
        self.start_fight()
        self.press(self.manual)
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(self.ran, [])  # 等它打完
        self.fight.clear()
        self.until(lambda: self.ran == [self.manual])

    def test_second_task_only_queues(self):
        self.press(self.manual)
        self.until(lambda: self.ran)
        self.press(self.other)
        self.assertEqual(len(self.starts), 1)
        self.assertTrue(self.other.enabled)
        self.stop(self.manual)
        self.until(lambda: self.ran == [self.manual, self.other])

    def test_task_queued_but_not_running_yet_counts(self):
        """前一个任务刚启用、执行器还停在常驻任务上：不能再启动一次。"""
        self.start_fight()
        self.press(self.manual)
        self.press(self.other)
        self.assertEqual(len(self.starts), 1)
        self.fight.clear()
        self.until(lambda: self.ran == [self.manual])
        self.stop(self.manual)
        self.until(lambda: self.ran == [self.manual, self.other])

    def test_two_quick_clicks_start_once(self):
        go, inside = threading.Event(), threading.Event()
        self.during = lambda: inside.set() or go.wait(5)
        self.controller.start(self.manual, exit_after=True)
        self.assertTrue(inside.wait(5))
        self.controller.start(self.other)
        go.set()
        self.until(lambda: self.manual.enabled and self.other.enabled)
        self.assertEqual((self.manual.exit_after_task, self.other.exit_after_task), (True, False))
        self.until(lambda: self.ran == [self.manual])
        self.stop(self.manual)
        self.until(lambda: self.ran == [self.manual, self.other])
        self.assertEqual(len(self.starts), 1)

    def test_paused_task_is_resumed_without_a_start(self):
        self.press(self.manual)
        self.until(lambda: self.ran)
        self.manual.pause()
        self.press(self.manual)
        self.assertEqual((self.manual.paused, len(self.starts), self.ran), (False, 1, [self.manual]))

    def test_paused_and_idle(self):
        self.executor.pause()
        self.press(self.manual)
        self.assertEqual(len(self.starts), 1)
        self.until(lambda: self.ran)

    def test_run_bar_and_command_line(self):
        self.press()
        self.assertEqual((len(self.starts), self.ran), (1, []))
        self.press(1)  # -t 2
        self.assertEqual(len(self.starts), 2)
        self.until(lambda: self.ran == [self.other])

    def test_cancel_while_the_game_starts(self):
        for cancel in (lambda: self.controller.cancel_task(self.manual), self.controller.cancel_start):
            self.during = cancel
            self.press(self.manual, exit_after=True)
            self.assertFalse(self.manual.enabled or self.manual.exit_after_task or self.controller.is_task_pending(self.manual))
        self.assertEqual(self.ran, [])
        self.during = lambda: None
        self.press(self.manual)  # 取消的那次要求的「完成后退出」不留到这一次
        self.assertEqual((self.manual.enabled, self.manual.exit_after_task), (True, False))

    def test_exit_after_task_is_kept_only_when_it_runs(self):
        self.launched = False
        self.press(self.manual, exit_after=True)
        self.assertFalse(self.manual.enabled or self.manual.exit_after_task)
        self.launched = True
        self.press(self.manual, exit_after=True)
        self.assertEqual((self.manual.enabled, self.manual.exit_after_task, self.other.exit_after_task), (True, True, False))
        self.manual.exit_after_task = False
        self.press(self.other)  # 下一次开始不带退出
        self.assertFalse(self.other.exit_after_task)

    def test_busy_ignores_triggers_that_only_watch(self):
        self.until(lambda: self.executor.current_task is self.pump)
        self.assertFalse(start_queue.busy(self.executor))
        self.start_fight()
        self.assertTrue(start_queue.busy(self.executor))
        self.fight.clear()
        self.until(lambda: not start_queue.busy(self.executor))
        self.manual._enabled = True
        self.assertTrue(start_queue.busy(self.executor))
        self.manual._enabled = False
        self.until(lambda: self.executor.current_task is not self.manual)
        with acquire_window_lease():
            self.assertTrue(start_queue.busy(self.executor))
        self.assertTrue(start_queue.busy(SimpleNamespace(current_job=object())))

    def test_ok_start_logic_is_unchanged(self):
        source = ''.join(''.join(inspect.getsource(getattr(StartController, name)).split())
                         for name in ('start', 'do_start', '_do_start', '_mark_task_enabled'))
        self.assertEqual(hashlib.sha256(source.encode()).hexdigest()[:16], 'fce3b5e1b59c0a24', OK_CHANGED)


for _name in [name for name in dir(base.ExecutorLoopTests) if name.startswith('test')]:
    setattr(StartQueueTests, _name, None)  # 只借用准备步骤


@base.unittest.skipUnless(base.HAS_OK, '需要 ok-script')
class FramePumpTests(base.unittest.TestCase):
    """模糊保持只取叠加会用到的画面。叠加处理用 OK 的真实代码，时间是模拟的。"""

    def overlay(self):
        options = SimpleNamespace(enabled=True, interval=1.)
        stopped = threading.Event()
        stopped.set()  # 不让后台线程处理，由这里记录送去处理的画面
        events = []
        blur = ok_blur.BlurOverlayProcessor(lambda w, h: [], lambda: options.enabled, None,
                                            lambda: events.append(('清除', self.now)), stopped,
                                            interval=lambda: options.interval)

        def submitted(frame):
            events.append(('更新', self.now))
            blur.overlay_active = True
        blur.queue = SimpleNamespace(put_nowait=submitted)
        return blur, options, events

    def play(self, pump, script, seconds):
        """每 16 毫秒来一张画面。pump 为空时每张都送，与之前相同。返回 (叠加事件, 取帧数)。"""
        self.now = 1000.
        blur, options, events = self.overlay()
        frames, script = 0, dict(script)
        if pump:
            pump.__dict__['_executor'].blur_overlay_processor = blur
        next_look = 0.
        with patch.object(ok_blur, 'time', SimpleNamespace(monotonic=lambda: self.now)), \
                patch.object(pump_module, 'monotonic', lambda: self.now):
            for step in range(int(seconds / .016)):
                self.now = 1000. + step * .016
                for at in [at for at in script if at <= self.now - 1000.]:
                    script.pop(at)(blur, options)
                if pump:
                    if self.now < next_look:
                        continue
                    wanted = pump.should_trigger()
                    next_look = self.now + (0 if wanted else pump.trigger_interval)
                    if not wanted:
                        continue
                frames += 1
                blur.next_frame(object())
        return events, frames

    def pump(self):
        with patch.object(pump_module.FramePumpTask, '__init__', lambda task: None):
            pump = pump_module.FramePumpTask()
        pump.__dict__.update(_executor=SimpleNamespace(blur_overlay_processor=None), trigger_interval=0, last_trigger_time=0)
        return pump

    SCRIPT = {
        0.: lambda blur, options: blur.set_visible(True), 3.3: lambda blur, options: blur.set_visible(False),
        4.1: lambda blur, options: blur.set_visible(True), 5.5: lambda blur, options: setattr(options, 'enabled', False),
        7.: lambda blur, options: setattr(options, 'enabled', True), 8.: lambda blur, options: setattr(options, 'interval', .25),
    }

    def test_overlay_is_updated_and_cleared_as_before(self):
        before, all_frames = self.play(None, self.SCRIPT, 10)
        after, frames = self.play(self.pump(), self.SCRIPT, 10)
        self.assertEqual([kind for kind, _ in after][:7], [kind for kind, _ in before][:7])
        for kind in ('更新', '清除'):
            old, new = ([at for name, at in events if name == kind] for events in (before, after))
            self.assertLessEqual(abs(len(old) - len(new)), kind == '更新')
            for at in old[:-1] if kind == '更新' else old:
                # 开关「启用模糊」时最多晚 0.2 秒，其余与每次一格的差别相同
                self.assertLess(min(abs(at - other) for other in new), .25, (kind, at))
        self.assertGreater(all_frames, 600)
        self.assertLess(frames, 25)

    def test_window_shown_again_is_covered_at_once(self):
        for shown in (1.5, 2.21, 3.337):
            events, _ = self.play(self.pump(), {0.: lambda blur, options: blur.set_visible(True),
                                                1.2: lambda blur, options: blur.set_visible(False),
                                                shown: lambda blur, options: blur.set_visible(True)}, shown + .5)
            first = min(at for kind, at in events if kind == '更新' and at - 1000. >= shown)
            self.assertLess(first - 1000. - shown, .06)

    def test_no_frames_when_nothing_needs_them(self):
        for script in ({0.: lambda blur, options: setattr(options, 'enabled', False)}, {}):  # 关闭模糊，或窗口不可见
            self.assertEqual(self.play(self.pump(), script, 5), ([], 0))
        self.assertFalse(self.pump().should_trigger())  # 没有配置遮挡区域

    def test_interval_zero_keeps_every_frame(self):
        script = {0.: lambda blur, options: (blur.set_visible(True), setattr(options, 'interval', 0))}
        self.assertEqual(self.play(self.pump(), script, 3), self.play(None, script, 3))


if __name__ == '__main__':
    base.unittest.main()
