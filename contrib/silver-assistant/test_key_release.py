"""Offline movement safety tests. No window lookup, capture or real input."""
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock,patch

from bg_capture import WindowFrames
from client import Stop,con,gui,win32process
from resumable import recoverable
from today_run import DailyRun


class KeyReleaseTests(TestCase):
    def setUp(self):
        self.now=0.
        self.messages=[]
        self.fail=set()
        self.c=c=DailyRun.__new__(DailyRun)
        c.hwnd,c.pid=15,17
        c.check,c.guard_pointer,c.log=Mock(),Mock(),Mock()
        c.hold=Mock(side_effect=self.advance)
        c.in_room=Mock(return_value=True)
        c.frames=Mock()
        self.enterContext(patch('today_run.exploring',return_value=True))
        self.enterContext(patch('today_run.monotonic',lambda:self.now))
        self.enterContext(patch('bg_probe.monotonic',lambda:self.now))
        self.enterContext(patch.object(gui,'IsWindow',return_value=True))
        self.enterContext(patch.object(win32process,'GetWindowThreadProcessId',return_value=(1,c.pid)))
        self.enterContext(patch.object(gui,'SendMessageTimeout',side_effect=self.send))

    def advance(self,seconds):
        self.now+=seconds

    def send(self,hwnd,msg,vk,bits,flags,timeout):
        self.assertEqual(hwnd,self.c.hwnd)
        self.assertIn(msg,(con.WM_KEYDOWN,con.WM_KEYUP))
        up=msg==con.WM_KEYUP
        self.assertEqual(bits>>30,3 if up else 0)
        event=('-' if up else '+')+chr(vk)
        self.messages.append((event,self.now,timeout))
        return int(event not in self.fail),0

    def keys(self):
        return [event for event,_,_ in self.messages]

    def test_frozen_capture_respects_remaining_time_including_keydown(self):
        frames=WindowFrames.__new__(WindowFrames)
        frames.lock,frames.ready,frames.problem=Lock(),Mock(),''
        frames.ready.wait.side_effect=self.advance
        self.c.frames=frames
        self.c.world=Mock()
        self.c.guard_pointer.side_effect=lambda:self.advance(.012)
        with patch('bg_capture.time') as clock:
            clock.monotonic.side_effect=lambda:self.now
            with self.assertRaisesRegex(Stop,'没有新画面'):
                self.c.walk('WA',.12)
        self.assertEqual(self.keys(),['+W','+A','-A','-W'])
        self.assertAlmostEqual(self.now,.12)
        self.assertLessEqual(self.messages[1][2],96)
        self.assertAlmostEqual(frames.ready.wait.call_args.args[0],.046)
        self.c.hold.assert_not_called()

    def test_hotel_stall_releases_before_reporting(self):
        def freeze(check,timeout):
            if timeout==3.5:return object()  # lobby verification
            self.assertLessEqual(timeout,.12)
            self.advance(timeout)
            raise Stop('没有新画面')
        self.c.frames.next.side_effect=freeze
        with self.assertRaisesRegex(Stop,'没有新画面'):
            self.c.hmove('SD',.12)
        self.assertEqual(self.keys(),['+S','+D','-D','-S'])
        self.assertAlmostEqual(self.now,.12)

    def test_first_release_timeout_does_not_skip_remaining_key(self):
        self.fail={'-A'}
        with self.assertRaisesRegex(Stop,'复位失败') as caught:
            self.c.walk('WA',.12)
        self.assertFalse(recoverable(caught.exception))
        self.assertEqual(self.keys(),['+W','+A','-A','-W'])
        self.assertAlmostEqual(self.messages[2][1],.12)
        self.assertIsNone(self.c.key_deadline)

    def test_all_failed_releases_reported_after_cleanup(self):
        self.fail={'-A','-W'}
        with self.assertRaisesRegex(Stop,'VK 65.*VK 87'):
            self.c.hmove('WA',.04)
        self.assertEqual(self.keys(),['+W','+A','-A','-W'])

    def test_ambiguous_keydown_gets_its_own_keyup(self):
        self.fail={'+A'}
        with self.assertRaisesRegex(Stop,'响应超时'):
            self.c.walk('WA',.12)
        self.assertEqual(self.keys(),['+W','+A','-A','-W'])
        self.c.hold.assert_not_called()

    def test_tap_down_timeout_releases_once(self):
        self.fail={'+F'}
        with self.assertRaisesRegex(Stop,'响应超时'):
            self.c.tap('F')
        self.assertEqual(self.keys(),['+F','-F'])

    def test_cancel_mid_step_releases_all(self):
        self.c.hold.side_effect=Stop('按下 F9')
        with self.assertRaisesRegex(Stop,'F9'):
            self.c.walk('WD',.7)
        self.assertEqual(self.keys(),['+W','+D','-D','-W'])
        self.c.hold.assert_called_once()

    def test_jump_release_failure_still_cleans_up_direction_pair(self):
        from ash_flow import step_over
        self.fail={'- ','-A'}
        with self.assertRaisesRegex(Stop,'复位失败'):
            step_over(self.c,'WA')
        self.assertEqual(self.keys(),['+W','+A','+ ','- ','-A','-W'])
        self.assertAlmostEqual(self.now,.33)
