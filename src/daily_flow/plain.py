"""一键日常卡片。只把本轮或最近一轮的结果说短，保留原报告。"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
import json
import os
from pathlib import Path
import re

from src.daily_flow import consumption_plan as cp, daily_order, roam_topup
from src.daily_flow.contracts import ModuleStatus
from src.daily_flow.modules.gift_plan import NAMES

_WEEK = daily_order.KEYS['weekly_review']
_REPORTS = Path('reports/daily')


@dataclass(frozen=True)
class Say:
    kind: str
    text: str


def answer(task, key, choice):
    config = task.config
    if key == cp.AUTO and choice in ('all', 'own'):
        field = cp.TRAIN_MODE_KEY
        mode = cp.MODE_ALL if choice == 'all' else cp.MODE_COUNT
    elif key == _WEEK and choice is None:
        if not cp.weekly_plan({**config, cp.WEEK_MODE_KEY: cp.MODE_ALL}).ok:
            return
        # OK 每写一个键就可能保存。必须先关掉未确认的默认历练，再允许消耗。
        if config.get(cp.ALLOW) is not True:
            config[cp.TRAIN_MODE_KEY] = cp.MODE_NONE
            if config.get(cp.TRAIN_MODE_KEY) != cp.MODE_NONE:
                return
        field, mode = cp.WEEK_MODE_KEY, cp.MODE_ALL
    else:
        return
    config[field] = mode
    if config.get(field) == mode:
        config[cp.ALLOW] = True


def _choice(config, key):
    """缺的选择和已选方案只取其一。未勾选时也能预览勾选后的效果。"""
    if key == _WEEK:
        plan = cp.weekly_plan(config)
        if not plan.ok:
            return '选打几次', ''
        return '', f'一周打 {sum(n for _, n in plan.allocations)} 次'
    if key != cp.AUTO:
        return '', ''

    energy = ('选花多少精力', '')
    if config.get(cp.ALLOW) is not True:
        return energy
    config = {**config, cp.AUTO: True}
    mode = config.get(cp.TRAIN_MODE_KEY, cp.MODE_LEGACY)
    if mode == cp.MODE_ALL and not cp.new_plan_active(config):
        mode = cp.MODE_LEGACY
    if mode not in (cp.MODE_ALL, cp.MODE_COUNT, cp.MODE_LEGACY):
        return energy
    config[cp.TRAIN_MODE_KEY] = mode
    plan = cp.training_plan(config)
    if not plan.ok:
        if mode == cp.MODE_LEGACY and any(word in plan.error for word in ('倍率', '预算', '预留')):
            return energy
        return '选打哪个副本', ''
    goal = config.get(cp.GOAL) is True
    if mode == cp.MODE_LEGACY:
        fee = 30 if config[cp.RATE] == cp.SINGLE else 60
        runs = (config.get(cp.BUDGET, 180) or fee) // fee
        return '', f'最多 {runs} 场，{runs * fee} 精力'
    if mode == cp.MODE_ALL:
        if goal:
            return '', '全部花完，按培养目标打'
        return '', f'全部花完，打 {len(cp.training_all_targets_from_config(config))} 个副本'
    entries = cp.training_count_entries_from_config(config)
    total = sum(amount for _, amount in entries)
    text = f'按培养目标，花 {total} 精力' if goal else f'{len(entries)} 个副本，共 {total} 精力'
    return '', text if len(text) <= 17 else text.replace(' ', '')


def missing(task, key):
    return _choice(task.config, key)[0]


def summary(task, key):
    need, text = _choice(task.config, key)
    return f'还差一步：{need}' if need else text


_PENDING = Say('look', '前面停了，没轮到')
_UNCERTAIN = Say('look', '可能领到了，去游戏里看一眼')
_UNSET = Say('look', '没做，还没选花多少精力')
_RETRY = {verb: Say('look', verb + '，可以再跑一次') for verb in ('没打完', '没送成', '没领成')}


def _rounds(note, verified):
    if verified:
        return verified
    groups = re.findall(r'\(([0-9]{1,4})/[0-9]+ 场\)', note)
    if groups:
        return sum(map(int, groups))
    count = re.search(r'已核验(?:领奖并回到大世界)? ([0-9]{1,4})(?:/[0-9]+)? 场', note)
    return int(count[1]) if count else 0


def _completed(module, note, verified):
    if module == 'estate_assist':
        found = re.search(r'已领取([^，；]+)，原来的人接着去了', note)
        if found:
            return f'领了 {found[1].count("、") + 1} 处，又派出去了'
    if module == 'gift':
        # 只数「已送」一段，后面的购买、改送和今天已送过都不算。
        gifts = re.findall(r'([\u4e00-\u9fff]+) ([1-3]) 件', note.partition('已送')[2].split('；')[0])
        if len(gifts) == 1 and gifts[0][0] in NAMES:
            return f'送了{gifts[0][0]} {gifts[0][1]} 件'
        if gifts:
            return f'送了 {len(gifts)} 人，共 {sum(int(n) for _, n in gifts)} 件'
    if module == 'detective' and (xp := re.search(r'经验 *\+([0-9]{1,7})', note)):
        return f'经验 +{xp[1]}'
    if module == 'reputation' and (times := re.search(r'已领取 ([0-9]{1,4}) 次', note)):
        return f'领了 {times[1]} 次'
    if module in ('training', 'weekly_review'):
        count = _rounds(note, verified)
        if count:
            return f'打了 {count} 场' if module == 'training' else f'打了 {count} 次'
    return {'estate': '收好了', 'mail': '领好了', 'achievement': '领好了', 'reputation': '领好了',
            'gift': '送好了', 'roam': '领满 100 了'}.get(module, '做好了')


def _result(module, status, note='', verified=0):
    if status == 'completed' and module == 'training' and '本次历练未执行' in note:
        return Say('none', '精力不够，没打' if '精力不足' in note else '这次没打')
    if status == 'completed':
        text = _completed(module, note, verified)
        return Say('ok', text if len(text) <= 17 else '做好了')
    if status == 'skipped_no_work':
        if '未解锁' in note or '还没解锁' in note:
            return Say('none', '游戏里还没解锁')
        if module == 'roam' and '已达 100' in note:
            return Say('ok', '已经领满了')
        return Say('none', {'gift': '今天送过了', 'estate_assist': '人都派出去了',
                            'training': '精力不够，没打'}.get(module, '没有可领的'))
    if status == 'skipped_cooldown':
        clock = re.search(r'([0-9]{1,2}):([0-5][0-9])', note)
        return Say('none', f'还要等 {int(clock[1])}:{clock[2]}' if clock else '还没到时间')
    if status == 'partial':
        if module == 'roam' and (score := re.search(r'足迹 ([0-9]{1,2})，距 100', note)):
            points = int(score[1])
            return Say('look', f'领到 {points}，离 100 还差 {100 - points}')
        if module == 'training' and re.search(r'精力(?:不足以领取下一场|用完|耗尽|不够)', note):
            count = _rounds(note, verified)
            if 0 < count <= 9999:
                return Say('ok', f'打了 {count} 场，精力用完了')
        return Say('look', '只做了一部分')
    if status == 'pending':
        return _PENDING
    if status in ('uncertain', 'skipped_pending'):
        return _UNCERTAIN
    if status == 'not_authorized':
        return _UNSET
    if module in ('training', 'weekly_review') or module in daily_order.EXTRAS:
        return _RETRY['没打完']
    return _RETRY['没送成' if module == 'gift' else '没领成']


def _manual(notes):
    return any(re.search(r'F10|手动停止|用户停止|用户接管|检测到手动|检测到按键或鼠标', note)
               for note in notes)


@lru_cache(maxsize=1)
def _latest(folder, changed):
    # 文件名只有日期和随机编号。同一天按写入时间排，原子替换会改变目录时间。
    with os.scandir(folder) as files:
        newest = max(((entry.stat().st_mtime_ns, entry.name) for entry in files
                      if entry.name.endswith('.json') and entry.is_file(follow_symlinks=False)),
                     default=None)
    return folder / newest[1] if newest else None


@lru_cache(maxsize=1)
def _saved(path, changed, size):
    # 半写或损坏的文件也要缓存，等下一次写入再解析。
    try:
        return _read_report(path)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None


def _read_report(path):
    data = json.loads(path.read_bytes())
    finished = datetime.fromisoformat(data['finished_at']).astimezone()
    notes = data.get('notes', [])
    if (not isinstance(notes, list) or not all(isinstance(note, str) for note in notes)
            or not isinstance(data['modules'], list)):
        return None
    stopped = data.get('overall_status') in ('interrupted', 'stopped')
    result = {}
    for row in data['modules']:
        module, status = row['module_id'], row['status']
        note, count = row.get('note', ''), row.get('verified_actions', 0)
        if not isinstance(note, str) or type(count) is not int or count < 0:
            return None
        if status == 'interrupted':
            stopped = True
        else:
            ModuleStatus(status)
        notes.append(note)
        if module in daily_order.KEYS:
            result[daily_order.KEYS[module]] = _result(module, status, note, count)
    return result, finished, stopped or _manual(notes)


def _recent():
    try:
        folder = _REPORTS.absolute()
        path = _latest(folder, folder.stat().st_mtime_ns)
        if path:
            info = path.stat()
            saved = _saved(path, info.st_mtime_ns, info.st_size)
            if saved and timedelta() <= datetime.now().astimezone() - saved[1] < timedelta(hours=20):
                return saved
    except OSError:
        pass
    return {}, None, False


def _view(task):
    report = getattr(task, 'daily_report', None)
    running = getattr(task, 'running', False) is True
    if report is None and not running:
        return _recent()
    progress = daily_order.progress(task)
    now = getattr(task, 'daily_now', None)
    skips = getattr(task, '_build_skips', None)
    rows = list(skips) if isinstance(skips, list) else []
    if report:
        rows.extend(report.modules)
    latest = {daily_order.KEYS.get(row.module_id): row for row in rows}
    result = {}
    for key, (state, _, _) in progress.items():
        if state in ('wait', 'now'):
            result[key] = Say(state, '正在做' if state == 'now' else '等待中')
        elif now and key == now[0]:
            module = next(name for name, switch in daily_order.KEYS.items() if switch == key)
            result[key] = _result(module, 'interrupted')
        elif key in latest:
            row = latest[key]
            result[key] = _result(row.module_id, row.status, row.note or '', row.verified_actions)
    if running:
        return result, None, False
    finished = datetime.fromisoformat(report.finished_at).astimezone() if report.finished_at else None
    stopped = bool(now or report.overall_status in ('interrupted', 'stopped')
                   or _manual(report.notes) or _manual(row.note or '' for row in rows))
    return result, finished, stopped


def cards(task):
    return dict(_view(task)[0])


def _when(finished):
    if not finished:
        return ''
    hour = finished.hour
    if finished.date() != datetime.now().date():
        word = '昨天'
    else:
        word = next(label for end, label in ((5, '凌晨'), (11, '今早'), (13, '中午'),
                                             (18, '下午'), (24, '今晚')) if hour < end)
    return f'{word} {hour}:{finished.minute:02} '


def headline(task):
    result, finished, stopped = _view(task)
    if not result:
        return []
    counts = Counter(say.kind for say in result.values())
    if getattr(task, 'running', False) is True:
        total = len(result)
        index = next((i for i, say in enumerate(result.values(), 1) if say.kind == 'now'),
                     min(total, total - counts['wait'] + 1))
        return [(f'正在做第 {index} 项，共 {total} 项', 'now')]
    line = [(_when(finished) + ('停下了。' if stopped else '跑完。'), '')]
    for kind, phrase in [('ok', '做好 {} 项'), ('none', '{} 项没有可领的'), ('look', '{} 项要你看一眼')]:
        if counts[kind]:
            line.append((phrase.format(counts[kind]) + '，', kind))
    text, kind = line[-1]
    line[-1] = (text.rstrip('，'), kind)
    return line


def advice(task, key):
    say = cards(task).get(key)
    if not say or say.kind != 'look' or say == _UNSET:
        return ''
    if say == _UNCERTAIN:
        return '去游戏里看一眼有没有到账。'
    if say == _PENDING:
        return '前面有一项停住了，没轮到它。再按一次「运行」。'
    if say in _RETRY.values():
        return '再按一次「运行」就行，做好的会自己跳过。'
    if key == daily_order.KEYS['roam']:
        if task.config.get(roam_topup.ENABLED_KEY) is True:
            return '剩下的要自己在游戏里做。'
        return '剩下的要自己在游戏里做，或者打开下面的自动补满。'
    return ''
