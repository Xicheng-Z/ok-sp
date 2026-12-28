"""创意工坊内的本地、社区采集路线。"""
from pathlib import Path

from src import workshop_routes as library


def route_dialog(parent, action='local'):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QLineEdit, QDialog, QFileDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout
    from ok.ui.qt.kit import Button, ComboBox, Label, theme
    from concurrent.futures import ThreadPoolExecutor
    from src.workshop_cloud import Client
    dialog = QDialog(parent)
    dialog.setWindowTitle('创意工坊 · 采集路线')
    dialog.resize(590,480)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22,20,22,18)
    layout.setSpacing(12)
    layout.addWidget(Label('采集路线','display'))
    layout.addWidget(Label('每种材料可启用一条路线。在「按材料自动采集」中选同一材料即可运行。','secondary',word_wrap=True))
    combo = ComboBox()
    combo.setAccessibleName('选择采集路线')
    layout.addWidget(combo)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlaceholderText('暂无路线。逐点录制后会自动出现在这里，也可以导入社区路线。')
    layout.addWidget(details,1)
    status = Label('','secondary',word_wrap=True)
    layout.addWidget(status)
    bar = QHBoxLayout()
    load = Button('导入 JSON','download','secondary','small')
    export = Button('导出 JSON',None,'secondary','small')
    use = Button('启用此路线',None,'primary','small')
    cloud = Button('工坊下载','globe','secondary','small')
    bar.addWidget(cloud)
    bar.addWidget(load)
    bar.addWidget(export)
    bar.addStretch()
    bar.addWidget(use)
    layout.addLayout(bar)
    items = []

    def browse():
        page = QDialog(dialog)
        page.setWindowTitle('工坊下载 · 采集路线')
        page.resize(530,250)
        col = QVBoxLayout(page)
        top = QHBoxLayout()
        code = QLineEdit()
        code.setPlaceholderText('可输入分享码 SP-123，留空查看公开路线')
        search = Button('查询','refresh','secondary','small')
        top.addWidget(code,1)
        top.addWidget(search)
        col.addLayout(top)
        results = ComboBox()
        col.addWidget(results)
        message = Label('','secondary',word_wrap=True)
        col.addWidget(message,1)
        fetch = Button('下载到路线库','download','primary','small')
        col.addWidget(fetch)
        theme.install(page)
        client = Client(previews={(library.KIND,library.SCHEMA):library.preview})
        works = []
        pool = ThreadPoolExecutor(max_workers=1)
        timer = QTimer(page)
        future = None
        def start(job):
            nonlocal future
            search.setEnabled(False)
            fetch.setEnabled(False)
            results.setEnabled(False)
            message.setText('正在连接创意工坊…')
            future = pool.submit(job)
            timer.start(80)

        def query():
            text = code.text().strip().upper().removeprefix('SP-')
            if text and not (text.isascii() and text.isdecimal() and len(text)<=12):
                message.setText('请输入数字分享码，例如 SP-123')
                return
            works.clear()
            results.clear()
            start(lambda:library.online(client,text))

        def get():
            item = works[results.currentIndex()]
            start(lambda:library.download(client,item))

        def completed():
            if not future.done():
                return
            timer.stop()
            search.setEnabled(True)
            results.setEnabled(True)
            try:
                data = future.result()
                if isinstance(data,list):
                    works[:] = data
                    for work in works:
                        results.addItem(f'{work.name} · @{work.author} · {work.code}')
                    message.setText(f'共 {len(works)} 条可下载路线。下载后请预览并手动启用。' if works else
                                    '没有可用的采集路线。可以换一个分享码，或返回导入作者给你的 JSON。')
                else:
                    library.save(data)
                    refresh(library.identity(data))
                    status.setText('已下载并校验。确认起点和动作后可启用。')
                    page.accept()
            except Exception:
                message.setText('未能下载或校验作品，请检查网络、分享码和路线版本。')
            fetch.setEnabled(bool(works))

        timer.timeout.connect(completed)
        search.clicked.connect(query)
        fetch.clicked.connect(get)
        query()
        try:
            page.exec()
        finally:
            timer.stop()
            pool.shutdown(wait=False,cancel_futures=True)
            page.deleteLater()

    def show(index):
        export.setEnabled(index>=0)
        use.setEnabled(index>=0)
        if index<0:
            details.clear()
            status.setText('未启用路线的材料会自动寻找近点。')
            return
        key,_,data = items[index]
        details.setPlainText(library.preview(data))
        enabled = library.choices().get(data['material'])==key
        use.setText('取消启用' if enabled else '启用此路线')
        status.setText('已启用。取消后恢复自动寻路。' if enabled else '启用后替换该材料原来的选择，保留原路线文件。')

    def refresh(key=None):
        items[:] = sorted(library.library(),key=lambda v:(v[2]['material'],v[2]['line_number'],v[1]))
        selected = library.choices()
        combo.blockSignals(True)
        combo.clear()
        index = 0
        for i,(digest,source,data) in enumerate(items):
            active = selected.get(data['material'])==digest
            text = library.title(data)+'    '+source
            if source=='社区' and sum(library.title(v[2])==library.title(data) for v in items)>1:
                text += ' '+digest[:6]
            combo.addItem(text+('    已启用' if active else ''))
            if digest==key or (not key and active):
                index = i
        combo.setCurrentIndex(index if items else -1)
        combo.blockSignals(False)
        show(combo.currentIndex())

    def toggle():
        key,_,data = items[combo.currentIndex()]
        name = data['material']
        library.select(name,None if library.choices().get(name)==key else key)
        refresh(key)

    def import_json():
        path,_ = QFileDialog.getOpenFileName(dialog,'导入采集路线','','路线文件 (*.json)')
        if path:
            data = library.read(path)
            library.save(data)
            refresh(library.identity(data))
            status.setText('已导入或已有相同路线。当前启用状态未改变。')

    def export_json():
        data = items[combo.currentIndex()][2]
        path,_ = QFileDialog.getSaveFileName(dialog,'导出采集路线',library.title(data)+'.json','路线文件 (*.json)')
        if path:
            dest = Path(path)
            if dest.exists() and dest.resolve().is_relative_to(library.routes.ROOT.resolve()):
                raise ValueError('请选择其他文件名，避免覆盖原路线')
            library.routes._save(dest,library.package(data))
            status.setText('已导出，可发给其他人从工坊导入。')

    def attempt(fn,*args):
        try:
            fn(*args)
        except (OSError,ValueError,RuntimeError,RecursionError):
            status.setText('操作失败，请检查路线格式、地图版本和文件权限。')

    combo.currentIndexChanged.connect(lambda i:attempt(show,i))
    cloud.clicked.connect(lambda:attempt(browse))
    load.clicked.connect(lambda:attempt(import_json))
    export.clicked.connect(lambda:attempt(export_json))
    use.clicked.connect(lambda:attempt(toggle))
    theme.install(dialog)
    attempt(refresh)
    if action in ('import','cloud'):
        QTimer.singleShot(0,dialog,lambda:attempt(browse if action=='cloud' else import_json))
    return dialog


def json_route_dialog(parent, material, selected=()):
    """「用JSON采集」为当前材料多选本地或社区路线。返回摘要列表，取消返回 None。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit, QVBoxLayout,
    )
    from ok.ui.qt.kit import Button, Label, theme
    dialog = QDialog(parent)
    dialog.setWindowTitle('用JSON采集 · 选择路线')
    dialog.resize(620, 500)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22, 20, 22, 18)
    layout.setSpacing(12)
    layout.addWidget(Label('选择 JSON 路线', 'display'))
    layout.addWidget(Label(
        f'当前材料：{material}。下面列出本地和社区的全部路线，勾选几条就按列表顺序逐条传送回放。',
        'secondary', word_wrap=True))
    items = library.for_material(material) if isinstance(material, str) and material != '请选择材料' else []
    selected = set(selected or ())
    counts = {}
    for _, source, data in items:
        key = (library.title(data), source)
        counts[key] = counts.get(key, 0) + 1
    listing = QListWidget(dialog)
    listing.setMinimumHeight(190)
    for digest, source, data in items:
        text = f'{library.title(data)} · {source}'
        if counts[(library.title(data), source)] > 1:
            text += ' ' + digest[:6]
        entry = QListWidgetItem(text)
        entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        entry.setData(Qt.ItemDataRole.UserRole, digest)
        entry.setCheckState(Qt.CheckState.Checked if digest in selected else Qt.CheckState.Unchecked)
        listing.addItem(entry)
    layout.addWidget(listing, 1)
    details = QPlainTextEdit(dialog)
    details.setReadOnly(True)
    details.setPlaceholderText('选择一条路线可查看起点、路程和按键记录。')
    layout.addWidget(details)
    status = Label('', 'secondary', word_wrap=True)
    layout.addWidget(status)
    bar = QHBoxLayout()
    pick_all = Button('全选', None, 'secondary', 'small')
    pick_none = Button('清空', None, 'secondary', 'small')
    cancel = Button('取消', None, 'secondary', 'small')
    save = Button('保存选择', None, 'primary', 'small')
    bar.addWidget(pick_all)
    bar.addWidget(pick_none)
    bar.addStretch()
    bar.addWidget(cancel)
    bar.addWidget(save)
    layout.addLayout(bar)
    result = {'keys': None}

    def chosen_keys():
        return [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                if listing.item(i).checkState() == Qt.CheckState.Checked]

    def refresh_status():
        count = len(chosen_keys())
        if not items:
            status.setText('该材料暂无本地或社区 JSON 路线。请先用「材料路线」里的「工坊下载」或「导入 JSON」。')
        else:
            status.setText(f'当前材料共 {len(items)} 条路线，已勾选 {count} 条。')
        save.setEnabled(bool(items))

    def show(index):
        if 0 <= index < len(items):
            details.setPlainText(library.preview(items[index][2]))
        else:
            details.clear()

    def set_all(state):
        for i in range(listing.count()):
            listing.item(i).setCheckState(state)

    def accept():
        result['keys'] = chosen_keys()
        dialog.accept()

    listing.currentRowChanged.connect(show)
    listing.itemChanged.connect(lambda _: refresh_status())
    pick_all.clicked.connect(lambda: set_all(Qt.CheckState.Checked))
    pick_none.clicked.connect(lambda: set_all(Qt.CheckState.Unchecked))
    cancel.clicked.connect(dialog.reject)
    save.clicked.connect(accept)
    if items:
        listing.setCurrentRow(0)
    refresh_status()
    theme.install(dialog)
    dialog.exec()
    dialog.deleteLater()
    return result['keys']
