"""Selection, review and recovery UI. Execution targets are revalidated at login."""
from pathlib import Path
from queue import SimpleQueue

from src.child_startup_plan import ACTIONS, eligible, load_plan


def add_manager(tab):
    from src import child_startup_isolation as isolation
    from ok.ui.qt.kit.cards import SettingRow
    from ok.ui.qt.kit.buttons import Button
    check = Button('管理启动项', size='small', parent=tab)
    check.clicked.connect(lambda: manage(tab))
    if isolation.LAB:
        tab.settings_group.add_row(SettingRow(
            '启动前隔离 · 实际接管' if isolation.TAKEOVER else '启动前隔离 · 验证版',
            '登录前禁用勾选项，注销后自动恢复。与上方进程关闭名单独立。' if isolation.TAKEOVER else
            '预览四类启动项的隔离方案。真实配置只读，仅可恢复实验样本。', check))
        return

    from ok.ui.qt.kit import Switch
    expand = Button('展开', size='small', parent=tab)
    expand.setCheckable(True)
    header = tab.settings_group.add_row(SettingRow('高级设置', '启动前隔离', expand))
    enabled = Switch(tab.settings.get('startup_isolation') is True, tab)
    option = tab.settings_group.add_row(SettingRow(
        '启动前隔离', '仅登录前临时禁用已勾选项，注销后恢复。会影响同一账号的其他登录。', enabled))
    plan = tab.settings_group.add_row(SettingRow(
        '启动项方案', '保存选择不会开启隔离。关闭后仍可检查和恢复备份。', check))

    def show_options(opened):
        expand.setText('收起' if opened else '展开')
        option.setVisible(opened)
        plan.setVisible(opened)

    def show_status(value):
        header.description_label.setText('启动前隔离 · 已开启' if value else '启动前隔离 · 已关闭')

    def change(value):
        tab.settings['confirmed_startup_selection'] = ''
        tab.settings['startup_isolation'] = value
        show_status(value)

    show_options(False)
    show_status(enabled.isChecked())
    expand.toggled.connect(show_options)
    enabled.toggled.connect(change)


def manage(tab):
    from PySide6.QtCore import Qt, QThreadPool, QTimer
    from PySide6.QtWidgets import QHBoxLayout, QTreeWidget, QTreeWidgetItem, QLineEdit, QComboBox
    from ok.child_session import protocol
    from ok.ui.qt.kit.buttons import Button
    from ok.ui.qt.kit.dialogs import Dialog
    from ok.ui.qt.kit.labels import Label
    from src import child_msix_lab as guard, child_startup_isolation as isolation
    from src.child_startup_preview import preview, protected_entry, mark_protected

    live_mode = not isolation.LAB or isolation.TAKEOVER
    if live_mode:
        from src import child_takeover as takeover
        takeover.ROOT.mkdir(parents=True, exist_ok=True)
        path = takeover.ROOT/'selection.json'
    else:
        path = Path(protocol.state_dir()) / 'startup-preview.json'
    class PlanDialog(Dialog):
        def validate(self):
            return save_plan()

    dialog = PlanDialog(tab, '启动前隔离 · 管理启动项', ok_text='保存方案', cancel_text='关闭', width=820)
    dialog.ok_button.setEnabled(False)
    note = ('开启隔离后，登录前临时禁用已勾选项，注销后恢复。影响同一账户的其他登录，不关闭已运行的程序。'
            if live_mode else '方案仅供预览，不会阻止自启动。灰色项受保护或无法确认。MSIX 仅显示清单声明。')
    dialog.body.addWidget(Label(note,
                                'secondary', dialog, word_wrap=True))
    bar = QHBoxLayout()
    search = QLineEdit(dialog)
    search.setPlaceholderText('搜索启动项或进程名')
    source = QComboBox(dialog)
    source.addItems(['所有来源', *ACTIONS])
    toggle = Button('迁移预览', size='small', parent=dialog)
    bar.addWidget(search, 1)
    bar.addWidget(source)
    bar.addWidget(toggle)
    dialog.body.addLayout(bar)
    tree = QTreeWidget(dialog)
    tree.setHeaderLabels(['启动入口', '来源', '进程', '拟处理方式'])
    for i, width in enumerate((220, 96, 150)):
        tree.setColumnWidth(i, width)
    tree.setRootIsDecorated(False)
    tree.setAlternatingRowColors(True)
    tree.setMinimumHeight(185)
    dialog.body.addWidget(tree)
    status = Label('正在读取四类启动项…', 'secondary', dialog, word_wrap=True)
    dialog.body.addWidget(status)
    footer = QHBoxLayout()
    recovery = Label('正在检查实验备份…', 'secondary', dialog, word_wrap=True)
    restore = Button('一键恢复' if live_mode else '一键恢复样本', size='small', parent=dialog)
    restore.setEnabled(False)
    footer.addWidget(recovery, 1)
    if live_mode:
        archive = Button('保留当前配置', size='small', parent=dialog)
        archive.hide()
        def keep_changes():
            from ok.ui.qt.kit.dialogs import confirm
            if not confirm(dialog,'保留当前配置？','冲突项不再自动恢复，仍被禁用的项目可能保持禁用。原备份将归档。',ok_text='确认保留'):
                return
            try:
                dest = takeover.archive_conflicts()
            except Exception:
                recovery.setText('当前无法归档，请重新打开管理页核对。')
                return
            archive.hide()
            restore.setEnabled(False)
            recovery.setText('已归档，悬停查看备份路径。请重新打开管理页。')
            recovery.setToolTip(str(dest))
        archive.clicked.connect(keep_changes)
        footer.addWidget(archive)
    footer.addWidget(restore)
    dialog.body.addLayout(footer)
    results = SimpleQueue()
    items, errors = [], []
    previewing = False

    def scan():
        try:
            rows, notes = preview(include_packages=True)
        except Exception:
            rows, notes = [], ['读取失败']
        results.put((rows, notes))

    def selection():
        return {row for item, row in items if item.checkState(0) == Qt.Checked}

    def refresh():
        query = search.text().strip().casefold()
        chosen = selection()
        visible = 0
        for item, row in items:
            match = (not source.currentIndex() or source.currentText() == row[0]) and query in ' '.join(row).casefold()
            show = row in chosen if previewing else match
            visible += int(show)
            item.setHidden(not show)
        tree.setColumnHidden(2, previewing)
        toggle.setText('返回选择' if previewing else '迁移预览')
        source.setEnabled(not previewing)
        search.setEnabled(not previewing)
        status.setText('  ·  '.join([f'共 {len(items)} 项，显示 {visible} 项，已选 {len(chosen)} 项', *errors]))

    def switch():
        nonlocal previewing
        previewing = not previewing
        refresh()

    def update():
        if results.empty():
            return
        timer.stop()
        rows, notes = results.get()
        errors.extend(notes)
        try:
            selected = load_plan(path)
        except (ValueError, OSError):
            selected = set()
            errors.append('原方案不可读，已禁止覆盖')
        else:
            dialog.ok_button.setEnabled(not live_mode or not takeover.journal_path().exists())
        live = set(rows)
        def order(r):
            recommended = live_mode and r[2].casefold() in ('clash-verge.exe', 'translucenttb.exe')
            return (r not in selected, not recommended, r[0], r[1].casefold())
        for row in sorted(live | selected, key=order):
            kind, label, exe = row
            valid = row in live and eligible(row)
            hint = ACTIONS[kind] if valid else ('未检出或已变化，取消勾选可移除' if row not in live else '需人工核对')
            if live_mode and valid and kind == '登录任务':
                hint = '暂时停用登录任务，注销后恢复'
            item = QTreeWidgetItem(tree, [label, kind, exe or '未知', hint])
            for col in range(4):
                item.setToolTip(col, item.text(col))
            reason = protected_entry(label, exe)
            if reason:
                mark_protected(item, 3, reason)
            elif valid or row in selected:
                item.setCheckState(0, Qt.Checked if row in selected else Qt.Unchecked)
            else:
                item.setDisabled(True)
            items.append((item, row))
        tree.itemChanged.connect(refresh)
        refresh()

    def save_plan():
        if live_mode and takeover.journal_path().exists():
            status.setText('接管期间不能修改方案，请先注销并恢复。')
            return False
        try:
            guard.save(path, dict(version=1, rows=[list(row) for row in sorted(selection())]))
        except (ValueError, OSError):
            status.setText('保存失败，请检查启动项方案目录权限。')
            return False
        return True

    def recover():
        if live_mode:
            if not guard.idle():
                recovery.setText('请先注销子会话，再恢复。')
                return
            proc = takeover.recover()
            if proc is None:
                recovery.setText('没有待恢复的备份。')
                return
            restore.setEnabled(False)
            def finished():
                if proc.poll() is None:
                    return
                wait.stop()
                pending = takeover.journal_path().exists()
                restore.setEnabled(pending)
                dialog.ok_button.setEnabled(not pending)
                recovery.setText('仍有冲突或正在恢复，请检查备份。' if pending else '启动项已恢复。')
                if not pending:
                    archive.hide()
            wait.timeout.connect(finished)
            wait.start(200)
            return
        try:
            roots = guard.restore_samples()
        except (OSError, RuntimeError, ValueError):
            recovery.setText('无法安全恢复，请确认子会话已注销、备份及包身份未变化。')
            return
        restore.setEnabled(False)
        recovery.setText('正在恢复样本…')
        attempts = 0

        def poll():
            nonlocal attempts
            attempts += 1
            data = [protocol.read_json(root/'result.json') for root in roots]
            if any(not isinstance(row, dict) for row in data) and attempts < 100:
                return
            wait.stop()
            ok = sum(isinstance(row, dict) and row.get('status') in ('restored', 'unchanged') for row in data)
            recovery.setText(f'已恢复 {ok} 组样本，{len(roots)-ok} 组待核对。冲突项保留原备份。')
            dialog.ok_button.setEnabled(can_save)

        can_save = dialog.ok_button.isEnabled()
        dialog.ok_button.setEnabled(False)
        wait.timeout.connect(poll)
        wait.start(150)

    toggle.clicked.connect(switch)
    source.currentIndexChanged.connect(refresh)
    search.textChanged.connect(refresh)
    restore.clicked.connect(recover)
    timer, wait = QTimer(dialog), QTimer(dialog)
    timer.timeout.connect(update)
    timer.start(100)
    if live_mode:
        active = takeover.journal_path().exists()
        restore.setEnabled(active)
        message = '暂无待恢复项。' if not active else '存在待恢复备份。注销后自动恢复，冲突时保留备份。'
        result = protocol.read_json(takeover.ROOT/'result.json')
        if active and isinstance(result,dict) and result.get('conflicts'):
            archive.show()
            message = '恢复冲突：' + '、'.join(result['conflicts'])
            recovery.setToolTip(message)
            message = message[:45]
        recovery.setText(message)
    else:
        try:
            pending = list(guard.pending())
            total = len(pending)
            kinds = set()
            for _, _, record in pending:
                kinds.add('MSIX')
                if 'shortcut' in record:
                    kinds.add('启动文件夹')
                if 'fixtures' in record:
                    kinds.update(('Run', '登录任务'))
            restore.setEnabled(bool(total))
            description = '、'.join(k for k in ACTIONS if k in kinds)
            recovery.setText(f'实验备份 {total} 组 · {description}' if total else '暂无实验备份，真实启动项未接管。')
        except (OSError, ValueError):
            recovery.setText('实验备份不可读，已暂停恢复。')
    QThreadPool.globalInstance().start(scan)
    try:
        dialog.exec()
    finally:
        timer.stop()
        wait.stop()
        dialog.deleteLater()
