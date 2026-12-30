import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src import ocr_threads


class OcrThreadsTest(unittest.TestCase):
    def test_only_ocr_cpu_is_limited(self):
        class Core:
            def compile_model(self, **kwargs):
                return kwargs['config']

        with patch.dict(sys.modules, openvino=SimpleNamespace(Core=Core)):
            ocr_threads.install()
            installed = Core.compile_model
            ocr_threads.install()
            self.assertIs(installed, Core.compile_model)
            core = Core()
            config = {'CPU_RUNTIME_CACHE_CAPACITY': '16', 'INFERENCE_PRECISION_HINT': 'f32'}
            self.assertIs(core.compile_model(device_name='CPU', config=config), config)
            scope = {'__name__': 'onnxocr.predict_base', 'core': core, 'config': config}
            exec('def compile_for(device): return core.compile_model(device_name=device, config=config)', scope)
            compile_for = scope['compile_for']
            self.assertIs(compile_for('NPU'), config)
            for count, expected in [(None, 1), (1, 1), (6, 3), (9, 4), (32, 4)]:
                with patch.object(ocr_threads.os, 'cpu_count', return_value=count):
                    self.assertEqual(compile_for('CPU'), dict(config, INFERENCE_NUM_THREADS=expected))
            self.assertNotIn('INFERENCE_NUM_THREADS', config)

    def test_executor_installs_once_before_load(self):
        events = []

        class Executor:
            def _create_ocr_lib(self, name):
                events.append(name)
                return 'engine'

        module = SimpleNamespace(TaskExecutor=Executor)
        with patch.dict(sys.modules, {'ok.task.TaskExecutor': module}), \
                patch.object(ocr_threads, 'install', side_effect=lambda: events.append('install')):
            ocr_threads.install_executor()
            ocr_threads.install_executor()
            self.assertEqual(events, [])
            self.assertEqual(Executor()._create_ocr_lib('default'), 'engine')
            self.assertEqual(events, ['install', 'default'])
