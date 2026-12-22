import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import numpy as np

from src.daily_flow.modules import hotel_entry as entry
from src.daily_flow.modules import hotel_difficulty as difficulty


class HotelEntryTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080,1920,3),np.uint8)
        self.task = SimpleNamespace(ocr=Mock(return_value=[]))
        self.words = {}
        self.enterContext(patch.object(entry,'_text',side_effect=lambda f,t,b:self.words.get(b,'')))

    def read(self):
        return entry.entry_action(self.frame,self.task,lambda *a,**k:None)

    def test_room_start_fallback_needs_exact_key_action_and_objective(self):
        self.words.update({(1050,537,1300,590):'开启战斗',(72,287,365,328):'与目标交互后开启战斗',
                           (870,505,1310,610):'F开启战斗'})
        self.assertTrue(entry.room_start(self.frame,self.task))
        for box,value in (((913,533,983,599),'E'),((870,505,1310,610),'F钩索'),
                          ((870,505,1310,610),'开启战斗'),((72,287,365,328),'交互后结算本局'),
                          ((1050,537,1300,590),'开启事件')):
            with patch.dict(self.words,{box:value}):
                self.assertFalse(entry.room_start(self.frame,self.task))

    def test_lobby_requires_hotel_layer_and_weekly_context(self):
        self.words[(100,29,297,98)] = entry.HOTEL
        self.words[(1115,947,1350,1011)] = entry.LAYER
        self.assertIsNone(self.read())
        self.words[(72,285,235,356)] = '每周报酬1700/3000'
        self.assertEqual(self.read(),('选择辉煌岁月层级',(1235,981)))

    def registration(self, selected=0, highest=2):
        self.frame.fill(0)
        self.words.update({(100,29,297,98):entry.HOTEL+entry.LAYER,
                          (1430,97,1650,138):entry.LAYER,
                          (1539,953,1742,1026):'登记入住',
                          (119,955,279,1008):'难度Xgx',  # 指针挡住末尾
                          (1430,132,1565,174):'难度'+difficulty.TIERS[selected]})
        self.frame[969:1007,1510:1770] = (145,195,210)
        for i,x in enumerate(difficulty.CENTERS):
            if i <= highest:
                self.frame[945:990,x-4:x+4] = 230
                self.frame[973:992,x+34:x+58] = 210
            else:
                self.frame[961:969,x+66:x+76] = 95
                self.frame[970:986,x+60:x+62] = self.frame[970:986,x+81:x+83] = 95
            if i == selected:
                self.frame[1003:1006,x:x+120] = 220
                self.frame[1009:1017,x-25:x+125,0] = 74
                for j in range(i+1):
                    self.frame[146:162,1490+9*j:1493+9*j] = 170

    def test_register_uses_highlight_and_title_not_cursor_or_particles(self):
        self.registration(2)
        self.assertEqual(self.read(),('选择难度I',(116,959)))
        self.registration()
        self.assertEqual(self.read(),('登记入住难度I',(1518,988)))
        self.frame[146:162,1499:1502] = 180  # 截断的 II
        self.assertIsNone(self.read())
        self.registration()
        self.frame[1000:1018] = 0
        self.assertIsNone(self.read())
        self.registration()
        self.frame[969:1007,1510:1770] = 80
        self.assertIsNone(self.read())

    def test_three_modes_lock_boundary_and_offset(self):
        self.task.config = {difficulty.MODE:'最高'}
        self.registration(2)
        self.assertEqual(self.read()[0],'登记入住难度III')
        self.words[(1430,132,1565,174)] = '难度II'
        self.assertIsNone(self.read())
        self.words[(1430,132,1565,174)] = '难度IIIII'
        self.words[(1430,136,1524,169)] = '难度III'
        self.assertEqual(self.read()[0],'登记入住难度III')
        self.frame[142:168,1505:1524] = 0
        self.assertIsNone(self.read())
        self.registration()
        self.assertEqual(self.read(),('选择难度III',(683,959)))
        self.task.config[difficulty.MODE] = '最高-X'
        self.assertEqual(self.read(),('选择难度II',(400,959)))
        self.registration(1)
        self.assertEqual(self.read()[0],'登记入住难度II')
        self.task.config[difficulty.OFFSET] = 4
        self.assertEqual(self.read()[0],'选择难度I')
        self.task.config[difficulty.OFFSET] = -1
        self.assertIsNone(self.read())
        self.task.config = {difficulty.MODE:'最高'}
        self.registration(4,4)
        self.assertEqual(self.read()[0],'登记入住难度V')
        self.frame[940:998,900:1080] = 0  # 黑块不等于锁
        self.assertIsNone(self.read())

    def test_first_room_f_requires_progress_target_and_matching_hotel_layer(self):
        self.words.update({(1050,537,1300,590):'开启战斗',(913,533,983,599):'F',
                          (49,111,160,187):'进度1/12',
                          (50,238,370,276):entry.LAYER+'难度III',
                          (72,287,365,328):'与目标交互后开启战斗'})
        self.assertEqual(self.read(),('第一房开启战斗','f'))
        for box in ((913,533,983,599),(49,111,160,187),(50,238,370,276),(72,287,365,328)):
            old = self.words.pop(box)
            self.assertIsNone(self.read())
            self.words[box] = old
        self.words[(49,111,160,187)] = '进度11/12'
        self.assertIsNone(self.read())
        self.words[(49,111,160,187)] = '进度1/12'
        self.words[(1050,537,1300,590)] = '钩索'
        self.assertIsNone(self.read())

    def test_activity_list_uses_ocr_position_and_only_scrolls_observed_upper_list(self):
        self.words[(103,43,241,91)] = '城中大事'
        self.frame = np.zeros((1080, 1920, 4), np.uint8)

        def read(frame, *, x, y, to_x, to_y, threshold):
            self.assertEqual(threshold, .80)
            self.assertEqual(frame.shape, (1080, 1920, 3))
            self.assertEqual((x, y, to_x, to_y), (74/1920, 138/1080, 306/1920, 978/1080))
            return labels
        self.task.ocr = read
        labels = [SimpleNamespace(name=entry.HOTEL, center=lambda: (174,573))]
        self.assertEqual(self.read(),('选择希尔伯特旅馆',(174,573)))
        labels = [SimpleNamespace(name='十四日推演'),SimpleNamespace(name='开幕签到')]
        self.assertEqual(self.read(),('下翻活动列表','scroll'))
        labels = [SimpleNamespace(name='未知活动')]
        self.assertIsNone(self.read())

    def test_nearby_hotel_f_and_unknown_pages_have_distinct_results(self):
        self.words[(1050,537,1300,590)] = entry.HOTEL
        self.assertIsNone(self.read())
        self.words[(913,533,983,599)] = 'F'
        self.assertEqual(self.read(),('进入希尔伯特旅馆','f'))
        self.assertIsNone(entry.entry_action(np.zeros((720,1280,3),np.uint8),self.task,Mock()))

    def test_battle_hourglass_approach_turns_strafes_walks_and_interacts(self):
        frame = np.full((1080, 1920, 3), 35, dtype=np.uint8)
        self.words[(72, 287, 365, 328)] = '与目标交互后开启战斗'

        # 无沙漏时返回有界扫视，绝不按 F。
        self.assertEqual(entry.battle_start_action(frame, self.task), ('寻找战斗目标', 'battle_scan'))
        self.assertIsNone(entry.battle_start_action(frame, self.task, tracked=True))

        # 右侧较远蓝色沙漏 -> 右转对准
        far = frame.copy()
        far[360:520, 1200:1245] = (230, 200, 145)
        self.assertEqual(entry.battle_start_action(far, self.task), ('对准战斗目标', 'battle_right'))

        # 左侧近景宽沙漏 -> 左横移对准
        near_left = frame.copy()
        near_left[360:610, 560:650] = (230, 200, 145)
        self.assertEqual(entry.battle_start_action(near_left, self.task), ('横移对准战斗目标', 'battle_a'))

        # 居中近景沙漏 -> 向前靠近
        centered = frame.copy()
        centered[360:610, 780:870] = (230, 200, 145)
        self.assertEqual(entry.battle_start_action(centered, self.task), ('靠近战斗目标', 'battle_walk'))

        # 出现其他非开启战斗交互条时拒绝移动与按 F
        with patch.dict(self.words, {(1050, 537, 1300, 590): '补给商店'}):
            self.assertIsNone(entry.battle_start_action(centered, self.task))

        # 出现 F「开启战斗」时才按 F
        with patch.dict(self.words, {(913, 533, 983, 599): 'F', (1050, 537, 1300, 590): '开启战斗'}):
            self.assertEqual(entry.battle_start_action(centered, self.task), ('开启旅馆战斗', 'f'))

        # 任务提示非开启战斗时一律不触发沙漏接近
        with patch.dict(self.words, {(72, 287, 365, 328): '选择一扇门进入下一房间'}):
            self.assertIsNone(entry.battle_start_action(centered, self.task))
