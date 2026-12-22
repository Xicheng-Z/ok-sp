"""Offline recognition and reverse mapping through the fake child-session RPC."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src import child_session_runtime as rt
from tests import test_child_session_runtime as fixtures
from tests.optional_deps import missing

OK_RUNTIME = missing('ok')


class ChildFrameTests(unittest.TestCase):
    @unittest.skipIf(OK_RUNTIME, OK_RUNTIME)
    def test_native_title_to_client_click(self):
        for w, h, expected in ((1280, 720, (640, 440)), (2560, 1440, (1280, 880))):
            with self.subTest(size=(w, h)):
                adapter, client, _ = fixtures.make_adapter()
                client.state.update(width=w, height=h)
                native = np.zeros((h, w, 3), np.uint8)
                x, y = expected
                native[y-5:y+5, x-5:x+5] = 255
                task = fixtures.ChildSessionRuntimeTests._foreground_task()[0]()
                task.next_frame = Mock(return_value=native)
                with patch.object(rt, "_title_entry_snapshot", return_value=True) as snapshot, patch.object(
                        rt, "_wait_after_title_click", return_value="home"):
                    self.assertTrue(rt.ensure_title_entered(adapter, task))
                frame = snapshot.call_args.args[0]
                self.assertEqual(frame.shape, (1080, 1920, 3))
                self.assertTrue(frame[660, 960].all())
                self.assertEqual(native.shape, (h, w, 3))
                for action in ("move", "click"):
                    points = [(kw["x"], kw["y"]) for cmd, kw in client.calls if cmd == action]
                    self.assertEqual(points, [expected])

    def test_startup_ocr_reads_normalized_frame(self):
        adapter, client, _ = fixtures.make_adapter()
        client.state.update(width=1280, height=720)
        native = np.zeros((720, 1280, 3), np.uint8)
        ocr = Mock(side_effect=RuntimeError("stop after first OCR"))
        rt._run_auto_enter_world(adapter, lambda: native, ocr, None, timeout=1)
        self.assertEqual(ocr.call_args.args[0].shape, (1080, 1920, 3))
        self.assertNotIn("click", client.names())
