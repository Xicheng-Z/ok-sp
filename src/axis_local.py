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
    return _first_local(store, names)


def _first_local(store, names):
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


def _restore(path, same, backup=None):
    """回滚前核对文件，保留别人后来存下的同名轴或选用记录。"""
    if path.exists() and same():
        if backup:
            backup.replace(path)
        else:
            path.unlink()


def create(store, axis, *, select):
    """只新建。录制先固定原来的选择，手动新建则在存好后选用。"""
    store.folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=store.folder, ignore_cleanup_errors=True) as folder, ExitStack() as undo:
        stage = type(store)(folder)
        if not select:
            choose(store, selected(store), stage, undo)
        for attempt in range(3):
            name = stage.save(replace(axis, name=store.free(axis.name or '新的轴')))
            source = stage.folder / (name + '.axis')
            target = store.folder / source.name
            written = source.stat()
            try:
                publish(source, target)
                break
            except FileExistsError:
                # 已经有别的轴存进来了。即使重试失败，也要保留原选择，不能改按名字排序。
                undo.pop_all()
                if attempt == 2:
                    raise
        if select:
            undo.callback(_restore, target, lambda: os.path.samestat(written, target.stat()))
            choose(store, name, stage, undo)
        undo.pop_all()
    return name


def choose(store, name, stage, undo):
    """换掉正在用的轴。先在 stage 写好再替换，后面哪步失败由 undo 换回来。"""
    choice, backup = store.folder / store.USING, stage.folder / 'old'
    exists = choice.exists()
    if exists:
        backup.write_bytes(choice.read_bytes())
    stage.use(name)
    source = stage.folder / stage.USING
    written = source.read_bytes()
    source.replace(choice)

    def same():
        if choice.read_bytes() != written:
            return False
        # 另一页刚录完也会写空记录。删掉它会自动选中那条新轴。
        return exists or bool(written) or not _first_local(store, store.names())

    undo.callback(_restore, choice, same, backup if exists else None)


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
    """改名和修改步骤时保留原编号。"""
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
