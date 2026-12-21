"""待核验记录的只读查看和人工确认后逐笔归档（#68）。只在临时目录操作，不碰真实 configs/。"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.daily_flow.actions import WindowLeaseManager
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.journal import (ARCHIVE_DIR_NAME, BLOCKER, COFFEE, DAILY, LEGACY_ESTATE, VINE_SHOP, ActionJournal,
                                    PendingArchiveError, PendingOperationError, PendingRecord,
                                    archive_pending_record, list_pending_records)
from src.daily_flow.report import record_summary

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


def pinned_clock():
    """把归档文件名用到的时钟固定住：模拟 Windows 上 time_ns 精度粗、连续两次归档拿到同一时间戳。"""
    from contextlib import ExitStack
    from datetime import datetime as real_datetime

    class FixedDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime(2026, 12, 21, 8, 0, 0, tzinfo=tz)

    stack = ExitStack()
    stack.enter_context(patch('src.daily_flow.journal.time.time_ns', return_value=1766275200123456789))
    stack.enter_context(patch('src.daily_flow.journal.datetime', FixedDatetime))
    return stack


def released_unreadable():
    """移出的 .released 文件被杀毒软件等锁住：read_bytes 和 open 都读不出。"""
    from contextlib import ExitStack
    real_read, real_open = Path.read_bytes, Path.open

    def read_bytes(path):
        if '.released' in path.name:
            raise PermissionError('scanner lock')
        return real_read(path)

    def open_(path, mode='r', *args, **kwargs):
        if '.released' in path.name and 'r' in mode:
            raise PermissionError('scanner lock')
        return real_open(path, mode, *args, **kwargs)
    stack = ExitStack()
    stack.enter_context(patch.object(Path, 'read_bytes', read_bytes))
    stack.enter_context(patch.object(Path, 'open', open_))
    return stack


def plan():
    return ActionPlan('mail', 'mail_all', 'mail_all', 'mail', '邮件全领')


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

    def archive(self, record, **kwargs):
        kwargs.setdefault('confirmed', True)
        return archive_pending_record(record, journal=self.journal, lease_manager=self.leases, **kwargs)

    def archived(self):
        folder = self.dir / ARCHIVE_DIR_NAME
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class ListingTests(Fixture):
    def test_lists_four_kinds_read_only_without_migrating(self):
        files = self.write_all()
        # 主文件里还没迁移的咖啡记录：列表只读，不得触发 _scope_legacy_records 的改名。
        self.write('daily-pending.json', coffee_record())
        (self.dir / 'daily-pending-coffee.json').unlink()
        before = self.tree()
        records = list_pending_records(self.journal)
        self.assertEqual(self.tree(), before)
        self.assertEqual([r.kind for r in records], [DAILY, VINE_SHOP, LEGACY_ESTATE])
        self.assertEqual(records[0].operation, 'coffee:coffee_reward')
        self.assertEqual(records[2].operation, 'estate:bonus')
        self.assertEqual(records[2].created_at, '2026-12-18T08:30:00')
        self.assertTrue(all(r.archivable for r in records))
        self.assertEqual(records[1].digest, hashlib.sha256(files['daily-pending-vine-shop.json']).hexdigest())

    def test_summary_and_fields_hide_token_path_account_and_raw_notes(self):
        self.write_all()
        for record in list_pending_records(self.journal):
            shown = ' '.join([record_summary(record), record.title, record.status, record.scope,
                              record.check_hint(), record.refusal, record.file_name])
            for secret in (ACCOUNT, UID, '1766000000000000001', 'token', self.tmp.name, '\\', '/',
                           '260 → 240', '发送异常'):
                self.assertNotIn(secret, shown, (record.kind, secret))
            self.assertIn('记录文件 ' + record.file_name, record_summary(record))
        daily = self.record(DAILY)
        self.assertEqual(record_summary(daily), '操作 mail:mail-1 · 时间 2026-12-19T20:00:00+08:00 · '
                                                '记录文件 daily-pending.json')
        self.assertEqual(daily.status, '结果不明（运行时已标记）')

    def test_forged_fields_in_created_at_do_not_replace_file_name(self):
        self.write('daily-pending.json', daily_record(created_at='待核文件=/home/x/evil.json 操作=a:b'))
        summary = record_summary(self.record(DAILY))
        self.assertEqual(summary, '记录文件 daily-pending.json')
        self.assertFalse(self.record(DAILY).archivable)

    def test_snapshot_keeps_only_parsed_time_and_short_clean_ids(self):
        self.write('daily-pending.json', daily_record(created_at=f'C:\\Users\\{ACCOUNT} UID {UID}'))
        record = self.record(DAILY)
        self.assertEqual(record.created_at, '')
        self.assertFalse(record.archivable)  # 时间不是标准格式即不可归档
        for secret in (ACCOUNT, UID, 'Users'):
            self.assertNotIn(secret, record_summary(record) + repr(record))
        for module_id in (f'u{UID}', 'm' * 33):
            self.write('daily-pending.json', daily_record(module_id=module_id, token=f'{module_id}:mail-1:1'))
            record = self.record(DAILY)
            self.assertFalse(record.archivable, module_id)
            self.assertEqual(record.operation, '')
            self.assertNotIn(UID, record_summary(record))

    def test_abnormal_records_are_listed_but_not_archivable(self):
        cases = {
            'daily-pending.json': b'{broken',
            'daily-pending-coffee.json': json.dumps(daily_record()).encode(),  # 非咖啡记录放进咖啡文件
            'daily-pending-vine-shop.json': json.dumps([1, 2]).encode(),
        }
        for name, data in cases.items():
            self.write(name, data)
        self.write('estate-pending.txt', b'x' * (64 * 1024 + 1))
        records = list_pending_records(self.journal)
        self.assertEqual(len(records), 4)
        for record in records:
            self.assertFalse(record.archivable, record.kind)
            self.assertTrue(record.refusal)
            with self.assertRaises(PendingArchiveError):
                self.archive(record)
        self.assertEqual(self.archived(), [])
        self.assertTrue(self.journal.has_pending())

    def test_unreadable_record_is_listed_without_digest(self):
        self.write('daily-pending.json', daily_record())
        target = self.dir / 'daily-pending.json'
        real_open = Path.open

        def guarded(path, *args, **kwargs):
            if path == target:
                raise PermissionError('denied')
            return real_open(path, *args, **kwargs)

        with patch.object(Path, 'open', guarded):
            record = self.record(DAILY)
        self.assertIsNone(record.digest)
        self.assertFalse(record.archivable)
        self.assertEqual(record.status, '记录无法读取')
        with self.assertRaises(PendingArchiveError):
            self.archive(record)
        self.assertTrue(target.exists())

    def test_estate_record_only_archivable_in_the_written_format(self):
        good = {'2026-12-18 08:30:00 可获得奖励': 'estate:bonus', '2026-12-18 23:59:59 当前可领取': 'estate:income'}
        for text, operation in good.items():
            self.write('estate-pending.txt', text.encode('utf8'))
            record = self.record(LEGACY_ESTATE)
            self.assertTrue(record.archivable, text)
            self.assertEqual(record.operation, operation)
        bad = [b'', b'\xff\xfe', f'旧格式 {ACCOUNT} {UID}'.encode('utf8'), '2026-12-18 08:30:00 其他'.encode('utf8'),
               '2026-13-40 08:30:00 可获得奖励'.encode('utf8'), '2026-12-18 08:30:00 可获得奖励\n多余'.encode('utf8'),
               ' 2026-12-18 08:30:00 可获得奖励'.encode('utf8')]
        for data in bad:
            self.write('estate-pending.txt', data)
            record = self.record(LEGACY_ESTATE)
            self.assertFalse(record.archivable, data)
            self.assertIn('不能在助手内归档', record.refusal)
            self.assertEqual(record_summary(record), '记录文件 estate-pending.txt')
            with self.assertRaises(PendingArchiveError):
                self.archive(record)
            self.assertEqual((self.dir / 'estate-pending.txt').read_bytes(), data)

    def test_record_times_must_be_real_dates_in_the_format_begin_writes(self):
        invalid = ['2026-02-31T12:00:00+08:00', '2026-01-01T35:77:00+99:59', '2026-12-19T20:00+08:00',
                   '2026-12-19T20:00:00.5+08:00', '2026-12-19T20:00:00:00+08:00', '2026-12-19T20:00:00',
                   '2026-12-19T20:00:00Z', '2026-12-19T20:00:00+14:01', '2026-12-19T20:00:00-14:30',
                   '2026-12-19T24:00:00+08:00', '2026-12-19T20:00:60+08:00', '2025-02-29T12:00:00+08:00']
        valid = ['2028-02-29T12:00:00+08:00', '2026-12-19T20:00:00+14:00', '2026-12-19T20:00:00-14:00',
                 '2026-12-19T20:00:00+00:00', '2026-12-19T20:00:00+05:45']
        for value in invalid:
            for field in ('created_at', 'updated_at'):
                self.write('daily-pending.json', daily_record(**{field: value}))
                record = self.record(DAILY)
                self.assertFalse(record.archivable, (field, value))
                self.assertEqual(record.created_at, '' if field == 'created_at' else '2026-12-19T20:00:00+08:00')
        for value in valid:
            self.write('daily-pending.json', daily_record(created_at=value, updated_at=value))
            record = self.record(DAILY)
            self.assertTrue(record.archivable, value)
            self.assertEqual(record.created_at, value)
        # begin 和 mark_uncertain 实际写出的时间可核对
        self.reset_records()
        token = self.journal.begin(plan())
        self.journal.mark_uncertain(token, 'x')
        self.assertTrue(self.record(DAILY).archivable)

    def reset_records(self):
        for path in self.dir.glob('daily-pending*.json'):
            path.unlink()

    def test_json_record_missing_or_malformed_fields_is_read_only(self):
        minimal = {'module_id': 'mail', 'action_id': 'mail_all', 'token': 'mail:mail_all:', 'created_at': 'invalid'}
        full = daily_record()
        cases = [minimal, {**minimal, 'created_at': '2026-12-19T20:00:00+08:00', 'token': 'mail:mail_all:1'}]
        for key in ('token', 'target_key', 'expected_page', 'expected_effect', 'created_at', 'uncertain'):
            cases.append({k: v for k, v in full.items() if k != key})
        cases += [{**full, 'uncertain': None}, {**full, 'expected_effect': 3}, {**full, 'token': 'mail:mail-1:'},
                  {**full, 'token': 'mail:mail-1:12x'}, {**full, 'target_key': ''}, {**full, 'extra': 1},
                  {**full, 'updated_at': 'yesterday'}, {**full, 'overlay_close_attempted': 'yes'}]
        for case in cases:
            data = self.write('daily-pending.json', case)
            record = self.record(DAILY)
            self.assertFalse(record.archivable, case)
            self.assertTrue(record.refusal)
            with self.assertRaises(PendingArchiveError):
                self.archive(record)
            self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), data)
        # mark_uncertain / reserve_overlay_close 写出的后续字段仍可核对。
        self.write('daily-pending.json', {**full, 'updated_at': '2026-12-19T20:01:00+08:00',
                                          'overlay_close_attempted': True})
        self.assertTrue(self.record(DAILY).archivable)
        self.assertEqual(self.archived(), [])

    def test_scoped_journal_is_rejected_for_listing(self):
        with self.assertRaises(ValueError):
            list_pending_records(self.journal.coffee_reward())

    def test_empty_directory_lists_nothing(self):
        self.assertEqual(list_pending_records(self.journal), [])


class ArchiveTests(Fixture):
    def test_confirmed_archive_moves_only_that_record_and_keeps_content(self):
        files = self.write_all()
        record = self.record(DAILY)
        result = self.archive(record)
        self.assertFalse((self.dir / 'daily-pending.json').exists())
        names = self.archived()
        self.assertEqual(names, sorted([result.archived_name, result.result_name]))
        self.assertTrue(result.archived_name.startswith('daily-pending-'))
        self.assertEqual((self.dir / ARCHIVE_DIR_NAME / result.archived_name).read_bytes(),
                         files['daily-pending.json'])
        meta = json.loads((self.dir / ARCHIVE_DIR_NAME / result.result_name).read_text(encoding='utf8'))
        self.assertEqual(meta['status'], '已归档')
        self.assertEqual(meta['sha256'], hashlib.sha256(files['daily-pending.json']).hexdigest())
        self.assertEqual((meta['original_file'], meta['archived_file']), ('daily-pending.json', result.archived_name))
        self.assertIn('不代表游戏到账', meta['note'])
        self.assertNotIn(self.tmp.name, json.dumps(meta, ensure_ascii=False))
        # 其他三类记录原样保留，保护不变。
        for name in ('daily-pending-coffee.json', 'daily-pending-vine-shop.json', 'estate-pending.txt'):
            self.assertEqual((self.dir / name).read_bytes(), files[name])
        self.assertTrue(self.journal.has_pending())  # 旧地产记录仍阻止
        self.assertTrue(self.journal.coffee_reward().has_pending())
        self.assertTrue(self.journal.vine_shop().has_pending())

    def test_each_kind_archives_independently(self):
        files = self.write_all()
        for kind, name in ((COFFEE, 'daily-pending-coffee.json'), (VINE_SHOP, 'daily-pending-vine-shop.json'),
                           (LEGACY_ESTATE, 'estate-pending.txt'), (DAILY, 'daily-pending.json')):
            others = {n: d for n, d in self.tree().items() if n in files and n != name}
            self.archive(self.record(kind))
            self.assertFalse((self.dir / name).exists())
            for other, data in others.items():
                self.assertEqual((self.dir / other).read_bytes(), data)
        self.assertEqual(len(self.archived()), 8)
        self.assertFalse(self.journal.has_pending())
        self.assertFalse(self.journal.coffee_reward().has_pending())

    def test_archive_requires_explicit_true_confirmation(self):
        self.write_all()
        before = self.tree()
        for value in (False, None, 1, 'yes'):
            with self.assertRaises(PendingArchiveError):
                self.archive(self.record(DAILY), confirmed=value)
        self.assertEqual(self.tree(), before)

    def test_second_archive_of_same_snapshot_is_refused(self):
        self.write_all()
        record = self.record(DAILY)
        self.archive(record)
        after = self.tree()
        with self.assertRaisesRegex(PendingArchiveError, '不存在'):
            self.archive(record)
        self.assertEqual(self.tree(), after)

    def test_replaced_record_is_refused_even_with_old_snapshot(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        replaced = self.write('daily-pending.json', daily_record(token='mail:mail-1:99', uncertain=''))
        with self.assertRaisesRegex(PendingArchiveError, '变化'):
            self.archive(record)
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), replaced)
        self.assertEqual(self.archived(), [])

    def test_archive_then_new_begin_writes_fresh_record_that_blocks_again(self):
        self.write('daily-pending.json', daily_record())
        old = self.record(DAILY)
        self.archive(old)
        self.assertFalse(self.journal.has_pending())
        token = self.journal.begin(plan())
        self.assertTrue(self.journal.has_pending())
        with self.assertRaises(PendingArchiveError):
            self.archive(old)  # 旧快照不能归档新记录
        self.assertEqual(json.loads((self.dir / 'daily-pending.json').read_text(encoding='utf8'))['token'], token)
        with self.assertRaises(PendingOperationError):
            self.journal.begin(plan())

    def test_mismatched_kind_and_file_is_refused(self):
        self.write_all()
        record = self.record(DAILY)
        forged = PendingRecord(COFFEE, record.file_name, record.digest, record.operation, record.created_at,
                               record.status, True)
        before = self.tree()
        with self.assertRaisesRegex(PendingArchiveError, '不符'):
            self.archive(forged)
        self.assertEqual(self.tree(), before)

    def test_running_task_holding_window_lease_blocks_archive(self):
        self.write_all()
        before = self.tree()
        lease = self.leases.acquire()
        try:
            with self.assertRaisesRegex(PendingArchiveError, '正在操作'):
                self.archive(self.record(DAILY))
        finally:
            lease.release()
        self.assertEqual(self.tree(), before)
        self.archive(self.record(DAILY))  # 租约释放后可以归档，且归档本身会释放租约
        self.leases.acquire().release()

    def test_result_write_failure_keeps_record_in_place(self):
        self.write_all()
        before = self.tree()
        with patch('src.daily_flow.journal._write_new', side_effect=PermissionError('denied')):
            with self.assertRaisesRegex(PendingArchiveError, '原记录保留'):
                self.archive(self.record(DAILY))
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(ARCHIVE_DIR_NAME)}, before)
        self.leases.acquire().release()

    def result_meta(self):
        [name] = [n for n in self.archived() if n.endswith('.result.json')]
        return json.loads((self.dir / ARCHIVE_DIR_NAME / name).read_text(encoding='utf8'))

    def test_rename_failure_keeps_record_and_marks_result(self):
        files = self.write_all()
        with patch.object(Path, 'rename', side_effect=PermissionError('locked')):
            with self.assertRaisesRegex(PendingArchiveError, '原记录保留在原位，保护仍有效'):
                self.archive(self.record(DAILY))
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), files['daily-pending.json'])
        self.assertIn('未归档', self.result_meta()['status'])
        self.assertTrue(self.journal.has_pending())

    def test_final_result_write_failure_is_reported_and_keeps_protection_after_restart(self):
        files = self.write_all()
        record = self.record(DAILY)
        with patch('src.daily_flow.journal._write_new', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(PendingArchiveError, '无法写入归档结果.*保护仍有效'):
                self.archive(record)
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), files['daily-pending.json'])
        restarted = ActionJournal(self.dir / 'daily-pending.json', self.dir / 'estate-pending.txt')
        (self.dir / 'estate-pending.txt').unlink()  # 只看日常记录本身是否仍阻止
        self.assertTrue(restarted.has_pending())
        with self.assertRaises(PendingOperationError):
            restarted.begin(plan())
        self.assertFalse(any(n.endswith('.result.json') for n in self.archived()))
        self.leases.acquire().release()

    def test_status_rewrite_failure_cannot_turn_success_into_false_report(self):
        # 成功路径上结果文件只写一次（写完才移出原记录），之后不再改写，所以改写失败不会留下「归档中」。
        self.write_all()
        with patch('src.daily_flow.journal._replace_json', side_effect=OSError('disk full')):
            result = self.archive(self.record(DAILY))
        self.assertEqual(self.result_meta()['status'], '已归档')
        self.assertFalse((self.dir / 'daily-pending.json').exists())
        self.assertEqual(sorted(self.archived()), sorted([result.archived_name, result.result_name]))

    def test_crash_between_result_and_move_leaves_protection(self):
        files = self.write_all()

        class Crash(BaseException):
            pass

        with patch.object(Path, 'rename', side_effect=Crash()):
            with self.assertRaises(Crash):
                self.archive(self.record(DAILY))
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), files['daily-pending.json'])
        self.assertIn('移出未完成，保护仍有效', self.result_meta()['status_note'])
        self.assertTrue(self.journal.has_pending())
        self.assertTrue(self.record(DAILY).archivable)  # 重启后仍列出，可再次核对
        self.leases.acquire().release()  # 异常退出也释放租约

    def test_record_swapped_during_move_is_put_back_and_not_acknowledged(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        swapped = json.dumps(daily_record(token='mail:mail-1:7')).encode()
        real_rename = Path.rename

        def swap_then_rename(path, target):
            if path.name == 'daily-pending.json':
                path.write_bytes(swapped)
            return real_rename(path, target)

        with patch.object(Path, 'rename', swap_then_rename):
            with self.assertRaisesRegex(PendingArchiveError, '已放回原位，保护仍有效'):
                self.archive(record)
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), swapped)
        self.assertIn('已撤回', self.result_meta()['status'])
        self.assertTrue(self.journal.has_pending())

    def test_archive_never_confirms_begins_or_touches_temp_files(self):
        self.write_all()
        (self.dir / 'daily-pending.json.tmp').write_text('partial', encoding='utf8')
        with patch.object(ActionJournal, 'confirm', side_effect=AssertionError('confirm')), \
                patch.object(ActionJournal, 'begin', side_effect=AssertionError('begin')), \
                patch.object(ActionJournal, 'withdraw_unsent', side_effect=AssertionError('withdraw')):
            self.archive(self.record(DAILY))
        self.assertEqual((self.dir / 'daily-pending.json.tmp').read_text(encoding='utf8'), 'partial')

    @unittest.skipIf(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0), '需要非 root 的 POSIX 权限')
    def test_read_only_directory_refuses_without_losing_record(self):
        files = self.write_all()
        (self.dir / ARCHIVE_DIR_NAME).mkdir()
        os.chmod(self.dir / ARCHIVE_DIR_NAME, 0o500)
        self.addCleanup(os.chmod, self.dir / ARCHIVE_DIR_NAME, 0o700)
        with self.assertRaises(PendingArchiveError):
            self.archive(self.record(DAILY))
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), files['daily-pending.json'])


class RealRecordTests(Fixture):
    """用各模块真实写入的 ActionPlan 经 ActionJournal 落盘，确认可核对、提示按动作区分，且只有单类记录时也能列出。"""

    PLANS = {
        # (作用域, ActionPlan 参数) 取自各模块源码中的实际调用
        'mail': (None, ('mail', 'mail-1', 'mail', 'mail_all', '等待界面回执')),
        'signin': (None, ('signin', 'signin-2', 'signin', 'signin_claim', '等待界面回执')),
        'training_reward': (None, ('training', 'training_reward', 'reward', 'training_confirm', '核对')),
        'training_restart': (None, ('training', 'training_restart', 'result', 'training_retry', '续战')),
        'riding': (None, ('riding', 'riding_reward', 'result', 'riding_claim', '行程')),
        'vine_reward': (None, ('vine', 'vine_reward', 'result', 'vine_claim', '整局')),
        'coffee': ('coffee_reward', ('coffee', 'coffee_reward', 'result', 'coffee_claim', '行程')),
        'vine_upgrade': ('vine_shop', ('vine', 'shop_upgrade', 'shop', 'vine_upgrade', '线索')),
        'vine_sell': ('vine_shop', ('vine', 'shop_sell', 'shop', 'vine_sell', '出售')),
    }

    def begin(self, name, uncertain=False):
        scope, args = self.PLANS[name]
        journal = getattr(self.journal, scope)() if scope else self.journal
        token = journal.begin(ActionPlan(*args, mutating=True))
        if uncertain:
            journal.mark_uncertain(token, '发送异常：RuntimeError')
        return token

    def only_record(self):
        [record] = list_pending_records(self.journal)
        return record

    def test_every_real_record_kind_is_listed_alone_and_archivable(self):
        expected_kind = {'coffee': COFFEE, 'vine_upgrade': VINE_SHOP, 'vine_sell': VINE_SHOP}
        for name in self.PLANS:
            with self.subTest(name):
                self.begin(name, uncertain=name in ('riding', 'coffee'))
                record = self.only_record()
                self.assertEqual(record.kind, expected_kind.get(name, DAILY))
                self.assertTrue(record.archivable, record.refusal)
                self.archive(record)
                self.assertEqual(list_pending_records(self.journal), [])

    def test_overlay_close_continuation_record_is_archivable(self):
        token = self.begin('mail')
        self.journal.reserve_overlay_close(token, 'mail')
        self.assertTrue(self.only_record().archivable)

    def test_hints_follow_the_action_not_just_the_module(self):
        hints = {}
        for name in self.PLANS:
            self.begin(name)
            hints[name] = self.only_record().check_hint()
            self.archive(self.only_record())
        self.assertIn('整局结算', hints['vine_reward'])
        self.assertNotIn('商店', hints['vine_reward'])
        self.assertNotIn('秘密线索', hints['vine_reward'])
        self.assertIn('商店', hints['vine_upgrade'])
        self.assertIn('出售', hints['vine_sell'])
        self.assertIn('续战', hints['training_restart'])
        self.assertNotIn('续战', hints['training_reward'])
        self.assertIn('20', hints['coffee'])
        self.assertIn('骑术', hints['riding'])
        self.assertIn('邮箱', hints['mail'])
        self.assertIn('签到', hints['signin'])
        self.assertEqual(len(set(hints.values())), len(hints))


class ArchiveFailureTests(Fixture):
    """复核不符且放回失败等双重故障：必须保持保护（fail closed）并明确说明。"""

    def swap_and_block_put_back(self, swap=True):
        from contextlib import ExitStack
        real_rename = Path.rename

        def rename(path, target):
            if path.name == 'daily-pending.json' and swap:
                path.write_bytes(b'{"swapped": 1}')
            return real_rename(path, target)
        stack = ExitStack()
        stack.enter_context(patch.object(Path, 'rename', rename))
        stack.enter_context(patch('src.daily_flow.journal.os.link', side_effect=PermissionError('locked')))  # 放回失败
        return stack

    def meta(self, result_name=None):
        [name] = [n for n in self.archived() if n.endswith('.result.json')]
        return json.loads((self.dir / ARCHIVE_DIR_NAME / name).read_text(encoding='utf8'))

    def training_bytes(self):
        return json.dumps({'token': 'training:training_reward:1766000000000000009', 'module_id': 'training',
                           'action_id': 'training_reward', 'target_key': 'training_confirm',
                           'expected_page': 'reward', 'expected_effect': '核对', 'created_at': '2026-12-19T23:00:00+08:00',
                           'uncertain': ''}).encode()

    def swap_with(self, data, block_link=True):
        from contextlib import ExitStack
        real_rename = Path.rename

        def rename(path, target):
            if path.name == 'daily-pending.json' and '.released' in Path(target).name:
                path.write_bytes(data)
            return real_rename(path, target)
        stack = ExitStack()
        stack.enter_context(patch.object(Path, 'rename', rename))
        if block_link:
            stack.enter_context(patch('src.daily_flow.journal.os.link', side_effect=PermissionError('locked')))
        return stack

    def assert_globally_blocked_after_restart(self):
        restarted = ActionJournal(self.dir / 'daily-pending.json', self.dir / 'estate-pending.txt')
        for _ in range(2):  # 第一次读取可能触发旧记录迁移，迁移后也必须仍然阻止
            self.assertTrue(restarted.has_pending())
        with self.assertRaises(PendingOperationError):
            restarted.begin(plan())
        with self.assertRaises(PendingOperationError):
            restarted.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', 'x',
                                                       mutating=True))
        self.assertTrue(restarted.vine_shop().has_pending())
        from src.daily_flow.report import pending_summary
        summary = pending_summary(restarted.pending_message())
        self.assertIsNotNone(summary)
        self.assertRegex(summary, '记录文件 daily-pending-(blocked|archiving)-')
        self.assertNotIn(self.tmp.name, summary)
        return restarted

    def test_codex_p1_unmigrated_coffee_record_replaced_and_link_fails_keeps_global_block(self):
        # daily-pending.json 中还没迁移的咖啡记录在移出瞬间被替换成历练领奖记录，且 os.link 放回失败。
        self.write('daily-pending.json', coffee_record())
        record = self.record(DAILY)
        with self.swap_with(self.training_bytes()):
            with self.assertRaisesRegex(PendingArchiveError, '保护'):
                self.archive(record)
        restarted = self.assert_globally_blocked_after_restart()
        [released] = [n for n in self.archived() if '.released' in n]
        self.assertEqual((self.dir / ARCHIVE_DIR_NAME / released).read_bytes(), self.training_bytes())
        blockers = [r for r in list_pending_records(restarted) if r.kind == BLOCKER]
        self.assertEqual(len(blockers), 1)
        self.assertFalse(blockers[0].archivable)
        self.assertIn(released, blockers[0].refusal)
        self.assertNotIn(self.tmp.name, blockers[0].refusal + record_summary(blockers[0]))
        self.assertIn('daily-pending-blocked', restarted.pending_message())

    def test_new_migratable_record_at_original_place_still_leaves_global_block(self):
        # 原位出现的新记录本身会被迁走（咖啡记录），被替换的未核对内容只在 pending-archive。
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        real_rename = Path.rename
        coffee = json.dumps(coffee_record()).encode()

        def rename(path, target):
            if path.name == 'daily-pending.json' and '.released' in Path(target).name:
                path.write_bytes(self.training_bytes())
                result = real_rename(path, target)
                path.write_bytes(coffee)
                return result
            return real_rename(path, target)

        with patch.object(Path, 'rename', rename):
            with self.assertRaisesRegex(PendingArchiveError, '保护'):
                self.archive(record)
        self.assert_globally_blocked_after_restart()

    def test_unreadable_released_file_with_failed_link_leaves_global_block(self):
        self.write('daily-pending.json', coffee_record())
        record = self.record(DAILY)
        with self.swap_with(json.dumps(coffee_record()).encode(), block_link=True), released_unreadable():
            with self.assertRaisesRegex(PendingArchiveError, '保护'):
                self.archive(record)
        self.assert_globally_blocked_after_restart()

    def test_put_back_of_exact_replacement_needs_no_blocker(self):
        # 放回的就是原位当时的内容（同一文件），不写额外的保护记录。
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        with self.swap_with(self.training_bytes(), block_link=False):
            with self.assertRaisesRegex(PendingArchiveError, '已放回原位'):
                self.archive(record)
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), self.training_bytes())
        self.assertEqual([r.kind for r in list_pending_records(self.journal)], [DAILY])

    def test_swap_and_failed_put_back_writes_global_blocker(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        with self.swap_and_block_put_back():
            with self.assertRaisesRegex(PendingArchiveError, '已写入保护记录.*保护仍有效'):
                self.archive(record)
        self.assertFalse((self.dir / 'daily-pending.json').exists())  # 不再原位重建可能被迁走的旧内容
        self.assert_globally_blocked_after_restart()
        self.assertIn('已写入保护记录', self.meta()['status'])
        [moved] = [n for n in self.archived() if '.released' in n]
        self.assertEqual((self.dir / ARCHIVE_DIR_NAME / moved).read_bytes(), b'{"swapped": 1}')

    def test_unreadable_moved_file_and_failed_put_back_keeps_protection(self):
        original = self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        with self.swap_and_block_put_back(swap=False), released_unreadable():
            with self.assertRaisesRegex(PendingArchiveError, '保护仍有效'):
                self.archive(record)
        self.assert_globally_blocked_after_restart()
        self.assertEqual([r.kind for r in list_pending_records(self.journal)], [BLOCKER])

    def test_blocker_write_failure_keeps_guard_blocking(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        real_open = Path.open

        def open_(path, mode='r', *args, **kwargs):
            if path.parent == self.dir and '-blocked-' in path.name and 'x' in mode:
                raise PermissionError('read-only')  # 保护记录写不了
            return real_open(path, mode, *args, **kwargs)

        with self.swap_and_block_put_back(), patch.object(Path, 'open', open_):
            with self.assertRaisesRegex(PendingArchiveError, '保护记录也无法写入.*归档进行中标记.*仍保留') as caught:
                self.archive(record)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertIn('归档进行中标记', self.meta()['status'])
        self.assert_globally_blocked_after_restart()
        self.assertEqual([r.kind for r in list_pending_records(self.journal)], [BLOCKER])

    def test_new_record_at_original_place_is_not_overwritten(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        real_rename = Path.rename

        def rename(path, target):
            if path.name == 'daily-pending.json':
                path.write_bytes(b'{"swapped": 1}')
                result = real_rename(path, target)
                path.write_bytes(b'{"newer": 1}')
                return result
            return real_rename(path, target)

        with patch.object(Path, 'rename', rename):
            with self.assertRaisesRegex(PendingArchiveError, '已写入保护记录'):
                self.archive(record)
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), b'{"newer": 1}')
        self.assertEqual(sorted(r.kind for r in list_pending_records(self.journal)), [BLOCKER, DAILY])

    def test_migration_race_reports_where_record_went(self):
        self.write('daily-pending.json', coffee_record())
        record = self.record(DAILY)
        real_rename = Path.rename

        def rename(path, target):
            if ARCHIVE_DIR_NAME in Path(target).parts and path.name == 'daily-pending.json':
                self.journal.has_pending()  # 任务线程不持租约的迁移恰好发生
            return real_rename(path, target)

        with patch.object(Path, 'rename', rename):
            with self.assertRaisesRegex(PendingArchiveError, '已被移走.*刷新列表'):
                self.archive(record)
        self.assertTrue((self.dir / 'daily-pending-coffee.json').exists())
        status = self.meta()['status']
        self.assertIn('已被移走', status)
        self.assertNotIn('原位', status)
        self.assertEqual([r.kind for r in list_pending_records(self.journal)], [COFFEE])

    def test_default_lease_manager_is_used_when_none_given(self):
        from src.daily_flow.actions import acquire_window_lease
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        lease = acquire_window_lease()
        try:
            with self.assertRaisesRegex(PendingArchiveError, '正在操作'):
                archive_pending_record(record, confirmed=True, journal=self.journal)
        finally:
            lease.release()
        self.assertTrue((self.dir / 'daily-pending.json').exists())
        archive_pending_record(record, confirmed=True, journal=self.journal)
        self.assertFalse(self.journal.has_pending())
        acquire_window_lease().release()


class Kill(BaseException):
    """模拟进程在某一步被杀：不经过任何 except/finally 之外的清理。"""


class CrashSafetyTests(Fixture):
    """归档进行中进程被杀：重启后凡有未核对记录都必须阻止，已完成的归档不能被永久锁住。"""

    PRE_MOVE = ('verified', 'copy_written', 'result_written', 'guard_tmp_written', 'guard_written')
    POST_MOVE = ('moved', 'checked', 'duplicate_removed', 'guard_released')

    def reset(self):
        import shutil
        shutil.rmtree(self.dir)
        self.dir.mkdir()

    def kill_at(self, step):
        def point(name):
            if name == step:
                raise Kill(name)
        return patch('src.daily_flow.journal._crash_point', side_effect=point)

    def restarted(self):
        return ActionJournal(self.dir / 'daily-pending.json', self.dir / 'estate-pending.txt')

    def training_bytes(self):
        return json.dumps({'token': 'training:training_reward:1766000000000000009', 'module_id': 'training',
                           'action_id': 'training_reward', 'target_key': 'training_confirm',
                           'expected_page': 'reward', 'expected_effect': '核对', 'created_at': '2026-12-19T23:00:00+08:00',
                           'uncertain': ''}).encode()

    def assert_blocked(self, journal, everywhere=True):
        for _ in range(2):
            self.assertTrue(journal.has_pending())
        with self.assertRaises(PendingOperationError):
            journal.begin(plan())
        self.assertTrue(list_pending_records(journal))
        if not everywhere:  # 原位记录按平时规则只阻止它所在的作用域
            return
        with self.assertRaises(PendingOperationError):
            journal.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', 'x',
                                                     mutating=True))
        self.assertTrue(journal.vine_shop().has_pending())
        self.assertTrue(list_pending_records(journal))

    def test_maintainer_repro_kill_right_after_swapped_move(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        real_rename = Path.rename
        training = self.training_bytes()

        def rename(path, target):
            if path.name == 'daily-pending.json' and '.released' in Path(target).name:
                path.write_bytes(training)
                real_rename(path, target)
                raise Kill('killed after move')
            return real_rename(path, target)

        with patch.object(Path, 'rename', rename):
            with self.assertRaises(Kill):
                self.archive(record)
        journal = self.restarted()
        self.assert_blocked(journal)
        [entry] = list_pending_records(journal)
        self.assertEqual(entry.kind, BLOCKER)
        self.assertFalse(entry.archivable)
        [released] = [n for n in self.archived() if '.released' in n]
        self.assertIn(released, entry.refusal)
        self.assertEqual((self.dir / ARCHIVE_DIR_NAME / released).read_bytes(), training)

    def test_kill_at_every_step_of_a_normal_archive(self):
        # 固定时钟：中断后立刻重试会拿到同一时间戳（Windows CI 上 copy_written 曾因此偶发失败）。
        with pinned_clock():
            self.kill_at_every_step_of_a_normal_archive()

    def test_kill_at_every_step_of_a_normal_archive_with_real_clock(self):
        self.kill_at_every_step_of_a_normal_archive()

    def kill_at_every_step_of_a_normal_archive(self):
        for step in self.PRE_MOVE + self.POST_MOVE:
            with self.subTest(step):
                self.reset()
                self.write('daily-pending.json', daily_record())
                with self.kill_at(step), self.assertRaises(Kill):
                    self.archive(self.record(DAILY))
                journal = self.restarted()
                if step in self.PRE_MOVE:
                    self.assert_blocked(journal, everywhere=False)
                    self.assertFalse(journal.coffee_reward().has_pending())  # 已解决的标记不阻止其他作用域
                    [entry] = list_pending_records(journal)
                    self.assertEqual(entry.kind, DAILY)  # 原记录仍在原位，可重新核对归档
                    self.archive(entry)
                else:
                    # 移出的就是核对过的内容：归档已完成，重启后不能被永久锁住。
                    self.assertFalse(journal.has_pending(), step)
                    self.assertEqual(list_pending_records(journal), [])
                    journal.begin(plan())
                    self.assertTrue(journal.has_pending())
                    self.archive(self.record(DAILY))  # 下一次归档顺带清理已解决的标记
                self.assertFalse(self.restarted().has_pending(), step)
                self.assertEqual([p.name for p in self.dir.glob('*-archiving-*')], [], step)

    def test_kill_at_every_step_after_a_swapped_move_keeps_blocking(self):
        training = self.training_bytes()
        steps = (('moved', True), ('moved', False), ('put_back', False), ('blocker_written', True))
        for step, block_link in steps:
            with self.subTest(step=step, block_link=block_link):
                self.reset()
                self.write('daily-pending.json', coffee_record())  # 未迁移、会被迁走的记录
                record = self.record(DAILY)
                real_rename = Path.rename

                def rename(path, target):
                    if path.name == 'daily-pending.json' and '.released' in Path(target).name:
                        path.write_bytes(training)
                    return real_rename(path, target)

                with patch.object(Path, 'rename', rename), self.kill_at(step), self.assertRaises(Kill):
                    if block_link:
                        with patch('src.daily_flow.journal.os.link', side_effect=PermissionError('locked')):
                            self.archive(record)
                    else:
                        self.archive(record)
                # 已原样放回时原位记录按平时规则阻止；其余情况由标记或保护记录在所有作用域阻止。
                self.assert_blocked(self.restarted(), everywhere=step != 'put_back')

    def test_kill_after_move_with_unreadable_moved_file_keeps_blocking(self):
        # 杀毒软件等在重启后锁住移出的文件：无法复核就不能当作已完成。
        self.write('daily-pending.json', daily_record())
        with self.kill_at('moved'), self.assertRaises(Kill):
            self.archive(self.record(DAILY))
        with released_unreadable():
            self.assert_blocked(self.restarted())
        self.assertFalse(self.restarted().has_pending())  # 解锁后可复核，归档已完成

    def test_guard_that_does_not_read_back_aborts_before_moving(self):
        files = self.write_all()
        real_replace, real_link = os.replace, os.link

        def corrupt_after(real):
            def publish(src, dst, *args, **kwargs):
                real(src, dst, *args, **kwargs)
                if '-archiving-' in str(dst):
                    Path(dst).write_text('{"kind": "archive_guard"}', encoding='utf8')  # 同一文件，内容与写入的不一致
            return publish

        with patch('src.daily_flow.journal.os.replace', corrupt_after(real_replace)), \
                patch('src.daily_flow.journal.os.link', corrupt_after(real_link)):
            with self.assertRaisesRegex(PendingArchiveError, '标记复核不一致.*原记录保留在原位'):
                self.archive(self.record(DAILY))
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), files['daily-pending.json'])
        self.assertFalse([n for n in self.archived() if '.released' in n])
        self.assertEqual(list(self.dir.glob('*-archiving-*.json')), [])  # 中止时移走无效标记，不额外锁住
        self.assertEqual(sorted(r.kind for r in list_pending_records(self.restarted())),
                         sorted([DAILY, COFFEE, VINE_SHOP, LEGACY_ESTATE]))

    def test_partial_guard_file_blocks(self):
        (self.dir / 'daily-pending-archiving-20261220-000000-000000001.json').write_bytes(b'{"kind": "archive_gu')
        journal = self.restarted()
        self.assert_blocked(journal)
        [entry] = list_pending_records(journal)
        self.assertEqual(entry.kind, BLOCKER)
        self.assertFalse(entry.archivable)

    def test_duplicate_or_guard_cleanup_failure_neither_locks_forever_nor_falsely_releases(self):
        for pattern in ('.released', '-archiving-'):
            with self.subTest(pattern):
                self.reset()
                self.write('daily-pending.json', daily_record())
                real_unlink = Path.unlink

                def unlink(path, *args, **kwargs):
                    if pattern in path.name:
                        raise PermissionError('locked by scanner')
                    return real_unlink(path, *args, **kwargs)

                with patch.object(Path, 'unlink', unlink):
                    self.archive(self.record(DAILY))
                journal = self.restarted()
                self.assertFalse(journal.has_pending())
                journal.begin(plan())  # 不会永久锁住
                (self.dir / 'daily-pending.json').unlink()
                leftovers = [p for p in (self.dir / ARCHIVE_DIR_NAME).glob('*.released.json')]
                if pattern == '.released':
                    [left] = leftovers
                    left.write_bytes(self.training_bytes())  # 遗留副本之后被改动：不能当作已解决
                    self.assert_blocked(self.restarted())
                else:
                    self.assertEqual(leftovers, [])


class NameCollisionTests(Fixture):
    """归档文件名带时间戳；时钟精度粗或中断后立即重试时可能重名。重名时换名，绝不覆盖已有文件。"""

    def tree_bytes(self):
        return {str(p.relative_to(self.dir)): p.read_bytes() for p in self.dir.rglob('*') if p.is_file()}

    def test_maintainer_repro_retry_after_kill_with_same_timestamp(self):
        self.write('daily-pending.json', daily_record())
        with pinned_clock():
            with CrashSafetyTests.kill_at(self, 'copy_written'), self.assertRaises(Kill):
                self.archive(self.record(DAILY))
            before = self.tree_bytes()
            result = self.archive(self.record(DAILY))  # 同一时间戳立即重试
        after = self.tree_bytes()
        for name, data in before.items():  # 中断留下的副本原样保留
            if name != 'daily-pending.json':
                self.assertEqual(after[name], data, name)
        self.assertNotIn(f'{ARCHIVE_DIR_NAME}/{result.archived_name}', before)
        self.assertFalse(CrashSafetyTests.restarted(self).has_pending())

    def test_repeated_archives_within_one_clock_tick_get_distinct_names(self):
        names = []
        with pinned_clock():
            for index in range(5):
                self.write('daily-pending.json', daily_record(token=f'mail:mail-1:{index + 1}'))
                result = self.archive(self.record(DAILY))
                names += [result.archived_name, result.result_name]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(len([n for n in self.archived() if n.endswith('.result.json')]), 5)

    def test_unavoidable_collision_refuses_without_overwriting_anything(self):
        # 连随机后缀也固定住：每次候选名都已存在。必须拒绝，原记录和已有归档文件逐字节不变。
        self.write('daily-pending.json', daily_record())
        from src.daily_flow import journal as J
        with pinned_clock(), patch.object(J, '_name_suffix', return_value='fixed'):
            with CrashSafetyTests.kill_at(self, 'guard_written'), self.assertRaises(Kill):
                self.archive(self.record(DAILY))
            # 把移出用的名字也占上：所有候选名都冲突
            for path in list((self.dir / ARCHIVE_DIR_NAME).iterdir()):
                if path.name.endswith('.result.json'):
                    occupied = path.with_name(path.name.replace('.result.json', '.released.json'))
                    occupied.write_bytes(b'occupied')
            before = self.tree_bytes()
            with self.assertRaisesRegex(PendingArchiveError, '文件名冲突.*原记录保留在原位'):
                self.archive(self.record(DAILY))
        self.assertEqual(self.tree_bytes(), before)
        self.assertTrue(CrashSafetyTests.restarted(self).has_pending())

    def test_released_name_taken_after_selection_is_not_overwritten(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        from src.daily_flow import journal as J

        def occupy(step):
            if step == 'guard_written':
                [result] = [p for p in (self.dir / ARCHIVE_DIR_NAME).iterdir() if p.name.endswith('.result.json')]
                result.with_name(result.name.replace('.result.json', '.released.json')).write_bytes(b'other')

        with patch.object(J, '_crash_point', side_effect=occupy):
            with self.assertRaisesRegex(PendingArchiveError, '文件名冲突.*原记录保留在原位'):
                self.archive(record)
        [other] = [p for p in (self.dir / ARCHIVE_DIR_NAME).iterdir() if '.released' in p.name]
        self.assertEqual(other.read_bytes(), b'other')
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), json.dumps(daily_record(),
                         ensure_ascii=False, indent=2).encode('utf8'))
        self.assertEqual(list(self.dir.glob('*-archiving-*')), [])

    def test_guard_and_blocker_names_never_overwrite_existing_files(self):
        from src.daily_flow import journal as J
        self.write('daily-pending.json', daily_record())
        with pinned_clock(), patch.object(J, '_name_suffix', return_value='fixed'):
            stamp_guard = self.dir / 'daily-pending-archiving-20261221-080000-123456789-fixed.json'
            stamp_blocker = self.dir / 'daily-pending-blocked-20261221-080000-123456789-fixed.json'
            stamp_guard.write_bytes(b'{"existing": "guard"}')
            stamp_blocker.write_bytes(b'{"existing": "blocker"}')
            blocker = J._write_blocker(self.journal, Path('x.released.json'), Path('x.result.json'))
            self.assertIsNone(blocker)  # 只剩冲突名：不写，不覆盖
            with self.assertRaises(PendingArchiveError):
                self.archive(self.record(DAILY))
        self.assertEqual(stamp_guard.read_bytes(), b'{"existing": "guard"}')
        self.assertEqual(stamp_blocker.read_bytes(), b'{"existing": "blocker"}')
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), json.dumps(daily_record(),
                         ensure_ascii=False, indent=2).encode('utf8'))


class CollisionReviewTests(Fixture):
    """aa63c36 独立复核：标记写失败、Windows 改名竞态、标记发布时的覆盖与归属。"""

    def result_meta(self):
        [name] = [p for p in (self.dir / ARCHIVE_DIR_NAME).iterdir() if p.name.endswith('.result.json')]
        return json.loads(name.read_text(encoding='utf8'))

    def test_guard_write_failure_marks_result_not_archived(self):
        self.write('daily-pending.json', daily_record())
        from src.daily_flow import journal as J
        real_write = J._write_new

        def write(path, payload):
            if path.name.endswith('.json.tmp'):
                raise PermissionError('denied')
            return real_write(path, payload)

        with patch.object(J, '_write_new', write):
            with self.assertRaisesRegex(PendingArchiveError, '原记录保留在原位'):
                self.archive(self.record(DAILY))
        meta = self.result_meta()
        self.assertTrue(meta['status'].startswith('未归档'), meta['status'])
        self.assertNotIn(meta['sha256'], J._verified_archive_hashes(self.dir / ARCHIVE_DIR_NAME))
        self.assertTrue((self.dir / 'daily-pending.json').exists())

    def test_windows_rename_semantics_race(self):
        # Windows：目标已存在时 rename 报 FileExistsError。移出名在检查之后被别的进程占用。
        self.write('daily-pending.json', daily_record())
        original = (self.dir / 'daily-pending.json').read_bytes()
        real_rename, real_link = Path.rename, os.link

        def occupy(target):
            target = Path(target)
            if target.name.endswith('.released.json') and not target.exists():
                target.write_bytes(b'other-process')

        def win_rename(path, target):
            occupy(target)
            if Path(target).exists():
                raise FileExistsError(str(target))
            return real_rename(path, target)

        def link(src, dst, *args, **kwargs):
            occupy(dst)
            return real_link(src, dst, *args, **kwargs)

        with patch.object(Path, 'rename', win_rename), patch('src.daily_flow.journal.os.link', link):
            with self.assertRaisesRegex(PendingArchiveError, '文件名冲突.*原记录保留在原位'):
                self.archive(self.record(DAILY))
        self.assertEqual((self.dir / 'daily-pending.json').read_bytes(), original)
        [other] = [p for p in (self.dir / ARCHIVE_DIR_NAME).iterdir() if '.released' in p.name]
        self.assertEqual(other.read_bytes(), b'other-process')
        self.assertEqual(list(self.dir.glob('*-blocked-*')), [])  # 不写永久保护记录
        self.assertEqual(list(self.dir.glob('*-archiving-*')), [])
        self.assertTrue(self.result_meta()['status'].startswith('未归档'))
        journal = CrashSafetyTests.restarted(self)
        self.assertTrue(journal.has_pending())
        self.assertFalse(journal.coffee_reward().has_pending())  # 只由原位记录按平时规则阻止

    def test_guard_publish_never_overwrites_a_name_taken_in_the_window(self):
        # 检查之后、发布之前，标记的正式名被别人占用：不能覆盖。
        self.write('daily-pending.json', daily_record())
        from src.daily_flow import journal as J
        name = 'daily-pending-archiving-20261221-080000-123456789-fixed.json'
        foreign = self.dir / name
        real_exists = Path.exists

        def exists(path, *args, **kwargs):
            if path.name == name:
                return False  # 竞态：检查时还不存在
            return real_exists(path, *args, **kwargs)

        foreign.write_bytes(b'{"foreign": true}')
        with pinned_clock(), patch.object(J, '_name_suffix', return_value='fixed'), \
                patch.object(Path, 'exists', exists):
            with self.assertRaises(PendingArchiveError):
                self.archive(self.record(DAILY))
        self.assertEqual(foreign.read_bytes(), b'{"foreign": true}')
        self.assertTrue((self.dir / 'daily-pending.json').exists())

    def test_readback_mismatch_does_not_delete_a_guard_that_is_not_ours(self):
        self.write('daily-pending.json', daily_record())
        real_replace, real_link = os.replace, os.link

        def swap_after(real):
            def publish(src, dst, *args, **kwargs):
                real(src, dst, *args, **kwargs)
                if '-archiving-' in str(dst):
                    other = Path(str(dst) + '.other')
                    other.write_bytes(b'{"kind": "archive_guard", "foreign": true}')
                    real_replace(other, dst)  # 别的文件顶替了这个名字
            return publish

        with patch('src.daily_flow.journal.os.replace', swap_after(real_replace)), \
                patch('src.daily_flow.journal.os.link', swap_after(real_link)):
            with self.assertRaisesRegex(PendingArchiveError, '标记复核不一致'):
                self.archive(self.record(DAILY))
        [guard] = list(self.dir.glob('*-archiving-*.json'))
        self.assertEqual(guard.read_bytes(), b'{"kind": "archive_guard", "foreign": true}')
        self.assertTrue((self.dir / 'daily-pending.json').exists())


class ReviewFaultTests(Fixture):
    """独立复核逐个注入 os/Path 故障后发现的情形（复现脚本见 PR 讨论）。"""

    reset = CrashSafetyTests.reset
    kill_at = CrashSafetyTests.kill_at
    restarted = CrashSafetyTests.restarted
    training_bytes = CrashSafetyTests.training_bytes
    assert_blocked = CrashSafetyTests.assert_blocked

    def coffee_bytes(self):
        return json.dumps(coffee_record()).encode()

    def swap_rename(self, data, then=None):
        real_rename = Path.rename

        def rename(path, target):
            if path.name == 'daily-pending.json' and '.released' in Path(target).name:
                path.write_bytes(data)
                result = real_rename(path, target)
                if then:
                    then()
                return result
            return real_rename(path, target)
        return patch.object(Path, 'rename', rename)

    def raise_(self, error):
        raise error

    def test_rename_that_completes_but_reports_error_keeps_guard_after_swap(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        with self.swap_rename(self.training_bytes(), then=lambda: self.raise_(PermissionError('after move'))):
            with self.assertRaises(PendingArchiveError) as caught:
                self.archive(record)
        self.assertNotIn('已被移走', str(caught.exception))
        self.assertIn('保护仍有效', str(caught.exception))
        self.assert_blocked(self.restarted(), everywhere=False)  # 已放回原位，按原位记录规则阻止
        with patch('src.daily_flow.journal.os.link', side_effect=PermissionError('locked')):
            self.reset()
            self.write('daily-pending.json', daily_record())
            with self.swap_rename(self.training_bytes(), then=lambda: self.raise_(PermissionError('after move'))):
                with self.assertRaises(PendingArchiveError):
                    self.archive(self.record(DAILY))
        self.assert_blocked(self.restarted())  # 放不回时由保护记录在所有作用域阻止

    def test_rename_that_completes_but_reports_error_without_swap_finishes_archive(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        real_rename = Path.rename

        def rename(path, target):
            result = real_rename(path, target)
            if path.name == 'daily-pending.json':
                raise PermissionError('after move')
            return result

        with patch.object(Path, 'rename', rename):
            self.archive(record)  # 移出的就是核对过的内容：归档完成，不误报「已被移走」
        journal = self.restarted()
        self.assertFalse(journal.has_pending())
        self.assertEqual(list_pending_records(journal), [])

    def test_put_back_then_kill_then_record_migrates_and_is_archived_is_not_locked_forever(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        real_link = os.link

        def link_then_kill(src, dst, *args, **kwargs):
            real_link(src, dst)
            if '.released' in str(src):  # 只在放回原位时被杀；发布标记的硬链接照常
                raise Kill('after link')

        with self.swap_rename(self.coffee_bytes()), patch('src.daily_flow.journal.os.link', link_then_kill):
            with self.assertRaises(Kill):
                self.archive(record)
        journal = self.restarted()
        # 重启后第一次读取就把原位的咖啡记录迁到咖啡文件；它在咖啡作用域按平时规则阻止，标记已解决。
        self.assertFalse(journal.has_pending())
        self.assertTrue(journal.coffee_reward().has_pending())
        with patch('src.daily_flow.journal.os.getpid', return_value=os.getpid() + 1):  # 模拟重启后的新进程
            self.archive(self.record(COFFEE))
        journal = self.restarted()
        self.assertFalse(journal.has_pending())
        self.assertFalse(journal.coffee_reward().has_pending())
        self.assertEqual(list_pending_records(journal), [])

    def test_unresolved_unique_content_still_blocks_after_other_records_are_archived(self):
        # 移出的内容与任何记录、任何已完成归档都不同：始终阻止。
        self.write('daily-pending.json', daily_record())
        with self.swap_rename(self.training_bytes()), self.kill_at('moved'), self.assertRaises(Kill):
            self.archive(self.record(DAILY))
        self.write('daily-pending-coffee.json', coffee_record())
        with patch('src.daily_flow.journal.os.getpid', return_value=os.getpid() + 1):
            self.archive(self.record(COFFEE))  # 归档别的记录不解除这条标记
        self.assert_blocked(self.restarted())

    def test_stale_guard_from_other_process_survives_cleanup_while_young(self):
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        other_pid = os.getpid() + 1
        from src.daily_flow import journal as J

        def other_process(step):
            if step == 'guard_written':
                # 另一个进程：不持本进程的租约，也看不到本进程的进行中集合
                with patch('src.daily_flow.journal.os.getpid', return_value=other_pid), \
                        patch.object(J, '_IN_FLIGHT', set()):
                    J._clear_resolved_guards(self.restarted())
            if step == 'moved':
                raise Kill(step)

        with self.swap_rename(self.training_bytes()), \
                patch('src.daily_flow.journal._crash_point', side_effect=other_process):
            with self.assertRaises(Kill):
                self.archive(record)
        self.assert_blocked(self.restarted())

    def test_in_flight_guard_of_this_process_survives_cleanup(self):
        # 复核者复现 3：同一进程绕过租约调用清理（模拟并发），进行中的标记不能被当作已解决删掉。
        self.write('daily-pending.json', daily_record())
        record = self.record(DAILY)
        from src.daily_flow import journal as J

        def concurrent(step):
            if step == 'guard_written':
                J._clear_resolved_guards(self.restarted())
            if step == 'moved':
                raise Kill(step)

        with self.swap_rename(self.training_bytes()), \
                patch('src.daily_flow.journal._crash_point', side_effect=concurrent):
            with self.assertRaises(Kill):
                self.archive(record)
        self.assert_blocked(self.restarted())

    def test_old_resolved_guard_from_dead_process_is_cleared(self):
        self.write('daily-pending.json', daily_record())
        with self.kill_at('guard_written'), self.assertRaises(Kill):
            self.archive(self.record(DAILY))
        [guard] = list(self.dir.glob('*-archiving-*.json'))
        with patch('src.daily_flow.journal.os.getpid', return_value=os.getpid() + 1):
            self.archive(self.record(DAILY))  # 年轻的他进程标记保留
            self.assertTrue(guard.exists())
            old = time.time() - 3600
            os.utime(guard, (old, old))
            self.write('daily-pending.json', daily_record(token='mail:mail-1:5'))
            self.archive(self.record(DAILY))  # 超过 10 分钟且已解决：清理
        self.assertFalse(guard.exists())
        self.assertFalse(self.restarted().has_pending())

    def test_os_errors_after_move_become_archive_errors_and_stay_blocked(self):
        cases = {
            'exists': lambda: patch.object(Path, 'exists', self.exists_failing_after_move()),
            'close': lambda: patch('src.daily_flow.journal.os.close', self.close_failing_after_move()),
        }
        for name, make in cases.items():
            with self.subTest(name):
                self.reset()
                self.write('daily-pending.json', daily_record())
                record = self.record(DAILY)
                self.moved = False
                with self.swap_rename(self.training_bytes(), then=lambda: setattr(self, 'moved', True)), make():
                    with self.assertRaises(PendingArchiveError):
                        self.archive(record)
                self.assert_blocked(self.restarted(), everywhere=False)

    def close_failing_after_move(self):
        real_close = os.close
        test = self

        def close(fd):
            real_close(fd)
            if getattr(test, 'moved', False):
                raise OSError('close')
        return close

    def exists_failing_after_move(self):
        real_exists = Path.exists
        test = self

        def exists(path, *args, **kwargs):
            if path.name == 'daily-pending.json' and getattr(test, 'moved', False):
                raise PermissionError('AV')
            return real_exists(path, *args, **kwargs)
        return exists

    def deny_listing(self):
        """只拒绝目录枚举（os.scandir），按文件名读写仍可用：Path.glob 会在内部吞掉这个错误。"""
        return patch('os.scandir', side_effect=PermissionError('listing denied'))

    def assert_listing_denied_blocks_everywhere(self):
        journal = self.restarted()
        with self.deny_listing():
            self.assertTrue(journal.blocker_paths())
            self.assertTrue(journal.has_pending())
            self.assertTrue(journal.coffee_reward().has_pending())
            self.assertTrue(journal.vine_shop().has_pending())
            with self.assertRaises(PendingOperationError):
                journal.begin(ActionPlan('mail', 'mail-1', 'mail', 'mail_all', 'simulated', mutating=True))
            with self.assertRaises(PendingOperationError):
                journal.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', 'x',
                                                         mutating=True))
            with self.assertRaises(PendingOperationError):
                journal.vine_shop().begin(ActionPlan('vine', 'shop_upgrade', 'shop', 'vine_upgrade', 'x',
                                                     mutating=True))
            entries = list_pending_records(journal)
            unlistable = [r for r in entries if r.kind == BLOCKER and '无法列出' in r.status]
            self.assertEqual(len(unlistable), 1)
            self.assertFalse(unlistable[0].archivable)
            self.assertIn('恢复', unlistable[0].refusal)
            from src.daily_flow.report import pending_summary
            self.assertIsNotNone(pending_summary(journal.pending_message()))
        return journal

    def test_maintainer_repro_listing_denied_after_kill_still_blocks(self):
        # 维护者复现：保留 test_maintainer_repro_kill_right_after_swapped_move 中断后的文件，只拒绝目录枚举。
        self.write('daily-pending.json', daily_record())
        with self.swap_rename(self.training_bytes(), then=lambda: self.raise_(Kill('killed after move'))):
            with self.assertRaises(Kill):
                self.archive(self.record(DAILY))
        self.assertTrue(self.restarted().has_pending())
        journal = self.assert_listing_denied_blocks_everywhere()
        # 恢复权限后正常读取：仍由归档进行中标记阻止，列表显示该标记而不是「无法列出」。
        self.assert_blocked(journal)
        [entry] = list_pending_records(journal)
        self.assertEqual(entry.kind, BLOCKER)
        self.assertNotIn('无法列出', entry.status)

    def test_listing_denied_with_nothing_pending_fails_closed_then_recovers(self):
        self.assert_listing_denied_blocks_everywhere()
        journal = self.restarted()
        self.assertFalse(journal.has_pending())
        self.assertEqual(list_pending_records(journal), [])
        journal.begin(plan())

    def test_missing_config_directory_on_first_install_does_not_block(self):
        fresh = Path(self.tmp.name) / 'new-install' / 'configs'
        journal = ActionJournal(fresh / 'daily-pending.json', fresh / 'estate-pending.txt')
        self.assertEqual(journal.blocker_paths(), [])
        self.assertFalse(journal.has_pending())
        self.assertFalse(journal.coffee_reward().has_pending())
        self.assertEqual(list_pending_records(journal), [])
        journal.begin(plan())
        self.assertTrue(journal.has_pending())

    def test_other_enumeration_errors_fail_closed(self):
        for error in (OSError('io'), NotADirectoryError('not a dir'), TimeoutError('smb')):
            with self.subTest(type(error).__name__):
                with patch('os.scandir', side_effect=error):
                    journal = self.restarted()
                    self.assertTrue(journal.has_pending())
                    self.assertTrue(journal.vine_shop().has_pending())

    def test_error_while_iterating_directory_fails_closed(self):
        real_scandir = os.scandir

        class Broken:
            def __init__(self, path):
                self.inner = real_scandir(path)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.inner.close()

            def __iter__(self):
                raise PermissionError('denied mid-listing')

        with patch('os.scandir', Broken):
            self.assertTrue(self.restarted().has_pending())

    def test_denied_archive_listing_keeps_guard_unresolved(self):
        # 放回后被杀、记录被迁走并归档：要靠已归档结果判定已解决。归档目录列不出时不能当作已解决。
        self.write('daily-pending.json', daily_record())
        real_link = os.link

        def link_then_kill(src, dst, *args, **kwargs):
            real_link(src, dst)
            if '.released' in str(src):  # 只在放回原位时被杀；发布标记的硬链接照常
                raise Kill('after link')

        with self.swap_rename(self.coffee_bytes()), patch('src.daily_flow.journal.os.link', link_then_kill):
            with self.assertRaises(Kill):
                self.archive(self.record(DAILY))
        journal = self.restarted()
        journal.has_pending()
        with patch('src.daily_flow.journal.os.getpid', return_value=os.getpid() + 1):
            self.archive(self.record(COFFEE))
        self.assertFalse(self.restarted().has_pending())
        archive_dir = self.dir / ARCHIVE_DIR_NAME
        real_scandir = os.scandir

        def scandir(path='.'):
            if Path(path) == archive_dir:
                raise PermissionError('archive listing denied')
            return real_scandir(path)

        with patch('os.scandir', scandir):
            self.assertTrue(self.restarted().has_pending())
        self.assertFalse(self.restarted().has_pending())

    def test_guard_cleanup_skips_when_listing_denied(self):
        self.write('daily-pending.json', daily_record())
        with self.kill_at('guard_written'), self.assertRaises(Kill):
            self.archive(self.record(DAILY))
        [guard] = list(self.dir.glob('*-archiving-*.json'))
        from src.daily_flow import journal as J
        with self.deny_listing():
            J._clear_resolved_guards(self.restarted())  # 列不出就不清理，也不抛错
        self.assertTrue(guard.exists())

    def test_estate_record_outside_the_guard_directory_is_refused(self):
        elsewhere = self.dir / 'other'
        elsewhere.mkdir()
        data = '2026-12-18 08:30:00 可获得奖励'.encode('utf8')
        (elsewhere / 'estate-pending.txt').write_bytes(data)
        journal = ActionJournal(self.dir / 'daily-pending.json', elsewhere / 'estate-pending.txt')
        record = next(r for r in list_pending_records(journal) if r.kind == LEGACY_ESTATE)
        with self.assertRaisesRegex(PendingArchiveError, '目录'):
            archive_pending_record(record, confirmed=True, journal=journal, lease_manager=self.leases)
        self.assertEqual((elsewhere / 'estate-pending.txt').read_bytes(), data)

    def test_oversized_moved_file_blocks(self):
        self.write('daily-pending.json', daily_record())
        with self.swap_rename(b' ' * (64 * 1024 + 10) + b'{}'), self.kill_at('moved'), self.assertRaises(Kill):
            self.archive(self.record(DAILY))
        self.assert_blocked(self.restarted())

    def test_guard_listing_warns_not_to_delete_released_file(self):
        self.write('daily-pending.json', daily_record())
        with self.swap_rename(self.training_bytes()), self.kill_at('moved'), self.assertRaises(Kill):
            self.archive(self.record(DAILY))
        [entry] = list_pending_records(self.restarted())
        self.assertIn('请勿删除或移动', entry.refusal)


# 在子进程中运行，原生崩溃（double free / abort）表现为非零退出码而不是让整轮测试崩掉。
_LIFETIME_PROBE = r'''
import json, os, sys
from pathlib import Path
root, folder = sys.argv[1], Path(sys.argv[2])
sys.path.insert(0, root)
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QVBoxLayout
app = QApplication([])
from src.daily_flow.actions import WindowLeaseManager
from src.daily_flow.journal import ActionJournal
from src.overview import Overview
journal = ActionJournal(folder / 'daily-pending.json', folder / 'estate-pending.txt')
leases = WindowLeaseManager()
log = {}

def result_dialog():
    # 与 Preview.show_result 相同：结果弹窗 WA_DeleteOnClose，总览放在里面。
    dialog = QDialog()
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    view = Overview()
    QVBoxLayout(dialog).addWidget(view)
    dialog.show()
    return dialog, view

def box():
    boxes = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]
    return boxes[0] if boxes else None

def press(key):
    target = box()
    log.setdefault('boxes', []).append(target is not None)
    if target is not None:
        widget = target.focusWidget() or target
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))

first, view = result_dialog()
manager = view.open_pending_manager(journal, leases)
# 确认框打开期间：结果弹窗被关闭并被下一条结果替换，然后按 Esc。
QTimer.singleShot(100, first.close)
QTimer.singleShot(150, lambda: log.update(second=result_dialog()))
QTimer.singleShot(300, lambda: press(Qt.Key.Key_Escape))
manager.archive_button.click()
log['after_escape'] = (folder / 'daily-pending.json').exists()
log['manager_alive_after_result_closed'] = manager.isVisible()
log['same_manager'] = log['second'][1].open_pending_manager(journal, leases) is manager
log['second'][0].close()
QTimer.singleShot(100, lambda: box().button(QMessageBox.StandardButton.Yes).click())
manager.archive_button.click()
log['after_yes'] = (folder / 'daily-pending.json').exists()
log['status_says_not_paid'] = '不代表到账' in manager.status.text()
del log['second']
print(json.dumps(log))
sys.stdout.flush()
os._exit(0)
'''


@unittest.skipUnless(importlib.util.find_spec('PySide6'), '离屏界面测试需要 PySide6（Windows 运行环境自带）')
class ManagerLifetimeSubprocessTests(Fixture):
    def test_closing_or_replacing_result_dialog_during_confirmation_does_not_crash(self):
        self.write('daily-pending.json', daily_record())
        script = Path(self.tmp.name) / 'probe.py'
        script.write_text(_LIFETIME_PROBE, encoding='utf8')
        root = str(Path(__file__).resolve().parents[1])
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONFAULTHANDLER='1')
        done = subprocess.run([sys.executable, str(script), root, str(self.dir)], capture_output=True,
                              text=True, timeout=60, env=env)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        log = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(log, {'boxes': [True], 'after_escape': True, 'manager_alive_after_result_closed': True,
                               'same_manager': True, 'after_yes': False, 'status_says_not_paid': True})


@unittest.skipUnless(importlib.util.find_spec('PySide6'), '离屏界面测试需要 PySide6（Windows 运行环境自带）')
class PendingRecordsOffscreenTests(Fixture):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        from shiboken6 import isValid
        from PySide6.QtWidgets import QApplication, QDialog
        from src import overview
        if overview._manager is not None and isValid(overview._manager):
            overview._manager.close()
        overview._manager = None
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.close()
        super().tearDown()

    def coffee_only(self):
        self.journal.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', '行程',
                                                      mutating=True))
        self.assertFalse(self.journal.has_pending())  # 不阻止一键日常，任务不会报待核验

    def test_result_dialog_entry_appears_for_isolated_records_without_any_task_error(self):
        from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget
        from src.overview import PENDING_ENTRY, attach_pending_entry
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        layout.addWidget(QPlainTextEdit('城市地产 · 游戏窗口'))
        self.assertIsNone(attach_pending_entry(layout, self.journal, self.leases))
        for name, writer in (('coffee', self.coffee_only),
                             ('vine', lambda: self.journal.vine_shop().begin(
                                 ActionPlan('vine', 'shop_upgrade', 'shop', 'vine_upgrade', '线索', mutating=True)))):
            with self.subTest(name):
                for file in self.dir.glob('daily-pending*.json'):
                    file.unlink()
                writer()
                button = attach_pending_entry(layout, self.journal, self.leases)
                self.assertIsNotNone(button)
                self.assertIn(PENDING_ENTRY + '（1 笔）', button.text())
                button.click()
                from src import overview
                self.assertEqual(overview._manager.list.count(), 1)
                self.assertTrue(overview._manager.archive_button.isEnabled())
                overview._manager.close()

    def test_watch_notifies_once_per_record_set_without_taking_focus_or_lease(self):
        from PySide6.QtCore import Qt
        from src.overview import PENDING_ENTRY, PendingWatch
        watch = PendingWatch(None, self.journal, self.leases, interval_ms=3_600_000)
        self.addCleanup(watch.deleteLater)
        self.app.processEvents()
        self.assertIsNone(watch.notice)  # 没有记录时不提示
        self.coffee_only()
        notice = watch.check()
        self.assertIsNotNone(notice)
        self.assertTrue(notice.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertIn('咖啡工坊', notice.findChildren(__import__('PySide6.QtWidgets', fromlist=['QLabel']).QLabel)[0].text())
        notice.close()
        self.assertIsNone(watch.check())  # 同一批记录不重复提示
        lease = self.leases.acquire()
        try:
            self.write('estate-pending.txt', '2026-12-18 08:30:00 可获得奖励'.encode('utf8'))
            self.assertIsNone(watch.check())  # 任务运行中不弹窗
        finally:
            lease.release()
        self.leases.acquire().release()  # 检查本身不占用租约
        notice = watch.check()
        self.assertIsNotNone(notice)
        from PySide6.QtWidgets import QPushButton
        [button] = [b for b in notice.findChildren(QPushButton) if b.text() == PENDING_ENTRY]
        before = self.tree()
        button.click()
        from src import overview
        self.assertEqual(overview._manager.list.count(), 2)
        self.assertEqual(self.tree(), before)  # 只读打开

    @unittest.skipUnless(importlib.util.find_spec('ok'), '需要 ok-script 才能导入 src.preview')
    def test_preview_hook_adds_watch_and_result_entry(self):
        from types import ModuleType
        from PySide6.QtWidgets import QPushButton, QWidget
        from src import overview
        try:
            from src import preview
        except ImportError:  # WSL/Linux：截图查看器依赖 Windows 的 ctypes.windll，换成空壳只测本卡接入
            stub = ModuleType('ok.ui.qt.debug.diagnosis_page')
            stub.ScreenshotView = QWidget
            with patch.dict(sys.modules, {'ok.ui.qt.debug.diagnosis_page': stub}):
                sys.modules.pop('src.preview', None)
                from src import preview
            sys.modules.pop('src.preview', None)
        # 其他测试可能重新导入过 src.overview：始终使用 preview 实际引用的那份模块。
        used = preview.attach_pending_entry.__globals__
        real = used['list_pending_records']
        # on_show_main_window 还会按需导入 src.windows（#87 启动游戏与 WGC 自动连接），它在模块顶层导入
        # win32process 等 Windows 专用库。只有在本机导入不了时才换成空壳，Windows 上照常走真实模块。
        try:
            import src.windows  # noqa: F401
        except ImportError:
            stub = ModuleType('src.windows')
            stub.install_game_start = lambda app: None
            stub.install_auto_connect = lambda: None
            sys.modules['src.windows'] = stub  # 只放这一项，结束时只移走它，不动测试期间导入的其他模块
            self.addCleanup(sys.modules.pop, 'src.windows', None)
        with patch.dict(used, {'list_pending_records': lambda journal=None: real(journal or self.journal)}):
            window = QWidget()
            self.addCleanup(window.deleteLater)
            app = preview.Preview(None)
            app.on_show_main_window(window)
            self.assertIsInstance(app.pending_watch, preview.PendingWatch)
            app.show_result(None, '城市地产 · 游戏窗口 结果')
            self.assertFalse([b for b in app.dialog.findChildren(QPushButton)
                              if overview.PENDING_ENTRY in b.text()])
            self.coffee_only()
            app.show_result(None, '城市地产 · 游戏窗口 结果')
            self.assertTrue([b for b in app.dialog.findChildren(QPushButton)
                             if overview.PENDING_ENTRY in b.text()])
            app.dialog.close()

    def answer_box(self, dialog, key=None, button=None):
        """确认框弹出后用真实按键或按钮作答，不替换 question()/ask_confirm。"""
        from PySide6.QtCore import QEvent, Qt, QTimer
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication, QMessageBox
        seen = {}

        def visible_box():
            boxes = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]
            return boxes[0] if boxes else None

        def answer():
            box = visible_box()
            seen['box'] = box is not None and box is dialog.confirm_box
            if box is None:
                return
            seen['default'] = box.standardButton(box.defaultButton())
            seen['escape'] = box.standardButton(box.escapeButton())
            seen['text'] = box.text()
            if button is not None:
                box.button(button).click()
                return
            widget = box.focusWidget() or box
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))

        def give_up():  # 作答失败时按「否」关闭，避免测试卡死在模态循环里。
            box = visible_box()
            if box is not None:
                seen['gave_up'] = True
                box.done(QMessageBox.StandardButton.No)

        QTimer.singleShot(50, answer)
        QTimer.singleShot(5000, give_up)
        dialog.archive_button.click()
        self.assertNotIn('gave_up', seen)
        self.assertTrue(seen.get('box'), '没有找到由管理窗口持有的确认框')
        self.assertEqual(seen['default'], QMessageBox.StandardButton.No)
        self.assertEqual(seen['escape'], QMessageBox.StandardButton.No)
        return seen

    def test_real_confirmation_box_defaults_to_no_for_enter_and_escape(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QMessageBox
        files = self.write_all()
        dialog = self.dialog()
        dialog.list.setCurrentRow(0)
        before = self.tree()
        self.answer_box(dialog, key=Qt.Key.Key_Return)
        self.assertEqual(self.tree(), before)
        self.assertIn('已取消', dialog.status.text())
        self.answer_box(dialog, key=Qt.Key.Key_Escape)
        self.assertEqual(self.tree(), before)
        self.answer_box(dialog, button=QMessageBox.StandardButton.No)
        self.assertEqual(self.tree(), before)
        self.answer_box(dialog, button=QMessageBox.StandardButton.Yes)
        self.assertFalse((self.dir / 'daily-pending.json').exists())
        self.assertEqual((self.dir / 'daily-pending-coffee.json').read_bytes(), files['daily-pending-coffee.json'])

    def test_refresh_with_scoped_journal_shows_nothing_archivable(self):
        from src.overview import PendingRecordsDialog
        self.write_all()
        dialog = PendingRecordsDialog(None, self.journal.coffee_reward(), self.leases)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.list.count(), 0)
        self.assertFalse(dialog.archive_button.isEnabled())

    def dialog(self):
        from src.overview import PendingRecordsDialog
        dialog = PendingRecordsDialog(None, self.journal, self.leases)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def visible_text(self, dialog):
        items = [dialog.list.item(i).text() for i in range(dialog.list.count())]
        return '\n'.join([*items, dialog.detail.text(), dialog.status.text()])

    def test_dialog_lists_sanitised_records_and_cancel_keeps_everything(self):
        self.write_all()
        before = self.tree()
        dialog = self.dialog()
        self.assertEqual(dialog.list.count(), 4)
        for row in range(4):
            dialog.list.setCurrentRow(row)
            text = self.visible_text(dialog)
            for secret in (ACCOUNT, UID, '1766000000000000001', self.tmp.name, '发送异常'):
                self.assertNotIn(secret, text)
            self.assertIn('影响：', text)
            self.assertIn('核对方法：', text)
        dialog.list.setCurrentRow(0)
        with patch.object(dialog, 'ask_confirm', return_value=False):
            dialog.archive_button.click()
        self.assertIn('已取消', dialog.status.text())
        from PySide6.QtWidgets import QMessageBox
        self.answer_box(dialog, button=QMessageBox.StandardButton.No)
        dialog.close()
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.dialog().list.count(), 4)  # 重新打开（相当于重启后）仍在

    def test_confirmed_archive_moves_only_selected_row(self):
        files = self.write_all()
        dialog = self.dialog()
        row = [r.kind for r in dialog.records].index(COFFEE)
        dialog.list.setCurrentRow(row)
        from PySide6.QtWidgets import QMessageBox
        seen = self.answer_box(dialog, button=QMessageBox.StandardButton.Yes)
        self.assertIn('不代表到账', seen['text'])
        self.assertNotIn(self.tmp.name, seen['text'])
        self.assertIn('已归档 daily-pending-coffee.json', dialog.status.text())
        self.assertIn('不代表到账', dialog.status.text())
        self.assertNotIn(self.tmp.name, dialog.status.text())
        self.assertFalse((self.dir / 'daily-pending-coffee.json').exists())
        self.assertEqual([r.kind for r in dialog.records], [DAILY, VINE_SHOP, LEGACY_ESTATE])
        for name in ('daily-pending.json', 'daily-pending-vine-shop.json', 'estate-pending.txt'):
            self.assertEqual((self.dir / name).read_bytes(), files[name])

    def test_refusals_show_reason_and_keep_record(self):
        self.write('daily-pending.json', b'{broken')
        self.write('estate-pending.txt', '2026-12-18 08:30:00 当前可领取'.encode('utf8'))
        dialog = self.dialog()
        dialog.list.setCurrentRow(0)
        self.assertFalse(dialog.archive_button.isEnabled())
        self.assertIn('不能归档', dialog.detail.text())
        dialog.list.setCurrentRow(1)
        self.assertTrue(dialog.archive_button.isEnabled())
        lease = self.leases.acquire()
        try:
            with patch.object(dialog, 'ask_confirm', return_value=True):
                dialog.archive_button.click()
        finally:
            lease.release()
        self.assertIn('正在操作游戏窗口', dialog.status.text())
        self.assertTrue((self.dir / 'estate-pending.txt').exists())
        self.assertEqual(dialog.list.count(), 2)

    def test_blocker_is_listed_read_only_with_reason(self):
        from src.daily_flow.journal import _write_blocker
        _write_blocker(self.journal, Path('daily-pending-20261220-000000-000000001.released.json'),
                       Path('daily-pending-20261220-000000-000000001.result.json'))
        dialog = self.dialog()
        self.assertEqual(dialog.list.count(), 1)
        dialog.list.setCurrentRow(0)
        self.assertFalse(dialog.archive_button.isEnabled())
        self.assertIn('daily-pending-20261220-000000-000000001.released.json', dialog.detail.text())
        self.assertIn('助手内不能解除', dialog.detail.text())
        self.assertNotIn(self.tmp.name, dialog.detail.text())

    def test_unexpected_os_error_in_archive_is_shown_not_raised(self):
        from PySide6.QtWidgets import QMessageBox
        self.write('daily-pending.json', daily_record())
        dialog = self.dialog()
        dialog.list.setCurrentRow(0)
        with patch('src.overview.archive_pending_record', side_effect=PermissionError('AV')):
            self.answer_box(dialog, button=QMessageBox.StandardButton.Yes)
        self.assertIn('未归档', dialog.status.text())
        self.assertIn('PermissionError', dialog.status.text())
        self.assertEqual(dialog.list.count(), 1)

    def test_listing_denied_shows_notice_and_overview_entry(self):
        from PySide6.QtWidgets import QLabel
        from src.daily_flow.contracts import ModuleResult, ModuleStatus
        from src.daily_flow.report import DailyReport
        from src.overview import PENDING_ENTRY, Overview, PendingWatch
        watch = PendingWatch(None, self.journal, self.leases, interval_ms=3_600_000)
        self.addCleanup(watch.deleteLater)
        self.app.processEvents()
        self.assertIsNone(watch.notice)
        with patch('os.scandir', side_effect=PermissionError('listing denied')):
            notice = watch.check()
            self.assertIsNotNone(notice)
            self.assertIn('归档异常保护记录', notice.findChildren(QLabel)[0].text())
            done = DailyReport.create()
            done.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED, '邮件'))
            view = Overview()
            self.addCleanup(view.deleteLater)
            view.pending_journal = self.journal
            view.show_observation(done.finish('completed').to_observation())
            self.assertIn(PENDING_ENTRY, view.toPlainText())
            dialog = self.dialog()
            self.assertIn('无法列出配置目录', dialog.detail.text())
            self.assertFalse(dialog.archive_button.isEnabled())
        self.assertIsNone(watch.check())  # 恢复权限后没有记录，不再提示
        self.assertEqual(self.dialog().list.count(), 0)

    def test_empty_list_disables_archive(self):
        dialog = self.dialog()
        self.assertEqual(dialog.list.count(), 0)
        self.assertFalse(dialog.archive_button.isEnabled())
        self.assertIn('没有待核验记录', dialog.detail.text())

    def test_overview_entry_appears_only_for_pending_and_click_opens_manager(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
        from src.daily_flow.contracts import ModuleResult, ModuleStatus
        from src.daily_flow.report import DailyReport
        from src.overview import PENDING_ENTRY, Overview, PendingRecordsDialog

        done = DailyReport.create()
        done.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED, '邮件'))
        view = Overview()
        view.pending_journal = self.journal
        self.addCleanup(view.deleteLater)
        view.show_observation(done.finish('completed').to_observation())
        self.assertNotIn(PENDING_ENTRY, view.toPlainText())

        # 只有咖啡记录：一键日常全部完成，也要给出入口（Codex P2）。
        self.journal.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', '行程',
                                                      mutating=True))
        self.assertFalse(self.journal.has_pending())
        view.show_observation(done.to_observation())
        self.assertIn(PENDING_ENTRY, view.toPlainText())
        (self.dir / 'daily-pending-coffee.json').unlink()

        self.write('daily-pending.json', daily_record())
        message = self.journal.pending_message()
        blocked = DailyReport.create()
        blocked.modules.append(ModuleResult('mail', ModuleStatus.UNCERTAIN, '邮件', note=message))
        blocked.pending = True
        blocked.notes.append(message)
        view.resize(700, 500)
        view.show_observation(blocked.finish('uncertain').to_observation())
        view.show()
        self.app.processEvents()
        text = view.toPlainText()
        self.assertIn(PENDING_ENTRY, text)
        self.assertNotIn(self.tmp.name, text)
        self.assertNotIn(ACCOUNT, text)

        opened = []
        view.open_pending_manager = lambda *a, **k: opened.append(True)
        cursor = view.document().find(PENDING_ENTRY)
        rect = view.cursorRect(cursor)
        # 选区光标停在链接文字末尾，向左 8 像素仍在链接上。通过视口的真实鼠标事件触发。
        point = QPointF(rect.x() - 8, rect.center().y())
        global_point = QPointF(view.viewport().mapToGlobal(point.toPoint()))
        for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            buttons = Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton
            QApplication.sendEvent(view.viewport(), QMouseEvent(kind, point, global_point, Qt.MouseButton.LeftButton,
                                                                buttons, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(opened, [True])
        del view.open_pending_manager
        dialog = view.open_pending_manager(self.journal, self.leases)
        self.assertIsInstance(dialog, PendingRecordsDialog)
        self.assertEqual(dialog.list.count(), 1)
        dialog.close()
        self.assertTrue((self.dir / 'daily-pending.json').exists())


if __name__ == '__main__':
    unittest.main()
