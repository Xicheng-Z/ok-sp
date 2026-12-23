import unittest
from unittest.mock import Mock, patch

from src import log_overlay as lo
from src.overlay_keys import Hotkeys


class LogOverlayTests(unittest.TestCase):
    def test_translate_keeps_progress_and_drops_noise(self):
        for text, expected in (
                ('info_set 当前模块 城市地产', (lo.GOOD, '▶ 开始：城市地产')),
                ('info_set 结果 · 城市地产 已完成：已领取', (lo.GOOD, '城市地产：已完成：已领取')),
                ('info_set 状态 没点上，请移动一下鼠标，动了会自动继续', (lo.WARN, '状态：没点上，请移动一下鼠标，动了会自动继续')),
                ('info_set 状态 先让开：检测到手动操作键盘或鼠标', (lo.WARN, '状态：先让开：检测到手动操作键盘或鼠标')),
                ('info_set 识别页面 world', None), ('info_set 技能回执 x', None), ('screen captured', None)):
            with self.subTest(text=text):
                self.assertEqual(lo.translate('DailyUnifiedTask', text), expected)

    def test_fight_counts_share_one_line(self):
        lo.reset()
        for text in ('状态 看到战斗，接手', '右键派发次数 1', 'Shift 派发次数 1', '右键派发次数 2'):
            grade, line = lo.translate('CombatAssist', 'info_set '+text)
            lo.push(line, grade)
        self.assertEqual([line for _, _, line in lo._lines], ['状态：看到战斗，接手', '战斗中：化解 2 次，闪避 1 次'])
        lo.reset()

    def test_f10_starts_only_while_the_window_is_on(self):
        for on in (True, False):
            keys = Hotkeys(Mock(), lambda: on)
            keys.logic = Mock(step=Mock(return_value='start'))
            with patch.dict('sys.modules', win32api=Mock(GetAsyncKeyState=Mock(return_value=0)), win32con=Mock()), \
                    patch('src.overlay_keys.running_task', return_value=None), \
                    patch('src.overlay_keys.assisting', return_value=False), patch.object(keys, 'start') as start:
                keys.poll(lambda: True)
            self.assertEqual(start.called, on)


if __name__ == '__main__':
    unittest.main()
