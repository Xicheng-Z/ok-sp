"""打轴：列表、选用、编辑、参考轴、文字导入导出。存取用 src.daily_flow.axis 和 src.axis_local，不发送游戏输入。"""
from dataclasses import replace
from hashlib import sha256

from src.phone.asking import confirm


def _mark(axis):
    from src.daily_flow.axis import dump
    return sha256(dump(axis).encode()).hexdigest()[:16]


class Axes:
    actions = ('getAxes', 'getAxis', 'useAxis', 'newAxis', 'saveAxis', 'renameAxis', 'deleteAxis', 'suggestAxis', 'importAxis', 'getAxisText',
               'getAxisFile')

    def __init__(self, service):
        self.service = service

    @staticmethod
    def _store():
        from src.daily_flow.axis import Store
        return Store()

    def _load(self, command, key='name'):
        """只认列表里有的名字。"""
        from src.daily_flow.axis import AxisError
        store, name = self._store(), command.get(key)
        if name not in store.names():
            raise ValueError('这套轴已经不在了。')
        try:
            return store, store.load(name, draft=True)
        except (AxisError, UnicodeError) as error:
            raise ValueError(f'「{name}」读不出来：{error}') from None

    def _write(self, work):
        """和电脑上的编辑排在同一个线程里，做完让打轴页重新读取，免得它拿旧内容盖回来。"""
        def run():
            result = work()
            self.service.hooks.refresh('axis')
            return result
        return self.service.hooks.ui(run)

    def getAxes(self, _command):
        from src import axis_local
        from src.daily_flow import axis
        from src.daily_flow.char_catalog import CHARACTERS
        store = self._store()
        return {'names': store.names(), 'using': axis_local.selected(store), 'people': [one.zh_name for one in CHARACTERS],
                'kinds': [{'id': key, 'name': one.name, 'label': one.label, 'slot': one.key == 'slot', 'seconds': one.seconds, 'longest': one.longest,
                           'lit': one.lit} for key, one in axis.KINDS.items()]}

    def _axis(self, found):
        from src.daily_flow import axis, axis_advice

        def steps(part):
            return [{'kind': one.kind, 'slot': one.slot, 'seconds': one.seconds, 'optional': one.optional, 'joined': one.joined, 'note': one.note,
                     'taps': one.taps} for one in part]
        return {'axis': {'name': found.name, 'team': list(found.team), 'opening': steps(found.opening), 'loop': steps(found.loop), 'mark': _mark(found),
                         'problems': axis.check(found), 'tips': axis_advice.tips(found)}}

    def getAxis(self, command):
        return self._axis(self._load(command)[1])

    def useAxis(self, command):
        store, found = self._load(command)
        self._write(lambda: store.use(found.name))
        return self.getAxes(command)

    def _create(self, source):
        from src import axis_local
        name = self._write(lambda: axis_local.create(self._store(), source, select=True))  # 新建后直接选用，和电脑上一样
        return {'name': name, **self.getAxes({})}

    def newAxis(self, command):
        from src.daily_flow import axis, axis_advice
        kind = command.get('from')
        if kind == 'copy':
            return self._create(self._load(command)[1])
        if kind == 'sample':
            return self._create(axis.parse(axis_advice.SAMPLE))
        return self._create(axis.Axis())

    def saveAxis(self, command):
        """整套保存。mark 是打开时的内容标记：电脑上改过就不覆盖。"""
        from src import axis_local
        store, before = self._load(command)
        if command.get('mark') != _mark(before):
            raise ValueError('这套轴在别处改过了，请重新打开再改。')
        changed = self._read(command.get('axis'), before.name)
        self._write(lambda: axis_local.edit(store, changed, before.name))
        return self._axis(changed)

    @staticmethod
    def _read(data, name):
        from src.daily_flow import axis
        bad = ValueError('这套轴的内容不对，没有保存。')
        if not isinstance(data, dict) or not isinstance(data.get('team'), list) or len(data['team']) > 4:
            raise bad
        team = [axis.official(one) if isinstance(one, str) and one.strip() and one.isprintable() and len(one) <= 16 else axis.EMPTY for one in data['team']]
        while team and team[-1] == axis.EMPTY:
            team.pop()

        def steps(part):
            if not isinstance(part, list) or len(part) > 200:
                raise bad
            made = []
            for one in part:
                info = axis.KINDS.get(one.get('kind')) if isinstance(one, dict) and isinstance(one.get('kind'), str) else None
                slot, seconds, note = (one.get('slot'), one.get('seconds'), one.get('note')) if info else (None, None, None)
                taps = one.get('taps', 0) if info else 0
                if (info is None or type(slot) is not int or not 0 <= slot <= 4 or isinstance(seconds, bool) or not isinstance(seconds, (int, float))
                        or not 0 <= seconds <= 90 or type(taps) is not int or not 0 <= taps <= 9000 or not isinstance(note, str) or type(one.get('optional')) is not bool or type(one.get('joined')) is not bool):
                    raise bad
                axis.check_note(note)
                made.append(axis.Step(one['kind'], slot if info.key == 'slot' else 0, round(float(seconds), 2) if info.seconds else 0.,
                                      one['optional'] and info.lit, one['joined'], note, taps if one['kind'] == 'attack' else 0))
            return tuple(made)
        return axis.Axis(name, tuple(team), steps(data.get('opening')), steps(data.get('loop')))

    def renameAxis(self, command):
        from src import axis_local
        store, found = self._load(command)
        name = ' '.join(str(command.get('new') or '').split())
        if not name or not name.isprintable() or len(name) > store.LONGEST:
            raise ValueError(f'名字要有 1 到 {store.LONGEST} 个字。')
        return {'name': self._write(lambda: axis_local.rename(store, found, name)), **self.getAxes(command)}

    def deleteAxis(self, command):
        store = self._store()
        name = command.get('name')
        if name not in store.names():
            raise ValueError('这套轴已经不在了。')
        confirm(command, f'删除「{name}」？', ['删掉后找不回来，需要的话先导出文字。'], '删除')
        self._write(lambda: store.delete(name))
        return self.getAxes(command)

    def suggestAxis(self, command):
        """按队伍排一套参考循环，只给出内容，保存仍由 saveAxis 做。"""
        from src.daily_flow import axis_advice
        found = self._read({'team': command.get('team'), 'opening': [], 'loop': []}, '参考')
        return self._axis(replace(found, loop=axis_advice.suggest(found.team)))

    def importAxis(self, command):
        from src.daily_flow import axis
        text = command.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ValueError('没有可以导入的文字。')
        found = axis.parse(text, draft=True)
        if not found.steps:
            raise ValueError('没有找到任何步骤。')
        return self._create(found)

    def getAxisText(self, command):
        from src.daily_flow.axis import dump
        return {'text': dump(self._load(command)[1])}

    def getAxisFile(self, command):
        """投稿到工坊用的文件，附上会公开哪些内容。"""
        from src import workshop_axis
        found = self._load(command)[1]
        return {'name': f'{found.name}.json', 'text': workshop_axis.export(found).decode('utf-8'), 'notice': workshop_axis.public_text(found)}
