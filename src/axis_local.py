"""打轴页和任务共用的本地选择。副本编号只留在本地，导出和复制时不会带走。"""
from contextlib import ExitStack
from dataclasses import replace
import os
import re
from tempfile import TemporaryDirectory


def selected(store):
    """工坊副本只能明确选用；旧的本地轴仍可按名字顺序默认选中。"""
    try:
        choice = (store.folder / store.USING).read_text('utf-8').strip()
    except FileNotFoundError:
        choice = None
    if choice == '':  # 首次安装留下的空记录表示还没选用
        return ''
    names = store.names()
    if choice in names:
        return choice
    # 选用的文件可能已经删除。不能把排序靠前但没选过的工坊副本交给任务。
    for name in names:
        try:
            if not identity(store.folder / (name + '.axis')):
                return name
        except OSError:
            continue  # 文件消失或不可读时，不猜测它是不是工坊副本
    return ''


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


def choose(store, name, stage, undo):
    """换掉正在用的轴。先在 stage 写好再替换，后面哪步失败由 undo 换回来。"""
    choice, backup = store.folder / store.USING, stage.folder / 'old'
    exists = choice.exists()
    if exists:
        backup.write_bytes(choice.read_bytes())
    stage.use(name)
    (stage.folder / stage.USING).replace(choice)
    if exists:
        undo.callback(backup.replace, choice)
    else:
        undo.callback(choice.unlink)


def rename(store, axis, name):
    """改名，编号和选择跟着走。旧文件删掉以前哪步失败，都撤回新的那份和改过的选择，只留原来那一份。"""
    old, using = axis.name, selected(store)
    with TemporaryDirectory(dir=store.folder, ignore_cleanup_errors=True) as folder, ExitStack() as undo:
        saved = edit(store, replace(axis, name=store.free(name)), old)
        undo.callback((store.folder / (saved + '.axis')).unlink)
        if old == using:
            choose(store, saved, type(store)(folder), undo)
        store.delete(old)
        undo.pop_all()
    return saved


def edit(store, axis, old):
    """改名和修改步骤时保留原编号，新建、复制和剪贴板导入仍走 Store.save。"""
    local_id = identity(store.folder / (old + '.axis'))
    with TemporaryDirectory(dir=store.folder, ignore_cleanup_errors=True) as folder:
        stage = type(store)(folder)
        name = stage.save(axis)
        source = stage.folder / (name + '.axis')
        if local_id:
            mark(source, local_id)
        target = store.folder / source.name
        if old == name:
            source.replace(target)
        else:
            publish(source, target)
    return name
