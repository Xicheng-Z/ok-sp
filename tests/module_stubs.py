"""测试用的临时模块。保留作用域内首次正常导入的共享依赖。"""
from contextlib import contextmanager, ExitStack
from importlib import import_module
import sys


@contextmanager
def stub_modules(stubs, *, fresh=()):
    """仅替换指定缓存项。fresh 中的子模块须在替身下重新导入，退出时也还原父包属性。"""
    with ExitStack() as cleanup:
        def save(mapping, key):
            if key in mapping:
                cleanup.callback(mapping.__setitem__, key, mapping.pop(key))
            else:
                cleanup.callback(mapping.pop, key, None)

        for name in fresh:
            parent, _, attr = name.rpartition('.')
            save(vars(import_module(parent)), attr)
        for name in (*stubs, *fresh):
            save(sys.modules, name)
        sys.modules.update(stubs)
        yield
