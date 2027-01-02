import base64
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import cv2
    import numpy as np
    from src.daily_flow import reconnect
    from src.daily_flow.modules import gather_travel as travel
except ModuleNotFoundError as error:
    if error.name not in ('numpy', 'cv2'):
        raise
    np = None

GOOD = '测试图钉', (1620, 988)


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class GatherTravelTests(unittest.TestCase):
    def setUp(self):
        self.point = (960, 540)
        self.map = np.full((1080, 1920, 3), 50, np.uint8)
        rng = np.random.default_rng(5)
        for x, y, w, h, level in rng.integers((752, 355, 10, 10, 80), (1150, 700, 46, 46, 220), (130, 5)):
            cv2.rectangle(self.map, (x, y), (x+w, y+h), (int(level),)*3, -1)
        cv2.circle(self.map, self.point, 22, (10, 240, 180), -1)
        self.tile = travel._crop(self.map, self.point)
        self.mark = {'title': '测试图钉', 'tile': base64.b64encode(self.tile).decode('ascii')}

    def test_mark_and_preview(self):
        self.assertTrue(np.array_equal(travel._load(self.mark), self.tile))
        preview = base64.b64decode(travel._preview(self.map, self.point))
        self.assertEqual(cv2.imdecode(np.frombuffer(preview, np.uint8), 1).shape, (320, 640, 3))
        with self.assertRaises(RuntimeError):
            travel._crop(self.map, (100, 90))
        for item in (None, {}, dict(self.mark, tile='*' * len(self.mark['tile']))):
            with self.assertRaises(RuntimeError):
                travel._load(item)

    def test_shift_zoom_and_changed_hover(self):
        finder = travel._Finder(self.tile)
        for zoom in (.8, 1., 1.3):
            matrix = cv2.getRotationMatrix2D(self.point, 0., zoom)
            matrix[:, 2] += [266, -75]
            view = cv2.warpAffine(self.map, matrix, (1920, 1080))
            cv2.circle(view, (1226, 465), 37, (0, 0, 0), -1)
            self.assertEqual(finder.find(view), (1226, 465))

    def test_wrong_area_and_duplicate_area(self):
        finder = travel._Finder(self.tile)
        unrelated = np.full_like(self.map, 55)
        cv2.circle(unrelated, self.point, 22, (10, 240, 180), -1)
        self.assertIsNone(finder.find(unrelated))
        duplicate = self.map.copy()
        duplicate[340:740, 140:620] = self.map[340:740, 720:1200]
        self.assertIsNone(finder.find(duplicate))

    def test_panel_requires_direct_travel_and_text(self):
        frame = np.full_like(self.map, 28)
        frame[:, 1322:1324] = (70, 130, 160)
        for name, x in (('前往', 1491), ('快速移动', 1620)):
            page = frame.copy()
            image = travel.map_travel._mark(name)
            h, w = image.shape
            left, top = x-w//2, 988-h//2
            page[top:top+h, left:left+w] = image[..., None]
            with patch.object(travel, 'read', return_value=[('测试图钉', (1, 2))]):
                expected = ('测试图钉', (1620, 988)) if name == '快速移动' else None
                self.assertEqual(travel._detail(page, None), expected)
            with patch.object(travel, 'read', return_value=[]):
                self.assertIsNone(travel._detail(page, None))

    def test_no_travel_on_wrong_title_or_late_change(self):
        task, native = MagicMock(), MagicMock()
        win = SimpleNamespace(GetAsyncKeyState=lambda _: 0)
        ticks = iter(range(99))
        with patch.dict(sys.modules, win32api=win), patch.object(travel, '_Map') as page, \
                patch.object(travel, 'monotonic', lambda: next(ticks)), \
                patch.object(travel, '_Finder') as finder, patch.object(travel, '_detail', return_value=None):
            page.return_value.frame.return_value = self.map
            finder.return_value.find.return_value = self.point
            page.return_value.open.return_value = ('错误图钉', self.point)
            with self.assertRaisesRegex(RuntimeError, '不一致'):
                travel.travel(task, native, None, task.note, self.mark)
            native.click_client.assert_not_called()
            native.click_client.side_effect = lambda action, pos, guard: guard()
            page.return_value.open.return_value = ('测试图钉', self.point)
            with self.assertRaisesRegex(RuntimeError, '地点或按钮变化'):
                travel.travel(task, native, None, task.note, self.mark)

    def test_bind_then_travel_stops_at_world(self):
        win = MagicMock()
        win.GetAsyncKeyState.side_effect = [0x8000, 0, 0, 0]
        win.WindowFromPoint.return_value = 55
        win.ScreenToClient.return_value = self.point
        task, native = MagicMock(), MagicMock()
        native.target, native.size = 55, (1920, 1080)
        page = travel._Map(task, native, None)
        page.guard, page.ready = MagicMock(), MagicMock(return_value=True)
        page.frame = MagicMock(return_value=self.map)
        native.click_client.side_effect = lambda action, point, guard: guard()
        with patch.dict(sys.modules, win32api=win, win32gui=win), patch.object(travel, '_Map', return_value=page), \
                patch.object(travel, '_detail', return_value=('测试图钉', (1620, 988))), \
                patch.object(travel.street_vision, 'read_ring', side_effect=[None, True, True, True]) as world:
            mark = travel.bind(task, native, None, task.note)
            self.assertEqual(mark['title'], '测试图钉')
            self.assertEqual(native.click_client.call_count, 1)
            travel.travel(task, native, None, task.note, mark)
            events = [call.args[:2] for call in native.click_client.call_args_list]
            self.assertEqual(events, [('gather_pin', self.point)]*2 + [('gather_travel', (1620, 988))])
            self.assertEqual(world.call_count, 4)

    def press(self, looks, *, pin=False, ready=True, drop=None):
        """走一次点击前复核。looks 依次是每张画面读到什么，最后一项会一直重复。返回 (是否按下, 看了几张, 用了几秒)。

        drop：看完第几张后、取下一张之前断线又恢复。"""
        now, seen, pressed = [0.], [], []
        task, native = MagicMock(), MagicMock()

        def sleep(seconds):
            now[0] += seconds
            if len(seen) == drop:
                reconnect.recovered()
        task.sleep.side_effect = sleep
        page = travel._Map(task, native, None)
        page.guard, page.ready = MagicMock(), lambda frame: ready

        def frame():
            look = looks[min(len(seen), len(looks)-1)]
            seen.append(look)
            if isinstance(look, Exception):
                raise look
            if look == '断线':
                reconnect.recovered()
                seen[-1] = look = GOOD
            elif look == '卡住':
                now[0] += 3
                seen[-1] = look = GOOD
            return self.map

        def click(action, point, guard):
            guard()
            pressed.append(point)
        page.frame, native.click_client.side_effect = frame, click
        try:
            with (patch.object(travel, 'monotonic', lambda: now[0]),
                  patch.object(travel, '_detail', side_effect=lambda *_: seen[-1]),
                  patch.object(travel.map_travel, 'confirm_button', side_effect=lambda _: seen[-1] == '确认框'),
                  patch.object(travel.map_travel, 'panel_open', side_effect=lambda _: seen[-1] == '详情'),
                  patch.object(travel.street_vision, 'read_ring', return_value=True)):
                if pin:
                    page.select(self.point, lambda _: seen[-1])
                else:
                    travel.depart(page, task, native, *GOOD, task.note)
        except RuntimeError as error:
            self.assertRegex(str(error), '停止点击|已取消传送|F10')
        # 传送后还要看三张大世界，不计入复核。
        return pressed, len(seen) - (3 if pressed and not pin else 0), now[0]

    def test_misread_before_travel_is_looked_at_again(self):
        target = GOOD[1]
        for name, looks, count in (
                ('照常', [GOOD], 1),
                ('按钮偏一像素', [('测试图钉', (1621, 988))], 1),
                ('名字漏读一张', [('测试图', target), GOOD], 3),
                ('按钮没认出一张', [None, GOOD], 3),
                ('按钮位置读错一张', [('测试图钉', (1650, 988)), GOOD], 3),
                ('对上一张后又没认清', [None, GOOD, None, GOOD], 5),
                ('断线恢复后的第一张不算', ['断线', GOOD], 3),
                ('看到一半断线', [None, GOOD, '断线', GOOD], 5)):
            with self.subTest(name):
                pressed, seen, _ = self.press(looks)
                self.assertEqual((pressed, seen), ([target], count))

    def test_reconnect_between_two_looks_starts_counting_again(self):
        self.assertEqual(self.press([None, GOOD], drop=2)[:2], ([GOOD[1]], 5))

    def test_real_change_before_travel_still_stops(self):
        for name, looks, most in (
                ('按钮真的挪了', [('测试图钉', (1650, 988))], .2),
                ('换了地点', [('另一处', GOOD[1])], 2.7),
                ('一直没认清', [None], 2.7),
                ('弹出确认框', ['确认框', GOOD], 0.),
                ('重看时弹出确认框', [None, '确认框', GOOD], .2),
                ('重看时按了 F10', [None, RuntimeError('F10'), GOOD], .2)):
            with self.subTest(name):
                pressed, _, seconds = self.press(looks)
                self.assertEqual(pressed, [])
                self.assertLessEqual(seconds, most)
        # 过了时限才取到的画面，就算对得上也不点。
        self.assertEqual(self.press([None, GOOD, '卡住', GOOD])[0], [])

    def test_slow_first_look_is_not_clicked(self):
        for pin in (False, True):
            with self.subTest(pin=pin):
                self.assertEqual(self.press(['卡住'], pin=pin)[:2], ([], 1))

    def test_recovery_during_the_first_look_neither_counts_nor_uses_up_the_limit(self):
        now, looks = [0.], []
        task = MagicMock()
        task.sleep.side_effect = lambda seconds: now.__setitem__(0, now[0]+seconds)

        def probe():
            now[0] += 10
            return self.map

        def frame():
            looks.append(1)
            return reconnect.wait(task, probe, MagicMock()) if len(looks) == 1 else self.map
        with patch.object(reconnect, 'wall_time', lambda: now[0]):
            self.assertTrue(travel.still(SimpleNamespace(frame=frame), task, lambda _: True))
        self.assertEqual(len(looks), 3)

    def test_pin_is_pressed_only_after_the_map_is_recognized_again(self):
        for name, looks, count in (('照常', [True], 1), ('没认清一张', [None, True], 3), ('位置读错一张', [False, True], 3)):
            with self.subTest(name):
                pressed, seen, _ = self.press(looks, pin=True)
                self.assertEqual((pressed, seen), ([self.point], count))
        for name, looks, ready, most in (
                ('地图真的挪了', [False], True, .2), ('详情已经打开', ['详情', True], True, 0.),
                ('一直没认清', [None], True, 2.7), ('一直不是地图页', [True], False, 2.7)):
            with self.subTest(name):
                pressed, _, seconds = self.press(looks, pin=True, ready=ready)
                self.assertEqual(pressed, [])
                self.assertLessEqual(seconds, most)

    def test_never_open_panel_with_competing_assist(self):
        task, native, lease = MagicMock(), MagicMock(), MagicMock(spec=['assert_valid'])
        task.executor.trigger_tasks = [type('TravelAssist', (), {'enabled': True})()]
        with self.assertRaisesRegex(RuntimeError, '地图快速传送'):
            travel._Map(task, native, lease).frame()
        native.click_client.assert_not_called()
        task.next_frame.assert_not_called()

    def test_lease_required_before_frame(self):
        task, native, lease = MagicMock(), MagicMock(), MagicMock(spec=['assert_valid'])
        lease.assert_valid.side_effect = RuntimeError('租约无效')
        with self.assertRaisesRegex(RuntimeError, '租约无效'):
            travel._Map(task, native, lease).frame()
        task.next_frame.assert_not_called()
        native.click_client.assert_not_called()
