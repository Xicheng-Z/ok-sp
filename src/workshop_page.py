"""创意工坊只提供发现和选包。安装、更新与删除都使用 ok-script 的插件管理器。"""
from pathlib import Path

from src import workshop

TITLE = '创意工坊'


def add_workshop(window):
    from ok.ui.qt.shell.lazy_page import LazyPage
    page = LazyPage(lambda: build_page(window))
    page.setObjectName('ok_sp_workshop')
    window.add_page(page, 'grid', TITLE, 'run')


def build_page(window):
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLineEdit, QScrollArea,
                                   QSizePolicy, QVBoxLayout, QWidget)
    from ok import og
    from ok.core.plugin_staging import pending_plugin_changes
    from ok.core.script_packager import get_ok_import_folder, scan_import_folders
    from ok.ui.qt.kit import Button, Card, ComboBox, Dialog, Label, Pill, icon, theme
    from src.start_queue import busy

    manager = window.plugin_tab

    def manage():
        window.switch_to(manager)

    def in_use():
        return (manager._busy or getattr(window.app.start_controller, 'starting', False)
                or busy(og.executor))

    def installed():
        return {e['file_name'].casefold() for e in scan_import_folders()}

    def pending_ids():
        return {key.casefold() for key in pending_plugin_changes()}

    class Workshop(QWidget):
        def __init__(self):
            super().__init__()
            self.running = False
            outer = QVBoxLayout(self)
            outer.setContentsMargins(28, 20, 28, 18)
            outer.setSpacing(14)
            header = QHBoxLayout()
            header.addWidget(Label(TITLE, 'display'))
            header.addStretch()
            self.refresh = Button('刷新目录', 'refresh', 'subtle')
            self.refresh.clicked.connect(self.fetch)
            header.addWidget(self.refresh)
            button = Button('管理插件', 'gear')
            button.clicked.connect(manage)
            header.addWidget(button)
            outer.addLayout(header)
            outer.addWidget(Label('插件可执行 Python 代码，并拥有助手的权限。请先核对来源，只安装你信任的插件。', 'secondary', word_wrap=True))
            search = QHBoxLayout()
            self.search = QLineEdit()
            self.search.setPlaceholderText('搜索名称、功能、作者或仓库')
            self.search.setClearButtonEnabled(True)
            self.search.setMinimumWidth(100)
            self.search.setAccessibleName('搜索插件')
            self.search.textChanged.connect(self.filter)
            search.addWidget(self.search, 1)
            self.category = ComboBox()
            self.category.setAccessibleName('插件分类')
            self.category.setMaximumWidth(180)
            self.category.currentIndexChanged.connect(self.filter)
            search.addWidget(self.category)
            outer.addLayout(search)
            self.info = Label('', 'secondary', word_wrap=True)
            outer.addWidget(self.info)
            self.scroll = QScrollArea()
            self.scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.scroll.setWidgetResizable(True)
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            outer.addWidget(self.scroll, 1)
            self.content = QWidget()
            self.content.setObjectName('scrollContents')
            self.scroll.setWidget(self.content)
            self.cards = QVBoxLayout(self.content)
            self.cards.setContentsMargins(0, 0, 6, 0)
            self.cards.setSpacing(10)
            self.cards.setAlignment(Qt.AlignmentFlag.AlignTop)
            self.count = Label('', 'secondary')
            footer = QHBoxLayout()
            footer.addWidget(self.count, 1)
            submit = Button('如何投稿', 'code', 'subtle', 'small')
            submit.clicked.connect(self.contribute)
            footer.addWidget(submit)
            outer.addLayout(footer)
            theme.install(self)
            try:
                entries = workshop.parse_catalog((workshop.ROOT / 'catalog.json').read_bytes())
            except (OSError, ValueError, RecursionError):
                self.populate((), '随包目录不可用，请刷新目录。')
            else:
                self.populate(entries, '随包目录')

        def contribute(self):
            dialog = Dialog(self, '提交社区插件',
                            '请在自己的 GitHub 仓库发布带 manifest.json 的 ZIP 或 .okscript 插件包。'
                            '在 OK-SP 的 workshop/catalog.json 添加插件信息、适配版本和附件 SHA-256，'
                            '通过 PR 提交。请说明插件会读取哪些数据、是否联网、是否操作游戏。详见 docs/workshop.md。',
                            ok_text='打开项目', cancel_text='关闭', scroll_message=True)
            if dialog.exec():
                QDesktopServices.openUrl(QUrl('https://github.com/Xicheng-Z/ok-sp'))
            dialog.deleteLater()

        def populate(self, entries, status):
            self.items = entries + workshop.EXAMPLES
            selected = self.category.currentData()
            self.category.blockSignals(True)
            self.category.clear()
            self.category.addItem('全部分类', '')
            for cat in dict.fromkeys(p.category for p in self.items):
                self.category.addItem(cat, cat)
            self.category.setCurrentIndex(max(0, self.category.findData(selected)))
            self.category.blockSignals(False)
            self.info.setText(f'{status}  ·  社区插件 {len(entries)}  ·  随包示例 {len(workshop.EXAMPLES)}')
            self.rebuild()

        def showEvent(self, event):
            super().showEvent(event)
            # 从原生插件页返回时重新查看已安装和待重启的状态。
            self.rebuild()

        def rebuild(self):
            while self.cards.count():
                widget = self.cards.takeAt(0).widget()
                widget.hide()
                widget.deleteLater()
            self.rows = []
            existing = installed()
            pending = pending_ids()
            for p in self.items:
                card = Card()
                row = QHBoxLayout(card)
                row.setContentsMargins(18, 16, 18, 16)
                row.setSpacing(12)
                glyph = Label()
                glyph.setFixedSize(34, 36)
                symbol = {'oksp-energy': 'bolt', 'oksp-coordinates': 'scan'}.get(p.id, 'grid')
                glyph.setPixmap(icon(symbol, 'accent').pixmap(26, 26))
                row.addWidget(glyph)
                text = QVBoxLayout()
                text.setSpacing(6)
                title = QHBoxLayout()
                name = Label(p.name, 'subtitle', word_wrap=True)
                name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                title.addWidget(name, 1)
                title.addWidget(Pill(p.category, 'accent'))
                text.addLayout(title)
                details = Label(p.description, 'body', word_wrap=True)
                details.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                text.addWidget(details)
                source = p.repo or 'OK-SP 随包示例'
                meta = Label(f'{source}  ·  v{p.version.lstrip("v")}', 'secondary', word_wrap=True)
                meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                text.addWidget(meta)
                row.addLayout(text, 1)
                actions = QVBoxLayout()
                if p.id in pending or p.id in existing:
                    state = '待处理' if p.id in pending else '已安装'
                    action = Button(state, 'check', 'tonal')
                    action.clicked.connect(manage)
                    action.setToolTip('前往插件管理查看安装状态、更新或删除')
                elif not p.compatible:
                    action = Button('需升级助手')
                    action.setEnabled(False)
                    text.addWidget(Label('需要 OK-SP ' + p.minimum + ' 或更高版本', 'secondary'))
                else:
                    action = Button('安装', 'download', 'primary')
                    action.clicked.connect(lambda _=False, item=p: self.install(item))
                action.setAccessibleName(action.text() + ' ' + p.name)
                actions.addWidget(action)
                if p.repo:
                    link = Button('来源', 'github', 'subtle', 'small')
                    link.clicked.connect(lambda _=False, url=p.release: QDesktopServices.openUrl(QUrl(url)))
                    actions.addWidget(link)
                row.addLayout(actions)
                self.cards.addWidget(card)
                self.rows.append((p, card))
            self.filter()

        def filter(self, *_):
            count = 0
            for p, card in self.rows:
                visible = p.matches(self.search.text(), self.category.currentData())
                card.setVisible(visible)
                count += visible
            self.count.setText(f'显示 {count} / {len(self.items)} 个插件' if count else '没有匹配的插件，请更换关键词或选择全部分类。')
            self.scroll.verticalScrollBar().setValue(0)

        def working(self, value, text):
            self.running = value
            self.refresh.setEnabled(not value)
            self.content.setEnabled(not value)
            self.info.setText(text)

        def fetch(self):
            if self.running or manager._busy:
                return self.info.setText('插件管理器正在处理其他操作，请稍后再试。')
            self.working(True, '正在读取社区目录…')

            def done(entries):
                self.working(False, '')
                self.populate(entries, '目录已刷新')

            manager._start_job(workshop.refresh_catalog, done, on_error=lambda _: self.working(
                False, '刷新失败，保留当前目录。请检查网络或稍后重试。'), quiet=True)

        def install(self, item):
            if self.running or in_use():
                return self.info.setText('请等待任务和插件操作结束后再安装。')
            if not manager._confirm_import():
                return
            if in_use():
                return self.info.setText('助手正忙，本次未安装。')
            self.working(True, f'正在准备「{item.name}」…')

            def ready(package):
                self.working(False, '')
                try:
                    if (in_use() or item.id in installed() or item.id in pending_ids()
                            or (Path(get_ok_import_folder()) / item.id).exists()):
                        package.close()
                        self.info.setText('助手正忙或插件状态已变化，未覆盖已有内容。')
                        self.rebuild()
                        return
                    self.info.setText('请在「插件」页查看安装结果。')
                    manage()
                    manager._install_prepared(package)
                except Exception:
                    package.close()
                    raise

            manager._start_job(lambda: workshop.prepare(item), ready, on_error=lambda _: self.working(
                False, '安装前检查失败。请核对网络、插件来源与目录版本，现有插件保持不变。'), quiet=True)

    return Workshop()
