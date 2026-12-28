"""「手机远程」页：总开关、地址、配对码和已配对的设备。也负责把接口要改的内容交给界面线程。"""
import logging
import threading
from concurrent.futures import Future

TITLE = '手机远程'
log = logging.getLogger('ok')
_service = None


def start(window):
    """主窗口显示后调用一次。没打开总开关时，不开线程、不监听端口。"""
    global _service
    if _service is None:
        from ok import og
        from src.phone.service import PhoneService
        _service = PhoneService(og.exit_event, hooks=_hooks(window))
        _service.apply()
    return _service


def _bridge():
    from PySide6.QtCore import QObject, Qt, Signal, Slot

    class Bridge(QObject):
        asked = Signal(object, object)

        def __init__(self):
            super().__init__()
            self.asked.connect(self.act, Qt.ConnectionType.QueuedConnection)

        @Slot(object, object)
        def act(self, work, answer):
            if not answer.set_running_or_notify_cancel():
                return
            try:
                answer.set_result(work())
            except BaseException as error:  # 原样交回给等着的那一边
                answer.set_exception(error)
    return Bridge()


def _hooks(window):
    from src.gacha.importer import run as read_gacha
    from src.phone.service import Hooks
    bridge = _bridge()

    class Desktop(Hooks):
        keep = bridge

        @staticmethod
        def ui(work):
            """在界面线程里做，等它做完。电脑上正开着对话框时也能排进去。"""
            if threading.current_thread() is threading.main_thread():
                return work()
            answer = Future()
            bridge.asked.emit(work, answer)
            try:
                return answer.result(15)
            except TimeoutError:
                answer.cancel()
                raise ValueError('电脑正忙，没有轮到这件事，请再试一次。') from None

        @staticmethod
        def refresh(what):
            """打开着的页面重新读取。刷新不成只是显示旧内容，不能让已经存好的改动报错。"""
            try:
                _refresh(window, what)
            except Exception as error:
                log.warning('电脑页面没有刷新：%s', type(error).__name__)

        @staticmethod
        def switch(task, on):
            from ok.ui.qt.tasks import tasks_page
            tasks_page.set_trigger_enabled(task, on)  # 用到时再取：互斥和唤醒是后来换上去的

        @staticmethod
        def notify(title, text):
            manager = getattr(window, 'notification_manager', None)
            if manager is not None:
                manager.submit(title, text)

        gacha_import = staticmethod(read_gacha)

        @staticmethod
        def delete_plugin(name):
            from ok import og
            og.task_manager.delete_imported_script(name)

        @staticmethod
        def update(version):
            card = window.about_tab.update_card
            index = next((i for i, one in enumerate(card.versions) if str(one['version']) == version), -1)
            if index < 0:  # 「关于」里还没查过
                import pyappify
                from ok import og
                card._run_in_background(lambda: pyappify.update_to_version(version, exit_event=og.exit_event), card._update_finished, 'phone update')
            else:
                card.update_to_version(version)
    return Desktop()


def _refresh(window, what):
    from src.look import desk as look
    if what == 'axis':
        page = getattr(window, 'axis_tab', None)
        if page is not None and page.is_built():
            page.page().reload()
    elif what == 'pending':
        from src.overview import refresh_pages
        refresh_pages()
    elif what == 'gacha':
        page = next((one for one in _pages(window) if one.objectName() == 'ok_sp_gacha_page'), None)
        if page is not None and page.is_built():
            page.page().reload()
    else:
        tasks = getattr(window, 'tasks_page', None)
        desk = vars(tasks).get('desk') if tasks is not None else None
        if isinstance(desk, look.Desk):
            desk.close_sheet(True)
            desk.reload()
            desk.refresh()
        elif tasks is not None and tasks.selected_task is not None:
            tasks.select_task(tasks.selected_task)


def _pages(window):
    from ok.ui.qt.shell.lazy_page import LazyPage
    return window.findChildren(LazyPage)


def build_page():
    from PySide6.QtCore import Qt, QTimer, QUrl
    from PySide6.QtGui import QDesktopServices
    from ok.ui.qt.kit import Button, Label, SettingGroup, SettingRow, Switch
    from ok.ui.qt.widget.Tab import Tab
    from src.phone import addresses
    from src.phone.service import LAN, TELL

    service = _service

    class PhonePage(Tab):
        def __init__(self):
            super().__init__()
            self.setObjectName('ok_sp_phone')
            self.add_widget(Label(TITLE, 'display'))
            group = SettingGroup()
            self.power = self._switch(group, '打开', '用手机或浏览器看进度、开始和停止任务、改设置。关着的时候谁也连不上。', service.on,
                                      lambda on: (service.set_on(on), self.refresh()))
            self.state_row = group.add_row(SettingRow('地址', '正在打开…'))
            self.state = self.state_row.description_label
            self.state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.open = Button('在浏览器打开', variant='primary')
            self.open.clicked.connect(self.browse)
            self.open_row = group.add_row(SettingRow('网页版', '不用安装。手机上用浏览器打开上面的地址也一样。', self.open))
            self.code = Button('显示配对码')
            self.code.clicked.connect(lambda: (service.pairing.new_code(), self.refresh()))
            self.code_row = group.add_row(SettingRow('配对码', '第一次用的手机或浏览器要填。只能用一次，5 分钟内有效。', self.code))
            self.lan = self._switch(group, '局域网也能打开', '同一个路由器下的设备，不装 Tailscale 也能用。没有加密，只在自己家里打开。',
                                    service.config.get(LAN) is True, service.set_lan)
            self.lan_row = group.rows[-1]
            self.tell = self._switch(group, '用助手的通知渠道告诉我', '跑完了、要你帮忙时，也从「设置 → 通知」里开着的渠道发一条。网页版只能靠它通知。',
                                     service.config.get(TELL) is True, lambda on: service.config.__setitem__(TELL, bool(on)))
            self.tell_row = group.rows[-1]
            self.add_widget(group)
            self.devices = SettingGroup('已配对的设备')
            self.add_widget(self.devices)
            self.listed = None
            self.timer = QTimer(self, interval=1000)
            self.timer.timeout.connect(self.refresh)
            self.refresh()

        @staticmethod
        def _switch(group, name, about, on, act):
            switch = Switch(on)
            switch.toggled.connect(act)
            switch.setAccessibleName(name)
            group.add_row(SettingRow(name, about, switch))
            return switch

        def showEvent(self, event):
            super().showEvent(event)
            self.refresh()
            self.timer.start()

        def hideEvent(self, event):
            self.timer.stop()
            super().hideEvent(event)

        def browse(self):
            if service.server is None:
                return
            if not service.pairing.current_code():  # 多半是第一次打开，顺手把配对码亮出来
                service.pairing.new_code()
            QDesktopServices.openUrl(QUrl(next(url for kind, url in service.server.urls if kind == addresses.LOCAL)))
            self.refresh()

        def refresh(self):
            on, server = service.on, service.server
            for row in (self.state_row, self.open_row, self.code_row, self.lan_row, self.tell_row):
                row.setVisible(on)
            lines = [f'{url}　{kind}' for kind, url in (server.urls if server else ())]
            self.state.setText('\n'.join([*lines, *([service.status] if service.status else [] if server else ['正在打开…'])]))
            code = service.pairing.current_code()
            self.code.setText(f'{code[0][:3]} {code[0][3:]}   {int(code[1]) // 60}:{int(code[1]) % 60:02d}' if code else '显示配对码')
            for button in (self.open, self.code):
                button.setEnabled(server is not None)
            devices = service.pairing.devices
            self.devices.setVisible(on and bool(devices))
            if devices != self.listed:
                self.listed = devices
                for row in self.devices.rows:
                    row.hide()
                    row.deleteLater()
                self.devices.rows = []
                for one in devices:
                    remove = Button('移除')
                    remove.clicked.connect(lambda _=False, device=one['id']: (service.pairing.remove(device), self.refresh()))
                    self.devices.add_row(SettingRow(one.get('name') or '没有名字的设备', f'{one.get("added")} 配对', remove))
    return PhonePage()
