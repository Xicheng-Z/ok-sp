"""独立版：只管理本次游戏的分辨率字段，注销后由现有恢复进程处理。"""
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile

from src import child_msix_lab as guard
from src.resolution import CHILD_DESKTOPS, CHILD_SIZES

KEYS = ('ResolutionSizeX', 'ResolutionSizeY', 'LastUserConfirmedResolutionSizeX',
        'LastUserConfirmedResolutionSizeY', 'DesiredScreenWidth', 'DesiredScreenHeight',
        'LastUserConfirmedDesiredScreenWidth', 'LastUserConfirmedDesiredScreenHeight')
SECTION = re.compile(rb'(?m)^\[/Script/Engine\.GameUserSettings\]\r?\n')
FIELD = re.compile(rb'(?m)^(' + b'|'.join(k.encode() for k in KEYS) + rb')=(\d+)(?=\r?$)')


def paths(game):
    from src.config import GAME_EXE
    exe = Path(game or '')
    if (not exe.is_absolute() or exe.name.casefold() != GAME_EXE.casefold()
            or not exe.is_file() or exe.parent.name.lower() != 'win64' or len(exe.parents) < 3):
        raise ValueError('游戏路径无法核实')
    ini = exe.parents[2] / 'Saved/Config/WindowsClient/GameUserSettings.ini'
    # Windows 临时目录可能采用 8.3 短名。先拒绝路径中所有重解析点，
    # 再按文件身份比对规范路径，不能仅凭路径字符串不同就判定为链接。
    if not ini.is_file():
        raise ValueError('游戏分辨率配置文件不存在')
    if '..' in ini.parts or any(getattr(part.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                               or part.is_symlink() for part in (ini, *ini.parents)):
        raise ValueError('配置路径含链接或重解析点')
    canonical = ini.resolve(strict=True)
    if not ini.samefile(canonical):
        raise ValueError('配置文件身份不一致')
    if canonical.stat().st_nlink != 1:
        raise ValueError('配置文件链接数异常')
    return exe, canonical


def _identity(path):
    info = path.stat()
    return [info.st_dev, info.st_ino]


def _backup_paths(record, *, retry_restore=False):
    # 旧版记录没有可执行文件路径，只允许用旧环境变量并匹配原配置文件。
    game = record['game'] if 'game' in record else os.getenv('OK_SP_CHILD_GAME_PATH')
    exe, ini = paths(game)
    if str(ini) != record['path'] or ('game' in record and _identity(exe) != record.get('identity')):
        raise ValueError('备份对应的游戏或配置路径已变化')
    if 'ini_identity' in record and _identity(ini) != record['ini_identity']:
        # 只在恢复重试时认可自己已提交的文件，启动和调窗仍要求原文件。
        if (not retry_restore or _identity(ini) != record.get('restore_identity')
                or hashlib.sha256(ini.read_bytes()).hexdigest() != record.get('restore_digest')):
            raise ValueError('备份对应的配置文件身份已变化')
    return exe, ini


def fields(data):
    section, = SECTION.finditer(data)
    end = data.find(b'\n[', section.end())
    matches = list(FIELD.finditer(data, section.end(), len(data) if end < 0 else end+1))
    result = {m[1].decode(): int(m[2]) for m in matches}
    if len(result) != len(matches) or set(result) not in (set(KEYS), set(KEYS[:4])):
        raise ValueError('分辨率字段重复或不完整')
    return result, matches


def save_before(root, game, settings, session):
    if not settings.get('backup_resolution'):
        return
    exe, ini = paths(game)
    pending = root/'game-size.json'
    child = (CHILD_DESKTOPS.get(settings.get('desktop_size') or '1080p') if settings.get('game_fullscreen')
             else CHILD_SIZES.get(settings.get('game_size')))
    context = dict(session=session, game=str(exe), identity=_identity(exe), path=str(ini),
                   ini_identity=_identity(ini), child=child and list(child))
    values, _ = fields(ini.read_bytes())
    if _identity(ini) != context['ini_identity']:
        raise ValueError('读取期间配置文件已被替换')
    record = dict(context, original=values, armed=False)
    if pending.exists():
        from ok.child_session import protocol
        saved = protocol.read_json(pending)
        if saved == record:
            return  # 首次启动从打开启动器到点击开始，未确认的备份必须完全一致。
        # 同一子会话重启游戏时，保留首次原值和确认状态，不能把子会话尺寸当成新基线。
        if (isinstance(saved, dict) and saved.get('armed') is True and not saved.get('changed')
                and all(key in saved and saved[key] == value for key, value in context.items())
                and isinstance(saved.get('original'), dict) and isinstance(saved.get('ready'), dict)
                and compatible(saved, saved['ready']) and compatible(saved, values)):
            return
        raise ValueError('已有游戏配置备份，保留首次记录')
    guard.save(pending, record)


def mark(root, probe):
    from ok.child_session import protocol
    pending = root/'game-size.json'
    if not pending.exists():
        raise ValueError('未找到启动前分辨率备份')
    record = protocol.read_json(pending)
    exe, ini = _backup_paths(record)
    if (probe.get('session') != record['session']
            or not probe.get('game_path') or not exe.samefile(probe['game_path'])):
        raise ValueError('游戏身份不一致')
    current, _ = fields(ini.read_bytes())
    record['armed'] = True
    record.setdefault('ready', current)
    if not compatible(record, current):
        record['changed'] = True
    guard.save(pending, record)
    return not record.get('changed')


def compatible(record, current):
    original = record['original']
    if current.keys() != original.keys():
        return False
    for i in range(0, len(current), 2):
        x, y = KEYS[i:i+2]
        allowed = ([original[x], original[y]], record['child'])
        if [current[x], current[y]] not in allowed:
            return False
    return True


def merged(record, data):
    current, matches = fields(data)
    if record.get('changed') or not compatible(record, current):
        return None
    for m in reversed(matches):
        value = record['original'][m[1].decode()]
        data = data[:m.start(2)] + str(value).encode() + data[m.end(2):]
    return data


def restore(root):
    from ok.child_session import protocol
    pending = root/'game-size.json'
    if not pending.exists():
        return
    record = protocol.read_json(pending)
    result = '未确认启动，跳过'
    if record['armed']:
        exe, ini = _backup_paths(record, retry_restore=True)
        if not guard.idle():
            raise ValueError('路径或会话已变化')
        data = ini.read_bytes()
        updated = merged(record, data)
        if updated is None:
            result = '用户配置变化，保留当前值'
        elif updated == data:
            result = '配置已一致'
        elif game_running(exe):
            result = '游戏已重新运行，保留当前值'
        else:
            with tempfile.NamedTemporaryFile(dir=ini.parent, delete=False) as out:
                tmp = Path(out.name)
                out.write(updated)
            try:
                # os.replace 会改变文件身份。在替换前落盘，任一步中断后都能识别提交进度。
                record.update(restore_identity=_identity(tmp), restore_digest=hashlib.sha256(updated).hexdigest())
                guard.save(pending, record)
                if not guard.idle() or game_running(exe) or ini.read_bytes() != data:
                    result = '检测到并发修改，保留当前值'
                else:
                    _backup_paths(record)  # 临时文件写入期间目标可能被同名替换。
                    os.replace(tmp, ini)
                    if ini.read_bytes() != updated:
                        raise ValueError('写入后核验失败')
                    result = '已核实启动前分辨率'
            finally:
                tmp.unlink(missing_ok=True)
    print('game settings', result, flush=True)
    guard.save(root/'game-size-result.json', dict(result=result, backup=record))
    pending.unlink()


def game_running(exe):
    import psutil
    return any((p.info['name'] or '').lower() == exe.name.lower() for p in psutil.process_iter(['name']))
