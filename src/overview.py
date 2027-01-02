"""日常总览和只读结果。"""
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTextEdit

from src.rounds import ROUND
from src.daily import DONE, READY, STATES, TODO, UNKNOWN
from src.daily_flow.failure import ResultView
from src.daily_flow.roam_topup import advise_from_observation

DETAIL_LINK, COPY_LINK = 'ok-sp:toggle-detail', 'ok-sp:copy-detail'


class Overview(QTextEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                     | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.setStyleSheet('QTextEdit {background:#ffffff;color:#203041;border:1px solid #d9e0e6;padding:5px;}')
        self.pending_journal = None  # 测试用；默认读取 configs 下的记录
        self.resume_store = None     # 测试用；默认只读检查 configs/daily-resume.json（无文件时不展示）
        self._result, self._expanded, self._copied = None, False, False

    def mouseReleaseEvent(self, event):
        href = self.anchorAt(event.position().toPoint())
        super().mouseReleaseEvent(event)
        if href in (DETAIL_LINK, COPY_LINK) and event.button() == Qt.MouseButton.LeftButton:
            self.toggle_detail() if href == DETAIL_LINK else self.copy_detail()

    def toggle_detail(self):
        self._expanded = not self._expanded
        self._render()

    def copy_detail(self):
        """复制首行和脱敏详情，与窗口显示同源。"""
        QApplication.clipboard().setText(f'{self._result.headline}\n\n{self._result.detail}')
        self._copied = True
        self._render()

    def _render(self):
        bar = self.verticalScrollBar()
        position = bar.value()
        self._show(self._result)
        bar.setValue(position)

    def _head(self, result):
        """统一首行、展开和复制链接（#149）。没有首行的结果（只读查看等）不加。"""
        if not getattr(result, 'headline', ''):
            return []
        lines = [f'<p><b>{escape(result.headline)}</b></p>',
                 f'<p><a href="{DETAIL_LINK}">{"收起详情" if self._expanded else "展开详情"}</a>　'
                 f'<a href="{COPY_LINK}">{"已复制" if self._copied else "复制诊断"}</a></p>']
        if result.first and not self._expanded:
            lines.insert(1, f'<p>首次原因：{escape(result.first)}</p>')
        if self._expanded:
            lines.append('<p>' + escape(result.detail).replace('\n', '<br>') + '</p>')
        return lines

    def _resume_preview_html(self) -> str:
        """结果页只读断点恢复预览（#376）：无断点文件时不显示，存在时只读展示且绝不自动开跑。"""
        from src.daily_flow.daily_resume import CheckpointStore, DEFAULT_CHECKPOINT_PATH
        from src.daily_resume_dialog import format_resume_html, inspect_resume, journal_for

        store = self.resume_store or CheckpointStore(DEFAULT_CHECKPOINT_PATH)
        if not store.exists():
            return ''
        journal = self.pending_journal if self.pending_journal is not None else journal_for(store.path)
        model = inspect_resume(store, journal=journal)
        html = format_resume_html(model)
        return '<hr>' + html if html else ''

    def show_observation(self, result):
        self._result, self._expanded, self._copied = result, False, False
        self._show(result)

    def _footprint_advice_html(self, result, *, pending: bool = False) -> str:
        """在结果展示中附加只读足迹缺口建议（#377）：只复用已有只读数据，不推测未知进度，不启用消费补做。"""
        advice = advise_from_observation(result, pending=pending)
        if advice is None:
            return ''
        parts = [f'<p><b>足迹缺口建议（只读）</b><br>{escape(advice.summary)}']
        for line in advice.suggestions:
            parts.append(f'<br>· {escape(line)}')
        if advice.note:
            parts.append(f'<br><small>{escape(advice.note)}</small>')
        parts.append('</p>')
        return '<hr>' + ''.join(parts)

    def _show(self, result):
        if isinstance(result, ResultView) and result.page != '一键日常':  # 独立活动（#149）
            lines = [f'<h3>{escape(result.page)}</h3>', *self._head(result)]
            self.setHtml(''.join(lines))
            return
        if result.page == UNKNOWN:
            self.setPlainText(result.report())
            return
        if result.page == '一键日常':
            labels = {'completed': '已核验', 'skipped_no_work': '无可领奖励', 'skipped_pending': '已跳过',
                      'skipped_cooldown': '冷却中', 'partial': '部分完成', 'unconfirmed': '未确认',
                      'not_implemented': '缺少适配', 'not_authorized': '未启用', 'pending': '未执行',
                      'uncertain': '结果不明', 'not_returned': '未返回', 'failed': '已停止'}
            lines = ['<h3>一键日常</h3>', *self._head(result), escape(result.note), '<hr>']
            hints = dict(getattr(result, 'hints', ()))
            waiting = {}  # 未开始且原因相同的项目合并成一行
            blocked = any(row.group == '记录' and row.value == 'uncertain' for row in result.items)
            not_started = []
            for row in result.items:
                if blocked and row.group == '记录':
                    lines.append(f'<p><b>{escape(row.name)}</b><br>{escape(row.evidence)}</p>')
                    continue
                if blocked and row.value == 'pending':
                    not_started.append(escape(row.name))
                    continue
                if row.value == 'pending':
                    if row.evidence in waiting:
                        at, names = waiting[row.evidence]
                        names.append(escape(row.name))
                        lines[at] = (f'<p><b>未开始（{len(names)} 项）</b><br>' + '、'.join(names)
                                     + f'<br>{escape(row.evidence)}</p>')
                        continue
                    waiting[row.evidence] = len(lines), [escape(row.name)]
                state = labels.get(row.value, row.value)
                color = '#147052' if row.value == 'completed' else '#7a4323'
                lines.append(f'<p><b>{escape(row.name)}</b>　'
                             f'<span style="color:{color}">{escape(state)}</span>'
                             f'<br>{escape(row.evidence)}'
                             + (f'<br>{escape(hints[row.name])}' if row.name in hints else '') + '</p>')
            if not_started:
                lines.append(f'<p><b>未开始（{len(not_started)} 项）</b><br>' + '、'.join(not_started) + '</p>')
            resume_html = self._resume_preview_html()
            if resume_html:
                lines.append(resume_html)
            has_pending = (any(row.value == 'uncertain' for row in result.items)
                           or bool(self.pending_journal and self.pending_journal.has_pending()))
            advice_html = self._footprint_advice_html(result, pending=blocked or has_pending)
            if advice_html:
                lines.append(advice_html)
            self.setHtml(''.join(lines))
            return
        colors = {READY: '#a14e00', TODO: '#1758a0', DONE: '#147052', UNKNOWN: '#576673'}
        if result.source == '地产专查':
            colors.update({'读数': '#1758a0', '预览': '#576673'})
        summary = '&nbsp; &nbsp; '.join(
            f'<b style="color:{colors[s]}">{s} {sum(row.state == s for row in result.items)}</b>'
            for s in STATES)
        lines = [f'<b>{escape(result.page)}</b> · {escape(result.source)} &nbsp; &nbsp; {summary}']
        if result.note:
            lines.append('<br>' + escape(result.note))
        lines.append('<table cellspacing="0" cellpadding="3" width="100%">'
                     '<tr bgcolor="#e7eef6"><td width="14%">状态</td><td width="40%">项目</td>'
                     '<td width="23%">进度或数值</td><td>识别依据</td></tr>')
        for i, row in enumerate(result.items):
            bg = '#f4f7fa' if i % 2 else '#ffffff'
            lines.append(f'<tr bgcolor="{bg}"><td><b style="color:{colors[row.state]}">{row.state}</b></td>'
                         f'<td>{escape(row.name)}</td><td>{escape(row.value)}</td>'
                         f'<td>{escape(row.evidence)}</td></tr>')
        scope = '仅汇总本轮各页最后稳定画面。' if result.page == ROUND else '仅统计本帧列出的项目。'
        footer = scope + '已领取只表示界面标记。'
        if result.source == '地产专查':
            footer = '左右两栏用 / 分隔，? 表示缺少读数。已领取仅表示画面核验通过。'
        lines.append('</table><small>' + footer + '</small>')
        advice_html = self._footprint_advice_html(result, pending=bool(self.pending_journal and self.pending_journal.has_pending()))
        if advice_html:
            lines.append(advice_html)
        self.setHtml(''.join(lines))
