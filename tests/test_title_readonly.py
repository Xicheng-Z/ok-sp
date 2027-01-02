"""本机与子会话共用标题识别。冷启动验证不创建真实窗口或输入驱动。"""
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest


class TitleReaderTests(unittest.TestCase):
    def isolated(self, code):
        result = subprocess.run(
            [sys.executable, '-I', '-S', '-B', '-X', 'utf8', '-c',
             'import sys; sys.path.insert(0, sys.argv[1])\n' + code, str(Path(__file__).resolve().parents[1])],
            capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_enter_game_does_not_load_child_session(self):
        # 只 import launcher 查不到登录函数内的反向导入。让已运行的游戏走非标题页返回路径。
        self.isolated("""
from types import SimpleNamespace as NS
from unittest.mock import patch
from src import launcher

sys.modules['src.monthly_card'] = NS(MonthlyCard=lambda task: NS(target=lambda frame: None))
for path in ('client.exe', 'D:/SilverPalaceLauncherGlobal/Silver Palace/client.exe'):
    driver = NS(identity=NS(path=path), hwnd_window=NS(visible_monitors=[]),
                size=(1920, 1080), check=lambda: None)
    driver.hwnd_window.visible_monitors.append(driver)
    task = NS(executor=None, next_frame=lambda: None)
    with patch('src.daily_flow.frame_gate.FrameGate.accept', return_value=None) as gate:
        launcher.enter_game(NS(foreground_input=lambda: driver), task, already_running=True)
        gate.assert_called_once()
    assert not driver.hwnd_window.visible_monitors
blocked = {'src.child_session_agent', 'src.child_session_runtime', 'src.child_title'}
assert not blocked.intersection(sys.modules), sorted(blocked.intersection(sys.modules))
""")

    def test_reader_is_portable_without_input_or_ocr_runtime(self):
        self.isolated("""
from src import title_readonly as reader
assert reader.title_screen(None, None) == ('unreadable', ())
assert not reader.title_entry_snapshot(None, None)
assert reader.task_start_page(None, None) is None
assert reader.global_title_target(()) == (None, None)
assert reader.update_restart_target(()) is None
assert reader.update_restart_prompt(None, None) is None
blocked = {'src.launcher', 'src.game_start', 'src.child_session_runtime', 'src.child_session_agent',
           'src.child_title', 'src.estate_live', 'ok', 'numpy', 'cv2', 'win32gui', 'PySide6'}
assert not blocked.intersection(sys.modules), sorted(blocked.intersection(sys.modules))
""")

    def test_child_entry_keeps_the_original_reader_names(self):
        from src import child_session_runtime as rt, title_readonly as reader

        for name in ('title_screen', 'task_start_page', 'title_entry_snapshot'):
            self.assertIs(getattr(rt, '_' + name), getattr(reader, name))
        for name in ('TITLE_BUTTON_TEXT', 'TITLE_ENTRY_CENTER', 'TITLE_LOAD_TIMEOUT', 'TITLE_OCR_THRESHOLD'):
            self.assertEqual(getattr(rt, name), getattr(reader, name))


class GlobalTargetTests(unittest.TestCase):
    @staticmethod
    def box(name, x, y, width=60, height=24, confidence=.99):
        return SimpleNamespace(name=name, x=x, y=y, width=width, height=height, confidence=confidence)

    def setUp(self):
        self.title = [self.box('白银之城', 737, 434, 440, 106),
                      *(self.box(name, 1836, 258 + i * 100)
                        for i, name in enumerate(('公告', '设置', '登出', '修复')))]
        self.server = self.box('Asia', 906, 874, 108)
        self.prompt = self.box('Click to Start', 744, 742, 432, 40, .90)

    def check(self, boxes, kind=None, point=None):
        from src import title_readonly
        self.assertEqual(title_readonly.global_title_target(boxes), (kind, point))

    def test_server_required_for_wake_but_optional_for_visible_prompt(self):
        self.check(self.title)
        self.check(self.title + [self.server], 'wake', (960, 660))
        for server in ([], [self.server]):
            self.check(self.title + server + [self.prompt], 'confirm', (960, 762))
        for bad in (self.box('Asia', 830, 874), self.box('Asia', 906, 838),
                    self.box('Asia', 780, 874, 361), self.box('Asia', 906, 860, 108, 51)):
            self.check(self.title + [bad])

    def test_dialog_duplicate_server_or_missing_label_blocks_both_actions(self):
        for prompt in ([], [self.prompt]):
            boxes = self.title + [self.server] + prompt
            for i in range(len(self.title)):
                self.check(boxes[:i] + boxes[i + 1:])
            self.check(boxes + [self.box('停服维护公告', 820, 300, 280, 40)])
            self.check(boxes + [self.server])

    def test_logo_ocr_variant_requires_server_prompt_and_full_sidebar(self):
        logo = self.box('日银之城', 735, 427, 426, 138, .8435)
        title = [logo, *self.title[1:]]
        self.check(title + [self.server, self.prompt], 'confirm', (960, 762))
        self.check(title + [self.server])
        self.check(title + [self.prompt])
        self.check(title[:-1] + [self.server, self.prompt])
        self.check(title + [self.server, self.prompt, self.box('确认', 820, 710)])
        self.check(title + [self.server, self.prompt, self.title[0]])
        for name in ('日银之城', '更新提示'):
            self.check([self.box(name, 900, 450), *title[1:], self.server, self.prompt])

    def test_prompt_must_be_unique_confident_and_inside_the_strict_bounds(self):
        boxes = self.title + [self.server]
        self.check(boxes + [self.prompt, self.prompt])
        for change in (dict(confidence=.899), dict(x=639), dict(x=849), dict(y=580),
                       dict(y=800), dict(width=99), dict(height=11)):
            with self.subTest(change=change):
                self.check(boxes + [SimpleNamespace(**(vars(self.prompt) | change))])
        # 错位落在区服栏区域内的 CLICKTOSTART 不能被误计为区服栏而触发唤醒，也不能绕过重复提示拒绝。
        in_server_band = self.box('Click to Start', 890, 868, 140, 28, .99)
        self.check(self.title + [in_server_band])
        self.check(self.title + [self.prompt, in_server_band])
        self.check(self.title + [self.server, self.box(None, 900, 700, 100, 20, None)], 'wake', (960, 660))


class UpdateRestartPromptTests(unittest.TestCase):
    @staticmethod
    def box(name, x, y, width=60, height=28, confidence=.99):
        return SimpleNamespace(name=name, x=x, y=y, width=width, height=height, confidence=confidence)

    def setUp(self):
        # 与 1280×720 真实截图归一化到 1920×1080 后的三处文字框一致。
        self.title = self.box('提示', 934, 375, 60, 36, 1.0)
        self.body = self.box('更新已完成，请重新启动游戏', 816, 522, 288, 26, .9997)
        self.confirm = self.box('确认', 940, 697, 46, 32, .9999)

    def test_matches_exact_single_button_update_dialog(self):
        from src.title_readonly import update_restart_target

        self.assertEqual(update_restart_target([self.title, self.body, self.confirm]), (963, 713))
        # 半角逗号、空白或同一行拆分成的两段正文均可识别；弹窗外的角落文字不影响判断。
        ascii_body = self.box('更新已完成, 请重新启动游戏', 816, 522, 288, 26, .99)
        corner = self.box('v1.2.8', 30, 20, 90, 24, .99)
        self.assertEqual(update_restart_target([self.title, ascii_body, self.confirm, corner]), (963, 713))
        split_body = [self.box('更新已完成，', 816, 522, 130, 26, .99),
                      self.box('请重新启动游戏', 950, 522, 154, 26, .99)]
        self.assertEqual(update_restart_target([self.title, *split_body, self.confirm]), (963, 713))

    def test_rejects_similar_or_choice_dialogs(self):
        from src.title_readonly import update_restart_target

        # 登录失效、网络断开、维护、下载更新等其他正文一律不点。
        for body_text in (
            '登录状态已失效，请重新登录',
            '网络连接已断开，请重新连接',
            '服务器正在维护中，请稍后再试',
            '发现新版本，请下载更新（128MB）',
            '资源校验异常，请重新启动游戏',
            '更新已完成',
            '请重新启动游戏',
        ):
            with self.subTest(body=body_text):
                self.assertIsNone(update_restart_target([
                    self.title, self.box(body_text, 816, 522, 288, 26), self.confirm,
                ]))

        # 需要选择的双按钮弹窗（带「取消」或按钮偏右）一律不点。
        cancel = self.box('取消', 760, 697, 46, 32)
        right_confirm = self.box('确认', 1110, 697, 46, 32)
        self.assertIsNone(update_restart_target([self.title, self.body, cancel, self.confirm]))
        self.assertIsNone(update_restart_target([self.title, self.body, cancel, right_confirm]))
        self.assertIsNone(update_restart_target([self.title, self.body, right_confirm]))

        # 标题或按钮文字不对、缺少任一文字、弹窗内多出额外说明、位置错位或置信度不足一律不点。
        for bad_boxes in (
            [self.body, self.confirm],
            [self.title, self.confirm],
            [self.title, self.body],
            [self.box('更新提示', 920, 375, 80, 36), self.body, self.confirm],
            [self.title, self.body, self.box('确定', 940, 697, 46, 32)],
            [self.title, self.body, self.box('重新启动', 920, 697, 80, 32)],
            [self.title, self.body, self.confirm, self.box('是否立即重启', 880, 560, 160, 24)],
            [self.title, self.body, self.confirm, self.box('不再提示', 880, 640, 120, 24)],
            [self.box('提示', 934, 520, 60, 36), self.body, self.confirm],
            [self.title, self.box('更新已完成，请重新启动游戏', 816, 380, 288, 26), self.confirm],
            [self.title, self.body, self.box('确认', 940, 560, 46, 32)],
            [self.title, self.body, self.box('确认', 940, 697, 46, 32, .79)],
        ):
            with self.subTest(bad=bad_boxes):
                self.assertIsNone(update_restart_target(bad_boxes))

    def test_real_dialog_crop_recognized_by_ocr(self):
        from importlib.util import find_spec

        for pkg in ('cv2', 'numpy', 'onnxocr', 'openvino', 'ok'):
            if find_spec(pkg) is None:
                self.skipTest(f'需要 {pkg}')
        fixture = Path(__file__).resolve().parent / 'fixtures' / 'update_restart_dialog.png'
        self.assertTrue(fixture.is_file(), f'缺少真实弹窗裁剪图：{fixture}')

        # 放到子进程里跑：OpenVINO 原生崩溃（如 0xc000001d）时只算这一条失败并留下退出码与处理器型号，不带崩整组测试进程。
        code = """
import json, os, sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.getcwd())
import openvino
cpu = openvino.Core().get_property('CPU', 'FULL_DEVICE_NAME')
print(cpu, file=sys.stderr, flush=True)

import cv2
import numpy as np
from ok.task.task import BaseTask
from onnxocr.onnx_paddleocr import ONNXPaddleOcr
from src.ocr_threads import install
from src.resolution import normalize_frame
from src.title_readonly import update_restart_prompt

install()           # 与正式运行用同一套线程和精度设置
crop = cv2.imdecode(np.fromfile(Path(sys.argv[1]), dtype=np.uint8), cv2.IMREAD_COLOR)
assert crop is not None and crop.shape == (280, 640, 3), getattr(crop, 'shape', None)

ocr_engine = ONNXPaddleOcr(use_angle_cls=False, use_gpu=False, use_npu=False, use_openvino=True)
precisions = [
    predictor.session.get_property('INFERENCE_PRECISION_HINT').get_type_name()
    for predictor in (ocr_engine.text_detector, ocr_engine.text_recognizer)
]
executor = SimpleNamespace(
    current_task=None, current_job=None, trigger_tasks=[], paused=False, debug=False,
    blocked_by_pause=lambda: False,
    config={'ocr': {'default': {'lib': 'onnxocr'}}},
    ocr_po_translation=None, feature_set=None, text_fix={},
    ocr_lib=lambda name='default': ocr_engine,
)
task = object.__new__(BaseTask)
task._executor = executor
task.ocr_default_threshold = 0.8

# 真实 1280×720 截图裁出的弹窗按原位置贴回（模拟常规暗背景与纯黑背景），归一化到 1920×1080 后均可识别。
points = {}
for bg in (12, 0):
    canvas = np.full((720, 1280, 3), bg, dtype=np.uint8)
    canvas[232:512, 320:960] = crop
    point = update_restart_prompt(normalize_frame(canvas), task)
    points[str(bg)] = list(point) if point is not None else None

# 遮住正文中的关键词后，真实 OCR 画面也不能误判。
altered = np.full((720, 1280, 3), 12, dtype=np.uint8)
altered[232:512, 320:960] = crop
altered[340:375, 535:745] = 18
altered_point = update_restart_prompt(normalize_frame(altered), task)

print('OKSP_OCR_RESULT=' + json.dumps({
    'cpu': cpu,
    'precisions': precisions,
    'points': points,
    'altered': list(altered_point) if altered_point is not None else None,
}, ensure_ascii=False), flush=True)
"""
        result = subprocess.run(
            [sys.executable, '-B', '-X', 'utf8', '-X', 'faulthandler', '-c', code, str(fixture)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, encoding='utf-8', errors='replace', timeout=60,
        )
        if result.returncode:
            code_text = (f'{result.returncode} (0x{result.returncode & 0xFFFFFFFF:08x})'
                         if result.returncode < 0 or result.returncode > 0xFFFF else str(result.returncode))
            self.fail(f'真实 OCR 测试子进程退出码 {code_text}，{result.stderr}\n{result.stdout}')
        prefix = 'OKSP_OCR_RESULT='
        payload_line = next((line[len(prefix):] for line in reversed(result.stdout.splitlines())
                             if line.startswith(prefix)), None)
        self.assertIsNotNone(payload_line, f'未读到子进程 OCR 结果：{result.stderr}\n{result.stdout}')
        data = json.loads(payload_line)
        self.assertEqual(data['precisions'], ['f32', 'f32'])
        for bg in (12, 0):
            with self.subTest(bg=bg):
                point = data['points'][str(bg)]
                self.assertIsNotNone(point)
                self.assertLessEqual(abs(point[0] - 963), 10)
                self.assertLessEqual(abs(point[1] - 713), 10)
        self.assertIsNone(data['altered'])
        print(data['cpu'].strip(), end=' ')       # 检查日志里留下处理器型号，崩溃只在个别型号上出现
