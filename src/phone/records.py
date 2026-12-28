"""待核验记录。查看和归档都用 journal 自己的函数，规则不变：归档只解除保护，不领取、不重跑。"""
import time

from src.phone.asking import confirm


class Pending:
    def __init__(self):
        self._counted = 0, 0

    def count(self):
        """几秒内不重复读盘。"""
        at, count = self._counted
        if time.monotonic() - at > 3 or not at:
            try:
                count = len(self._records())
            except OSError:
                count = 0
            self._counted = time.monotonic(), count
        return count

    @staticmethod
    def _records():
        from src.daily_flow.journal import list_pending_records
        return list_pending_records()

    def list(self):
        return [{'file': one.file_name, 'digest': one.digest, 'title': one.title.removesuffix('记录'), 'status': one.status, 'scope': one.scope,
                 'at': one.created_at, 'operation': one.operation, 'hint': one.check_hint(), 'canArchive': bool(one.archivable and one.digest),
                 'refusal': one.refusal} for one in self._records()]

    def archive(self, command):
        """带回的文件名和摘要要和现在的完全一致：看的是哪一笔，归的就是哪一笔。"""
        from src.daily_flow.journal import archive_pending_record
        record = next((one for one in self._records() if one.file_name == command.get('file')), None)
        if record is None or not record.digest or record.digest != command.get('digest'):
            raise ValueError('这笔记录已经变了，请重新查看。')
        if not record.archivable:
            raise ValueError(record.refusal or '这笔记录不能在这里归档。')
        confirm(command, '已经在游戏里核对过了？', [record.title, '归档不代表到账，不会领取，也不会重跑。', f'归档后解除：{record.scope}'],
                '已核对，归档', '还没核对')
        try:
            result = archive_pending_record(record, confirmed=True)
        except RuntimeError as error:
            raise ValueError(str(error)) from None
        self._counted = 0, 0
        return getattr(result, 'message', '') or '已归档。'
