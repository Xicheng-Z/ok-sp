"""单次发送与 ok-script AgentClient 的约定：真实客户端连接本地套接字，不涉及窗口或键鼠。"""
import importlib.util
import json
import socket
import threading
import unittest
from unittest.mock import patch

from src import child_session_runtime as rt


class Server:
    """按 script 逐条处理命令：'ok' 应答，'drop' 断开，'junk' 应答非 JSON，Event 则等到置位后再应答。"""

    def __init__(self, *script):
        self.script, self.seen, self.threads, self.conns = list(script), [], [], []
        self.lock = threading.Lock()
        self.stopping = False
        self.server = socket.create_server(('127.0.0.1', 0))
        self.port = self.server.getsockname()[1]
        self.accepting = threading.Thread(target=self.accept)
        self.accepting.start()

    def accept(self):
        while True:
            conn, _ = self.server.accept()
            if self.stopping:
                conn.close()
                return
            thread = threading.Thread(target=self.serve, args=(conn,))
            self.conns.append(conn)
            self.threads.append(thread)
            thread.start()

    def serve(self, conn):
        with conn, conn.makefile('rb') as reader:
            try:
                for line in reader:
                    request = json.loads(line)
                    if request['cmd'] == 'hello':
                        conn.sendall(b'{"ok": true}\n')
                        continue
                    with self.lock:
                        self.seen.append(request)
                        step = self.script.pop(0) if self.script else 'ok'
                    if step == 'drop':
                        return
                    if step == 'junk':
                        conn.sendall(b'junk\n')
                        continue
                    if step != 'ok':
                        step.wait(10)
                    conn.sendall(json.dumps({'ok': True, 'for': request['cmd']}).encode() + b'\n')
            except OSError:
                pass

    def close(self):
        self.stopping = True
        with socket.create_connection(('127.0.0.1', self.port)):
            pass
        self.accepting.join(5)
        self.server.close()
        for conn in self.conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for thread in self.threads:
            thread.join(5)


@unittest.skipUnless(importlib.util.find_spec('ok'), '需要 ok-script')
class SendOnceTests(unittest.TestCase):
    def connect(self, *script):
        from ok.child_session import client as ok_client
        server = Server(*script)
        client = ok_client.AgentClient('unused')
        client.agent_info = lambda: {'port': server.port, 'token': 't', 'pid': 1}
        self.addCleanup(server.close)
        self.addCleanup(client.close)
        return server, client, ok_client

    def test_installed_ok_script_still_supports_single_dispatch(self):
        # 升级 ok-script 后若这里失败，先适配 _send_once；不能退回会重发的 AgentClient.call。
        server, client, _ = self.connect()
        for name in rt._CLIENT_MEMBERS:
            self.assertTrue(hasattr(client, name), name)
        self.assertEqual(rt._send_once(client, 'click', {'x': 1})['for'], 'click')
        self.assertEqual(server.seen, [{'x': 1, 'cmd': 'click'}])
        self.assertEqual(client.call('ok_probe')['for'], 'ok_probe')  # 与 call 共用连接

    def test_missing_member_refuses_to_send(self):
        for name in rt._CLIENT_MEMBERS:
            with self.subTest(name=name):
                present = {member: None for member in rt._CLIENT_MEMBERS if member != name}
                with self.assertRaisesRegex(rt.InputNotSent, '不兼容'):
                    rt._send_once(type('Client', (), present)(), 'click', {})

    def test_lost_or_broken_reply_is_unclear_and_sent_once(self):
        for step in ('drop', 'junk'):
            with self.subTest(step=step):
                server, client, _ = self.connect(step)
                with self.assertRaisesRegex(rt.InputUnclear, '未重发'):
                    rt._send_once(client, 'click', {})
                self.assertIsNone(client._sock)
                self.assertEqual([r['cmd'] for r in server.seen], ['click'])

    def test_late_reply_is_not_read_as_the_next_answer(self):
        late = threading.Event()
        server, client, ok_client = self.connect(late)
        with patch.object(ok_client, 'CALL_TIMEOUT', 1.5):
            with self.assertRaises(rt.InputUnclear) as caught:
                rt._send_once(client, 'click', {})
            self.assertTrue(rt._timed_out(caught.exception))
        late.set()
        self.assertEqual(client.call('ok_probe')['for'], 'ok_probe')
        self.assertEqual([r['cmd'] for r in server.seen], ['click', 'ok_probe'])

    def test_failure_before_sending_is_definite(self):
        from ok.child_session import client as ok_client
        with socket.create_server(('127.0.0.1', 0)) as unused:
            port = unused.getsockname()[1]
        for info in (None, {'port': port, 'token': 't', 'pid': 1}):
            with self.subTest(info=bool(info)):
                client = ok_client.AgentClient('unused')
                client.agent_info = lambda info=info: info
                with self.assertRaisesRegex(rt.InputNotSent, '未发送'):
                    rt._send_once(client, 'click', {})


if __name__ == '__main__':
    unittest.main()
