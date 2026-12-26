"""抽卡记录存在本机 configs/gacha，每个 UID 一个 json；升级 ok-sp 不动这个目录。

一条记录是 {pool, name, time, star, up}，从旧到新，和小程序的备份文件同一格式。
游戏里的记录没有编号，只能按「同一秒、同一卡池」成组合并：没见过的组加进来，已有的不删也不改。
没读全的卡池另放在 partial 里，不混进读全的记录；下次从头读，读全了才并进来，partial 里的那份就清掉。
"""
import json
import os
import re
import time
from functools import wraps
from pathlib import Path

from src.gacha import GachaError

FOLDER = Path(__file__).resolve().parents[2]/'configs'/'gacha'
FIELDS, GAP = {'pool', 'name', 'time', 'star', 'up'}, {'page', 'why', 'least', 'most', 'cut'}


def unnamed(kind):
    """文件名就是 UID，系统的报错里带着整条路径。换成自己的话再抛，日志和提示里就不会有 UID。"""
    def wrap(work):
        @wraps(work)
        def run(*args):
            try:
                return work(*args)
            except OSError:
                pass
            raise GachaError(kind)  # 写在 except 外面，原来的报错不会跟着
        return run
    return wrap


class Store:
    def __init__(self, folder=FOLDER):
        self.folder = Path(folder)

    @unnamed('damaged')
    def accounts(self):
        """存过的 UID，最近导入的在前。"""
        files = [path for path in self.folder.glob('*.json') if re.fullmatch(r'\d{1,24}', path.stem)]
        return [path.stem for path in sorted(files, key=lambda path: path.stat().st_mtime_ns, reverse=True)]

    @unnamed('damaged')
    def load(self, uid):
        """返回 (记录, 上次导入的时间戳)；还没有存过时是 ([], 0)。读不出来就报 damaged，不当成没有。"""
        return self._read(uid)[:2]

    @unnamed('damaged')
    def partial(self, uid):
        """没读全的卡池：{卡池 id: {pulls 读到的，从旧到新, gap 差在哪，见 sheets.Reading}}。"""
        return self._read(uid)[2]

    def _read(self, uid):
        path = self._path(uid)
        if not path.exists():
            return [], 0, {}
        try:
            data = json.loads(path.read_text('utf-8'))
            pulls, saved, partial = data['pulls'], data['savedAt']/1000, data.get('partial', {})
            every = pulls+[pull for part in partial.values() for pull in part['pulls']]
            sound = (data['uid'] == uid and all(FIELDS <= pull.keys() for pull in every)
                     and all(GAP <= part['gap'].keys() for part in partial.values()))
        except (ValueError, LookupError, TypeError, AttributeError):
            sound = False
        if not sound:
            raise GachaError('damaged')
        return pulls, saved, partial

    @unnamed('disk')
    def add(self, uid, fresh, pool=''):
        """并入新取到的记录，返回多了几条。pool 是这次读全的卡池，上次没读全时留的那份就不要了。"""
        before, partial = self.load(uid)[0], self.partial(uid)
        pulls = merge(before, fresh)
        partial.pop(pool, None)
        self._write(uid, pulls, partial)
        return len(pulls)-len(before)

    @unnamed('disk')
    def keep(self, uid, pool, pulls, gap):
        """没读全的卡池先单独留着，返回留了没有；上次留的更多，就还用上次的。"""
        partial = self.partial(uid)
        if pool in partial and len(partial[pool]['pulls']) > len(pulls):
            return False
        partial[pool] = {'pulls': pulls, 'gap': gap}
        self._write(uid, self.load(uid)[0], partial)
        return True

    def _write(self, uid, pulls, partial):
        """先写临时文件再换名，写到一半断电也不会损坏原来的。"""
        path = self._path(uid)
        temporary = path.with_suffix('.saving')
        data = {'uid': uid, 'savedAt': int(time.time()*1000), 'pulls': pulls}
        text = json.dumps(data | {'partial': partial} if partial else data, ensure_ascii=False, separators=(',', ':'))
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(temporary, 'w', encoding='utf-8') as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)

    @unnamed('kept')
    def delete(self, uid):
        self._path(uid).unlink(missing_ok=True)

    def _path(self, uid):
        return self.folder/f'{uid}.json'


def merge(before, fresh):
    """同一秒的一组只在新的更长时替换：游戏里只能查到最近半年，最早那次十连可能只剩一半。"""
    groups = _groups(before)
    for key, group in _groups(fresh).items():
        if len(group) > len(groups.get(key, ())):
            groups[key] = group
    return [pull for key in sorted(groups) for pull in groups[key]]


def _groups(pulls):
    groups = {}
    for pull in pulls:
        groups.setdefault((pull['time'], pull['pool']), []).append(pull)
    return groups
