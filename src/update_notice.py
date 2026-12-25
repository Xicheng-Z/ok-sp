"""沿用「关于」的后台检查，启动提示只带玩家去看更新内容。"""
import logging
import re
from types import SimpleNamespace


log = logging.getLogger('ok')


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

    window._startup_update_check = check_once
    card.new_version_available.disconnect(window._show_new_version_toast)
    card.new_version_available.connect(notify, Qt.ConnectionType.SingleShotConnection)
    card.update_button.clicked.disconnect(card.update_to_selected_version)
    card.update_button.clicked.connect(update)
