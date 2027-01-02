"""在助手里投稿战斗轴。请求全部是假的，不连接工坊，不打开浏览器。"""
from dataclasses import replace
from hashlib import sha256
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from src import axis_share, workshop_axis as wa, workshop_cloud as cloud, workshop_publish as publishing
from tests.test_workshop_axis import AXIS, CONTENT, DESKTOP, work
from tests.test_workshop_install import PageCase

QUOTA = dict(axisLimit=256*1024, routeLimit=2*1024*1024, remaining=3)


class Service:
    """按接口返回固定内容，记下提交。"""

    def __init__(self, rows=(), answer=None):
        self.rows, self.answer, self.posts = list(rows), {'code': 'SP-31'} if answer is None else answer, []
        self.quota = QUOTA
        self.login = 'Helper'

    def __call__(self, endpoint, data=None, **options):
        if endpoint == 'works?tab=mine':
            return {'items': self.rows, 'user': {'login': self.login} if self.login else None}
        if endpoint == 'publish/quota':
            return self.quota
        if endpoint.startswith('works/'):
            return {'versions': self.rows, 'user': {'login': self.login}}
        assert endpoint == 'publish', endpoint
        self.posts.append((data, options))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def client_for(test, service, token='mock'):
    from tempfile import TemporaryDirectory
    client = cloud.Client('https://one.example', test.enterContext(TemporaryDirectory()))
    client.token, client.request = token, service
    return client


class Publish(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(publishing.unconfirmed, clear=True))

    def send(self, service, **options):
        return axis_share.publish(client_for(self, service), AXIS, ' 适合新手 ', **{'title': '速切', **options})

    def test_new_work_sends_what_the_website_sends(self):
        service = Service()
        self.assertEqual(self.send(service, tags='#灰姑娘 新手 新手'), 'SP-31')
        (info, options), = service.posts
        self.assertEqual(info, dict(title='速切', description='适合新手', category='战斗轴', tags='灰姑娘 新手', notes='',
                                    minimum='0.0.42', version='1.0.0',
                                    slug='axis-'+sha256(CONTENT).hexdigest()[:16]))
        self.assertEqual(options, dict(upload=CONTENT, kind='axis'))

    def test_update_keeps_code_bumps_version_and_minimum(self):
        row = dict(work(), slug='axis-old', mine=1, minimum='0.0.44', version='1.2.0')
        service = Service([row])
        self.assertEqual(self.send(service, code='SP-31', notes='改了循环'), 'SP-31')
        info = service.posts[0][0]
        self.assertEqual([info[k] for k in ('slug', 'expected', 'version', 'minimum', 'notes')],
                         ['axis-old', 'axis-old', '1.2.1', '0.0.44', '改了循环'])
        for change in (dict(status='pending'), dict(mine=0), dict(author='别人'), dict(kind='gather_route')):
            with self.subTest(change=change):
                service = Service([dict(row, **change)])
                self.assertRaises(publishing.Unavailable, self.send, service, code='SP-31')
                self.assertFalse(service.posts)

    def test_nothing_is_sent_when_it_cannot_be_accepted(self):
        for quota in (dict(QUOTA, axisLimit=1), dict(QUOTA, remaining=0), {}, dict(QUOTA, axisLimit=None)):
            service = Service()
            service.quota = quota
            self.assertRaises(ValueError, self.send, service)
            self.assertFalse(service.posts)
        for tags in (' '.join(map(str, range(9))), '长'*17, '<b>'):
            service = Service()
            self.assertRaises(publishing.Unavailable, self.send, service, tags=tags)
            self.assertFalse(service.posts)

    def test_refused_can_be_retried_but_unclear_results_cannot(self):
        service = Service(answer=cloud.Refused('投稿次数受限，请稍后再试'))
        self.assertRaises(cloud.Refused, self.send, service)
        for answer in (ConnectionError(), ValueError('未确认'), {'code': 'SP-0'}, []):
            service = Service(answer=answer)
            publishing.unconfirmed.clear()
            self.assertRaises(publishing.Uncertain, self.send, service)
            self.assertEqual(len(service.posts), 1)

    def test_unclear_result_holds_only_the_same_target(self):
        row = dict(work(wa.export(replace(AXIS, name='旧版'))), mine=1)
        service = Service([row], ConnectionError())
        self.assertRaises(publishing.Uncertain, self.send, service)
        self.assertRaises(publishing.Uncertain, self.send, service)
        self.assertEqual(len(service.posts), 1)
        service.answer = {'code': 'SP-31'}
        self.assertEqual(self.send(service, code='SP-31'), 'SP-31')
        self.assertEqual(len(service.posts), 2)
        service.answer = ConnectionError()
        # 查到上次的投稿被退回，才可以再投。再丢一次回复时，那条旧的退回记录不能当成这次的结果。
        service.rows = [dict(work(), id=40, version='1.0.0', slug='axis-'+sha256(CONTENT).hexdigest()[:16], mine=1, status='rejected')]
        for _ in range(3):
            self.assertRaises(publishing.Uncertain, self.send, service)
        self.assertEqual(len(service.posts), 3)
        service.rows = [dict(service.rows[0], revision=90, status='pending')]
        self.assertEqual(self.send(service), 'SP-40')
        self.assertEqual(len(service.posts), 3)

    def test_another_device_or_account_never_settles_a_lost_reply(self):
        # 另一台设备更新了同一作品，内容不同，不管什么状态都不算这次的结果。
        row = dict(work(wa.export(replace(AXIS, name='旧版'))), mine=1, version='1.0.0')
        other = dict(work(wa.export(replace(AXIS, name='别处'))), mine=1, revision=90)
        for version in ('1.0.1', '1.0.2'):
            for status in ('rejected', 'pending', 'published'):
                with self.subTest(version=version, status=status), patch.dict(publishing.unconfirmed, clear=True):
                    service = Service([row], ConnectionError())
                    self.assertRaises(publishing.Uncertain, self.send, service, code='SP-31')
                    service.rows = [dict(other, version=version, status=status), row]
                    self.assertRaises(publishing.Uncertain, self.send, service, code='SP-31')
                    self.assertEqual(len(service.posts), 1)
        # 同一内容换账号投，互不影响。换回来仍要等原来那次的结果。
        service = Service(answer=ConnectionError())
        self.assertRaises(publishing.Uncertain, self.send, service)
        service.login, service.answer = 'Other', {'code': 'SP-50'}
        self.assertEqual(self.send(service), 'SP-50')
        service.login = 'Helper'
        self.assertRaises(publishing.Uncertain, self.send, service)
        self.assertEqual(len(service.posts), 2)

    def test_old_rejected_record_is_not_taken_as_the_lost_reply(self):
        rejected = dict(work(), id=40, version='1.0.0', slug='axis-'+sha256(CONTENT).hexdigest()[:16], mine=1, status='rejected')
        service = Service([rejected], ConnectionError())
        for _ in range(3):
            self.assertRaises(publishing.Uncertain, self.send, service)
        self.assertEqual(len(service.posts), 1)
        # 已经待审或公开的同一内容不再发送。
        publishing.unconfirmed.clear()
        for status in ('pending', 'published'):
            service.rows = [dict(rejected, status=status)]
            with self.assertRaisesRegex(publishing.Unavailable, 'SP-40'):
                self.send(service)
        self.assertEqual(len(service.posts), 1)

    def test_upload_limits_follow_the_kind(self):
        client = client_for(self, Service())
        del client.request
        with patch('requests.Session.request', side_effect=AssertionError('不该发送')):
            self.assertRaises(cloud.Refused, client.request, 'publish', {}, upload=b'x'*(256*1024+1), kind='axis')
            self.assertRaises(cloud.Refused, client.request, 'publish', {}, upload=b'', kind='axis')
            client.token = ''
            self.assertRaises(cloud.Refused, client.request, 'publish', {}, upload=b'x', kind='axis')
        client.token = 'mock'
        with patch('requests.Session.request') as post:
            response = post.return_value.__enter__.return_value
            response.status_code = 201
            response.iter_content.return_value = [b'{"code":"SP-31"}']
            client.request('publish', {'title': '速切'}, upload=CONTENT, kind='axis')
            self.assertEqual(post.call_args.kwargs['files'], {'file': ('axis.json', CONTENT, 'application/json')})
            for status, kind in [(400, cloud.Refused), (401, cloud.Expired), (409, cloud.Refused), (429, cloud.Refused), (500, ValueError)]:
                response.status_code = status
                with self.assertRaises(kind) as caught:
                    client.request('publish', {}, upload=CONTENT, kind='axis')
                self.assertEqual(isinstance(caught.exception, cloud.Refused), status < 500)
                self.assertNotIn('路线', str(caught.exception))


@skipUnless(DESKTOP, '需要桌面框架')
class Window(PageCase):
    def wait(self, condition):
        end = time.monotonic()+4
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return
            time.sleep(.01)
        self.fail('等待分享窗口超时')

    def share(self, service, steps, token='mock', modern=False):
        from ok.ui.qt.kit import Dialog
        self.build(modern)
        client = client_for(self, service, token)

        def drive(dialog):
            dialog.open()
            steps(dialog, client)
            dialog._finish(False, 'cancel')
        with patch.object(Dialog, 'exec', drive):
            return axis_share.share_dialog(self.shop, client, AXIS, CONTENT)

    def test_check_write_submit_and_copy_in_one_window(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        service = Service()

        def steps(dialog, client):
            self.assertIn('都会公开', dialog.message_label.text())
            self.assertFalse(dialog.form.isVisible())
            self.wait(lambda: dialog.user)
            dialog.ok_button.click()
            self.assertEqual(dialog.name.text(), AXIS.name)
            self.assertFalse(dialog.ok_button.isEnabled())
            dialog.about.setPlainText('适合新手')
            self.press(dialog.name, Qt.Key_Return)
            self.assertFalse(service.posts)
            dialog.ok_button.click()
            dialog.reject()     # 正在提交时不能关
            self.assertTrue(dialog.isVisible())
            self.wait(lambda: dialog.step == 'done')
            self.assertEqual(dialog.receipt.text(), 'SP-31')
            with patch.object(QApplication, 'clipboard') as clip:
                dialog.ok_button.click()
                clip.return_value.setText.assert_called_once_with('SP-31')
        self.share(service, steps, modern=True)
        self.assertEqual(len(service.posts), 1)

    def test_login_inside_the_window_then_update_an_old_work(self):
        from PySide6.QtGui import QDesktopServices
        service = Service([dict(work(wa.export(replace(AXIS, name='旧版'))), mine=1, description='原说明')])

        def steps(dialog, client):
            dialog.ok_button.click()
            self.assertTrue(dialog.login.isVisible())
            with (patch.object(QDesktopServices, 'openUrl', return_value=True) as browser,
                  patch.object(client, 'poll', side_effect=[False, True]) as poll):
                dialog.login.click()
                self.assertIn('#pair=', browser.call_args.args[0].toString())
                self.assertIn('配对码', dialog.status.text())
                self.assertFalse(dialog.ok_button.isEnabled())
                dialog.poll()
                self.wait(lambda: not dialog.job)
                client.token = 'mock'
                dialog.poll()
                self.wait(lambda: dialog.user)
                self.assertEqual(poll.call_count, 2)
            self.assertFalse(dialog.login.isVisible())
            dialog.target.setCurrentIndex(1)
            self.assertIn('将更新 SP-31', dialog.status.text())
            self.assertEqual(dialog.about.toPlainText(), '原说明')
            dialog.notes.setPlainText('改了循环')
            dialog.ok_button.click()
            self.wait(lambda: dialog.step == 'done')
        self.share(service, steps, token='')
        self.assertEqual(service.posts[0][0]['expected'], 'test-axis')

    def test_expired_session_asks_to_login_again(self):
        service = Service()
        service.login = ''

        def steps(dialog, client):
            self.wait(lambda: not dialog.job)
            dialog.ok_button.click()
            self.assertTrue(dialog.login.isVisible())
            self.assertIn('登录已失效', dialog.status.text())
        self.share(service, steps)

    def test_switching_works_replaces_only_untouched_fields(self):
        first = dict(work(), mine=1, title='甲', description='甲的说明', tags=['零命'])
        service = Service([first, dict(first, id=32, slug='axis-b', title='乙', description='乙的说明')])

        def steps(dialog, client):
            self.wait(lambda: dialog.user)
            dialog.ok_button.click()

            def filled():
                return dialog.name.text(), dialog.tags.text(), dialog.about.toPlainText()
            fresh = filled()
            self.assertEqual(fresh, (AXIS.name, ' '.join(AXIS.team), ''))
            for index in (1, 2, 0):
                dialog.target.setCurrentIndex(index)
                item = dialog.chosen()
                self.assertEqual(filled(), (item.name, ' '.join(item.tags), item.description) if item else fresh)
            dialog.about.setPlainText('自己写的')
            for index in (1, 2, 0):
                dialog.target.setCurrentIndex(index)
                self.assertEqual(dialog.about.toPlainText(), '自己写的')
        self.share(service, steps)

    def test_session_expiring_while_writing_keeps_text_and_choice(self):
        from PySide6.QtGui import QDesktopServices
        row = dict(work(wa.export(replace(AXIS, name='旧版'))), mine=1, description='原说明')
        for stage in ('works/', 'publish/quota', 'publish'):
            with self.subTest(stage=stage):
                service, expired = Service([row]), [True]

                def request(endpoint, *args, **options):
                    if expired[0] and (endpoint == stage or stage == 'works/' and endpoint.startswith(stage)):
                        raise cloud.Expired
                    return service(endpoint, *args, **options)

                def steps(dialog, client):
                    client.request = request
                    self.wait(lambda: dialog.user)
                    dialog.ok_button.click()
                    dialog.target.setCurrentIndex(1)
                    dialog.about.setPlainText('新的说明')
                    dialog.ok_button.click()
                    self.wait(lambda: not dialog.job)
                    self.assertIn('登录已失效', dialog.status.text())
                    self.assertFalse(dialog.ok_button.isEnabled())
                    self.assertTrue(dialog.login.isVisible())
                    expired[0] = False
                    with (patch.object(QDesktopServices, 'openUrl', return_value=True),
                          patch.object(client, 'poll', return_value=True)):
                        dialog.login.click()
                        dialog.poll()
                        self.wait(lambda: dialog.user)
                    self.assertEqual(dialog.target.count(), 2)
                    self.assertEqual((dialog.chosen().code, dialog.about.toPlainText()), ('SP-31', '新的说明'))
                    dialog.ok_button.click()
                    self.wait(lambda: dialog.step == 'done')
                self.share(service, steps)
                self.assertEqual(len(service.posts), 1)

    def test_signed_out_answers_ask_for_login_everywhere(self):
        service = Service([dict(work(), mine=1)])
        service.login = ''
        plain = service.__call__
        client = client_for(self, lambda endpoint, *a, **k: dict(plain(endpoint, *a, **k), user=None))
        with self.assertRaises(cloud.Expired):
            axis_share.publish(client, AXIS, '说明', title='', code='SP-31')

    def test_offline_offers_retry_instead_of_login(self):
        service = Service()

        def steps(dialog, client):
            self.wait(lambda: dialog.offline)
            dialog.ok_button.click()
            self.assertEqual(dialog.login.text(), '重试')
            client.request = service
            dialog.login.click()
            self.wait(lambda: dialog.user)
            self.assertFalse(dialog.login.isVisible())
        self.share(lambda *_, **__: (_ for _ in ()).throw(ConnectionError()), steps)

    def test_lost_reply_is_checked_after_reopening_and_never_sent_twice(self):
        old = dict(work(wa.export(replace(AXIS, name='旧版'))), mine=1, description='原说明')
        new = dict(work(), id=40, version='1.0.0', slug='axis-'+sha256(CONTENT).hexdigest()[:16], mine=1, status='pending')
        update = dict(work(), slug='test-axis', mine=1, status='pending', version='1.2.1', revision=90)
        for index, arrived, code in ((0, new, 'SP-40'), (1, update, 'SP-31')):
            for answer in (ConnectionError(), {'code': 'SP-0'}):
                with self.subTest(code=code, answer=answer), patch.dict(publishing.unconfirmed, clear=True):
                    service = Service([old], answer)

                    def attempt(words, done):
                        def steps(dialog, client):
                            self.wait(lambda: dialog.user)
                            dialog.ok_button.click()
                            dialog.target.setCurrentIndex(index)
                            dialog.about.setPlainText('适合新手')
                            dialog.ok_button.click()
                            self.wait(lambda: not dialog.job)
                            self.assertIn(words, dialog.status.text())
                            self.assertEqual(dialog.step == 'done', done)
                            self.assertEqual(dialog.about.toPlainText(), '适合新手')
                            if done:
                                self.assertEqual(dialog.receipt.text(), code)
                        self.share(service, steps)
                        self.assertEqual(len(service.posts), 1)
                    attempt('可能已经送达', False)
                    attempt('还没查到', False)      # 关掉重开，列表还没更新
                    service.rows = [arrived, old] if index else [old, arrived]
                    attempt('审核通过后', True)
                    self.assertFalse(publishing.unconfirmed)

    def test_login_elsewhere_is_picked_up_by_the_same_session_file(self):
        client = cloud.Client('https://one.example', self.root)
        self.assertFalse(client.sync())
        client.path.parent.mkdir(parents=True, exist_ok=True)
        client.path.write_bytes(b'sealed')
        self.assertTrue(client.sync())
        self.assertFalse(client.sync())
