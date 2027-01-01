"""重案回顾（周本）的只读观察、每周到账进度与用尽记录。

本模块只做页面识别与本地记录，不发送输入。战斗接入见 weekly_review_runner。
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re

from src.atomic_io import atomic_write_json
from src.daily_flow.modules.training_vision import _read

GROUP = '重案回顾'
# v0.34 的历练目录只保留「永恒与瞬息」，但实测周本页仍有两张副本卡；周本独立维护。
DUNGEONS = ('永恒与瞬息', '告别与焚毁')
WEEKLY_MAX_COUNT = 3
RESET_HOUR = 5
FULL_NOTE = f'本周已领满 {WEEKLY_MAX_COUNT}/{WEEKLY_MAX_COUNT}，等周一刷新'
PLAN_DONE = '本周计划已完成，等周一刷新。'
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


def week_key(now: datetime | None = None) -> str:
    """按本地时间周一 05:00 换周，沿用 ISO 周年和周号。"""
    return _iso_week((now or local_now()) - timedelta(hours=RESET_HOUR))


def until_reset() -> timedelta:
    """任务页空闲时只需在下一次周一刷新时更新一次。"""
    now = local_now()
    monday = now.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())
    return (monday if now < monday else monday + timedelta(days=7)) - now


def _cache_week(entry):
    # 旧版在周一凌晨写的是新 ISO 周号。用原始观测时间还原所属游戏周，避免刷新后误跳过。
    try:
        return week_key(datetime.fromisoformat(entry['recorded_at']))
    except (KeyError, TypeError, ValueError):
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


def progress_summary() -> str:
    """卡片只展示本机确认到账的次数。没有记录时沿用计划文案。"""
    try:
        count = sum(WeeklyLedger().claims().values())
    except ValueError:
        return '账本异常，请检查重案回顾记录'
    if count == WEEKLY_MAX_COUNT:
        return f'本周已满 {count}/{WEEKLY_MAX_COUNT} · 等周一刷新'
    return f'本周已领 {count}/{WEEKLY_MAX_COUNT}' if count else ''


class WeeklyLedger:
    """到账次数在两个副本间共享，旧版次数为零的观测仍只对同副本、同阶段有效。

    文件损坏时 claims() 拒绝读取，不能把异常当成还有次数。
    """

    def __init__(self, path='configs/weekly-review.json'):
        self.path = Path(path)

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

    def claims(self, *, now=None) -> dict[str, int]:
        """返回本游戏周按副本累计的已核验领奖次数，账本异常时拒绝提供计划依据。"""
        return self._load().get('claims', {}).get(week_key(now), {})

    def record_claim(self, dungeon: str, *, observed_at=None, now=None) -> None:
        """每笔到账核验成功后调用一次。提交与核验跨周时不归入新周。"""
        if dungeon not in DUNGEONS:
            raise ValueError('无效的重案回顾副本')
        data = self._load()
        week = week_key(now)
        if observed_at is not None and week_key(observed_at) != week:
            raise ValueError('领奖与核验跨周，拒绝写入')
        counts = data.setdefault('claims', {}).setdefault(week, {})
        if sum(counts.values()) >= WEEKLY_MAX_COUNT:
            raise ValueError(FULL_NOTE)
        counts[dungeon] = counts.get(dungeon, 0) + 1
        self._save(data)

    def exhausted(self, dungeon, stage, *, now=None):
        try:
            return bool(self.skip_reason(dungeon, stage, now=now))
        except ValueError:
            return False

    def skip_reason(self, dungeon: str, stage: str, *, now=None) -> str:
        """单次读取同时检查账本、全周上限和单关缓存，异常时拒绝执行。"""
        data = self._load()
        now = now or local_now()
        if sum(data.get('claims', {}).get(week_key(now), {}).values()) == WEEKLY_MAX_COUNT:
            return FULL_NOTE
        entry = data.get('exhausted', {}).get(dungeon)
        # 保留旧的单副本 ISO 周隔离，并且不让周一凌晨的缓存跨过 05:00。
        if not entry or entry.get('week') != _iso_week(now) or _cache_week(entry) != week_key(now):
            return ''
        if (entry.get('stage') == stage and entry.get('remaining') == 0
                and isinstance(entry.get('limit'), int) and entry['limit'] > 0):
            return f'本地账本记录本周「{dungeon}」（{stage}）可收取次数已用尽，跳过；未取新帧、未发送输入。'
        return ''

    def record_exhausted(self, dungeon, stage, view, *, now=None, observed_at=None):
        """记录一次「本周可收取次数为 0」的观测。

        只接受同副本的 WeeklyView，且 remaining 必须为 0。周次取自观测时刻
        observed_at（缺省为 now 或当前时间）；如果同时给出 now（写入时刻）且两者
        跨了 ISO 周或游戏周，拒绝写入，避免把上一周的耗尽记到新一周。
        """
        if not isinstance(view, WeeklyView) or view.title != dungeon or dungeon not in DUNGEONS:
            raise ValueError('无效的重案回顾记录')
        if view.remaining != 0:
            raise ValueError('只有本周可收取次数为 0 才能记录为已用尽')
        if view.limit <= 0:
            raise ValueError('无效的重案回顾记录')
        if now is not None and observed_at is not None and (
                _iso_week(now) != _iso_week(observed_at) or week_key(now) != week_key(observed_at)):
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
        current_week = week_key(now)
        rows = []
        counts = data.get('claims', {}).get(current_week, {})
        if counts:
            rows.append(f'本周已领 {sum(counts.values())}/{WEEKLY_MAX_COUNT}（周一 {RESET_HOUR:02d}:00 刷新）')
            rows.extend(f'{name} · 已领 {counts[name]} 次' for name in DUNGEONS if name in counts)
        for dungeon in DUNGEONS:
            entry = data.get('exhausted', {}).get(dungeon)
            if not entry or _cache_week(entry) != current_week:
                continue
            rows.append(f"{dungeon} · {entry.get('stage', '未知阶段')}：已记录用尽"
                        f"（0/{entry.get('limit', '?')}）")
        if not rows:
            return f'{current_week} 暂无本周重案回顾耗尽缓存。'
        return f'{current_week} 重案回顾\n' + '\n'.join(rows) + '\n\n仅代表本机记录，不是游戏实际次数。'

    def clear_current_week(self, *, now=None):
        """只清除当前游戏周的进度和耗尽缓存，返回移除的条目数。"""
        data = self._load()
        current_week = week_key(now)
        exhausted = data.get('exhausted', {})
        kept = {dungeon: entry for dungeon, entry in exhausted.items() if _cache_week(entry) != current_week}
        removed = len(exhausted) - len(kept)
        if data.get('claims', {}).pop(current_week, None):
            removed += 1
        if removed == 0:
            return 0
        data['exhausted'] = kept
        self._save(data)
        return removed
