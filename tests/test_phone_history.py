"""每次运行怎么记下来，待核验记录怎么归档，状态怎么等。全用替身。"""
import importlib.util
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.daily_flow.failure import Failure, Kind
from src.phone.asking import Ask
from src.phone.history import KEPT, History, conclusion
from src.phone.records import Pending
from src.phone.state import StateFeed


def ended(kind, pending=False):
    return Failure('任务', '这一步', kind, '原因', pending=pending)


class ConclusionTests(unittest.TestCase):
    def state(self, outcome=None, **entry):
        task = NS(outcome=outcome, info={'结果': '抓到 3 个'})
        return conclusion(task, {'outcome': None, **entry})

    def test_the_own_words_of_the_task_decide(self):
        for kind, state in ((Kind.FINISHED, 'done'), (Kind.PARTIAL, 'partial'), (Kind.UNCLEAR, 'unclear'), (Kind.TAKEOVER, 'stopped')):
            self.assertEqual(self.state(ended(kind))[0], state, kind)
        self.assertEqual(self.state(ended(Kind.PARTIAL, pending=True))[0], 'unclear')

    def test_without_words_the_way_it_ended_decides(self):
        self.assertEqual(self.state(done=True)[:2], ('done', '抓到 3 个'))
        self.assertEqual(self.state(done=True, stopped='Stopped')[0], 'stopped')
        self.assertEqual(self.state(error='等不到画面')[:2], ('failed', '等不到画面'))
        self.assertEqual(self.state()[0], 'stopped')

    def test_the_result_of_the_run_before_does_not_count(self):
        old = ended(Kind.FINISHED)
        self.assertEqual(conclusion(NS(outcome=old, info={}), {'outcome': old})[0], 'stopped')


class DailyConclusionTests(unittest.TestCase):
    def state(self, status, found, pending=False):
        task = type('DailyUnifiedTask', (), {})()
        task.info, task.daily_report = {}, NS(finished_at='x', pending=pending, overall_status=status)
        with patch('src.daily_flow.report.report_failure', return_value=found), patch('src.daily_flow.report.report_detail', return_value=''):
            return conclusion(task, {'outcome': None})[0]

    def test_only_what_may_have_been_claimed_has_to_be_checked(self):
        self.assertEqual(self.state('unconfirmed', ended(Kind.STOPPED)), 'partial')  # 没看清数字，没有点领取
        self.assertEqual(self.state('unconfirmed', ended(Kind.UNCLEAR, pending=True)), 'unclear')
        self.assertEqual(self.state('partial', ended(Kind.STOPPED), pending=True), 'unclear')
        self.assertEqual(self.state('completed', ended(Kind.VERIFIED)), 'done')


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def record(self, i):
        return {'id': f'r{i}', 'task': 'X', 'name': 'X', 'picture': True, 'state': 'done'}

    def test_only_the_newest_stay_and_their_pictures_with_them(self):
        history = History(self.folder)
        for i in range(KEPT + 5):
            (self.folder / f'r{i}.jpg').write_bytes(b'x')
            history.add(self.record(i))
        self.assertEqual(len(history.runs), KEPT)
        self.assertEqual(history.runs[0]['id'], f'r{KEPT + 4}')
        self.assertFalse((self.folder / 'r0.jpg').exists())
        self.assertEqual(History(self.folder).runs, history.runs)
        for wrong in ('r0', '../runs', None):
            with self.assertRaises(ValueError):
                history.picture(wrong)

    def test_a_torn_file_starts_a_new_list(self):
        (self.folder / 'runs.json').write_text('{"runs": [', encoding='utf-8')
        self.assertEqual(History(self.folder).runs, [])


@unittest.skipUnless(importlib.util.find_spec('ok'), '需要 OK')
class EndingTests(unittest.TestCase):
    def test_the_end_of_a_run_is_told_and_the_game_stays(self):
        from src.phone import service
        phone, told = service.PhoneService.__new__(service.PhoneService), []
        phone.tell = lambda title, text: told.append((title, text))
        with patch.object(service, 'game', lambda: {'state': 'open'}), patch.object(service.PhoneService, '_close_game') as close:
            for state in ('done', 'partial', 'unclear', 'failed', 'stopped'):
                phone._ended({'task': 'DailyUnifiedTask', 'name': '一键日常', 'state': state, 'text': '全部做完。', 'told': False})
            close.assert_not_called()
        self.assertEqual(told[0], ('一键日常做完了', '全部做完。游戏还开着'))
        self.assertEqual(len(told), 4)  # 自己停下的不用再说


class PendingTests(unittest.TestCase):
    def test_only_the_record_that_was_shown_is_put_away(self):
        record = NS(file_name='a.json', digest='d1', title='邮件记录', scope='邮件', archivable=True, refusal='')
        with patch.object(Pending, '_records', staticmethod(lambda: [record])), patch('src.daily_flow.journal.archive_pending_record') as archive:
            archive.return_value = NS(message='已归档。')
            pending = Pending()
            for wrong in ({}, {'file': 'a.json'}, {'file': 'a.json', 'digest': 'd2'}, {'file': 'b.json', 'digest': 'd1'}):
                with self.assertRaises(ValueError):
                    pending.archive(wrong)
            command = {'file': 'a.json', 'digest': 'd1'}
            with self.assertRaises(Ask) as asked:
                pending.archive(command)
            archive.assert_not_called()
            self.assertEqual(pending.archive({**command, 'confirm': asked.exception.id}), '已归档。')
            archive.assert_called_once_with(record, confirmed=True)


class FeedTests(unittest.TestCase):
    def test_waiting_ends_with_the_next_change(self):
        state = {'n': 1}
        feed = StateFeed(lambda: dict(state), again=.05)
        rev, first = feed.wait('', 1, threading.Event())
        self.assertEqual(first, {'n': 1})
        self.assertIsNone(feed.wait(rev, .15, threading.Event())[1])
        threading.Timer(.1, lambda: (state.update(n=2), feed.wake())).start()
        began = time.monotonic()
        after, second = feed.wait(rev, 5, threading.Event())
        self.assertEqual((second, after != rev), ({'n': 2}, True))
        self.assertLess(time.monotonic() - began, 1)
        json.dumps(second)


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ('ok', 'cv2', 'numpy')), '需要 OK 和 OpenCV')
class PictureTests(unittest.TestCase):
    def test_the_account_number_is_never_on_a_picture(self):
        import cv2
        import numpy as np
        from src.config import build_config
        from src.phone import picture
        config = build_config('SilverPalaceClient-Win64-Shipping.exe', 'UnrealWindow')
        self.enterContext(patch('ok.og.config', config, create=True))
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[1050:1076, 40:235] = 255  # 左下角的 UID
        seen = cv2.imdecode(np.frombuffer(picture.jpeg(frame, 'normal'), np.uint8), cv2.IMREAD_COLOR)
        self.assertLess(int(seen[-40:, :220].max()), 60)
        self.assertTrue(frame[1060, 100].all())  # 不改原来那张，任务还在用


if __name__ == '__main__':
    unittest.main()
