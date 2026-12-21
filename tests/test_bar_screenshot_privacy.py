"""#48 截图隐私：带黑边或无法确认有效画面时，保存和预览副本仍遮住左下 UID 区。

只用合成画面：在有效画面的左下 UID 区画满标记色，检查处理后的副本中一个标记像素都不剩；
普通 16:9 帧只按整帧比例遮挡左下 UID；原始捕获帧不被改写。
"""
import importlib.util
import unittest

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

from src.resolution import BASE, Viewport
from src.vision import IDENTITY_BOXES, private_screenshot

MARK = (255, 0, 255)  # 内容纹理的蓝、红通道不会同时为 255、绿为 0，能唯一识别标记


def content(w, h, seed=0, low=30, high=230):
    """块状随机纹理，最暗像素也亮于黑边阈值，模拟有效画面（与黑边检测测试同法）。"""
    rng = np.random.default_rng(seed)
    small = rng.integers(low, high, (18, 32, 3), dtype=np.uint8)
    return small[np.arange(h) * 18 // h][:, np.arange(w) * 32 // w].copy()


def marked(client, area, seed=0, channels=3, dark=False, fill=1.0, bar=(0, 8)):
    """客户区 client 中 area 为画面、其余为带噪声的黑边，左下 UID 区画上标记。

    dark=True 时有效画面为接近全黑的暗场；fill<1 时标记只画成稀疏的“文字”笔画；
    bar 为黑边像素各通道的取值范围（含端点，上限不超过 BAR_LEVEL=24）。
    """
    w, h = client
    rng = np.random.default_rng(seed + 1000)
    frame = rng.integers(bar[0], bar[1] + 1, (h, w, 3), dtype=np.uint8)
    x, y, aw, ah = area
    frame[y:y + ah, x:x + aw] = content(aw, ah, seed, *((0, 18) if dark else ()))
    view = Viewport(client, area)
    for box in IDENTITY_BOXES:
        l, t, r, b = view.client_box(box)
        region = frame[t:b, l:r]
        if fill >= 1:
            region[...] = MARK
        else:
            step = max(1, round(1 / fill))
            region[::step, ::step] = MARK
    if channels == 4:
        frame = np.concatenate([frame, np.full((h, w, 1), 255, np.uint8)], axis=2)
    return frame


def visible_marks(frame):
    return int(np.all(frame[..., :3] == MARK, axis=-1).sum())


def reference_mask(frame):
    """独立计算左下 UID的遮挡，作为 16:9 基准。"""
    if frame is None:
        return None
    masked = frame.copy()
    height, width = masked.shape[:2]
    for l, t, r, b in ((0, 995, 530, 1080),):
        block = masked[t*height//1080:(b*height+1079)//1080,
                       l*width//1920:(r*width+1919)//1920]
        block[...] = 0
        if masked.ndim == 3 and masked.shape[2] == 4:
            block[:, :, 3] = 255
    return masked


def inner_strip(client, area, width, sides, seed=0, value=200):
    """黑边内沿贴着画面的亮条（宽 width 像素，沿画面整条边），sides 取自 'tblr'。"""
    f = marked(client, area, seed=seed)
    x, y, w, h = area
    if 't' in sides:
        f[max(0, y - width):y, x:x + w] = value
    if 'b' in sides:
        f[y + h:y + h + width, x:x + w] = value
    if 'l' in sides:
        f[y:y + h, max(0, x - width):x] = value
    if 'r' in sides:
        f[y:y + h, x + w:x + w + width] = value
    return f


def inner_strip_cases():
    """维护者反例（2560×1440 上下内沿 24 像素、1920×1080 居中 1600×900 四边内沿 16 像素）
    及左右内沿、只有一侧、宽 1–48 像素的变体。"""
    out = []
    f = marked((2560, 1440), (320, 180, 1920, 1080))
    f[156:180, 640:1920] = 200
    f[1260:1284, 640:1920] = 200
    out.append(('维护者：2560×1440 上下内沿 24 像素', f))
    out.append(('1920×1080 居中 1600×900 四边内沿 16 像素',
                inner_strip((1920, 1080), (160, 90, 1600, 900), 16, 'tblr', seed=1)))
    layouts = (((2560, 1440), (320, 180, 1920, 1080)), ((1920, 1200), (0, 60, 1920, 1080)),
               ((2560, 1080), (320, 0, 1920, 1080)), ((2560, 1600), (320, 260, 1920, 1080)))
    for i, (client, area) in enumerate(layouts):
        for width in (1, 8, 24, 48):
            for sides in ('tb', 'lr', 't', 'b', 'l', 'r', 'tblr'):
                x, y, w, h = area
                if ('t' in sides or 'b' in sides) and not y or ('l' in sides or 'r' in sides) and not x:
                    continue  # 这一轴没有黑边
                out.append((f'{client[0]}×{client[1]} 内沿 {sides} {width} 像素',
                            inner_strip(client, area, width, sides, seed=i * 100 + width)))
    return out


def edge_counter_examples():
    """名称 → 带标记的帧。2560×1440 四周黑边（16:9 客户区）与 2560×1080 左右黑边。"""
    out = []
    for channels in (3, 4):
        f = marked((2560, 1440), (320, 180, 1920, 1080), seed=21, channels=channels)
        f[0, 0, :3] = f[-1, -1, :3] = 245
        out.append((f'对角两个亮点（{channels} 通道）', f))
    f = marked((2560, 1440), (320, 180, 1920, 1080), seed=22)
    f[[0, -1], :, :3] = 245
    f[:, [0, -1], :3] = 245
    out.append(('一圈 1 像素亮边', f))
    f = marked((2560, 1440), (320, 180, 1920, 1080), seed=23)
    f[[0, -1], 1200:1210, :3] = 245
    out.append(('上下边缘短亮段', f))
    f = marked((2560, 1440), (320, 180, 1920, 1080), seed=24)
    for y0 in (60, 1320):  # 上下黑边里各一行稀疏文字（每 3 列一笔，约 12% 的列）
        f[y0:y0 + 24, 400:1300:3, :3] = 230
    for x0 in (100, 2400):  # 左右黑边里竖排的稀疏文字
        f[300:1100:3, x0:x0 + 20, :3] = 230
    out.append(('黑边内稀疏文字', f))
    f = marked((2560, 1080), (320, 0, 1920, 1080), seed=25)
    f[[0, -1], :, :3] = 245
    f[:, [0, -1], :3] = 245
    f[0, 5, :3] = 245
    out.append(('左右黑边+一圈亮边', f))
    f = marked((2560, 1600), (320, 260, 1920, 1080), seed=26)
    f[0, 0, :3] = f[-1, -1, :3] = 245
    out.append(('16:10 四周黑边+对角亮点', f))
    return out


def recolour_bars(frame, area, value):
    """把有效画面以外的留边换成 value（数值、BGR 三元组或返回数组的函数）。"""
    out = frame.copy()
    outside = np.ones(out.shape[:2], bool)
    x, y, w, h = area
    outside[y:y + h, x:x + w] = False
    out[outside, :3] = value(int(outside.sum())) if callable(value) else value
    return out


def uncertain_cases():
    """名称 → 带标记的帧。布局不明确时仍要遮住 UID、保留内容。"""
    rng = np.random.default_rng(5)
    A = ((2560, 1440), (320, 180, 1920, 1080))
    out = [
        ('灰色留边 25–40', recolour_bars(marked(*A, seed=41), A[1],
                                         lambda n: rng.integers(25, 41, (n, 3), dtype=np.uint8))),
        ('灰色留边恒为 32', recolour_bars(marked(*A, seed=42), A[1], 32)),
        ('深蓝留边', recolour_bars(marked(*A, seed=43), A[1], (40, 0, 0))),
        ('白色留边', recolour_bars(marked(*A, seed=44), A[1], 255)),
        ('HDR 抬高的黑 26–34', recolour_bars(marked(*A, seed=45), A[1],
                                           lambda n: rng.integers(26, 35, (n, 3), dtype=np.uint8))),
        ('2560×1080 灰色左右留边', recolour_bars(marked((2560, 1080), (320, 0, 1920, 1080), seed=46),
                                              (320, 0, 1920, 1080), 30)),
    ]
    out.append(('维护者验收 1：16:9 客户区灰色 25 留边', recolour_bars(marked(*A), A[1], 25)))
    f = marked((1920, 1080), (160, 0, 1600, 900))
    f[900:960, 300:1620] = 245
    out.append(('维护者验收 2：偏心画面下方留边亮条', f))
    f = marked((1920, 1080), (160, 0, 1600, 900), seed=47)
    f[1000:1060, 160:1760] = 200  # 画面偏上，唯一的下方黑边里有一条亮提示
    out.append(('偏心画面+单侧黑边亮提示', f))
    out.append(('四边内沿 100 像素亮条', inner_strip(*A, 100, 'tblr', seed=48)))
    out.append(('16:10 无留边全幅', marked((1920, 1200), (0, 0, 1920, 1200), seed=49)))
    noise = np.random.default_rng(50).integers(30, 231, (1080, 1920, 3), dtype=np.uint8)
    out.append(('逐像素随机噪声', noise))
    return out


def ok_script_saved(frame):
    """按 ok-script 3.0.26 保存截图的方式处理：Screenshot.to_pil_image 对原始帧的副本
    调用一次 screenshot_processor。装有 ok-script 时直接调用其函数，否则按同样步骤模拟。"""
    from unittest.mock import patch
    from src.config import build_config
    config = {'screenshot_processor': build_config('test.exe')['screenshot_processor'], 'blur_area': None}
    try:
        from ok.core.screenshot import Screenshot
    except Exception:  # 未装 ok-script 或缺少 Windows 依赖
        return config['screenshot_processor'](frame.copy())
    with patch('ok.core.screenshot.og', new=type('OG', (), {'config': config, 'global_config': None})()):
        image = Screenshot.to_pil_image(None, frame)
    return np.asarray(image)[..., ::-1]  # RGB → BGR


# 名称 / 客户区 / 有效画面（最后一项为 16:9 客户区内四周留边）
BAR_CASES = (
    ('上下黑边 1920×1200', (1920, 1200), (0, 60, 1920, 1080)),
    ('左右黑边 2560×1080', (2560, 1080), (320, 0, 1920, 1080)),
    ('四周黑边 2560×1600', (2560, 1600), (320, 260, 1920, 1080)),
    ('上下奇数黑边 1680×1050', (1680, 1050), (0, 52, 1680, 945)),
    ('四周黑边 16:9 2560×1440', (2560, 1440), (320, 180, 1920, 1080)),
)


@unittest.skipIf(np is None, '需要 NumPy')
class BarPrivacyTests(unittest.TestCase):
    def check(self, frame, name):
        raw = frame.copy()
        out = private_screenshot(frame)
        self.assertTrue(np.array_equal(frame, raw), f'{name}：原始捕获帧被改写')
        self.assertEqual(out.shape, frame.shape)
        self.assertEqual(visible_marks(out), 0, f'{name}：身份区标记漏出')
        if out.shape[-1] == 4:
            self.assertTrue(np.all(out[..., 3] == 255))
        return out

    def test_letterboxed_frames_keep_picture(self):
        """按有效画面换算 UID，保留其余画面及边框。"""
        for name, client, area in BAR_CASES:
            for channels, bar in ((3, (0, 8)), (4, (0, 8)), (3, (9, 24)), (4, (24, 24))):
                with self.subTest(case=name, channels=channels, bar=bar):
                    frame = marked(client, area, seed=len(name), channels=channels, bar=bar)
                    self.assertGreater(visible_marks(frame), 0)
                    out = self.check(frame, name)
                    expected = frame.copy()
                    l, t, r, b = Viewport(client, area).client_box(IDENTITY_BOXES[0])
                    expected[t:b, l:r, :3] = 0
                    self.assertTrue(np.array_equal(out, expected))

    def test_small_game_with_gray_borders_in_4k(self):
        client = (3840, 2160)
        for w, h in ((1280, 720), (1366, 768), (1600, 900)):
            area = ((client[0]-w)//2, (client[1]-h)//2, w, h)
            with self.subTest(area=area):
                frame = recolour_bars(marked(client, area), area, 32)
                expected = frame.copy()
                l, t, r, b = Viewport(client, area).client_box(IDENTITY_BOXES[0])
                expected[t:b, l:r] = 0
                self.assertGreater(visible_marks(frame), 0)
                self.assertTrue(np.array_equal(private_screenshot(frame), expected))
                self.assertTrue(np.array_equal(ok_script_saved(frame), expected))

    def test_original_whole_frame_mask_leaked_these_frames(self):
        """反向对照：原实现按整帧比例遮挡时，左下 UID 区的标记会漏出。"""
        leaks = {}
        for name, client, area in BAR_CASES:
            frame = marked(client, area, seed=len(name))
            l, t, r, b = Viewport(client, area).client_box(IDENTITY_BOXES[0])
            only_uid = frame.copy()
            only_uid[..., :3][np.all(frame[..., :3] == MARK, axis=-1)] = (90, 90, 90)
            only_uid[t:b, l:r] = frame[t:b, l:r]
            leaks[name] = visible_marks(reference_mask(only_uid))
        self.assertEqual(leaks['上下黑边 1920×1200'], 26500)
        self.assertEqual(leaks['左右黑边 2560×1080'], 12155)
        self.assertTrue(all(leaks.values()), leaks)

    def test_layout_change_between_frames(self):
        """ok-script 逐帧调用处理器；布局突变后的下一帧不能沿用上一帧的区域。"""
        sequence = [((1920, 1200), (0, 60, 1920, 1080)),
                    ((1920, 1200), (0, 0, 1920, 1200)),       # 切到无黑边的 16:10 全幅
                    ((1920, 1200), (0, 60, 1920, 1080)),
                    ((2560, 1600), (320, 260, 1920, 1080)),   # 换窗口尺寸
                    ((2560, 1600), (0, 160, 2560, 1440)),     # 同客户区内黑边宽度改变
                    ((1920, 1080), (0, 0, 1920, 1080))]
        for i, (client, area) in enumerate(sequence):
            with self.subTest(step=i, client=client, area=area):
                self.check(marked(client, area, seed=i), f'第 {i} 帧')

    def test_uncertain_frames_are_not_shown_unmasked(self):
        """有效画面无法确认（暗场、字幕、一侧暗内容、全黑）时不显示漏遮的原图。"""
        cases = {}
        # 黑边 + 暗场：身份区文字是画面里少数亮像素，单帧检测报告“过暗”。
        cases['上下黑边+暗场'] = marked((1920, 1200), (0, 60, 1920, 1080), 1, dark=True, fill=.25)
        cases['左右黑边+暗场'] = marked((2560, 1080), (320, 0, 1920, 1080), 2, dark=True, fill=.25)
        cases['四周黑边+暗场'] = marked((2560, 1600), (320, 260, 1920, 1080), 3, dark=True, fill=.25)
        # 下方黑边中的字幕让两侧暗带不对称。
        f = marked((1920, 1200), (0, 60, 1920, 1080), 4)
        f[1160:1180, 700:1220] = 235
        cases['黑边内字幕'] = f
        # 有效画面右缘一段暗内容让左右暗带不对称。
        f = marked((2560, 1080), (320, 0, 1920, 1080), 5)
        f[:, 2140:2240] = 6
        cases['一侧暗内容'] = f
        # 黑边加暗场且身份区标记很稀疏。
        cases['稀疏标记+暗场'] = marked((1920, 1200), (0, 60, 1920, 1080), 6, dark=True, fill=.1)
        for name, frame in cases.items():
            with self.subTest(case=name):
                self.assertGreater(visible_marks(frame), 0)
                self.check(frame, name)
        for shape in ((1200, 1920, 3), (1080, 1920, 4), (1080, 2560, 3)):
            with self.subTest(case='整帧全黑', shape=shape):
                frame = np.full(shape, 12, np.uint8)
                out = private_screenshot(frame)
                self.assertTrue(np.array_equal(out, reference_mask(frame)))
                self.assertTrue(np.all(frame == 12))

    def test_plain_16_9_only_masks_uid(self):
        sizes = ((1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160),
                 (1365, 768), (1921, 1080))
        for w, h in sizes:
            for channels in (3, 4):
                for seed, kind in enumerate(('content', 'dark_inside', 'content_fine')):
                    with self.subTest(size=(w, h), channels=channels, kind=kind):
                        if kind == 'content':
                            frame = content(w, h, seed=w + h)
                        elif kind == 'dark_inside':  # 中央一半是暗场，整行/整列都不像黑边
                            frame = content(w, h, seed=w + 1)
                            dark = content(w, h, seed=w, low=0, high=18)
                            frame[h // 4:h * 3 // 4, w // 4:w * 3 // 4] = dark[h // 4:h * 3 // 4, w // 4:w * 3 // 4]
                        else:  # 更细的块状纹理
                            blocks = np.random.default_rng(w * h).integers(30, 231, (45, 80, 3), dtype=np.uint8)
                            frame = blocks[np.arange(h) * 45 // h][:, np.arange(w) * 80 // w]
                        if channels == 4:
                            frame = np.concatenate([frame, np.full((h, w, 1), 128, np.uint8)], axis=2)
                        out = private_screenshot(frame)
                        expected = reference_mask(frame)
                        self.assertEqual(out.dtype, expected.dtype)
                        self.assertEqual(out.tobytes(), expected.tobytes())

    def test_bright_specks_and_thin_edges_in_bars(self):
        """维护者反例：黑边两侧有亮点、一圈细亮边、上下边缘短亮段或黑边里有稀疏文字。

        单帧检测会被这些亮像素截断；隐私路径另量暗带，四种情况都不漏出身份区。"""
        for name, frame in edge_counter_examples():
            with self.subTest(case=name):
                self.assertGreater(visible_marks(frame), 0)
                raw = frame.copy()
                self.check(frame, name)
                saved = ok_script_saved(frame)
                self.assertEqual(visible_marks(saved), 0, f'{name}：保存的图漏出身份区')
                self.assertTrue(np.array_equal(frame, raw))

    def test_bright_strips_hugging_the_inner_edge_of_bars(self):
        """黑边内沿贴着画面的亮条让暗带量短；按内沿不确定范围和另一轴推出的上限遮挡。"""
        for name, frame in inner_strip_cases():
            with self.subTest(case=name):
                self.assertGreater(visible_marks(frame), 0)
                raw = frame.copy()
                self.check(frame, name)
                self.assertEqual(visible_marks(ok_script_saved(frame)), 0, f'{name}：保存的图漏出身份区')
                self.assertTrue(np.array_equal(frame, raw))

    def test_thin_bars_hidden_under_bright_edges(self):
        """独立审查反例：1–2 像素黑边被同宽的亮边盖住，单帧量不到暗带。

        量不到暗带时也按 BAR_SYMMETRY_PX 放宽；16:9 客户区最外一圈是单色细边时
        不走整帧快捷分支。"""
        cases = []
        f = marked((1942, 1219), (1, 43, 1941, 1092), seed=31)
        f[[0, -1]] = 250
        f[:, [0, -1]] = 250
        cases.append(('1942×1219 一圈亮边盖住 1 像素黑边', f))
        for client, area in (((1924, 1082), (0, 1, 1922, 1081)), ((1920, 1080), (0, 0, 1918, 1080))):
            f = marked(client, area, seed=32)
            outside = np.ones(f.shape[:2], bool)
            x, y, w, h = area
            outside[y:y + h, x:x + w] = False
            f[outside] = 255  # 1–2 像素留边本身是白色，等同被亮边盖住
            cases.append((f'{client[0]}×{client[1]} 白色 1–2 像素留边 {area}', f))
        f = marked((1924, 1082), (2, 1, 1920, 1080), seed=33, channels=4)
        f[0, :, :3] = f[-1, :, :3] = f[:, 0, :3] = f[:, -1, :3] = 250  # 1 像素亮边，内侧仍有 1 像素黑边
        cases.append(('1924×1082 一圈亮边（四通道）', f))
        for name, frame in cases:
            with self.subTest(case=name):
                self.assertGreater(visible_marks(frame), 0)
                self.check(frame, name)
                self.assertEqual(visible_marks(ok_script_saved(frame)), 0)

    def test_off_centre_picture_with_one_bar_is_covered(self):
        """画面贴上方、只有下方和两侧黑边（各通道 ≤24）时也不漏出。"""
        for bar in ((0, 8), (9, 24)):
            with self.subTest(bar=bar):
                self.check(marked((1920, 1080), (160, 0, 1600, 900), seed=34, bar=bar), '画面偏上')

    def test_dark_scene_with_bright_ring_keeps_picture(self):
        """暗场加一圈亮边时仍保留主体。"""
        frame = content(1920, 1080, seed=3, low=0, high=18)
        frame[[0, -1]] = 200
        frame[:, [0, -1]] = 200
        self.assertTrue(np.array_equal(private_screenshot(frame)[:900], frame[:900]))

    def test_unconfirmed_layouts_keep_content_for_save_and_preview(self):
        for name, frame in uncertain_cases():
            with self.subTest(case=name):
                raw = frame.copy()
                if name != '逐像素随机噪声':
                    self.assertGreater(visible_marks(frame), 0)
                out = self.check(frame, name)
                self.assertTrue(np.array_equal(out[:frame.shape[0]//2], frame[:frame.shape[0]//2]), name)
                saved = ok_script_saved(frame)
                self.assertEqual(visible_marks(saved), 0)
                self.assertTrue(np.array_equal(saved[..., :3], out[..., :3]))
                self.assertTrue(np.array_equal(frame, raw))

    def test_normalized_recognition_frame_is_unchanged(self):
        """识别坐标帧（已缩放成 1920×1080）只遮住左下 UID 区。"""
        frame = marked((1920, 1200), (0, 60, 1920, 1080), 9)
        normalized = Viewport((1920, 1200), (0, 60, 1920, 1080)).normalize(frame)
        out = private_screenshot(normalized)
        self.assertEqual(out.tobytes(), reference_mask(normalized).tobytes())
        self.assertEqual(visible_marks(out), 0)

    def test_ok_script_processor_and_none(self):
        from src.config import build_config
        processor = build_config('test.exe')['screenshot_processor']
        self.assertIs(processor, private_screenshot)
        frame = marked((2560, 1080), (320, 0, 1920, 1080), 10)
        # ok-script 的 to_pil_image 与模板截图都传入 frame.copy()。
        self.assertEqual(visible_marks(processor(frame.copy())), 0)
        self.assertIsNone(private_screenshot(None))
        # 已遮挡的副本再次经过处理器仍无漏出（只看隐私；保留内容见 test_ok_script_save_path_masks_once_and_keeps_center 与诊断调用点测试）。
        self.assertEqual(visible_marks(processor(private_screenshot(frame))), 0)

    def test_ok_script_save_path_masks_once(self):
        """按 ok-script 路径（原始帧交给 task.screenshot，Screenshot.to_pil_image 对副本调用一次
        processor）：无留边 4K 画面只遮身份区、中心保留；Codex 的 3840×2160 居中 1920×1080
        有留边时保留主体。"""
        frame = marked((3840, 2160), (0, 0, 3840, 2160), seed=12)
        raw = frame.copy()
        out = ok_script_saved(frame)
        self.assertEqual(visible_marks(out), 0)
        self.assertTrue(np.array_equal(out[1080, 1920], raw[1080, 1920]))
        self.assertTrue(np.array_equal(out[:672], raw[:672]))
        self.assertTrue(np.array_equal(frame, raw))
        boxed = marked((3840, 2160), (960, 540, 1920, 1080), seed=12)
        raw = boxed.copy()
        out = ok_script_saved(boxed)
        self.assertEqual(visible_marks(out), 0)
        self.assertTrue(np.array_equal(out[:1450], raw[:1450]))
        self.assertTrue(np.array_equal(boxed, raw))

    def test_gray_frames(self):
        frame = marked((1920, 1200), (0, 60, 1920, 1080), 11)[..., 0].copy()
        out = private_screenshot(frame)
        self.assertEqual(out.shape, frame.shape)
        l, t, r, b = Viewport((1920, 1200), (0, 60, 1920, 1080)).client_box(IDENTITY_BOXES[0])
        self.assertEqual(int(out[t:b, l:r].max()), 0)


@unittest.skipUnless(np is not None and importlib.util.find_spec('PySide6') and importlib.util.find_spec('ok'),
                     '离屏界面测试需要 PySide6 和 ok-script（Windows 运行环境自带）')
class PreviewOffscreenTests(unittest.TestCase):
    def test_preview_window_shows_masked_copy(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        import sys
        import types
        from unittest.mock import patch
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QApplication, QWidget
        app = QApplication.instance() or QApplication([])
        try:
            from ok.ui.qt.debug.diagnosis_page import ScreenshotView
        except ImportError:  # 该模块导入 ctypes.windll，非 Windows 上换成同接口的替身
            class ScreenshotView(QWidget):
                def set_image(self, path, image=None):  # 与 ok-script 3.0.26 相同：保存为 QPixmap
                    self.path = path
                    self._pixmap = QPixmap.fromImage(image) if image is not None and not image.isNull() else None
            stub = types.ModuleType('ok.ui.qt.debug.diagnosis_page')
            stub.ScreenshotView = ScreenshotView
            self.enterContext(patch.dict(sys.modules, {'ok.ui.qt.debug.diagnosis_page': stub}))
            sys.modules.pop('src.preview', None)
        from src.preview import Preview
        preview = Preview(None)
        preview.window = QWidget()
        cases = [(f'{c[0]}×{c[1]}', marked(c, a, seed=c[0]))
                 for c, a in (((1920, 1200), (0, 60, 1920, 1080)), ((2560, 1080), (320, 0, 1920, 1080)))]
        strips = [c for c in inner_strip_cases() if c[0].startswith(('维护者', '1920×1080')) or c[0].endswith('tblr 24 像素')]
        for name, frame in cases + edge_counter_examples() + strips + uncertain_cases():
            with self.subTest(case=name):
                raw = frame.copy()
                preview.show_result(frame, '')
                app.processEvents()
                view = preview.dialog.findChild(ScreenshotView)
                image = view._pixmap.toImage().convertToFormat(view._pixmap.toImage().Format.Format_RGB888)
                shown = np.frombuffer(image.constBits(), np.uint8).reshape(
                    image.height(), image.bytesPerLine())[:, :image.width() * 3].reshape(
                    image.height(), image.width(), 3)[..., ::-1]  # RGB → BGR
                self.assertEqual(shown.shape[:2], frame.shape[:2])
                self.assertEqual(visible_marks(shown), 0)
                self.assertTrue(np.array_equal(shown[:len(frame)//2], raw[:len(frame)//2, :, :3]))
                self.assertTrue(np.array_equal(frame, raw))
        # 按顺序销毁对话框和父窗口，避免后续离屏测试处理到已释放的控件。
        from PySide6.QtCore import QEvent
        preview.dialog.close()
        preview.window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
