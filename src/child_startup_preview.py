"""在原有 close_apps 设置中按进程名选择。只读登录入口，不执行启动命令。"""

import ntpath
import os
import re

from src import child_startup_isolation as isolation
from src.child_session_guard import is_protected_name, protection_reason

DEFAULTS = {'QQ.exe': 'QQ', 'Weixin.exe': '微信', 'WeChat.exe': '微信（旧版）'}


def _exe(path, *, display=False):
    name = ntpath.basename((path or '').strip().strip('"'))
    if display and is_protected_name(name):
        return name
    if (not name.lower().endswith('.exe') or any(c in name for c in ',%/:*?"<>|')
            or is_protected_name(name) or name.lower() in {
                'cmd.exe', 'powershell.exe', 'pwsh.exe', 'python.exe', 'pythonw.exe',
                'rundll32.exe', 'wscript.exe', 'cscript.exe', 'mshta.exe', 'msiexec.exe'}):
        return ''
    return name


def _run_exe(value, *, display=False):
    if not isinstance(value, str):
        return ''
    match = re.match(r'^\s*(?:"([^"]+)"|([^\s"]+))(?:\s|$)', value)
    return _exe(match.group(1) or match.group(2), display=display) if match else ''


def _run_names():
    import winreg

    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run',
                             0, winreg.KEY_QUERY_VALUE)
    except FileNotFoundError:
        return
    with key:
        for index in range(winreg.QueryInfoKey(key)[1]):
            name, value, _ = winreg.EnumValue(key, index)
            yield name or '（默认值）', _run_exe(value, display=True)


def _folder_names():
    from ok.child_session import host

    import pythoncom
    from win32com.shell import shell

    pythoncom.CoInitialize()
    try:
        with os.scandir(host.startup_folder()) as entries:
            for item in entries:
                if item.name.casefold() == 'desktop.ini' or not item.is_file(follow_symlinks=False):
                    continue
                exe = _exe(item.name, display=True)
                if item.name.lower().endswith('.lnk'):
                    try:
                        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
                        link.QueryInterface(pythoncom.IID_IPersistFile).Load(item.path, 0)
                        exe = _exe(link.GetPath(shell.SLGP_RAWPATH)[0], display=True)
                    except Exception:
                        exe = ''
                    finally:
                        link = None
                yield item.name, exe
    finally:
        pythoncom.CoUninitialize()


def _login_task(task, accounts):
    if not task.Enabled:
        return False
    return any(trigger.Type == 9 and trigger.Enabled and (trigger.UserId or '').casefold() in accounts
               for trigger in task.Definition.Triggers)


def task_accounts():
    import win32api
    import win32com.client
    import win32security

    account = win32api.GetUserNameEx(2)  # NameSamCompatible
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
        sid = win32security.ConvertSidToStringSid(sid)
    finally:
        token.Close()
    accounts = {account.casefold(), sid.casefold(), win32api.GetUserName().casefold()}
    return sid, accounts


def _read_tasks(names):
    import win32com.client
    sid, accounts = task_accounts()
    service = win32com.client.dynamic.Dispatch('Schedule.Service')
    service.Connect()
    folders = [service.GetFolder('\\')]
    partial = False
    while folders:
        folder = folders.pop()
        try:
            for child in folder.GetFolders(0):
                if child.Path.casefold() != r'\microsoft':
                    folders.append(child)
            for task in folder.GetTasks(1):
                try:
                    if _login_task(task, accounts):
                        actions = task.Definition.Actions
                        exe = ''
                        if actions.Count == 1 and actions.Item(1).Type == 0:
                            exe = _exe(actions.Item(1).Path, display=True)
                        if isolation.TAKEOVER and (task.Definition.Triggers.Count != 1 or
                                (task.Definition.Principal.UserId or '').casefold() not in accounts):
                            exe = ''
                        names.append((task.Path.replace(sid, '当前用户'), exe))
                except Exception:
                    partial = True
        except Exception:
            partial = True
    return not partial


def _task_names():
    import pythoncom

    names = []
    pythoncom.CoInitialize()
    try:
        try:
            failed = not _read_tasks(names)
        except Exception:
            # 先释放 COM 对象和异常回溯，再退出当前线程的 COM 环境。
            failed = True
    finally:
        pythoncom.CoUninitialize()
    yield from names
    if failed:
        raise OSError('incomplete task list')


def preview(*, include_packages=False):
    from ok.child_session import win_api
    import win32ts

    if win_api.current_session_id() != win32ts.WTSGetActiveConsoleSessionId():
        return [], ['请在本机主桌面查看启动项']
    rows, errors = [], []
    sources = [('Run', _run_names), ('启动文件夹', _folder_names), ('登录任务', _task_names)]
    if include_packages:
        sources.append(('MSIX', isolation.packages))
    for title, read in sources:
        try:
            for label, exe in read():
                rows.append((title, label if include_packages else ' '.join(label.split()), exe))
        except Exception:
            errors.append(f'{title} 未能完整读取')
    return rows, errors


def choices(selected, rows):
    # 多个启动入口可能指向同一进程。保存时只使用进程名，保留用户手填项的拼写。
    names, sources = {}, {}
    for name in [*selected, *DEFAULTS]:
        names.setdefault(name.casefold(), name)
    for source, label, exe in rows:
        if exe:
            names.setdefault(exe.casefold(), exe)
            sources.setdefault(exe.casefold(), []).append(f'{source} · {label}')
    labels = {key.casefold(): label for key, label in DEFAULTS.items()}
    for key, name in names.items():
        yield labels.get(key, name), name, '、'.join(sources.get(key, [])) or ('常用' if key in labels else '已添加')
    for source, label, exe in rows:
        if not exe:
            yield label, '', f'{source} · 受保护或无法确认进程'


def protected_entry(label, exe):
    key = ntpath.basename(label).casefold()
    if key in {'okspchildsessionagent', 'okspchildsessionguard'}:
        return '子会话代理与保护任务'
    return protection_reason(ntpath.basename(exe)) or protection_reason(key)


def mark_protected(item, column, reason):
    item.setText(column, '保护 · ' + reason)
    item.setToolTip(column, reason)
    font = item.font(column)
    if font.pixelSize() > 0:
        font.setPixelSize(max(11, font.pixelSize()-1))
    else:
        font.setPointSizeF(max(9, font.pointSizeF()-1))
    item.setFont(column, font)
    item.setDisabled(True)


def add_preview(tab):
    from queue import SimpleQueue

    from PySide6.QtCore import Qt, QThreadPool, QTimer
    from PySide6.QtWidgets import QHBoxLayout, QTreeWidget, QTreeWidgetItem, QWidget
    from ok.ui.qt.kit.buttons import Button
    from ok.ui.qt.kit.dialogs import Dialog
    from ok.ui.qt.kit.labels import Label

    for setting in tab.settings_group.rows:
        if setting.control is getattr(tab, 'elevate_switch', None):
            setting.description_label.setText('游戏以管理员身份运行时开启，子会话内无需再次确认。')
        if isolation.MANUAL and setting.control is getattr(tab, 'auto_start_switch', None):
            setting.hide()
    edit = tab.close_apps_edit
    row = next(r for r in tab.settings_group.rows if r.control is edit)
    row.description_label.setText('从启动项选择，或用英文逗号分隔进程名。仅在子会话启动后生效。')
    panel = QWidget(row)
    layout = QHBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    button = Button('选择启动项', size='small', parent=panel)
    row.set_control(panel)
    edit.setMinimumWidth(0)
    layout.addWidget(edit, 1)
    layout.addWidget(button)

    def show(_checked=False):
        dialog = Dialog(tab, '在子会话中关闭',
                        ok_text='保存', cancel_text='取消', width=720)
        note = Label('下次启动子会话代理后的 3 分钟内关闭勾选的同名进程。不会修改 Windows 启动项。'
                     '列表可能包含已禁用项。', 'secondary', dialog, word_wrap=True)
        dialog.body.addWidget(note)
        listing = QTreeWidget(dialog)
        listing.setRootIsDecorated(False)
        listing.setHeaderLabels(['应用', '进程名', '启动来源'])
        listing.setColumnWidth(0, 185)
        listing.setColumnWidth(1, 155)
        listing.setMinimumHeight(190)
        listing.setAlternatingRowColors(True)
        dialog.body.addWidget(listing)
        status = Label('正在读取启动项…', 'secondary', dialog, word_wrap=True)
        dialog.body.addWidget(status)
        dialog.ok_button.setEnabled(False)
        results = SimpleQueue()
        selected = [name.strip() for name in edit.text().split(',') if name.strip()]
        keys = {name.casefold() for name in selected}
        items = []

        def read():
            try:
                results.put(preview())
            except Exception:
                results.put(([], ['未能确认当前桌面']))

        def update():
            if results.empty():
                return
            timer.stop()
            rows, errors = results.get()
            for label, exe, source in choices(selected, rows):
                item = QTreeWidgetItem(listing, [label, exe, source])
                for column in range(3):
                    item.setToolTip(column, item.text(column))
                reason = protected_entry(label, exe)
                if reason:
                    mark_protected(item, 2, reason)
                elif exe:
                    item.setCheckState(0, Qt.Checked if exe.casefold() in keys else Qt.Unchecked)
                    items.append((item, exe))
                else:
                    item.setDisabled(True)

            def count():
                n = sum(item.checkState(0) == Qt.Checked for item, _ in items)
                status.setText('  ·  '.join([f'已选择 {n} 项', *errors]))

            listing.itemChanged.connect(count)
            count()
            dialog.ok_button.setEnabled(True)

        timer = QTimer(dialog)
        timer.timeout.connect(update)
        timer.start(100)
        QThreadPool.globalInstance().start(read)
        try:
            if dialog.exec() and items:
                names = [exe for item, exe in items if item.checkState(0) == Qt.Checked]
                if names != selected:
                    edit.setText(', '.join(names))
                    tab._save_close_apps()
        finally:
            timer.stop()
            dialog.deleteLater()

    button.clicked.connect(show)
