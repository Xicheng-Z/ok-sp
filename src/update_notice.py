"""沿用「关于」的后台检查，启动提示只带玩家去看更新内容。证书没通过时多认一份根证书再试。"""
import logging
import re
from types import SimpleNamespace


log = logging.getLogger('ok')
RELEASES = 'https://github.com/Xicheng-Z/ok-sp/releases/latest'
CERTIFICATE_FAILED = '更新网站的证书没有通过验证'
CERTIFICATE_HELP = r"""• 可能是代理、加速器或杀毒软件换掉了证书，也可能是电脑日期不对，处理后再试一次。
• 有 Mirror酱 CDK 的，可以在下面换更新源。
• 还不行就点「下载」，用浏览器从发布页下载新版，解压到新文件夹，不要覆盖旧的。
• 设置和记录在旧文件夹的 data\apps\ok-sp\working\configs，退出助手后复制到新文件夹的同一位置。"""


def _with_bundled_roots(operation):
    """除了 Windows 里的根证书，再认随包的一份（certifi），只管这一次。证书照常验证。

    Windows 不会一次装全根证书，用到了才补。Python 只读已经装上的，也不会叫 Windows 去补。
    """
    import ssl
    import urllib.request
    import certifi

    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=context)))
    try:
        return operation()
    finally:
        urllib.request.install_opener(None)  # 下次重新读证书和代理设置，关掉代理后不用重启助手


def _verified(operation):
    """证书没通过时多认一份根证书再试一次，还不行才报给玩家。别的错误照旧。"""
    for attempt in (operation, lambda: _with_bundled_roots(operation)):
        try:
            return attempt()
        except Exception as exc:
            if 'CERTIFICATE_VERIFY_FAILED' not in str(exc):  # PyAppify 只留下文字，没有原来的错误类型
                raise
            log.warning('%s，%s', CERTIFICATE_FAILED, exc)
            error = exc
    raise RuntimeError(CERTIFICATE_FAILED) from error


def _check(about):
    from PySide6.QtCore import Qt
    from pyappify.versions import version_tag_key

    card = about.update_card
    api = card.pyappify_module
    current = version_tag_key(card.current_version)
    status = card.status_label.text()

    def stable_versions(*, release_only, exit_event):
        try:
            versions = api.get_version_list(release_only=True, exit_event=exit_event)
            stable = []
            for item in versions:
                version = item['version']
                if item.get('prerelease') or not re.fullmatch(r'v?\d+\.\d+\.\d+', version):
                    continue
                # 当前装的是测试版时，PyAppify 把正式版标成 other。按它的标签顺序判断。
                if item.get('relation') == 'other' and current and version_tag_key(version) > current:
                    item = dict(item, relation='newer')
                stable.append(item)
            return stable
        except Exception as exc:
            # 框架会把检查异常写成错误，日志小窗也会显示。
            log.warning('启动时检查更新失败，%s', str(exc).split('\n')[0])
            return []

    def restore_if_empty(result):
        if not result[1]:
            card._set_status(status)

    # OK 3.0.26 在主线程取出 get_version_list，再交给后台。只替换这一次，不动手动检查和测试版勾选。
    card._versions_loaded.connect(restore_if_empty, Qt.ConnectionType.SingleShotConnection)
    card.pyappify_module = SimpleNamespace(get_version_list=stable_versions)
    try:
        about.check_for_updates(automatic=True)
    finally:
        card.pyappify_module = api


def install(window):
    from PySide6.QtCore import Qt
    from ok.ui.qt.kit import show_toast

    about = getattr(window, 'about_tab', None)
    if about is None or about.update_card is None:  # 管家禁用更新时，OK 已记录原因
        return
    card = about.update_card
    checked = False

    def check_once():
        nonlocal checked
        if checked or card._busy:
            return
        checked = True
        # 图形启动器自行管理版本。源码检查会拉取 Git 对象和标签。
        if not card.pyappify_module.is_package_install():
            log.info('当前安装方式不在助手启动时检查更新')
            return
        _check(about)

    def notify(version):
        show_toast(window, '在「关于」里查看更新内容，再决定是否更新。', title=f'发现新版本 {version}',
                   tone='accent', duration=0, actions=[('查看更新', lambda: window.switch_to(about), 'primary')])

    def update():
        from src.overlay_keys import assisting
        from src.windows import _task_running
        if _task_running() or assisting():
            show_toast(window, '任务正在运行，请等任务结束后再更新。', tone='warning')
            return
        card.update_to_selected_version()

    def explain(result):
        if result[1] == CERTIFICATE_FAILED:
            card._set_notes(CERTIFICATE_HELP)

    # 手动检查和更新都经过框架的这一个后台入口。
    background = card._run_in_background
    card._run_in_background = lambda operation, *args: background(lambda: _verified(operation), *args)
    card._versions_loaded.connect(explain)
    card._update_finished.connect(explain)
    card.download_url = RELEASES  # 检查或更新失败时，框架会在提示旁边显示「下载」
    window._startup_update_check = check_once
    card.new_version_available.disconnect(window._show_new_version_toast)
    card.new_version_available.connect(notify, Qt.ConnectionType.SingleShotConnection)
    card.update_button.clicked.disconnect(card.update_to_selected_version)
    card.update_button.clicked.connect(update)
