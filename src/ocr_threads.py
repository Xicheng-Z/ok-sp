"""ok-script 3.0.26 不转发线程和精度参数，onnxocr-ppocrv6 0.0.1 又在模型内部创建 Core。"""
import logging
import os
import sys
from functools import wraps
from inspect import signature

logger = logging.getLogger(__name__)


def install():
    """离线读图也直接调用这里，优化不可用时保留原编译路径。"""
    try:
        from openvino import Core

        original = Core.compile_model
        if getattr(original, '_oksp_ocr_limit', False):
            return
        # onnxocr-ppocrv6 0.0.1 的 predict_base.py:123–130 用这三个关键字编译。
        signature(original).bind(None, model=None, device_name='CPU', config={})

        @wraps(original)
        def compile_model(self, *args, **kwargs):
            try:
                config = kwargs.get('config')
                if (not args and kwargs.keys() == {'model', 'device_name', 'config'}
                        and kwargs['device_name'] == 'CPU' and isinstance(config, dict)
                        and 'INFERENCE_NUM_THREADS' not in config
                        and sys._getframe(1).f_globals.get('__name__') == 'onnxocr.predict_base'):
                    threads = max(1, min(4, (os.cpu_count() or 1) // 2))
                    # 不指定精度时，支持 bf16 的处理器会改用 bf16。至强 8573C 上会偶发非法指令，整个程序退出。
                    limited = {'INFERENCE_PRECISION_HINT': 'f32', **config, 'INFERENCE_NUM_THREADS': threads}
                    return original(self, **dict(kwargs, config=limited))
            except Exception:
                logger.debug('OCR 线程限制不可用，按原配置编译', exc_info=True)
            return original(self, *args, **kwargs)

        compile_model._oksp_ocr_limit = True
        Core.compile_model = compile_model
    except Exception:
        logger.debug('跳过 OpenVINO 线程限制', exc_info=True)


def install_executor():
    """后台预载和按需加载共用此入口。保持 OpenVINO 延迟导入。"""
    try:
        from ok.task.TaskExecutor import TaskExecutor

        create = TaskExecutor._create_ocr_lib
        if getattr(create, '_oksp_ocr_limit', False):
            return

        def create_ocr_lib(self, name):
            try:
                backend = self.config['ocr'][name]
                if backend.get('lib') == 'onnxocr' and (backend.get('params') or {}).get('use_openvino'):
                    install()
            except Exception:
                logger.debug('跳过 OCR 线程限制，按原配置初始化', exc_info=True)
            return create(self, name)

        if signature(create) != signature(create_ocr_lib):
            return
        create_ocr_lib._oksp_ocr_limit = True
        TaskExecutor._create_ocr_lib = wraps(create)(create_ocr_lib)
    except Exception:
        logger.debug('跳过 OCR 初始化入口适配', exc_info=True)
