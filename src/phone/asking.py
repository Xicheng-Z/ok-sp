"""要用户再确认一次的操作。说明在电脑上写好，手机和网页只负责显示。

确认时带回说明的编号。期间设置变过，说明就变了，编号对不上会重新问，不会照旧的答复去做。
"""
import hashlib


class Ask(Exception):
    def __init__(self, title, lines, yes, no='取消'):
        super().__init__(title)
        self.title, self.lines, self.yes, self.no = title, [line for line in lines if line], yes, no

    @property
    def id(self):
        return hashlib.sha256('\n'.join((self.title, *self.lines, self.yes)).encode()).hexdigest()[:24]

    def reply(self):
        return {'ok': False, 'confirm': {'id': self.id, 'title': self.title, 'lines': self.lines, 'yes': self.yes, 'no': self.no}}


def confirm(command, title, lines, yes, no='取消'):
    """带着同一份说明的编号来的才放行，否则抛出 Ask，由 service 变成要显示的话。"""
    ask = Ask(title, lines, yes, no)
    if command.get('confirm') != ask.id:
        raise ask
