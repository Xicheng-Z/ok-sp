"""按缺失依赖跳过用例，而不是按平台跳过。

find_spec 只看包是否存在；ok.child_session 的部分模块在非 Windows 上导入时才因 winreg 失败，
所以这里实际导入一次。全部可用时返回 None，否则返回第一个缺失项的说明。
"""
import importlib


def missing(*modules):
    for name in modules:
        try:
            importlib.import_module(name)
        except (ImportError, OSError) as exc:
            return f'需要 {name}（{type(exc).__name__}: {exc}）'
    return None
