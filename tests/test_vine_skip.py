"""底栏动作识别的关键状态测试；真实录像回放单独核对。"""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from src.daily_flow.modules import vine_skip


class VineSkipTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080,1920,3),dtype=np.uint8)
        self.words = {
            (880,164,1048,234): ('D','竞秘成功'),
            (880,175,1048,225): ('竞秘成功',),
            (883,371,1040,456): ('获得道具',),
            (620,958,785,1020): ('跳过',),
            (1123,958,1310,1020): ('领取奖励',),
            (899,574,1026,628): ('2/15',),
            (748,623,1176,669): ('有竞秘奖励需要耗费空闲行程领取,可能获得',),
            (1140,907,1295,957): ('消耗:','10'),
        }
        self.enterContext(patch.object(vine_skip, '_read', side_effect=lambda f,t,*b:self.words.get(b,())))
        self.task = SimpleNamespace()
        self.button(547,False)
        self.button(1055,True)

    def button(self,x,light):
        self.frame[959:1019,x:x+319] = 210 if light else 30
        self.frame[959:964,x:x+319] = (170,190,210)
        self.frame[1014:1019,x:x+319] = (170,190,210)
        self.frame[959:1019,x:x+5] = (170,190,210)
        self.frame[959:1019,x+314:x+319] = (170,190,210)

    def test_skip_avoids_title_decoration_and_checks_variable_quantity(self):
        self.assertEqual(vine_skip.result_action(self.frame,self.task), 'skip')
        self.words[(899,574,1026,628)] = ('15/15',)
        self.words[(1140,907,1295,957)] = ('消耗:','75')
        self.assertEqual(vine_skip.result_action(self.frame,self.task), 'skip')
        self.words[(880,175,1048,225)] = ('D','竞秘成功')
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))

    def test_skip_requires_both_complete_labels(self):
        for left, right in (((), ('领取奖励',)), (('跳',), ('领取奖励',)),
                            (('跳过',), ()), (('跳过',), ('奖励',))):
            with self.subTest(left=left, right=right):
                self.words[(620,958,785,1020)] = left
                self.words[(1123,958,1310,1020)] = right
                self.assertIsNone(vine_skip.result_action(self.frame,self.task))

    def test_exit_requires_preview_and_consumption_removed(self):
        self.words[(620,958,785,1020)] = ('退出',)
        self.words[(1123,958,1310,1020)] = ('重新挑战',)
        for box in ((899,574,1026,628),(748,623,1176,669),(1140,907,1295,957)):
            self.words[box] = ()
        self.button(1055,False)
        self.assertEqual(vine_skip.result_action(self.frame,self.task), 'exit')
        self.words[(620,958,785,1020)] = ('退',)
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))
        self.words[(620,958,785,1020)] = ('退出',)
        self.words[(1140,907,1295,957)] = ('消耗:','5')
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))

    def test_exit_only_accepts_empty_or_plain_digits_in_quantity_box(self):
        self.words[(620,958,785,1020)] = ('退出',)
        self.words[(1123,958,1310,1020)] = ('重新挑战',)
        self.words[(748,623,1176,669)] = ()
        self.words[(1140,907,1295,957)] = ()
        self.button(1055,False)
        for qty in ((), ('30',), ('30000',)):
            with self.subTest(accept=qty):
                self.words[(899,574,1026,628)] = qty
                self.assertEqual(vine_skip.result_action(self.frame,self.task), 'exit')
        for qty in (('3O',), ('2|15',), ('2/15',), ('消耗:5',), ('0',), ('030',), ('30+',)):
            with self.subTest(reject=qty):
                self.words[(899,574,1026,628)] = qty
                self.assertIsNone(vine_skip.result_action(self.frame,self.task))

    def test_wrong_cost_is_unknown(self):
        self.words[(1140,907,1295,957)] = ('消耗:','15')
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))

    def test_appearance_and_success_title_are_required(self):
        self.button(547,True)
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))
        self.button(547,False)
        self.words[(880,175,1048,225)] = ('竞秘失败',)
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))

    def test_missing_button_border_does_not_return_an_action(self):
        self.frame[959:1019,547:866] = 30
        self.assertIsNone(vine_skip.result_action(self.frame,self.task))
