import gc
import unittest
import weakref
from unittest.mock import patch

import cv2
import numpy as np

from src import template_scale as scale


class LocalScaleCacheTest(unittest.TestCase):
    def test_equal_pixel_sizes_and_source_lifetime(self):
        img = np.arange(400, dtype=np.uint8).reshape(20, 20)
        ref = weakref.ref(img)
        result = scale.scaled_template(img, .99)
        self.assertIs(result, scale.scaled_template(img, .98))
        self.assertIsNot(result, scale.scaled_template(img, 1.01))
        del img
        gc.collect()
        self.assertIsNone(ref())

    def test_byte_limit_and_eviction_preserve_pixels(self):
        with (patch.object(scale, '_CACHE_LIMIT', 4096),
              patch.object(scale, '_cache_bytes', 0),
              patch.object(scale, '_cache', scale.OrderedDict())):
            images = [np.full((32, 32, 3), i, np.uint8) for i in range(4)]
            for img in images + images[:1]:
                expected = cv2.resize(img, (31, 31), interpolation=cv2.INTER_AREA)
                np.testing.assert_array_equal(scale.scaled_template(img, .97), expected)
                self.assertLessEqual(scale._cache_bytes, 4096)
                self.assertEqual(len(scale._cache), 1)
