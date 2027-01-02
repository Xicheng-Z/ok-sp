"""重案回顾（周本）的只读观察、每周到账进度与用尽记录。

本模块只做页面识别与本地记录，不发送输入。战斗接入见 weekly_review_runner。
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re

from src.atomic_io import atomic_write_json
from src.daily_flow.modules.training_vision import _read

GROUP = '重案回顾'
# v0.34 的历练目录只保留「永恒与瞬息」，但实测周本页仍有两张副本卡；周本独立维护。
DUNGEONS = ('永恒与瞬息', '告别与焚毁')
WEEKLY_MAX_COUNT = 3
# 仅登记已核实的周本刷新规则（服务器时区、周一刷新小时）。
# 国服日常时刻不能证明周本刷新时间，国际服客户端也不能确定区服。
SERVER_RESETS: dict[str, tuple[timezone, int]] = {}
FULL_NOTE = f'本周已领满 {WEEKLY_MAX_COUNT}/{WEEKLY_MAX_COUNT}'
PLAN_DONE = '本周计划已完成。'
COUNT_PATTERN = re.compile(r'本周可收取奖励次数[:：]?(\d+)[/／](\d+)')
LEDGER_UI_KEY = '重案回顾耗尽记录'
LEGACY_LEDGER_UI_KEY = '周本耗尽记录'


@dataclass(frozen=True)
class WeeklyView:
    title: str
    remaining: int
    limit: int


def read_weekly_view(task, frame):
    """读取周本详情页左上角的本周可收取次数；标题、标签或数值不完整时返回 None。

    标题和次数谁先出现在 OCR 结果里取决于识别框顺序，两种顺序都要接受；
    只有整段文字里恰好出现一个已知副本名，且次数标签完整、数值合理时才确认。
    """
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None
    text = ''.join(word.text.strip().replace(' ', '')
                   for word in _read(task, frame, (16, 30, 700, 165)))
    match = COUNT_PATTERN.search(text)
    if not match:
        return None
    remaining, limit = int(match.group(1)), int(match.group(2))
    if limit <= 0 or remaining < 0 or remaining > limit:
        return None
    # 把次数片段排除后再找标题：标题在次数前或后都能确认，缺标题则不算读到。
    without_count = text[:match.start()] + text[match.end():]
    titles = [name for name in DUNGEONS if name in without_count]
    if len(titles) != 1:
        return None
    return WeeklyView(titles[0], remaining, limit)


def _iso_week(value):
    year, week, _ = value.isocalendar()
    return f'{year}-W{week:02d}'


def local_now() -> datetime:
    return datetime.now().astimezone()


def week_key(now: datetime | None = None, *, server: str = '') -> str | None:
    """只按已核实的服务器时钟换周。未知时回游戏核对。"""
    rule = SERVER_RESETS.get(server)
    stamp = now or local_now()
    if rule is None or stamp.utcoffset() is None:
        return None
    zone, hour = rule
    return _iso_week(stamp.astimezone(zone) - timedelta(hours=hour))


def _cache_week(entry):
    # 无账号的旧缓存只供查看和清理，不参与计划。
    return entry.get('week')


def _valid_claims(claims):
    if not isinstance(claims, dict):
        return False
    for week, counts in claims.items():
        if not re.fullmatch(r'[0-9]{4}-W[0-9]{2}', week) or not isinstance(counts, dict):
            return False
        try:
            date.fromisocalendar(int(week[:4]), int(week[-2:]), 1)
        except ValueError:
            return False
        if any(name not in DUNGEONS or type(n) is not int or n <= 0 for name, n in counts.items()):
            return False
        if not 1 <= sum(counts.values()) <= WEEKLY_MAX_COUNT:
            return False
    return True


def _valid_accounts(accounts):
    if not isinstance(accounts, dict):
        return False
    for owner, entry in accounts.items():
        if not re.fullmatch(r'(cn|global):[a-f0-9]{24}', owner) or not isinstance(entry, dict):
            return False
        remaining = entry.get('remaining')
        counts = entry.get('counts')
        if type(remaining) is not int or not 0 <= remaining <= WEEKLY_MAX_COUNT or not isinstance(counts, dict):
            return False
        if any(k not in DUNGEONS or type(n) is not int or n <= 0 for k, n in counts.items()):
            return False
        if sum(counts.values()) + remaining > WEEKLY_MAX_COUNT:
            return False
        try:
            if datetime.fromisoformat(entry['recorded_at']).utcoffset() is None:
                return False
        except (KeyError, TypeError, ValueError):
            return False
    return True


def progress_summary(task) -> str:
    """卡片不读取游戏，只显示任务上次核对的次数。"""
    ledger = WeeklyLedger()
    try:
        entry = ledger.entry(getattr(task, '_weekly_owner', ''), for_display=True)
    except ValueError:
        return '账本异常，请检查重案回顾记录'
    if not entry:
        return ''
    return f"上次核对已领 {WEEKLY_MAX_COUNT - entry['remaining']}/{WEEKLY_MAX_COUNT}"


class WeeklyLedger:
    """按客户端和本机加盐的账号标记保存最近一次实测。旧账本不参与计划。"""

    def __init__(self, path='configs/weekly-review.json', *, owner: str = ''):
        self.path = Path(path)
        self.owner = owner

    @property
    def server(self) -> str:
        return self.owner.partition(':')[0]

    def _read(self):
        """返回 (data, problem)：文件缺失/正常时 problem 为 None，损坏或形状异常时给出说明。"""
        try:
            raw = self.path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return {}, None
        except UnicodeDecodeError:
            return {}, '账本不是有效 UTF-8'
        except OSError as error:
            return {}, f'账本无法读取（{type(error).__name__}）'
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return {}, '账本不是有效 JSON'
        if not isinstance(data, dict):
            return {}, '账本顶层不是对象'
        exhausted = data.get('exhausted', {})
        if not isinstance(exhausted, dict):
            return {}, '账本的 exhausted 不是对象'
        if any(not isinstance(entry, dict) for entry in exhausted.values()):
            return {}, '账本中存在未知形状的记录'
        if not _valid_claims(data.get('claims', {})):
            return {}, '账本中的每周领奖次数无效'
        if not _valid_accounts(data.get('accounts', {})):
            return {}, '账本中的账号进度无效'
        return data, None

    def problem(self):
        """返回账本问题说明；账本可读（含文件不存在）时返回 None。"""
        return self._read()[1]

    def _load(self):
        data, problem = self._read()
        if problem is not None:
            raise ValueError(problem)
        return data

    def _save(self, data):
        atomic_write_json(self.path, data, ensure_ascii=False, indent=2, trailing_newline=True, fsync=True)

    def entry(self, owner: str, *, now=None, for_display: bool = False) -> dict:
        """计划只读已确认同周的账号记录。刷新规则未知时只可展示上次实测总数。"""
        entry = self._load().get('accounts', {}).get(owner, {})
        if not entry:
            return {}
        server = owner.partition(':')[0]
        recorded = datetime.fromisoformat(entry['recorded_at'])
        now = now or local_now()
        # 即便游戏剩余次数恰好相同，也不能拿相隔一周以上的旧分关记录抵扣。
        if now.utcoffset() is None or not timedelta(0) <= now - recorded < timedelta(days=7):
            return {}
        current = week_key(now, server=server)
        if current is None:
            return {**entry, 'counts': {}} if for_display else {}
        if week_key(recorded, server=server) != current:
            return {}
        return entry

    def claims(self, *, now=None) -> dict[str, int]:
        """上次核实的分关次数，不含无法确定副本的手动领取。"""
        return self.entry(self.owner, now=now).get('counts', {})

    def _store(self, remaining, counts, stamp):
        if not self.owner:
            return
        data = self._load()
        entry = {'recorded_at': stamp.isoformat(), 'remaining': remaining, 'counts': counts}
        accounts = data.setdefault('accounts', {})
        accounts[self.owner] = entry
        if not _valid_accounts(accounts):
            raise ValueError('周本次数或账号信息无效')
        self._save(data)

    def observe(self, view: WeeklyView, *, now: datetime,
                run_progress: tuple[str, dict[str, int]] | None = None) -> dict[str, int] | None:
        """核对游戏余量。连续执行只接同账号的本轮回执，账号无法确认时返回 None。"""
        if view.limit != WEEKLY_MAX_COUNT or not 0 <= view.remaining <= view.limit:
            raise ValueError('游戏周本次数与已知上限不符')
        if run_progress is not None and view.remaining:
            owner, counts = run_progress
            return counts if owner and owner == self.owner else None
        entry = self.entry(self.owner, now=now)
        if entry and view.remaining == entry['remaining']:
            return entry['counts']
        counts = entry['counts'] if entry and view.remaining < entry['remaining'] else {}
        if entry or view.remaining < view.limit:
            self._store(view.remaining, counts, now)
        return counts

    def record_claim(self, dungeon: str, *, remaining: int, counts: dict[str, int],
                     observed_at: datetime, now=None) -> dict[str, int]:
        """只在游戏次数减一、成功页和精力扣费均核验后写入，返回本轮可接续的分关次数。"""
        now = now or local_now()
        if week_key(observed_at, server=self.server) != week_key(now, server=self.server):
            raise ValueError('领奖与核验跨周，拒绝写入')
        if dungeon not in DUNGEONS or not 0 <= remaining < WEEKLY_MAX_COUNT:
            raise ValueError('无效的重案回顾领奖记录')
        updated = {**counts, dungeon: counts.get(dungeon, 0) + 1}
        self._store(remaining, updated, now)
        return updated

    def exhausted(self, dungeon, stage, *, now=None):
        """仅供查询旧版单关记录，不能作为跳过依据。"""
        entry = self._read()[0].get('exhausted', {}).get(dungeon, {})
        return (_cache_week(entry) == _iso_week(now or local_now()) and entry.get('stage') == stage
                and entry.get('remaining') == 0)

    def record_exhausted(self, dungeon, stage, view, *, now=None, observed_at=None):
        """记录一次「本周可收取次数为 0」的观测。

        只接受同副本的 WeeklyView，且 remaining 必须为 0。周次取自观测时刻
        observed_at（缺省为 now 或当前时间）；如果同时给出 now（写入时刻）且两者
        跨了 ISO 周，拒绝写入，避免把上一周的耗尽记到新一周。
        """
        if not isinstance(view, WeeklyView) or view.title != dungeon or dungeon not in DUNGEONS:
            raise ValueError('无效的重案回顾记录')
        if view.remaining != 0:
            raise ValueError('只有本周可收取次数为 0 才能记录为已用尽')
        if view.limit <= 0:
            raise ValueError('无效的重案回顾记录')
        if now is not None and observed_at is not None and _iso_week(now) != _iso_week(observed_at):
            raise ValueError('观测与写入跨周，拒绝写入')
        stamp = observed_at or now or local_now()
        data = self._load()
        exhausted = data.get('exhausted', {})
        exhausted[dungeon] = {
            'week': _iso_week(stamp),
            'stage': stage,
            'remaining': 0,
            'limit': int(view.limit),
            'recorded_at': stamp.isoformat(timespec='seconds'),
        }
        data['exhausted'] = exhausted
        self._save(data)

    def describe(self, *, now=None):
        """给设置页的账本按钮显示当前游戏周的领奖与耗尽记录。"""
        data, problem = self._read()
        if problem is not None:
            return f'账本异常：{problem}。请勿直接清除未知格式的文件。'
        current_week = _iso_week(now or local_now())
        rows = []
        owner = self.owner
        if entry := self.entry(owner, now=now, for_display=True):
            counts = entry['counts']
            rows.append(f"上次核对的账号（{owner.partition(':')[0]}）已领 "
                        f"{WEEKLY_MAX_COUNT - entry['remaining']}/{WEEKLY_MAX_COUNT}，运行时重新核对。")
            rows.extend(f'{name} · 已领 {counts[name]} 次' for name in DUNGEONS if name in counts)
        for dungeon in DUNGEONS:
            entry = data.get('exhausted', {}).get(dungeon)
            if not entry or _cache_week(entry) != current_week:
                continue
            rows.append(f"{dungeon} · {entry.get('stage', '未知阶段')}：已记录用尽"
                        f"（0/{entry.get('limit', '?')}）")
        if not rows:
            return '暂无可核对的重案回顾缓存。'
        return '重案回顾\n' + '\n'.join(rows) + '\n\n仅代表本机记录，不是游戏实际次数。'

    def clear_current_week(self, *, now=None):
        """只清除当前游戏周的进度和耗尽缓存，返回移除的条目数。"""
        data = self._load()
        current_week = _iso_week(now or local_now())
        exhausted = data.get('exhausted', {})
        kept = {dungeon: entry for dungeon, entry in exhausted.items() if _cache_week(entry) != current_week}
        removed = len(exhausted) - len(kept)
        if self.entry(self.owner, now=now, for_display=True):
            del data['accounts'][self.owner]
            removed += 1
        if data.get('claims', {}).pop(current_week, None):
            removed += 1
        if removed == 0:
            return 0
        data['exhausted'] = kept
        self._save(data)
        return removed
