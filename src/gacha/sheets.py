"""把「破幕记录」一页一页拼成一个卡池的记录。只管对不对，不看画面。

游戏里从新到旧排，一次十连的十条时间相同。对得上才收；整页都存过就不用再翻，更早的上次已经存好。
"""
from dataclasses import dataclass
from itertools import groupby

from src.gacha.names import STARS

TEN = 10


class Unclear(Exception):
    """这一页对不上，不能收。"""


@dataclass(frozen=True)
class Row:
    name: str
    time: str  # 2026-12-20 10:00:09
    star: int
    up: bool


class Reading:
    """一个卡池读到哪了。saved 是本机存着的这个卡池的记录，从旧到新。"""

    def __init__(self, pool, saved=()):
        self.pool, self.rows = pool, []
        self.saved = {time: [pull['name'] for pull in group]
                      for time, group in groupby(reversed(saved), lambda pull: pull['time'])}

    def add(self, rows, last):
        """收下一页，last 是不是最后一页。返回读完了没有；对不上抛 Unclear，之前收的不受影响。"""
        found = self.rows+list(rows)
        self._check(found, last)
        self.rows = found
        return last or all(row.time in self.saved for row in rows)

    def _check(self, rows, last):
        if any(new.time < old.time for new, old in zip(rows, rows[1:])):
            raise Unclear('时间没有从新到旧')
        groups = [(time, [row.name for row in group]) for time, group in groupby(rows, lambda row: row.time)]
        for number, (time, names) in enumerate(groups, 1):
            saved = self.saved.get(time)
            if number < len(groups):
                if len(names) not in (1, TEN):
                    raise Unclear('同一秒的不是一条也不是十条')
            elif len(names) > TEN:
                raise Unclear('同一秒的超过十条')
            elif saved:  # 最后一组可能还没翻完；到头时也可能缺几条，游戏只留最近半年
                saved = saved[:len(names)]
            if saved and not (len(names) == len(saved) and all(map(_same, names, saved))):
                raise Unclear('和存过的对不上')
        read = {time for time, _ in groups}
        if rows and any(time > rows[-1].time and time not in read for time in self.saved):
            raise Unclear('少了存过的')

    def pulls(self):
        """还没存过的，从旧到新，和 records 同一格式。"""
        return [{'pool': self.pool, 'name': row.name, 'time': row.time, 'star': row.star, 'up': row.up}
                for row in reversed(self.rows) if row.time not in self.saved]


def _same(name, saved):
    """名单里没有的名字，两次认出来的字可能差一点，不拿来核对。"""
    return name == saved or name not in STARS or saved not in STARS
