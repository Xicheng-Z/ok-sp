import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src import ocr_threads


class OcrThreadsTest(unittest.TestCase):
    def test_only_ocr_cpu_is_limited(self):
        class Core:
            def compile_model(self, model, device_name=None, config=None):
                return config

        with patch.dict(sys.modules, openvino=SimpleNamespace(Core=Core)):
            ocr_threads.install()
            installed = Core.compile_model
            ocr_threads.install()
            self.assertIs(installed, Core.compile_model)
            core = Core()
            config = {'CPU_RUNTIME_CACHE_CAPACITY': '16'}
            self.assertIs(core.compile_model(model=None, device_name='CPU', config=config), config)
            scope = {'__name__': 'onnxocr.predict_base', 'core': core, 'config': config}
            exec('def compile_for(device): return core.compile_model(model=None, device_name=device, config=config)', scope)
            compile_for = scope['compile_for']
            self.assertIs(compile_for('NPU'), config)
            for count, expected in [(None, 1), (1, 1), (6, 3), (9, 4), (32, 4)]:
                with patch.object(ocr_threads.os, 'cpu_count', return_value=count):
                    self.assertEqual(compile_for('CPU'), dict(
                        config, INFERENCE_NUM_THREADS=expected, INFERENCE_PRECISION_HINT='f32'))
            self.assertEqual(config, {'CPU_RUNTIME_CACHE_CAPACITY': '16'})
            # 线程和精度各自补缺，已指定的不改。
            config['INFERENCE_NUM_THREADS'] = 7
            self.assertEqual(compile_for('CPU'), dict(config, INFERENCE_PRECISION_HINT='f32'))
            config['INFERENCE_PRECISION_HINT'] = 'bf16'
            self.assertEqual(compile_for('CPU'), config)
            del config['INFERENCE_NUM_THREADS']
            with patch.object(ocr_threads.os, 'cpu_count', return_value=6):
                self.assertEqual(compile_for('CPU'), dict(config, INFERENCE_NUM_THREADS=3))

    def test_executor_installs_once_before_load(self):
        events = []

        class Executor:
            config = {'ocr': {'default': {'lib': 'onnxocr', 'params': {'use_openvino': True}}}}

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

    def test_other_backends_and_failed_hook_keep_original_creation(self):
        calls = []

        class Executor:
            config = {'ocr': {
                'other': {'lib': 'paddleocr', 'params': {'use_openvino': True}},
                'omitted': {'lib': 'onnxocr'},
                'runtime': {'lib': 'onnxocr', 'params': {'use_openvino': False}},
                'vino': {'lib': 'onnxocr', 'params': {'use_openvino': True}},
            }}

            def _create_ocr_lib(self, name):
                calls.append(name)
                return 'engine'

        module = SimpleNamespace(TaskExecutor=Executor)
        with patch.dict(sys.modules, {'ok.task.TaskExecutor': module}), \
                patch.object(ocr_threads, 'install', side_effect=RuntimeError('hook unavailable')) as hook:
            ocr_threads.install_executor()
            executor = Executor()
            for name in ('other', 'omitted', 'runtime'):
                self.assertEqual(executor._create_ocr_lib(name), 'engine')
            hook.assert_not_called()
            self.assertEqual(executor._create_ocr_lib('vino'), 'engine')
            hook.assert_called_once_with()
            self.assertEqual(calls, ['other', 'omitted', 'runtime', 'vino'])

    def test_changed_interfaces_are_left_alone(self):
        class Executor:
            def _create_ocr_lib(self, name, options):
                return options

        class Core:
            def compile_model(self, model, device):
                return model

        create, compile_model = Executor._create_ocr_lib, Core.compile_model
        with patch.dict(sys.modules, {'ok.task.TaskExecutor': SimpleNamespace(TaskExecutor=Executor),
                                      'openvino': SimpleNamespace(Core=Core)}):
            ocr_threads.install_executor()
            ocr_threads.install()
            self.assertIs(Executor._create_ocr_lib, create)
            self.assertIs(Core.compile_model, compile_model)

    def test_rejected_thread_option_retries_original_cpu_config(self):
        calls = []

        class Core:
            def compile_model(self, model, device_name=None, config=None):
                calls.append(config)
                if 'INFERENCE_NUM_THREADS' in config:
                    raise RuntimeError('unsupported property')
                return 'compiled'

        config = {'CPU_RUNTIME_CACHE_CAPACITY': '16'}
        with patch.dict(sys.modules, openvino=SimpleNamespace(Core=Core)):
            ocr_threads.install()
            scope = {'__name__': 'onnxocr.predict_base', 'core': Core(), 'config': config}
            exec("result = core.compile_model(model=None, device_name='CPU', config=config)", scope)
            self.assertEqual(scope['result'], 'compiled')
            self.assertEqual(len(calls), 2)
            self.assertIn('INFERENCE_NUM_THREADS', calls[0])
            self.assertIs(calls[1], config)
