"""Prepare a single account for the mini program's paste and file imports."""
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from src.atomic_io import atomic_write_text
from src.gacha import GachaError
from src.gacha.records import Store, fragments
from src.gacha.stats import FIRST, POOLS

POOL_NAMES = {pool.id: pool.name for pool in POOLS}
MAX_PULLS = 20_000
SIZE_LIMIT = 2_500_000


@dataclass(frozen=True)
class MobileExport:
    """An empty error enables that action. The file uses the same text encoded as UTF-8."""
    count: int = 0
    saved: float = 0
    text: str = field(default='', repr=False)
    partial_note: str = ''
    copy_error: str = ''
    file_error: str = ''

    def copy_to(self, clipboard) -> bool:
        """Qt does not return a write status. Verify the plain text without logging clipboard contents."""
        if self.copy_error or not self.text:
            return False
        try:
            clipboard.setText(self.text)
            return clipboard.text() == self.text
        except (OSError, RuntimeError):
            return False

    def save_to(self, filename: str, store: Store) -> bool:
        """Write the exact clipboard payload, never over an account's live store."""
        if self.file_error or not self.text or not filename:
            return False
        try:
            path = Path(filename)
            if path.suffix.lower() != '.json' or path.resolve().is_relative_to(store.folder.resolve()):
                return False
            atomic_write_text(path, self.text)
            return True
        except (OSError, RuntimeError, ValueError):
            return False


def _js_length(text: str) -> int:
    # JavaScript counts UTF-16 code units, including two for each supplementary character.
    return len(text.encode('utf-16-le')) // 2


def _pull(row: dict) -> dict:
    pool, name, when, star, up = (row[key] for key in ('pool', 'name', 'time', 'star', 'up'))
    if not isinstance(pool, str) or pool not in POOL_NAMES:
        raise ValueError
    if type(star) is not int or star not in (3, 4, 5) or not isinstance(up, bool):
        raise ValueError
    if not isinstance(name, str) or not name or name != name.strip().strip('\ufeff'):
        raise ValueError
    if re.search(r'[\x00-\x1f]', name) or _js_length(name) > 45:
        raise ValueError
    if not isinstance(when, str) or len(when) != 19 or datetime.fromisoformat(when).isoformat(' ') != when:
        raise ValueError
    return dict(pool=pool, name=name, time=when, star=star, up=up)


def _partial_note(partial: dict) -> str:
    if not partial:
        return ''
    pools = '、'.join(POOL_NAMES.get(key, '未知卡池') for key in partial)
    count = sum(len(piece['pulls']) for part in partial.values() for piece in fragments(part))
    detail = f'暂存的 {count} 条记录未计入' if count else '仅计入已确认的记录'
    return f'{pools}尚未读全，{detail}。'


def prepare(store: Store, uid: str) -> MobileExport:
    """Read one numeric UID without writing. Return the saved time in seconds and only confirmed pulls."""
    empty = '先点一键导入获取抽卡记录'
    if uid == '':
        return MobileExport(copy_error=empty, file_error=empty)
    if not isinstance(uid, str) or not re.fullmatch(r'[0-9]{1,24}', uid):
        message = '账号无效，请重新选择账号。'
        return MobileExport(copy_error=message, file_error=message)
    try:
        rows, saved, partial = store.snapshot(uid)
    except (GachaError, OSError, OverflowError, RecursionError):
        message = '无法读取本机记录，请检查存档后重试。'
        return MobileExport(copy_error=message, file_error=message)
    note = _partial_note(partial)

    def blocked(message: str) -> MobileExport:
        return MobileExport(saved=saved, partial_note=note, copy_error=message, file_error=message)

    if not rows:
        return blocked(empty)
    if len(rows) > MAX_PULLS:
        return blocked(f'记录超过小程序单次导入上限 {MAX_PULLS} 抽，无法导出。')
    try:
        pulls = [_pull(row) for row in rows]
    except ValueError:
        return blocked('抽卡记录格式有误，请核对本机记录后重试。')
    if sum(pull['pool'] == FIRST.id for pull in pulls) > FIRST.hard:
        return blocked(f'首演角色记录超过 {FIRST.hard} 抽，请核对本机记录。')
    text = json.dumps({'uid': uid, 'pulls': pulls}, ensure_ascii=False, separators=(',', ':'))
    if _js_length(text) >= SIZE_LIMIT:
        return blocked('记录内容过长，超过小程序的导入上限。')
    file_error = '文件超过 2.5 MB，请改用复制。' if len(text.encode('utf-8')) > SIZE_LIMIT else ''
    return MobileExport(len(pulls), saved, text, note, file_error=file_error)
