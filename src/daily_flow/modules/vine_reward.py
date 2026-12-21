"""红藤整局结算。失败也可能有奖励，桌边回合胜利不能作为整局结算。"""
from dataclasses import dataclass
import re

from src.daily_flow.contracts import ActionPlan
from src.daily_flow.reward_budget import claim_allowed
from src.daily_flow.modules.riding_reward import _energy

NEEDS = ('vine_reward_claim', 'vine_reward_preview', 'vine_reward_coin')
COST = 5
AMOUNT = 5000
# 提交前标价或行程读数短暂缺失时，最多再取几帧新画面复读（#66）。只在未发送领奖前使用。
REREADS = 3
OUTCOMES = ('竞秘失败', '竞秘胜利', '竞秘成功')

# 三种结果。未提交：未写待核记录、未发送；已提交待核验：已写记录并交给输入驱动，结果不明；
# 已核验：连续两帧新画面确认道具到账且行程按单笔扣减。
NOT_SUBMITTED, PENDING, VERIFIED = '未提交', '已提交待核验', '已核验'
REASONS = {
    'unauthorised': '未开启红藤领奖或本轮行程上限不足',
    'round_win': '当前是回合胜利，不是整局结算',
    'unstable': '整局结算未稳定',
    'energy': '空闲行程不足 5 点',
    'price': '标价或份数与单笔 5 点不符',
    'claimed': '本局奖励已领取',
    'receipt': '提交后回执不明',
    'unknown': '证据不足，无法确认领奖页',
    'price_missing': '标价或份数读数缺失',
    'energy_missing': '空闲行程读数缺失',
}
# 仅这两类在提交前复读新帧；其余原因当帧即停。
TRANSIENT = ('price_missing', 'energy_missing')


@dataclass(frozen=True)
class Reward:
    state: str
    outcome: str
    energy: int
    point: tuple[int, int] | None = None


class Claim(int):
    """单次领奖结果。按整数比较时与原接口相同（核验消耗点数），另带阶段和原因供提示。"""

    def __new__(cls, cost, stage, reason=None, text=''):
        value = super().__new__(cls, cost)
        value.stage, value.reason, value.text = stage, reason, text
        return value

    def __reduce__(self):
        # 复制和序列化时保留阶段与原因；默认的 int 归约会丢掉 __new__ 的必需参数。
        return (type(self), (int(self), self.stage, self.reason, self.text))


class RewardUncertain(RuntimeError):
    """已写待核记录并交给输入驱动，但未核验到账。记录保留，不重发。"""
    stage = PENDING

    def __init__(self, detail, note=''):
        self.reason, self.detail = 'receipt', detail
        super().__init__(f'红藤领奖结果不明（{PENDING}：{detail}），保留待核记录，不重发；本笔行程消耗未确认{note}')


def _unsent(reason, note=''):
    return Claim(0, NOT_SUBMITTED, reason, f'{NOT_SUBMITTED}：{REASONS[reason]}{note}')


def _round_win(hit):
    """只读诊断：整局结算标志缺失时，是否为桌边回合胜利。区域和阈值同 vine.Player 的回合胜利判断。"""
    try:
        banner = hit('vine_win_banner', 301, 454, 597, 562, threshold=.83)
        clue = hit('vine_win_clue', 1233, 397, 1540, 502, threshold=.70)
    except Exception:
        return 'unknown'
    return 'round_win' if banner and clue else 'unknown'


def _preview_reason(frame, task, quantity, read):
    """只读诊断：新版两按钮预览未通过时，区分多份预览、标价不符、读数缺失。"""
    if re.fullmatch(r'[1-9][0-9]{0,2}/[1-9][0-9]{0,2}', quantity) and not quantity.startswith('1/'):
        return 'price'
    fee = ''.join(read(frame, task, 1140, 907, 1295, 957))
    if fee and fee != f'消耗:{COST}':
        return 'price'
    if not quantity or not fee:
        return 'price_missing'
    return 'unstable'


def read_reward(frame, task, hit, *, why=None):
    """返回 Reward 或 None。why 为列表时，返回 None 前追加一个 REASONS 原因代码；
    额外的诊断识别只在 why 给出且原判断未通过时进行，不改变原读取顺序和返回值。"""
    from src.daily_flow.ocr import read_region_words as _read

    def miss(code):
        if why is not None:
            why.append(code)
        return None

    if frame is None or frame.shape[:2] != (1080, 1920):
        return miss('unknown')
    if not hit('vine_items', 837, 353, 1082, 465, threshold=.84):
        return miss(_round_win(hit) if why is not None else 'unknown')
    title = _read(frame, task, 880, 164, 1048, 234)
    if title not in tuple((t,) for t in OUTCOMES):
        return miss('unstable')
    failed = hit('vine_failed', 806, 140, 1114, 251, threshold=.85)
    if bool(failed) != (title[0] == '竞秘失败'):
        return miss('unstable')
    energy = _energy(frame, task)
    if energy is None:
        return miss('energy_missing')
    claim = hit('vine_reward_claim', 1225, 941, 1387, 1024, threshold=.86)
    cost = hit('vine_cost', 1200, 891, 1410, 967)
    preview = hit('vine_reward_preview', 886, 651, 1034, 757, threshold=.88)
    coin = hit('vine_reward_coin', 856, 436, 1071, 603, threshold=.88)
    reason = None
    if claim and cost and preview and not coin:
        if energy < COST:
            reason = 'energy'
        elif not (hit('vine_exit', 536, 946, 714, 1031)
                  and hit('vine_again', 848, 948, 1090, 1025, threshold=.84)
                  and frame[977:1005, 1194:1242, :3].mean() >= 175):
            reason = 'unstable'
        else:
            fee = ''.join(_read(frame, task, 1235, 906, 1380, 953))
            if fee != '消耗:5':
                reason = 'price' if fee else 'price_missing'
            elif _read(frame, task, 1210, 957, 1402, 1020) != ('领取奖励',):
                reason = 'unstable'
            else:
                amount = _read(frame, task, 908, 716, 1012, 770)
                if amount == (str(AMOUNT),):
                    return Reward('ready', title[0], energy, claim)
                reason = 'price' if amount else 'price_missing'
    # 新版两按钮的胜利预览：只允许当前确选一份，价格和余额均核实。
    if not coin and not failed and energy >= COST:
        from src.daily_flow.modules.vine_skip import result_action
        quantity = ''.join(_read(frame,task,899,574,1026,628))
        if (re.fullmatch(r'1/[1-9][0-9]{0,2}',quantity) and result_action(frame,task)=='skip'):
            return Reward('ready',title[0],energy,(1330,989))
        if why is not None and reason is None:
            reason = _preview_reason(frame, task, quantity, _read)
    # 到账后只剩退出和重新挑战。鼠标可能遮住重试文字，不把它当成必须点击的操作。
    if coin and not (claim or cost or preview) and hit('vine_exit_free', 595, 948, 811, 1020):
        if (_read(frame, task, 883, 371, 1040, 456) == ('获得道具',)
                and _read(frame, task, 894, 578, 1032, 633) == (str(AMOUNT),)):
            return Reward('paid', title[0], energy)
    if reason is None:
        reason = 'unstable' if coin else ('energy' if energy < COST else 'unknown')
    return miss(reason)


def _ready_reason(value, why):
    """读数不能作为提交依据时返回原因代码，可以时返回 None。"""
    if not value:
        return why[-1] if why and why[-1] in REASONS else 'unknown'
    if value.state == 'paid':
        return 'claimed'
    if value.state != 'ready':
        return 'unknown'
    if value.outcome not in OUTCOMES:
        # 防御：真实 read_reward 的标题已限于 OUTCOMES，此分支只防替身或日后改动传入回合胜利。
        return 'round_win' if '回合' in str(value.outcome) else 'unknown'
    if type(value.energy) is not int or not 0 <= value.energy <= 300:
        return 'unknown'
    if value.energy < COST:
        return 'energy'
    if not value.point:
        return 'unknown'
    x, y = value.point
    if not (1280 <= x <= 1332 and 968 <= y <= 1010):
        return 'unknown'
    return None


def claim_once(task, native, lease, journal, read, guard, budget) -> int:
    """返回 Claim：0 为未提交（带原因），COST 为已核验。已提交但未核验时抛出 RewardUncertain。
    read 须接受关键字 why（见 read_reward），每次调用取一帧新画面。"""
    def enabled():
        return claim_allowed(task.config, budget, COST)

    def check():
        lease.assert_valid()
        guard()

    def observe(why=None):
        check()
        value = read() if why is None else read(why=why)
        check()
        return value

    if not enabled():
        return _unsent('unauthorised')
    journal.assert_clear()
    # 提交前：首个可领读数再经两帧新画面复核。标价或行程读数短暂缺失时整段重来，
    # 只取新帧，合计最多重读 REREADS 次；恢复后须与首次可领读数完全相同。
    before = None
    misses = 0
    while True:
        why = []
        current = observe(why)
        reason = _ready_reason(current, why)
        if reason is None and before is not None and current != before:
            reason = 'unstable'
        if reason is None:
            before = current
            task.sleep(.12)
            for _ in range(2):
                why = []
                again = observe(why)
                if again != before:
                    code = why[-1] if again is None and why else None
                    reason = code if code in TRANSIENT else 'unstable'
                    break
        if reason is None:
            break
        if reason not in TRANSIENT:
            return _unsent(reason)
        if misses >= REREADS:
            return _unsent(reason, f'，已重读 {REREADS} 次新画面仍未恢复')
        misses += 1
        task.sleep(.12)
    if not enabled():
        return _unsent('unauthorised')
    expected = Reward('paid', before.outcome, before.energy-COST)
    plan = ActionPlan('vine', 'vine_reward', 'result', 'vine_claim',
                      f'{before.outcome}，空闲行程 {before.energy} → {expected.energy}，获得道具 {AMOUNT}',
                      mutating=True)
    token = journal.begin(plan)
    if not token:
        raise RuntimeError('红藤领奖记录缺失，未提交')
    # 记录已写入：此后任何异常都按已提交待核验处理，保留记录，不重发。
    detail = '提交过程中断'

    def input_guard():
        nonlocal detail
        check()
        if not enabled():
            detail = '点击前领奖授权或上限变化'
            raise RuntimeError('已关闭红藤领奖或预算变化')
        if isinstance(getattr(native, 'point', None), tuple) and observe() != before:
            detail = '点击前复核画面变化'
            raise RuntimeError('领奖页、价格或行程在点击前变化，未提交')

    try:
        check()
        if not enabled():
            detail = '点击前领奖授权或上限变化'
            raise RuntimeError('已关闭红藤领奖或预算变化')
        native.click_client('vine_claim', before.point, input_guard)
        detail = REASONS['receipt']
        prior = None
        for _ in range(20):
            task.sleep(.10)
            after = observe()
            if after and (after.outcome != before.outcome or
                          (after.state == 'paid' and after.energy != expected.energy)):
                detail = '回执与预期不符（胜负或行程扣减）'
                raise RuntimeError('整局结算或行程扣减不一致')
            if after == expected and prior == after:
                journal.confirm(token, plan.expected_effect)
                return Claim(COST, VERIFIED, None,
                             f'{VERIFIED}：{before.outcome}，消耗 {COST} 点空闲行程，获得道具 {AMOUNT}')
            prior = after
        raise RuntimeError('未确认连续两帧的道具与行程回执')
    except Exception as error:
        journal.mark_uncertain(token, f'红藤领奖未核验：{detail}（{type(error).__name__}）')
        raise RewardUncertain(detail) from error
