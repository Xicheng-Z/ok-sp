"""连接自检、截图方式、日志、截图和更新。"""
import base64
import re
import secrets
import tempfile
import time
from pathlib import Path

from src.phone.asking import confirm

LOG = Path('logs/ok-script.log')
LINE = re.compile(r'^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d),\d+ (DEBUG|INFO|WARNING|ERROR|CRITICAL) (.+?) ([\w.\-]+):(.*)$')
LEVEL = {'INFO': 20, 'WARNING': 30, 'ERROR': 40, 'CRITICAL': 50}
SHOT = re.compile(r'^(\d{4}-\d\d-\d\d|\d\d-\d\d)?[_ ]?(.*?)(?:_original)?$')
PART = 600_000
STABLE = re.compile(r'v?\d+\.\d+\.\d+')


class Checks:
    actions = ('getCheck', 'getDevices', 'setDevice', 'getLog', 'getShots', 'getShot', 'exportLogs', 'getExport', 'getUpdate', 'installUpdate')

    def __init__(self, service):
        self.service, self._exports, self._versions = service, {}, []

    # ---- 连接 ----
    def getCheck(self, _command):
        from src.connection_check import run_check
        report, _, brief = run_check()
        return {'overall': report.overall, 'summary': brief, 'items': [
            {'name': one.label, 'status': one.status, 'text': one.detail, 'advice': one.suggestion} for one in report.items]}

    def getDevices(self, _command):
        from ok import og
        manager = og.device_manager
        device = manager.get_preferred_device() or {}
        return {'editable': bool(og.executor.paused), 'device': device.get('imei'), 'capture': manager.get_preferred_capture(),
                'interaction': manager.get_preferred_interaction(),
                'devices': [{'key': one.get('imei'), 'label': ' · '.join(str(part) for part in (one.get('nick'), one.get('resolution')) if part) or '游戏窗口',
                             'here': bool(one.get('connected'))} for one in manager.get_devices()],
                'captures': list(manager.available_capture_methods(device) or ()), 'interactions': list(manager.available_interaction_methods(device) or ()),
                'child': self._child(manager)}

    @staticmethod
    def _child(manager):
        from src.config import child_selected
        if not getattr(manager, 'child_session_config', None):
            return '这次启动没有用子会话。要用的话，在电脑上带 --child-session 启动。'
        if not child_selected(manager):
            return '可以用子会话，现在选的是普通窗口。'
        return '子会话已经连上。' if manager.child_session_client().try_call('ping') is not None else '子会话还没连上。第一次登录要在电脑上输入 Windows 密码。'

    def setDevice(self, command):
        """和电脑的连接面板一样，助手暂停时才能改。"""
        from ok import og
        now, kind, value = self.getDevices(command), command.get('kind'), command.get('value')
        if not now['editable'] or self.service.active_tasks() or self.service.launching:
            raise ValueError('助手正在看画面，先暂停它再改。')
        choices = {'device': [one['key'] for one in now['devices']], 'capture': now['captures'], 'interaction': now['interactions']}
        if kind not in choices or value not in choices[kind]:
            raise ValueError('没有这个选项。')
        manager = og.device_manager
        act = {'device': lambda: manager.set_preferred_device(imei=value), 'capture': lambda: manager.set_capture(value),
               'interaction': lambda: manager.set_interaction(value)}[kind]
        self.service.hooks.ui(act)
        return self.getDevices(command)

    # ---- 日志和截图 ----
    def getLog(self, command):
        """从上次读到的地方接着给。brief 只要日志小窗里那种短句。"""
        from src import log_overlay
        after, brief = command.get('after'), command.get('brief') is True
        after = after if type(after) is int else 0
        try:
            size = LOG.stat().st_size
        except OSError:
            return {'lines': [], 'after': 0}
        start = after if 0 < after <= size else max(0, size - 200_000)
        with LOG.open('rb') as stream:
            stream.seek(start)
            data = stream.read(600_000)
        whole = data[:data.rfind(b'\n') + 1]
        rows, home, texts = [], str(Path.home()), whole.decode('utf-8', 'replace').splitlines()
        for text in texts[0 if start in (0, after) else 1:]:
            found = LINE.match(text)
            if not found or found[3] == 'DEBUG':
                continue
            tone = {'WARNING': 'warn', 'ERROR': 'bad', 'CRITICAL': 'bad'}.get(found[3])
            if brief:
                said = log_overlay.translate(found[5], found[6], LEVEL[found[3]])
                if said and (not rows or rows[-1]['text'] != said[1]):
                    rows.append({'at': found[2], 'tone': said[0], 'text': said[1]})
            else:
                rows.append({'at': found[2], 'tone': tone, 'text': found[6].replace(home, '~')[:400]})
        return {'lines': rows[-500:], 'after': start + len(whole)}

    @staticmethod
    def _folder():
        from ok import og
        return Path(getattr(getattr(og.ok, 'screenshot', None), 'screenshot_folder', None) or 'screenshots')

    def _shots(self):
        folder, found = self._folder(), []
        for place, wrong in ((folder, False), (folder / 'error', True)):
            for path in place.glob('*.png') if place.is_dir() else ():
                if not path.stem.endswith('_boxed'):
                    found.append((path.stat().st_mtime, path, wrong))
        return sorted(found, reverse=True)[:200]

    def getShots(self, _command):
        from src.phone.server import text_of
        return {'shots': [{'id': f'{"error/" if wrong else ""}{path.name}', 'at': text_of(at), 'wrong': wrong} for at, path, wrong in self._shots()]}

    def getShot(self, command):
        """截图存盘时左下角的 UID 已经遮住。编号要在列表里，不当成路径用。"""
        import cv2
        import numpy as np
        from src.phone.picture import data_uri
        path = next((path for _, path, wrong in self._shots() if f'{"error/" if wrong else ""}{path.name}' == command.get('id')), None)
        if path is None:
            raise ValueError('这张截图已经不在了。')
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError('这张截图打不开。')
        high, wide = image.shape[:2]
        if wide > 1600:
            image = cv2.resize(image, (1600, round(high * 1600 / wide)), interpolation=cv2.INTER_AREA)
        done, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not done:
            raise ValueError('这张截图打不开。')
        return {'image': data_uri(data.tobytes())}

    def exportLogs(self, command):
        """和电脑日志页的导出一样：最近一天的日志和截图，最多 20 MB。to='pc' 时放进电脑的下载文件夹。"""
        from ok import og
        from ok.util.file import get_downloads_folder
        from ok.util.log_export import build_log_archive
        here = command.get('to') == 'pc'
        confirm(command, '导出最近一天的日志和截图？', ['里面有任务记录、游戏截图和电脑上的文件夹名字。截图遮住了 UID，但可能有昵称和聊天。',
                                             '会放进电脑的「下载」文件夹。' if here else '会下载到这个设备。', '发给别人以前，请先看一遍。'], '导出')
        name = f'ok-sp-log-{time.strftime("%Y%m%d-%H%M%S")}.zip'
        path = Path(get_downloads_folder() if here else tempfile.mkdtemp(prefix='oksp-phone-')) / name
        result = build_log_archive(path, [(Path.cwd() / 'logs', 'logs')], [(self._folder(), 'screenshots')],
                                   info_lines=[f'app: ok-sp {og.config.get("version", "")}'])
        if here:
            return {'text': f'已经放进电脑的「下载」文件夹：{name}'}
        self._forget()
        token = secrets.token_hex(8)
        self._exports[token] = path
        return {'file': token, 'name': name, 'size': result.size}

    def getExport(self, command):
        """一段一段取。取完就从电脑上删掉。"""
        path, at = self._exports.get(command.get('file')), command.get('at')
        if path is None or type(at) is not int or at < 0:
            raise ValueError('这份导出已经不在了，请重新导出。')
        with path.open('rb') as stream:
            stream.seek(at)
            data = stream.read(PART)
        if at + len(data) >= path.stat().st_size:
            self._forget()
        return {'data': base64.b64encode(data).decode(), 'next': at + len(data)}

    def _forget(self):
        for path in self._exports.values():
            path.unlink(missing_ok=True)
            try:
                path.parent.rmdir()
            except OSError:
                pass
        self._exports.clear()

    # ---- 更新 ----
    def getUpdate(self, _command):
        import pyappify
        from ok import og
        now = str(og.config.get('version'))
        if not pyappify.is_package_install():
            return {'version': now, 'installed': False, 'versions': [], 'text': '这份助手是从源码或启动器运行的，不能在这里更新。'}
        from src.update_notice import _online
        found = _online(lambda: pyappify.get_version_list(release_only=True, exit_event=og.exit_event))
        self._versions = [one for one in found if STABLE.fullmatch(str(one.get('version'))) and not one.get('prerelease')][:12]
        return {'version': now, 'installed': True, 'versions': [
            {'version': str(one['version']), 'newer': one.get('relation') == 'newer', 'notes': str(one.get('notes') or one.get('update_note') or '')[:4000]}
            for one in self._versions]}

    def installUpdate(self, command):
        version = next((str(one['version']) for one in self._versions if str(one['version']) == command.get('version')), None)
        if version is None:
            raise ValueError('请先检查更新。')
        if self.service.active_tasks() or self.service.gacha.state['running']:
            raise ValueError('任务正在运行，等它结束再更新。')
        confirm(command, f'把助手换成 {version}？', ['助手会关掉，更新后自己重新打开，这几分钟里连不上。', '一直连不上的话，要到电脑前打开它。'], '更新')
        self.service.hooks.ui(lambda: self.service.hooks.update(version))
