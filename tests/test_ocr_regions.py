"""局部读字：同一张画面同一处只读一次，和上一张一模一样的地方不重读，有一点变化就重读。"""
import unittest
from types import SimpleNamespace

import numpy as np

from src.daily_flow import ocr
from src.daily_flow.modules import bounty_ui, gift_ui


class PointTests(unittest.TestCase):
    """用像素记下原图坐标，裁图和中心点以迁移前的悬赏读数为准。"""
    area = (51, 63, 131, 103)

    def setUp(self):
        y, x = np.mgrid[:160, :200]
        self.frame = np.dstack((x, y, x+y, x)).astype(np.uint8)
        self.boxes = [SimpleNamespace(name=' 图\t破　幕\nＡ', x=3, y=4, width=9, height=7),
                      SimpleNamespace(name='破幕记录', x=39, y=10, width=12, height=8)]

    def ocr(self, *, frame, threshold, log, screenshot):
        self.seen = frame.shape, frame[0, 0, :2].tolist(), frame[-1, -1, :2].tolist(), threshold
        self.assertFalse(log)
        self.assertFalse(screenshot)
        return self.boxes

    def test_bounty_exports_the_shared_functions(self):
        self.assertIs(bounty_ui.read, ocr.read)
        self.assertIs(bounty_ui.find, ocr.find)

    def test_crop_and_round_after_adding_the_origin(self):
        words = ocr.read(self.frame, self, self.area)
        self.assertEqual(self.seen, ((40, 80, 3), [51, 63], [130, 102], .8))
        self.assertEqual(words, [('图破幕Ａ', (58, 70)), ('破幕记录', (96, 77))])
        self.assertEqual(ocr.read_region_words(self.frame, self, *self.area), ('图破幕A', '破幕记录'))
        self.assertEqual(self.seen, ((80, 160, 3), [51, 63], [130, 102], .75))

    def test_scale(self):
        words = ocr.read(self.frame, self, self.area, scale=2.5)
        self.assertEqual(self.seen, ((100, 200, 3), [51, 63], [130, 102], .8))
        self.assertEqual(words, [('图破幕Ａ', (54, 66)), ('破幕记录', (69, 69))])

    def test_tilt_and_scale_share_the_same_coordinates(self):
        for scale, shape, points in ((1, (40, 80), [(58, 70), (96, 77)]),
                                     (2, (80, 160), [(55, 67), (74, 70)]),
                                     (2.5, (100, 200), [(54, 66), (69, 69)])):
            with self.subTest(scale=scale):
                words = ocr.read(self.frame, self, self.area, tilt=14, scale=scale, threshold=.5)
                self.assertEqual(self.seen, ((*shape, 3), [47, 73], [133, 92], .5))
                self.assertEqual([point for _, point in words], points)

    def test_read_empty_area_returns_empty(self):
        for tilt, scale in ((0, 1), (0, 2), (14, 1), (14, 2)):
            with self.subTest(tilt=tilt, scale=scale):
                self.assertEqual(ocr.read(self.frame, self, (50, 50, 50, 80), tilt=tilt, scale=scale), [])

    def test_tilt_near_the_frame_edge_does_not_crop_empty(self):
        frame = np.zeros((160, 200, 3), np.uint8)
        for area, shape in (((25, 20, 120, 80), (60, 95)), ((0, 0, 60, 50), (50, 60)),
                            ((150, 100, 190, 150), (50, 40)), ((180, 140, 195, 155), (15, 15))):
            with self.subTest(area=area):
                self.seen = None
                self.boxes = []
                self.assertEqual(ocr.read(frame, self, area, tilt=14), [])
                self.assertEqual(self.seen, ((*shape, 3), [0, 0], [0, 0], .8))

    def test_only_one_box_may_contain_the_text(self):
        first, second = self.boxes
        for boxes in ([first, second], [first, first], [], None):
            self.boxes = boxes
            self.assertIsNone(ocr.find(self.frame, self, self.area, '破幕'))
        second.name = '其他'
        self.boxes = [first, second]
        self.assertEqual(ocr.find(self.frame, self, self.area, '破幕', scale=2.5), (54, 66))
        self.assertIsNone(gift_ui.find(self.frame, self, self.area, '破幕'))
        first.name = '破？幕'
        self.assertIsNone(ocr.find(self.frame, self, self.area, '破幕'))


class RegionTests(unittest.TestCase):
    def setUp(self):
        self.calls = 0
        self.addCleanup(ocr.keep, None)

    def read(self, frame, area=(10, 10, 60, 40)):
        def words(**_):
            self.calls += 1
            return [SimpleNamespace(name=f'第{self.calls}次')]
        return ocr.read_region_words(frame, SimpleNamespace(ocr=words), *area)

    def test_same_pixels_are_read_once(self):
        first = ocr.keep(np.zeros((100, 100, 3), np.uint8))
        self.assertEqual([self.read(first), self.read(first)], [('第1次',)]*2)
        self.assertEqual(self.read(first, (0, 0, 50, 30)), ('第2次',))        # 换个位置要读
        second = ocr.keep(first.copy())
        self.assertEqual(self.read(second), ('第1次',))                       # 下一张画面，这一块没变
        third = first.copy()
        third[20, 20] = 1
        self.assertEqual(self.read(ocr.keep(third)), ('第3次',))              # 只变了一个点也重读
        self.assertEqual(self.read(ocr.keep(first.copy())), ('第4次',))       # 只和紧挨着的上一张比

    def test_reused_buffer_is_not_mistaken_for_the_old_picture(self):
        frame = ocr.keep(np.zeros((100, 100, 3), np.uint8))
        self.read(frame)
        frame[20, 20] = 9                                                     # 截图程序把新画面写进了同一块内存
        self.assertEqual(self.read(ocr.keep(frame)), ('第2次',))

    def test_other_pictures_are_always_read(self):
        ocr.keep(np.zeros((100, 100, 3), np.uint8))
        frame = np.zeros((100, 100, 3), np.uint8)
        self.assertEqual([self.read(frame), self.read(frame)], [('第1次',), ('第2次',)])

    def test_words_sort_same_line_jitter_without_reversing_stacked_rows(self):
        frame = np.zeros((160, 200, 3), np.uint8)
        # 同行 2px 抖动跨过 20 边界：不按固定整除分桶，保持从左到右。
        same_line = [SimpleNamespace(name='道具', x=80, y=19, width=40, height=28),
                     SimpleNamespace(name='获得', x=10, y=21, width=40, height=28)]
        task = SimpleNamespace(ocr=lambda **_: same_line)
        self.assertEqual(ocr.read_region_words(frame, task, 0, 0, 100, 60), ('获得', '道具'))
        self.assertEqual(ocr.region_text(frame, task, (0, 0, 100, 60)), '获得道具')
        self.assertTrue(ocr.region_is(frame, task, (0, 0, 100, 60), '获得道具'))
        self.assertEqual(ocr.crop_region(frame, (50, 50, 50, 80), scale=2).size, 0)
        # 紧邻上下两行（上行更窄偏右，下行更宽偏左）：不能混成一行按 x 倒置。
        stacked = [SimpleNamespace(name='耗费空闲行程', x=10, y=42, width=140, height=24),
                   SimpleNamespace(name='1/1', x=60, y=12, width=36, height=24)]
        self.assertEqual(ocr.read_region_words(frame, SimpleNamespace(ocr=lambda **_: stacked), 0, 0, 160, 80),
                         ('1/1', '耗费空闲行程'))
        # 缺少坐标的替身对象保持原序，空切片安全返回空元组。
        plain = [SimpleNamespace(name='先'), SimpleNamespace(name='后')]
        self.assertEqual(ocr.read_region_words(frame, SimpleNamespace(ocr=lambda **_: plain), 0, 0, 100, 60),
                         ('先', '后'))
        self.assertEqual(ocr.read_region_words(frame, task, 50, 50, 50, 80), ())

    def test_region_is_keeps_exact_match_and_rejects_empty_target(self):
        frame = np.zeros((100, 200, 3), np.uint8)
        empty_task = SimpleNamespace(ocr=lambda **_: [])
        self.assertFalse(ocr.region_is(frame, empty_task, (0, 0, 100, 40), ''))
        self.assertFalse(ocr.region_is(frame, SimpleNamespace(), (0, 0, 100, 40), '获得道具'))
        extra = [SimpleNamespace(name='爵区莫戈街临河区', x=10, y=10, width=100, height=20),
                 SimpleNamespace(name='L08', x=120, y=10, width=30, height=20)]
        self.assertFalse(ocr.region_is(frame, SimpleNamespace(ocr=lambda **_: extra), (0, 0, 180, 40), '爵区莫戈街临河区'))

    def test_uid_normalizes_fullwidth_and_guards_empty_results(self):
        frame = np.zeros((1080, 1920, 4), np.uint8)
        for returned, expected in (
            ([[[[[70, 9]], ('１２３４５６７８', .95)], [[[20, 9]], ('ＵＩＤ：', .92)]]], '12345678'),
            ([[[[[20, 9]], ('UID:123456 FPS:60', .95)]]], None),
            ([[[[[20, 9]], ('UID:123456', .79)]]], None),
            ([], None),
            ([None], None),
            (None, None),
        ):
            def fail_ocr(**_):
                raise AssertionError('uid 不应调用 task.ocr')
            engine = SimpleNamespace(ocr=lambda crop, r=returned: r)
            task = SimpleNamespace(ocr=fail_ocr, executor=SimpleNamespace(ocr_lib=lambda _: engine))
            with self.subTest(returned=returned):
                got = ocr.uid(frame, task)
                self.assertEqual(got, expected)
                if got is not None:
                    self.assertTrue(got.isascii())
        self.assertIsNone(ocr.uid(None, SimpleNamespace()))
        self.assertIsNone(ocr.uid(np.zeros((100, 100, 3), np.uint8), SimpleNamespace()))


if __name__ == '__main__':
    unittest.main()
