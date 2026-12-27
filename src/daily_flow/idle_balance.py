"""读取空闲行程和精力的余额与上限，不判定扣减或到账。"""
import re
from typing import NamedTuple


class Balance(NamedTuple):
    amount: int
    cap: int

    def __str__(self):
        return f'{self.amount}/{self.cap}'


def parse_balance(text, digits=3):
    """两边都要读全。上限是整十数，使用补给后余额可能超过上限。"""
    match = re.fullmatch(rf'([0-9]{{1,{digits}}})/([1-9][0-9]0)', text.strip())
    if match:
        return Balance(int(match[1]), int(match[2]))


def read_idle_balance(frame, task):
    # 扣减后的行程在录像中只出现 9 帧，沿用漫游单行识别，跳过整图文字检测。
    answers = task.executor.ocr_lib('default').ocr(frame[40:83, 1736:1842, :3], det=False)[0]
    if not answers or len(answers) != 1:
        return None
    text, score = answers[0]
    return parse_balance(text) if score >= .90 else None
