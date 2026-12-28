"""任务和助手的设置：能改什么、什么范围、哪些会消耗。

OK 的 Config 给什么存什么，不检查类型、范围和选项，所以每个值都先在这里核对。写入由 service 交给界面线程。
"""
import re

from src.phone.asking import confirm

GLOBAL = 'global:'
# 不放到手机和网页上的：在 ok-sp 里已经不起作用、能执行代码，或者只和这台电脑的键盘、桌面有关。
LEFT_OUT = {'Auto Resize Game Window', 'Enable MCP Server', 'Create Start Menu Shortcut', 'Create Desktop Shortcut', 'Start/Stop'}
SECRETS = ('Token', 'Password', 'Webhook', 'Device Key')
NOTE = re.compile(r'^(.+?)（(.+)）$')
FIGHT = {'左键长按普攻', '右键格挡', 'Shift 闪避', '红圈 F 追击', '开场按一次中键锁敌', '允许无计时单目标', '大招 Q', '技能 E',
         '自动放支援技', '支援技顺序'}
# 打开、调高或选成这些时会多花什么。列了选项的，只在选中它们时才问。
SPENDS = {
    '允许消耗精力领奖': '精力', '自动重案回顾': '精力，每次 60', '补满可用空闲行程': '空闲行程，每次 20 点', '补满可用精力': '精力',
    '每日送礼': '背包里的礼物，不够时按设置用古董币买', '礼物不够就去买': '古董币', '自动领取宝箱奖励': '精力，每个宝箱 60 或 120',
    '自动点会员特权': '会员印章', '速清空闲行程': '空闲行程，每次 20 点', '体力药上限': '体力药', '领取次数': '空闲行程',
    '部分领取次数': '空闲行程，每次 20 点', '永恒与瞬息次数': '精力，每次 60', '告别与焚毁次数': '精力，每次 60',
    '本轮精力预算': '精力', '最多花多少古董币': '古董币', '连续挑战上限': '精力',
    '领取倍率': '双倍的精力', '领奖倍率': '双倍的精力', '消耗模式': '全部空闲行程', '历练精力消耗': '精力', '重案回顾精力消耗': '精力'}
SPENDING_OPTIONS = {'领取倍率': ('双倍（60精力）', '自动选择'), '领奖倍率': ('双倍领取',), '消耗模式': ('全部',),
                    '历练精力消耗': ('次数消耗', '全部消耗', '旧版预算'), '重案回顾精力消耗': ('次数消耗', '全部消耗')}
UNLIMITED = {'最多花多少古董币'}  # 填 0 是不限


def short(key):
    return str(key).split('（')[0].strip()


def tr(text):
    from ok import og
    return og.app.tr(text) if text and isinstance(text, str) and getattr(og, 'app', None) is not None else (text or '')


def _keys(value):
    return [value] if isinstance(value, str) else list(value or ())


def _kind(spec, default):
    from ok.core.config_schema import resolve_config_type
    kind = resolve_config_type(spec, default)
    if kind == 'drop_down' and isinstance(default, list) or 'options_available' in spec:
        return 'order'
    if kind:
        return {'drop_down': 'choice', 'multi_selection': 'choices', 'text_edit': 'lines', 'line_edit': 'text'}.get(kind)
    for of, name in ((bool, 'switch'), (int, 'whole'), (float, 'number'), (str, 'text')):
        if isinstance(default, of):
            return name
    return None


class Page:
    """一个任务（或一组助手设置）能改的全部内容。only 只取其中几项和它们带出来的子项。"""

    def __init__(self, page_id, config, defaults, types, descriptions, *, task=None, only=None):
        self.id, self.config, self.task, self.only = page_id, config, task, only
        self.defaults, self.types, self.descriptions = defaults or {}, types or {}, descriptions or {}
        self.advanced = set(getattr(task, 'advanced_keys', ()) or ())

    def _spec(self, key):
        found = self.types.get(key)
        return found if isinstance(found, dict) else {}

    def _children(self):
        """{子项: {上一级: [哪些值会带出它]}}。「高级设置」只是折叠开关，不算条件。"""
        from src.task_registry import ADVANCED
        found = {}
        for parent in self.types:
            if parent != ADVANCED:
                for value, keys in (self._spec(parent).get('sub_configs') or {}).items():
                    for key in _keys(keys):
                        found.setdefault(key, {}).setdefault(parent, []).append(value)
        return found

    def settings(self):
        children, rows, done = self._children(), [], set()

        def add(key, group):
            if key in done:
                return
            done.add(key)
            row = self._row(key, group, children.get(key, {}))
            if row:
                rows.append(row)
            for child, parents in children.items():
                if key in parents:
                    add(child, group)

        roots = [key for key in self.config if key not in children]
        if self.only is not None:
            roots = [key for key in self.only if key in self.config]
        for key in sorted(roots, key=lambda one: one in self.advanced):  # 常用的在前，各自的先后不变
            add(key, self._group(key))
        here = {row['key'] for row in rows}
        for row in rows:  # 上一级不在这一页的，不当条件
            row['when'] = [rule for rule in row['when'] if rule['key'] in here]
        order = ['', '战斗', '更多']
        return sorted(rows, key=lambda row: order.index(row['group']))

    def _group(self, key):
        if self.only is not None:
            return '战斗' if short(key) in FIGHT else ''
        return ('战斗' if short(key) in FIGHT else '更多') if key in self.advanced else ''

    def _row(self, key, group, parents):
        spec, name = self._spec(key), str(key)
        if name.startswith('_') or spec.get('hidden') or key not in self.config or name in LEFT_OUT or name == '高级设置':
            return None
        default = self.defaults.get(key, self.config.get(key))
        kind = _kind(spec, default)
        if kind is None:  # 按钮和清单编辑器另有接口
            return None
        label, about = _words(tr(name), tr(str(self.descriptions.get(key) or '')))
        row = {'key': name, 'label': label, 'about': about, 'kind': kind, 'value': self.config.get(key), 'default': default, 'group': group,
               'when': [{'key': parent, 'any': values} for parent, values in parents.items()]}
        if any(word in name for word in SECRETS) and 'Notification' not in name:
            return {**row, 'kind': 'secret', 'value': bool(self.config.get(key)), 'default': False}
        if kind in ('whole', 'number'):
            row['min'] = spec.get('min', 0 if not default else 1 if default > 0 else -999999)
            row['max'] = spec.get('max', 99999999)
            row['step'] = spec.get('step') or 1
        options = spec.get('options', spec.get('options_available'))
        if options is not None:
            row['options'] = [{'key': one, 'label': str(tr(one) if isinstance(one, str) else one)} for one in options]
        if kind == 'order':
            row['repeat'] = short(name) == '历练队列'
            row['most'] = 8 if row['repeat'] else len(row.get('options') or ())
        if short(name) in SPENDS:
            row['spend'] = SPENDS[short(name)]
        return row

    def change(self, key, value, command):
        """核对后返回可以写入的 (键, 值)。不合格抛 ValueError，会多花东西的先问。"""
        row = next((one for one in self.settings() if one['key'] == key), None)
        if row is None:
            raise ValueError('这一项不能在这里改。')
        value = checked(row, value)
        self._together(key, value)
        if rises(row, value):
            confirm(command, f'{"打开" if value is True else "调整"}「{row["label"]}」？',
                    [f'会消耗{row["spend"]}。', f'改成：{_say(row, value)}' if value is not True else '', row['about']], '确定')
        return key, value

    def _together(self, key, value):
        """几项合在一起才看得出的问题，用 ok-sp 自己的检查。"""
        from src.daily_flow import consumption_plan as cp
        counts = {k: dungeon for dungeon, k in cp.WEEK_COUNT_KEYS.items()}
        if key in counts:
            total = sum(value if k == key else self.config.get(k) or 0 for k in counts)
            if total > cp.WEEKLY_MAX_COUNT:
                raise ValueError(f'两个副本加起来每周最多 {cp.WEEKLY_MAX_COUNT} 次，先把另一个调小。')


def _words(title, note):
    """名字后面括号里的话挪到说明里。"""
    match = NOTE.match(title)
    if not match:
        return title, note
    extra = '，'.join(part for part in re.split('[，,]', match[2]) if part and part not in note)
    return match[1].strip(), '。'.join(part for part in (extra, note) if part)


def _say(row, value):
    names = {one['key']: one['label'] for one in row.get('options') or ()}
    if isinstance(value, list):
        return '、'.join(names.get(one, str(one)) for one in value) or '不选'
    if short(row['key']) in UNLIMITED and value == 0:
        return '不限'
    return names.get(value, str(value)) if not isinstance(value, bool) else '打开' if value else '关闭'


def rises(row, value):
    """这次改动会不会让它多花东西。"""
    if not row.get('spend') or row['kind'] == 'secret':
        return False
    name, before = short(row['key']), row['value']
    if row['kind'] == 'switch':
        return value is True and before is not True
    if row['kind'] == 'choice':
        return value != before and value in SPENDING_OPTIONS.get(name, ())
    if name in UNLIMITED:
        return value != before and (value == 0 or before != 0 and value > before)
    return row['kind'] == 'whole' and value > (before if type(before) is int else 0)


def checked(row, value):
    """按这一项的类型、范围和选项核对。1 不等于打开，代码只认 True。"""
    kind, options = row['kind'], [one['key'] for one in row.get('options') or ()]
    bad = ValueError('这个值不适合这一项设置。')
    if kind == 'switch':
        if type(value) is not bool:
            raise bad
    elif kind in ('whole', 'number'):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or kind == 'whole' and value != int(value):
            raise bad
        value = int(value) if kind == 'whole' else float(value)
        if not row['min'] <= value <= row['max']:
            raise ValueError(f'请填 {row["min"]} 到 {row["max"]}。' if row['max'] < 99999999 else f'请填不小于 {row["min"]} 的数。')
    elif kind == 'choice':
        if value not in options or type(value) is not type(options[options.index(value)]):
            raise bad
    elif kind in ('choices', 'order'):
        if not isinstance(value, list) or any(not isinstance(one, str) or one not in options for one in value):
            raise bad
        if len(set(value)) != len(value) and not row.get('repeat') or len(value) > row.get('most', len(options)):
            raise bad
        value = [one for one in options if one in value] if kind == 'choices' else list(value)
    elif not isinstance(value, str) or len(value) > 4000 or kind != 'lines' and not value.isprintable():
        raise bad
    return value


def task_page(task, page_id=None, only=None):
    return Page(page_id or type(task).__name__, task.config, task.default_config, task.config_type, task.config_description, task=task, only=only)


def global_pages(executor):
    return [Page(GLOBAL + name, config, option.default_config, option.config_type, option.config_description)
            for name, config, option in executor.global_config.get_all_visible_configs()]


def global_list(executor):
    return [{'id': GLOBAL + name, 'name': str(tr(name)), 'about': str(tr(option.description or ''))}
            for name, _config, option in executor.global_config.get_all_visible_configs()]
