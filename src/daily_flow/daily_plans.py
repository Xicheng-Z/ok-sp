"""一键日常的本地方案。旧窗口的方案只在首次打开时导入，配置里的授权不随方案走。"""
import json
from pathlib import Path

from src.atomic_io import atomic_write_bytes
from src.daily_flow import daily_order, daily_presets as presets

BASE = '日常'
_DAMAGED = '日常方案文件损坏或版本不兼容，已保留原文件'


def _read(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(presets.MAX_SIZE + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError('无法读取日常方案，请检查文件权限') from exc
    try:
        if len(raw) > presets.MAX_SIZE:
            raise ValueError
        state = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=presets._unique)
        if not isinstance(state, dict):
            raise ValueError
        state.setdefault('base', BASE)
        state.setdefault('temporary', False)
        if set(state) != {'version', 'active', 'timer', 'plans', 'base', 'temporary'}:
            raise ValueError
        plans = state['plans']
        if (type(state['version']) is not int or state['version'] != 1
                or not isinstance(plans, dict) or state['base'] not in plans
                or type(state['temporary']) is not bool
                or state['active'] not in plans
                or state['timer'] is not None and presets._name(state['timer']) != state['timer']
                or len({n.casefold() for n in plans}) != len(plans)):
            raise ValueError
        for name, data in plans.items():
            if presets._name(name) != name:
                raise ValueError
            presets.validate(data)
        return state
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(_DAMAGED) from exc


def _upgrade(config, legacy):
    try:
        old = presets.Store(legacy).load()
    except OSError as exc:
        raise ValueError('无法读取原有日常方案，请检查文件权限') from exc
    plans = {BASE: presets.capture(config)}
    for name, data in old.items():
        if name == BASE:
            i = 1
            while (name := f'日常（旧{i}）') in old:
                i += 1
        plans[name] = data
    return dict(version=1, base=BASE, temporary=False, active=BASE, timer=BASE, plans=plans)


def _write(path, before, after):
    def check():
        if _read(path) != before:
            raise ValueError('方案列表已经变化，请重新打开')
    try:
        presets.write_json(path, after, check)
    except OSError as exc:
        raise ValueError('日常方案保存失败，请检查磁盘空间和权限') from exc


def _patch(task, data):
    config = task.config
    available = {i for i, key in daily_order.KEYS.items() if key in config}
    if getattr(task, 'executor', None) is not None:
        from src.daily_flow import extras
        for i, key in daily_order.EXTRAS.items():
            if i in data['enabled'] and extras.task_of(task, key) is None:
                available.discard(i)
    patch = presets.changes(config, data, available)
    validate = getattr(config, 'validate', None)
    if validate and not all(validate(k, v) for k, v in patch.items()):
        raise ValueError('方案设置未通过检查，未切换')
    return patch


def _path(task):
    return Path(task.config.config_file).with_name('daily_plans.json')


def borrow_timer(task):
    """定时借用期间，OK 写任意设置都可能把整份临时配置落盘。"""
    plans = getattr(task, '_daily_plans', None)
    config = task.config
    file = getattr(config, 'config_file', None)
    if plans is None:
        if not file or not _path(task).exists():
            return None, ''
        plans = Plans(task)
    if _read(plans.path) != plans._state:
        raise ValueError('方案列表已经变化，请重新打开')
    plans.touched()
    state = plans._state
    name = plans.timer
    missing = state['timer'] not in state['plans']
    message = f'原定时方案已不存在，改用「{name}」。' if missing else f'使用方案「{name}」。'
    patch = _patch(task, plans._get(name))
    original = dict(config)
    if file:
        file = Path(file)
        raw = file.read_bytes()
        presets.check_current_file(file, {k: v for k, v in original.items() if k != presets.ADVANCED})

    def restore():
        current = {k: v for k, v in config.items() if k != presets.ADVANCED}
        dict.clear(config)
        dict.update(config, original)
        task._timed_plan = False
        if file and file.read_bytes() != raw:
            atomic_write_bytes(file, raw, before_replace=lambda: presets.check_current_file(file, current))
        # 定时唤起后才创建的页面也要拿到归还后的状态。
        task._daily_plans._commit(temporary=state['temporary'])

    plans._commit(temporary=True)
    task._timed_plan = True
    dict.update(config, patch)
    return restore, message


class Plans:
    """页面和定时共用。方案和两个选择一起替换，仅在临时操作中断时回填配置。"""

    def __init__(self, task, path=None):
        self.task = task
        if path is None:
            path = _path(task)
        self.path = Path(path)
        self._cleared = False
        self._state = _read(self.path)
        if self._state is None:
            state = _upgrade(task.config, self.path.with_name('daily_presets.json'))
            _write(self.path, None, state)
            self._state = state
        elif getattr(task, '_timed_plan', False):
            self._cleared = task._daily_plans.cleared
        else:
            if self._state['temporary']:
                self.restore()
            else:
                self.touched()  # 旧版本、其他页面或玩家直接改过配置
        task._daily_plans = self

    @property
    def base(self):
        return self._state['base']

    @property
    def names(self):
        return [self.base, *(n for n in self._state['plans'] if n != self.base)]

    @property
    def active(self):
        return self._state['active']

    @property
    def cleared(self):
        return self._cleared

    def _get(self, name):
        if name not in self._state['plans']:
            raise ValueError('找不到这个日常方案')
        return self._state['plans'][name]

    def _name(self, name, old=None):
        name = presets._name(name)
        if any(n != old and n.casefold() == name.casefold() for n in self.names):
            raise ValueError('已有同名方案，请换一个名字')
        return name

    def _commit(self, **changes):
        state = {**self._state, **changes}
        if state != self._state:
            _write(self.path, self._state, state)
            self._state = state

    def count(self, name):
        return len(self._get(name)['enabled'])

    def _apply(self, patch, *, clear=False, **changes):
        if getattr(self.task, '_timed_plan', False):
            raise ValueError('定时任务结束后才能更换方案')
        config = self.task.config
        path = getattr(config, 'config_file', None)
        before = self._state
        self._commit(temporary=True, **changes)
        if path and patch:
            original = {k: v for k, v in config.items() if k != presets.ADVANCED}
            try:
                presets.write_json(Path(path), {**original, **patch},
                                   lambda: presets.check_current_file(Path(path), original))
            except (ValueError, OSError) as exc:
                if self._state != before:
                    self._commit(**before)
                if isinstance(exc, ValueError):
                    raise
                raise ValueError('无法保存日常设置，未切换方案') from exc
        dict.update(config, patch)
        self._cleared = clear
        if not clear:
            self._commit(temporary=False)

    def switch(self, name):
        self._apply(_patch(self.task, self._get(name)), active=name)

    def clear(self):
        self._apply({k: False for k in daily_order.DEFAULT if self.task.config.get(k) is True}, clear=True)

    def restore(self):
        self.switch(self.active)

    def touched(self):
        if not self.cleared and not getattr(self.task, '_timed_plan', False):
            self._commit(plans={**self._state['plans'], self.active: presets.capture(self.task.config)})

    def add(self, name):
        name = self._name(name)
        self._apply({}, plans={**self._state['plans'], name: presets.capture(self.task.config)}, active=name)

    def rename(self, name, new):
        self._get(name)
        new = self._name(new, name)
        self._commit(plans={new if k == name else k: v for k, v in self._state['plans'].items()},
                     base=new if self.base == name else self.base,
                     active=new if self.active == name else self.active,
                     timer=new if self._state['timer'] == name else self._state['timer'])

    def delete(self, name):
        if name == self.base:
            raise ValueError(f'不能删除「{self.base}」')
        self._get(name)
        changes = dict(plans={k: v for k, v in self._state['plans'].items() if k != name},
                       timer=None if self.timer == name else self._state['timer'])
        if self.active == name:
            self._apply(_patch(self.task, self._get(self.base)), active=self.base, **changes)
        else:
            self._commit(**changes)

    @property
    def timer(self):
        return self._state['timer'] if self._state['timer'] in self._state['plans'] else self.base

    def set_timer(self, name):
        self._get(name)
        self._commit(timer=name)
