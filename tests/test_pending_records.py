"""临时目录与旧文件样本。只用样本验证新版本不会读取或重写旧文件。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.daily_flow.actions import WindowLeaseManager
from src.daily_flow.journal import ActionJournal, list_pending_records


class Kill(BaseException):
    pass


ACCOUNT = '某玩家账号'
UID = '1234567890'


def daily_record(**extra):
    record = {
        # 与 reward_cycle 实际写入一致：动作名为「模块-序号」。
        'token': 'mail:mail-1:1766000000000000001',
        'module_id': 'mail', 'action_id': 'mail-1', 'target_key': 'mail_all',
        'expected_page': 'mail', 'expected_effect': f'{ACCOUNT} 邮件 {UID}',
        'created_at': '2026-12-19T20:00:00+08:00',
        'uncertain': f'发送异常：C:\\Users\\{ACCOUNT}\\x {UID}',
    }
    record.update(extra)
    return record


def coffee_record():
    return {
        'token': 'coffee:coffee_reward:1766000000000000002', 'module_id': 'coffee',
        'action_id': 'coffee_reward', 'target_key': 'coffee_claim', 'expected_page': 'result',
        'expected_effect': '空闲行程 260 → 240', 'created_at': '2026-12-19T21:00:00+08:00', 'uncertain': '',
    }


def vine_record():
    return {
        'token': 'vine:shop_upgrade:1766000000000000003', 'module_id': 'vine', 'action_id': 'shop_upgrade',
        'target_key': 'vine_upgrade', 'expected_page': 'shop', 'expected_effect': '升级',
        'created_at': '2026-12-19T22:00:00+08:00', 'uncertain': '',
    }


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / 'configs'
        self.dir.mkdir()
        self.journal = ActionJournal(self.dir / 'daily-pending.json', self.dir / 'estate-pending.txt')
        self.leases = WindowLeaseManager()

    def write(self, name, payload):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False,
                                                                    indent=2).encode('utf8')
        (self.dir / name).write_bytes(data)
        return data

    def write_all(self):
        return {
            'daily-pending.json': self.write('daily-pending.json', daily_record()),
            'daily-pending-coffee.json': self.write('daily-pending-coffee.json', coffee_record()),
            'daily-pending-vine-shop.json': self.write('daily-pending-vine-shop.json', vine_record()),
            'estate-pending.txt': self.write('estate-pending.txt', '2026-12-18 08:30:00 可获得奖励'.encode('utf8')),
        }

    def tree(self):
        return {str(p.relative_to(self.dir)): p.read_bytes() for p in sorted(self.dir.rglob('*')) if p.is_file()}

    def record(self, kind):
        return next(r for r in list_pending_records(self.journal) if r.kind == kind)


def snapshot(journal):
    """把本轮回执的实际字段用于断言，不再通过磁盘观察点击时序。"""
    entry = journal.current
    return dict(token=entry.token, action_id=entry.plan.action_id, module_id=entry.plan.module_id,
                target_key=entry.target, expected_page=entry.plan.expected_page,
                expected_effect=entry.plan.expected_effect, uncertain=entry.uncertain,
                **({'overlay_close_attempted': True} if entry.overlay else {}))


def next_round(journal):
    """仅用于同一个测试里模拟独立启动，沿用配置目录，不继承内存回执。"""
    journal._round.records.clear()
    journal._round.skipped.clear()
    journal._token = None
    journal._returning = False
