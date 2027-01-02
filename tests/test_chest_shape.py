"""只构造几何图形。覆盖光柱、箱盖、底边、遮挡和竞争目标，不代表真实箱型。"""
from unittest import TestCase

import cv2
import numpy as np

from src.daily_flow.modules.exploration.chest_shape import candidate, lights, remains


def draw(frame, x=575, *, seam=True, flat=False):
    # 为了测试绝对坐标，光点和轮廓分别画。
    for y in range(450, 690):
        frame[y, x-30:x+30] = 180
    for i in range(10):
        cv2.circle(frame, (x + (-1)**i * 68, 475 + 19*i), 2, (255, 255, 255), -1)
    if flat:
        cv2.rectangle(frame, (x-110, 700), (x+110, 850), (225,)*3, -1)
    else:
        cv2.ellipse(frame, (x, 760), (110, 60), 0, 180, 360, (225,)*3, -1)
    cv2.rectangle(frame, (x-110, 760), (x+110, 850), (225,)*3, -1)
    if seam:
        cv2.line(frame, (x-102, 780), (x+102, 780), (40,)*3, 4)
    for xx in (x-55, x+55):
        cv2.line(frame, (xx, 720), (xx, 845), (115,)*3, 6)
    return frame


def background():
    return np.full((1080, 1920, 3), 35, np.uint8)


class ShapeTests(TestCase):
    def test_whole_lid_and_body(self):
        frame = draw(background())
        x, y, w, h = candidate(frame)
        self.assertLessEqual(max(abs(a-b) for a, b in zip((x, y, w, h), (465, 700, 220, 150))), 4)
        self.assertEqual(candidate(cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)), (x, y, w, h))

    def test_light_without_body_and_wrong_shapes(self):
        frame = draw(background())
        frame[700:] = 35
        self.assertTrue(lights(frame))
        for failure in (frame, draw(background(), flat=True), draw(background(), seam=False),
                        draw(draw(background()), 1500), draw(background())[:975], background(), None):
            self.assertIsNone(candidate(failure))

    def test_body_without_glow_is_not_empty(self):
        frame = draw(background())
        box = candidate(frame)
        frame[:695] = 35
        self.assertFalse(lights(frame))
        self.assertTrue(remains(frame, box))
        self.assertFalse(remains(background(), box))

    def test_distant_particles_without_strong_beam(self):
        frame = draw(draw(background()), 1500)
        frame[450:690, 1470:1530] = 50
        self.assertEqual(len(lights(frame)), 1)
        self.assertIsNone(candidate(frame))

    def test_bright_buttons_in_a_row(self):
        frame = draw(background())
        frame[450:690, 500:515] = 35
        frame[450:690, 635:650] = 35
        for x in range(612, 690, 10):
            cv2.circle(frame, (x, 565), 2, (255,)*3, -1)
        cv2.circle(frame, (466, 673), 2, (255,)*3, -1)
        self.assertFalse(lights(frame))

    def test_figure_across_the_lid(self):
        frame = draw(background())
        frame[:, 525:600] = 25
        self.assertIsNone(candidate(frame))
