import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import cv2
    import numpy as np
    from src.daily_flow.modules import map_travel as travel
except ModuleNotFoundError as error:
    if error.name not in ('numpy', 'cv2'):
        raise
    np = None


class Words:
    """按区域返回预设文字，位置取区域内的偏移。"""

    def __init__(self):
        self.button, self.question, self.reads = ['快速移动'], travel.QUESTION + '？', 0

    def ocr(self, frame, **_):
        self.reads += 1
        height = frame.shape[0]
        if height == travel.DIALOG_TEXT[3] - travel.DIALOG_TEXT[1]:
            names = [self.question]
        elif height == travel.DIALOG_BUTTONS[3] - travel.DIALOG_BUTTONS[1]:
            names = ['取消', '确认']
        else:
            names = self.button
        return [SimpleNamespace(name=name, x=80 + 260*i, y=20, width=60, height=20) for i, name in enumerate(names)]


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class MapTravelTests(unittest.TestCase):
    def setUp(self):
        self.words, self.travel, self.now = Words(), travel.Travel(), 0.

    def world(self):
        return np.full((1080, 1920, 3), 90, np.uint8)

    def panel(self, place=0):
        image = self.world()
        image[:, 1323:] = 28
        image[:, 1322:1324] = (70, 130, 160)
        image[60:80, 1400+place*60:1440+place*60] = 230
        return image

    def dialog(self):
        image = np.full((1080, 1920, 3), 25, np.uint8)
        image[612:668, 990:1290] = (200, 230, 242)
        return image

    def look(self, image, seconds=.2):
        self.now += seconds
        return self.travel.look(image, self.words, self.now)

    def click(self, image, name):
        hit = self.look(image)
        self.assertEqual(hit and hit[0], name)
        self.travel.clicked(self.now)
        return hit[1]

    def test_panel_is_recognised_at_every_resolution_and_nothing_else_is_read(self):
        for height in (1080, 1440, 2160):
            image = cv2.resize(self.panel(), (height*16//9, height), interpolation=cv2.INTER_LINEAR)
            self.assertTrue(travel.panel_open(cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)))
        for image in (self.world(), np.zeros((1080, 1920, 3), np.uint8), self.dialog()):
            self.assertFalse(travel.panel_open(image))
        self.assertIsNone(self.look(self.world()))
        self.assertEqual(self.words.reads, 0)

    def test_buttons_are_chosen_by_text(self):
        for texts, name in ((['快速移动'], '快速移动'), (['前往', '追踪'], '前往'), (['前往', '取消追踪'], '前往'),
                            (['追踪', '回家'], None), (['前往'], None), (['前往', '领取'], None), ([], None)):
            self.words.button = texts
            hit = travel.panel_button(self.panel(), self.words)
            self.assertEqual(hit and hit[0], name)

    def test_only_the_exact_question_is_confirmed(self):
        self.assertEqual(travel.confirm_button(self.dialog(), self.words)[0], '确认')
        for question in ('是否返回事务所，向阿芙赠送礼物？', '是否消耗精力？', ''):
            self.words.question = question
            self.assertIsNone(travel.confirm_button(self.dialog(), self.words))

    def test_goto_is_followed_by_one_confirm(self):
        self.words.button = ['前往', '追踪']
        self.click(self.panel(), '前往')
        self.assertIsNone(self.look(self.panel()))  # 等确认框弹出来
        self.click(self.dialog(), '确认')
        self.assertIsNone(self.look(self.dialog()))

    def test_cancelled_place_is_left_alone_until_another_is_opened(self):
        self.words.button = ['前往', '追踪']
        self.click(self.panel(), '前往')
        self.look(self.dialog())
        for fading in (.4, .7, 1., 1., 1., 1.):  # 详情栏淡入，标题由暗变亮
            image = self.panel()
            image[60:80, 1400:1440] = int(230*fading)
            self.assertIsNone(self.look(image))
        for _ in range(20):
            self.assertIsNone(self.look(self.panel()))
        self.click(self.panel(place=2), '前往')

    def test_no_response_is_retried_three_times(self):
        clicks = 0
        for _ in range(60):
            if self.look(self.panel()):
                self.travel.clicked(self.now)
                clicks += 1
        self.assertEqual(clicks, travel.TRIES)
        for _ in range(8):  # 关掉地图再打开同一个地点
            self.look(self.world())
        self.click(self.panel(), '快速移动')


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class TravelAssistTests(unittest.TestCase):
    def setUp(self):
        try:
            import win32api  # noqa: F401
            from src.tasks import AssistTask
        except ImportError as error:
            self.skipTest(f'需要 Windows 和 OK 运行库：{error}')
        self.module = AssistTask

    def task(self, click):
        module, info = self.module, {}
        native = SimpleNamespace(hwnd_window=SimpleNamespace(visible_monitors=[]), click_client=click, check=lambda: None)
        executor = SimpleNamespace(interaction=SimpleNamespace(on_run=lambda: None, foreground_input=lambda: native),
                                   pause=MagicMock())

        class Task(module.TravelAssist):
            __init__ = lambda self: None
            executor = property(lambda self: globals_executor)
            on_foreground = picture = lambda self: True
            info_set = lambda self, key, value: info.update({key: value})
        globals_executor = executor
        task = Task()
        task._target, task._travel = None, SimpleNamespace(look=MagicMock(), clicked=MagicMock())
        return task, info

    def run_task(self, task, looks):
        with patch.object(self.module, 'player_idle', return_value=.5), \
                patch.object(self.module, 'f10_down', return_value=False), \
                patch.object(self.module, 'check_task_runtime'):
            for hit in looks:
                task._travel.look.return_value = hit
                task.run()

    def test_clicks_only_a_target_seen_twice_in_place(self):
        clicks = []
        task, info = self.task(lambda name, point, guard: (guard(), clicks.append(point)))
        self.run_task(task, [('前往', (10, 10)), ('确认', (500, 500)), None, ('前往', (10, 10)), ('前往', (90, 10))])
        self.assertEqual(clicks, [])
        self.run_task(task, [('前往', (91, 10))])
        self.assertEqual((clicks, info['状态']), ([(91, 10)], '已点「前往」'))
        task._travel.clicked.assert_called_once()

    def test_failed_click_keeps_the_switch_on_but_a_stuck_button_stops(self):
        def click(*_):
            raise RuntimeError(reason)
        reason = '点击目标被遮挡，停止点击。'
        task, info = self.task(click)
        self.run_task(task, [('前往', (10, 10))]*2)
        self.assertIn('没点上', info['状态'])
        reason = '鼠标释放失败'
        with self.assertRaisesRegex(RuntimeError, '释放'):
            self.run_task(task, [('前往', (10, 10))]*2)


if __name__ == '__main__':
    unittest.main()
