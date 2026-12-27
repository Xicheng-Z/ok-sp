"""打轴页和任务共用的本地选择。副本编号只留在本地，导出和复制时不会带走。"""
import os
import re
from tempfile import TemporaryDirectory


def selected(store):
    # Store.using 在没有选择时默认取第一条。空记录表示首次安装后还没选用。
    try:
        if (store.folder / store.USING).stat().st_size == 0:
            return ''
    except FileNotFoundError:
        pass
    return store.using()


def identity(path):
    with path.open('rb') as source:
        line = source.readline(100)
    match = re.fullmatch(rb'# ok-sp ([0-9a-f]{32})\r?\n', line)
    return match[1].decode() if match else ''


def mark(path, local_id):
    path.write_bytes(f'# ok-sp {local_id}\n'.encode() + path.read_bytes())


def publish(source, target):
    # Windows 的 rename 不覆盖已有文件，其他系统用硬链接保证同名时失败。
    if os.name == 'nt':
        source.rename(target)
    else:
        os.link(source, target)


def edit(store, axis, old):
    """改名和修改步骤时保留原编号，新建、复制和剪贴板导入仍走 Store.save。"""
    local_id = identity(store.folder / (old + '.axis'))
    if not local_id:
        return store.save(axis)
    with TemporaryDirectory(dir=store.folder, ignore_cleanup_errors=True) as folder:
        stage = type(store)(folder)
        name = stage.save(axis)
        source = stage.folder / (name + '.axis')
        mark(source, local_id)
        target = store.folder / source.name
        if old == name:
            source.replace(target)
        else:
            publish(source, target)
    return name
