"""抽卡总结：读存下来的记录、算统计、导入和删除。数字全部来自 src.gacha，这里不另算。"""
import threading

from src.phone.asking import confirm

CRYSTALS = 160  # 一抽的水晶，和抽卡总结页一致


class Gacha:
    actions = 'getGacha', 'importGacha', 'cancelImport', 'deleteGacha'

    def __init__(self, service):
        self.service, self.rev, self.state = service, 0, {'running': False, 'text': ''}
        self._stop, self._lock = None, threading.Lock()

    @staticmethod
    def _store():
        from src.gacha.records import Store
        return Store()

    def getGacha(self, command):
        from src.gacha import GachaError
        from src.gacha.stats import short, summarize
        store = self._store()
        try:
            accounts = store.accounts()
            uid = command.get('uid') if command.get('uid') in accounts else accounts[0] if accounts else None
            if uid is None:
                return {'accounts': [], 'uid': None, 'summary': None}
            pulls, saved = store.load(uid)
            found = summarize(pulls, store.partial(uid))
        except GachaError as error:
            raise ValueError('。'.join(error.problem)) from None
        return {'accounts': accounts, 'uid': uid, 'savedAt': int(saved * 1000), 'summary': {
            'total': found.total, 'title': found.title, 'note': found.note, 'crystals': found.total * CRYSTALS,
            'scores': [{'value': value, 'unit': unit, 'name': name} for value, unit, name in found.scores],
            'pools': [{'id': one.pool.id, 'name': one.pool.name, 'hard': one.pool.hard, 'limited': one.pool.limited, 'total': one.total,
                       'pity': one.pity, 'since': one.since, 'average': short(one.average) if one.golds else '', 'perUp': short(one.per_up),
                       'golds': len(one.golds), 'status': one.status, 'ended': one.ended} for one in found.pools],
            'golds': [{'pool': one.pool.id, 'poolName': one.pool.name, 'name': one.name, 'time': one.time, 'count': one.count, 'share': min(1, one.pulls / one.pool.hard),
                       'tone': one.tone, 'up': one.up, 'off': one.off, 'full': one.full,
                       'cycle': [f'{name} {count} 抽{"（歪）" if off else ""}' for name, count, off in one.cycle]} for one in found.golds]}}

    def importGacha(self, _command):
        with self._lock:
            if self.state['running']:
                return
            if self.service.locked:
                raise ValueError('电脑锁屏或者断开了远程桌面，现在点不了游戏。')
            self._stop = threading.Event()
            self.state = {'running': True, 'text': '正在打开游戏里的破幕记录'}
        threading.Thread(target=self._work, args=(self._stop,), name='PhoneGachaImport', daemon=True).start()

    def cancelImport(self, _command):
        if self._stop is not None:
            self._stop.set()

    def _progress(self, pool, number, count):
        self.state = {'running': True, 'text': f'正在读取{pool.name}，第 {number} 页，{count} 条'}

    def _work(self, stop):
        text = '没有导入成功。'
        try:
            result = self.service.hooks.gacha_import(self._store(), self._progress, stop)
            added = sum(result.added.values())
            if result.problem:
                text = '。'.join(part.strip('。') for part in result.problem) + '。' + (f'读完的 {added} 条已经存好。' if added else '')
            else:
                text = f'导入完成，新增 {added} 条。' if added else '已经是最新的，没有新记录。'
        finally:  # 出了没想到的错，也要能再点一次
            self.state, self._stop = {'running': False, 'text': text}, None
            self._changed()

    def _changed(self):
        self.rev += 1
        self.service.hooks.ui(lambda: self.service.hooks.refresh('gacha'))
        self.service.feed.wake()

    def deleteGacha(self, command):
        from src.gacha import GachaError
        store, uid = self._store(), command.get('uid')
        if uid not in store.accounts():  # 只认存过的账号，不拿来当文件名用
            raise ValueError('没有这个账号的记录。')
        if self.state['running']:
            raise ValueError('正在导入，等它做完再删。')
        confirm(command, f'删除账号 {uid} 的抽卡记录？', ['删掉后找不回来。游戏里只查得到最近半年。'], '删除')
        try:
            store.delete(uid)
        except GachaError as error:
            raise ValueError('。'.join(error.problem)) from None
        self._changed()
