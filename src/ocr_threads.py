"""ok-script 3.0.26 不转发线程参数，onnxocr-ppocrv6 0.0.1 又在模型内部创建 Core。"""
import os
import sys
from functools import wraps


def install():
    from openvino import Core

    original = Core.compile_model
    if getattr(original, '_oksp_ocr_limit', False):
        return

    @wraps(original)
    def compile_model(core, *args, **kwargs):
        # 锁定版本的 PredictBase 用关键字编译。只改它的 CPU 分支，保留形状缓存上限。
        if (kwargs.get('device_name') == 'CPU'
                and sys._getframe(1).f_globals.get('__name__') == 'onnxocr.predict_base'):
            threads = max(1, min(4, (os.cpu_count() or 1) // 2))
            kwargs['config'] = dict(kwargs.get('config') or {}, INFERENCE_NUM_THREADS=threads)
        return original(core, *args, **kwargs)

    compile_model._oksp_ocr_limit = True
    Core.compile_model = compile_model


def install_executor():
    """后台预载和按需加载共用此入口。保持 OpenVINO 延迟导入。"""
    from ok.task.TaskExecutor import TaskExecutor

    create = TaskExecutor._create_ocr_lib
    if getattr(create, '_oksp_ocr_limit', False):
        return

    @wraps(create)
    def create_ocr_lib(executor, name):
        install()
        return create(executor, name)

    create_ocr_lib._oksp_ocr_limit = True
    TaskExecutor._create_ocr_lib = create_ocr_lib
