"""任务停止时的统一说明（#149）：任务、步骤、原因、建议操作，以及脱敏。

只解释已有结果、异常类型和已知固定原文，不读画面、不发送输入、不改任务流程。
认不出的原因写「原因未确定」，不猜测；没有证据表明已发出的操作不写成已提交。
"""
from dataclasses import dataclass
from enum import Enum
import re
from unicodedata import normalize
from urllib.parse import unquote

from src.daily import Observation
from src.daily_flow.journal import PendingOperationError, classify_block

# ---- 脱敏。显示、复制和保存共用。 ----
HIDDEN, HIDDEN_PATH, HIDDEN_DIGITS = '〈已隐藏〉', '〈本地路径〉', '〈数字已隐藏〉'
HIDDEN_WORDS, HIDDEN_LONG = '〈识别文字已隐藏〉', '〈长文本已省略〉'
# 出现这几种说明整句是自由文字，旁边的内容也无法判断，展示时整句不留。
_FREE_TEXT = (HIDDEN, HIDDEN_WORDS, HIDDEN_LONG)
_RECORD_FILE = (r'(?<![A-Za-z0-9_.\-\\/])(?:daily-pending[A-Za-z0-9_.-]{0,60}\.json|estate-pending\.txt)'
                r'(?![A-Za-z0-9_.\-\\/])')
_STAMP = (r'(?<!\d)20\d\d-[01]\d-[0-3]\d(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?(?![\d-])')
_KEEP = re.compile(f'{_RECORD_FILE}|{_STAMP}')
_CLAUSE = r'[^；;，。\n"\'<>|]{0,400}'  # 路径可能带空格和括号，删到分句为止
_ID_VALUE = r'(?:\d(?:[ ,._·•-]{0,3}\d){0,40}|[A-Za-z0-9_-]{4,60})'
# 没有冒号时，后面是状态说明的不当作名字。
_NOT_STATE = (r'(?!(?:未登录|未知|未确认|未读到|未绑定|未设置|未显示|未通过|已登录|已绑定|失效|异常|错误|不可用|不存在'
              r'|不一致|无效|为空))')
_NAME = r'(?:玩家名|玩家昵称|昵称|角色名|用户名|账号名?|帐号名?|username|account)'
# 每条都限定长度，避免异常长的文字拖住界面。
_RULES = tuple((re.compile(pattern, re.I), shown) for pattern, shown in (
    # 识别文字没有固定格式：有标注的整段去掉。
    (r'(?:(?<!未)(?:识别到|识别为|识别成|读到)|识别文字|识别结果|识别原文|正文|OCR(?: ?(?:原文|文字|结果|全文))?)'
     r' ?[:：=“"「『][^；;\n]{0,4000}', HIDDEN_WORDS),
    (r'(?:(?<!未)(?:识别到|识别为|识别成|读到)|识别文字|识别结果|识别原文|正文|OCR ?(?:原文|文字|结果|全文)) '
     + _NOT_STATE + r'(?!\d)[^；;\n]{1,4000}', HIDDEN_WORDS),
    (r'(?:authorization|cookie) ?[:：=][^；;\n]{0,4000}', HIDDEN),
    (r'\bbearer \S{1,400}', HIDDEN),
    (r'(?:access[_-]?token|token|api[_-]?key|secret|password|passwd|密码|密钥|口令|兑换码)'
     r' ?[:：=]? ?[^\s，。；;、）)」\u4e00-\u9fff]{1,400}', HIDDEN),
    (r'(?<![A-Za-z0-9])(?:(?:sk|pk|rk)-|gh[pousr]_|github_pat_|glpat-|xox[a-z]-|AKIA|AIza|eyJ)[A-Za-z0-9_.-]{4,400}', HIDDEN),
    (r'[\w.+-]{1,64} ?(?:@|\(at\)|\[at\]| at ) ?[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,4}', HIDDEN),
    # 路径
    (r'file:\S{0,400}|https?://\S{0,400}', HIDDEN_PATH),
    (r'(?<![A-Za-z])[A-Za-z][:：][\\/]' + _CLAUSE, HIDDEN_PATH),
    (r'(?<![:/\w])//(?=[\w.])' + _CLAUSE, HIDDEN_PATH),
    (r'(?<![\w./])/(?=[\w. -]{0,80}[A-Za-z_])(?:(?:home|Users|mnt|root|var|tmp|opt|usr|etc|media|private|data|srv|run'
     r'|Volumes)(?![A-Za-z])|[\w. -]{1,80}/)' + _CLAUSE, HIDDEN_PATH),
    (r'(?<![A-Za-z])(?:Users|home)[\\/]' + _CLAUSE, HIDDEN_PATH),
    (r'(?<![\w~])~(?:[\\/]|[A-Za-z_])' + _CLAUSE, HIDDEN_PATH),
    (r'(?<![^\s=，。；：、（）()「」\\])[^\s=，。；：、（）()「」\\]{0,80}\\' + _CLAUSE, HIDDEN_PATH),
    (r'(?:用户目录|主目录) ?[:：=]? ?[^\s，。；;、）)」|]{1,60}', HIDDEN_PATH),
    # 账号和名字
    (r'(?:(?:用户|玩家|角色|账号|帐号|游戏) ?ID|(?<![A-Za-z])UID) ?[(（:：=#号为是]{0,3} ?' + _ID_VALUE + r' ?[)）]?', HIDDEN),
    (r'(?:' + _NAME + r'|玩家) ?[:：=] ?[^，。；;、）)」|\n]{1,60}', HIDDEN),
    (_NAME + r' ' + _NOT_STATE + r'[^\s，。；;、）)」|]{1,60}', HIDDEN),
    (r'(?:玩家昵称|昵称|玩家名|角色名)' + _NOT_STATE + r'[^\s，。；;、（）()「」|]{1,60}', HIDDEN),
))
# 没有标注的长数字，含用单个分隔符拆开的；带单位且不超过 8 位的是游戏内数量，保留。
_DIGITS = re.compile(r'(?<![\d/.])\d(?:(?: - |[ ,._·•-])?\d){5,60}(?![\d/])')
_UNIT = re.compile(r' ?(?:金币|道具|经验|足迹|精力|行程|线索|点|次|秒|分|场|个|枚|张|帧|px|%)')
_LONG_KEY = re.compile(r'(?<![A-Za-z0-9_+=-])[A-Za-z0-9_+=-]{24,}')
_LONG_RUN = re.compile(r'[^；;，。、：:（）()「」\n]{61,}')
_ESCAPED = re.compile(r'%[0-9A-Fa-f]{2}')
_INVISIBLE = re.compile('[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]')
_DASHES = re.compile('[\u2010-\u2015\u2212]')
_DISPLAY = frozenset('，：；（）！？')  # 中文标点只影响显示，不折成半角
DETAIL_LIMIT = 300
_INPUT_LIMIT = 4000


def _fold(text):
    """全角或变体字母、数字和路径符号折成半角，去掉不可见字符，解开百分号转义，合并连续空格。"""
    if not text.isascii():
        text = _DASHES.sub('-', _INVISIBLE.sub('', text))
        text = ''.join(new if char not in _DISPLAY and not char.isascii() and len(new := normalize('NFKC', char)) == 1
                       and new.isascii() else char for char in text)
    for _ in range(3):  # 多次转义也解开
        if not _ESCAPED.search(text):
            break
        text = unquote(text, errors='replace')
    return re.sub(r'[ \t\u3000]{2,}', ' ', text)


def redact(text, limit=None) -> str:
    """去掉路径、账号、UID、密钥、长数字和识别文字。记录文件名、时间、分数和带单位的数量保留。

    没有标注的人名或短识别文字无法识别，由调用方改用已归类的原因。"""
    text = str(text or '')
    if len(text) > _INPUT_LIMIT:
        text = text[:_INPUT_LIMIT] + '；' + HIDDEN_LONG
    text = _fold(text)
    kept = []

    def hold(found):
        kept.append(found.group())
        return f'\ue000{chr(0xe100 + len(kept) - 1)}'

    text = _KEEP.sub(hold, re.sub('[\ue000-\uf8ff]', '', text))
    for pattern, shown in _RULES:
        text = pattern.sub(shown, text)
    text = _LONG_KEY.sub(_key, text)
    text = _DIGITS.sub(_number, text)
    text = _LONG_RUN.sub(HIDDEN_LONG, text)
    text = re.sub('\ue000([\ue100-\uf8ff])', lambda found: kept[ord(found.group(1)) - 0xe100], text)
    return text if limit is None or len(text) <= limit else text[:limit - 1] + '…'


def _key(found):
    word = found.group()
    return word if word in _TYPES or word.endswith(('Error', 'Exception')) else HIDDEN


def _number(found):
    digits = sum(char.isdigit() for char in found.group())
    amount = re.fullmatch(r'\d+|\d{1,3}(?:,\d{3})+', found.group())
    if amount and digits <= 8 and _UNIT.match(found.string, found.end()):
        return found.group()
    return HIDDEN_DIGITS


# ---- 状态 ----
class Kind(str, Enum):
    FOCUS = '窗口失焦'
    TAKEOVER = '手动接管'
    UNRECOGNIZED = '页面未识别'
    CONFLICT = '识别冲突'
    TIMEOUT = '等待超时'
    NOT_SUBMITTED = '未提交'
    SUBMITTED = '已提交待核验'
    VERIFIED = '已核验'
    # 以下不属于上面八种，单列以免误说。
    UNCLEAR = '提交结果不明'    # 记录已保留，但没有证据说明操作是否真的发出
    STOPPED = '运行停止'        # 原因已知，但不是上面几类
    FINISHED = '已结束'
    NOT_RUN = '未执行'
    UNKNOWN = '原因未确定'


PENDING_KINDS = (Kind.SUBMITTED, Kind.UNCLEAR)
QUIET_KINDS = (Kind.VERIFIED, Kind.FINISHED)
NO_RECORD_ACTION = '没有留下待核验记录，重复领取不受保护；先在游戏内核对空闲行程和道具，确认前不要再启动'
NO_RECORD_DAILY = '没有留下待核验记录，重复领取不受保护；先在游戏内核对奖励和消耗，确认前不要再启动'
PENDING_ACTION = '先在游戏内核对，再到主界面左侧「待核验记录」处理这一笔，核对前不要重复领取'
_ACTIONS = {
    Kind.FOCUS: '把游戏窗口切回前台并移开遮挡，看清停留的画面后再决定是否继续',
    Kind.TAKEOVER: '看清停留的画面，需要继续时再手动启动',
    Kind.UNRECOGNIZED: '查看游戏是否有弹窗、加载或不支持的页面，回到可识别的页面后再启动',
    Kind.CONFLICT: '对照游戏画面手动处理完当前这一步，再决定是否继续',
    Kind.TIMEOUT: '查看游戏是否仍在加载或停在弹窗，处理后再决定是否继续',
    Kind.NOT_SUBMITTED: '查看原因并在游戏内确认当前状态，再决定是否继续',
    Kind.SUBMITTED: PENDING_ACTION,
    Kind.UNCLEAR: PENDING_ACTION,
    Kind.VERIFIED: '无需操作',
    Kind.FINISHED: '无需操作',
    Kind.NOT_RUN: '需要这一项时，按原因调整设置',
    Kind.STOPPED: '按原因检查后再决定是否继续',
    Kind.UNKNOWN: '复制诊断反馈，并说明停留的画面；确认游戏状态前不要继续',
}
TOTAL_TIMEOUT = '在高级设置调大「总超时（秒）」，或减少本轮内容'
SETTINGS = '打开任务设置，改好后再启动'
RETURN_HOME = '手动回到大世界主界面，再决定是否继续'
RECONNECT = '等助手重新连上游戏窗口且画面正常后再启动'
REINSTALL = '完整解压或修复安装后重启助手'


@dataclass(frozen=True)
class Failure:
    task: str
    step: str
    kind: Kind
    reason: str
    action: str = ''
    retries: str = ''        # 实际次数及上限，如「窗口复核 3/3 次」；没有记录时为空
    first: str = ''          # 最初的原因，与最终结果不同时才有
    record: str | None = None  # 待核验记录文件名（不含路径）
    pending: bool = False
    also: str = ''           # 首行之外还需先核对的项目

    @property
    def quiet(self) -> bool:
        return self.kind in QUIET_KINDS

    def brief(self) -> str:
        extra = f'（{self.retries}）' if self.retries else ''
        return f'{self.kind.value}：{redact(self.reason, 80)}{extra}'

    def headline(self) -> str:
        """首行：任务、步骤、失败原因、建议操作。"""
        place = ' · '.join(redact(part, 30) for part in (self.task, self.step) if part)
        also = f'｜另需先核对：{redact(self.also, 80)}' if self.also else ''
        return f'{place}｜{self.brief()}{also}｜建议：{self.suggestion()}'

    def suggestion(self) -> str:
        return self.action or _ACTIONS[self.kind]

    def lines(self) -> list[str]:
        rows = [('状态', self.kind.value), ('停在', redact(self.step, 60) or '未确定'), ('原因', redact(self.reason, DETAIL_LIMIT)),
                ('首次原因', redact(self.first, DETAIL_LIMIT)), ('次数', self.retries),
                ('另需先核对', redact(self.also, DETAIL_LIMIT)),
                ('待核验记录', self.record or ''), ('建议', self.suggestion())]
        return [f'{name}：{value}' for name, value in rows if value]

    def report(self) -> str:
        return '\n'.join([f'任务：{self.task}', *self.lines()])


@dataclass(frozen=True)
class ResultView(Observation):
    """结果窗口用的总览，另带首行和可展开、可复制的脱敏详情。"""
    headline: str = ''
    detail: str = ''
    record: str | None = None
    hints: tuple[tuple[str, str], ...] = ()
    first: str = ''
    pending: bool = False   # 这次操作可能已发出但没有核验
    prompted: bool = False  # 随后会有 #143 的受阻提示，详情放进那个窗口


@dataclass(frozen=True)
class Cause:
    kind: Kind
    reason: str
    step: str = ''
    action: str = ''
    retries: str = ''


# ---- 已知固定原文 → 状态。全部按整句匹配；原文变化时落到「原因未确定」或原句，不误分类。 ----
# 每条：(整句正则, 状态, 展示原因；None 用原句, 建议)。步骤和次数用命名分组 step、n、cap。
_F, _T, _U, _C, _O, _N, _S = (Kind.FOCUS, Kind.TAKEOVER, Kind.UNRECOGNIZED, Kind.CONFLICT, Kind.TIMEOUT,
                              Kind.NOT_SUBMITTED, Kind.STOPPED)
_COFFEE_START = '停在大世界、主菜单、咖啡机、营业列表或制作画面后再启动'
KNOWN = tuple((re.compile(pattern, re.S), kind, reason, action) for pattern, kind, reason, action in (
    # 窗口与接管
    (r'窗口遮挡或失焦仍未恢复，已复核 (?P<n>\d+) 次：.*', _F, '窗口被遮挡或不在前台，复核后仍未恢复', ''),
    (r'所选窗口不在前台，已停止输入', _F, None, ''),
    (r'目标被遮挡，停止点击|点击位置被遮挡，未点击', _F, None, ''),
    (r'窗口失焦或被遮挡|窗口持续遮挡或失焦，未继续输入', _F, None, ''),
    (r'等待游戏窗口切换到前台超时，未发送输入', _F, None, ''),
    (r'Windows 未允许切到前台。请从助手窗口手动启动任务', _F, 'Windows 未允许切到前台', '从助手窗口手动启动任务'),
    (r'按下 F10，停止本次前台操作|窗口失焦时检测到手动按键或鼠标，停止输入|检测到按键或鼠标(?:持续)?按下，停止输入'
     r'|光标偏移，停止点击|检测到手动按键，停止活动输入|用户接管或手动停止', _T, None, ''),
    (r'活动已暂停，停止按键', _T, '任务已暂停', ''),
    (r'窗口失焦或用户接管，未(?:补)?按 Esc 返回', _S, None, _ACTIONS[Kind.FOCUS]),
    (r'所选窗口已关闭、隐藏或最小化', _S, None, RECONNECT),
    (r'窗口、进程或客户区发生变化，已停止输入|WGC 截图目标已切换，停止本次前台操作|坐标不一致', _S, None, RECONNECT),
    (r'活动截图 .*窗口重连后请重启任务', _S, '截图或窗口尺寸不受支持', '把游戏设为受支持的 16:9 尺寸，窗口重连后再启动'),
    (r'重复画面对象，停止读取|重复或过期画面，停止读取|画面缺少有效捕获时间，停止读取|未取得画面，停止输入'
     r'|未取得独立新帧（重复或过期画面）', _S, '截图没有更新', RECONNECT),
    (r'助手正在退出，已停止活动按键', _S, None, ''),
    (r'游戏尚未绑定，未发送输入。.*', _N, '游戏窗口尚未绑定', '打开游戏窗口，等助手连接后再启动'),
    (r'实机任务要求 WGC 截图，.*', _N, '游戏窗口尚未连接成功', RECONNECT),
    # 总超时与动作超时
    (r'达到活动总超时|超过总超时，未发送输入|超过总超时，禁止新的输入|超过总超时，未执行|总超时|日常总超时'
     r'|一键日常总超时，停止历练|历练任务达到总超时', _O, '达到总超时', TOTAL_TIMEOUT),
    (r'动作(?:已)?超时，未发送|动作超时，禁止新的输入|点击前复读超时（超过本步时限），本次未(?:发送|点击)', _O,
     '动作准备超时，本次未发送', ''),
    # 提交前复核
    (r'动作前页面或目标变化，本次未发送|返回前页面变化，本次未发送|点击前地产状态已变化，本次未点击'
     r'|点击前页面或目标变化，本次未点击|咖啡结算或结束提示已变化，停止点击|咖啡订单或选中状态变化，未点击'
     r'|提交前复读与已确认页面不一致，未发送|候选导航路径与当前页面不一致|预期页面状态变化，与提交前确认不一致'
     r'|行令切页后等级或经验不一致，未提交行录领取|漫游状态冲突或存在待核验记录，已停止'
     r'|足迹礼盒档位与目标不一致，未点击|漫游计划与当前可见目标不一致，未点击|缺少唯一目标', _C, None, ''),
    (r'提交前复读与已确认页面不一致 (?P<n>\d+) 次，未发送', _C, '提交前复读与已确认页面不一致，未发送', ''),
    # 日常页面识别
    (r'未取得连续一致的页面证据|预期页面持续出现但读数不稳定|预期页面闪现但未连续两帧一致|页面已识别但不是预期页面'
     r'|持续未识别页面|菜单入口未匹配，未点击|补按 Esc 后页面未稳定', _U, None, ''),
    (r'未确认返回主界面', _U, None, RETURN_HOME),
    (r'Esc 后未确认离开原页（已补按 (?P<n>\d+) 次）', _U, '按 Esc 后未确认离开原页', RETURN_HOME),
    (r'未确认稳定主界面或主菜单的城中动向入口（.*），未发送输入', _U, '未确认主界面或主菜单的城中动向入口，未发送输入',
     '停在大世界或主菜单后再启动'),
    # 咖啡工坊与活动导航
    (r'未确认活动画面，停止操作', _U, '启动后未认出活动画面', _COFFEE_START),
    (r'「(?P<step>.{1,40})」后未确认活动画面，已停止', _U, '未认出活动画面', ''),
    (r'未找到活动交互提示，已停止前进', _U, None, '走到咖啡机前出现交互提示后再启动'),
    (r'(?P<head>已核验领取 \d+/\d+)，未确认重新挑战，停止', _U, '未认出「重新挑战」，{head}', ''),
    (r'未确认咖啡到账后的结算页，停止续局', _U, None, ''),
    (r'未确认本关通关，不自动进入下一关', _U, None, '在游戏内确认本关成绩，再选择要打的关卡'),
    (r'未确认「理论与实践」已解锁', _U, None, ''),
    (r'(?P<step>.{1,20})后未确认下一步，已停止导航', _O, '等待下一页面超时', ''),
    (r'「(?P<step>.{1,40})」后界面未变化，已停止', _O, '已点击，但画面在时限内没有变化', ''),
    (r'咖啡工坊：等待「(?P<step>.{1,20})」状态变化超时', _O, '画面在时限内没有变化', ''),
    (r'等待活动状态变化超时', _O, None, ''),
    (r'当前订单已超时，停止配料', _O, None, '在游戏内处理完这一单，再决定是否继续'),
    (r'操作目标超出已确认区域|结算位置不明确|重试按钮超出已验证区域|结算按钮未确认|下一关按钮超出结算底栏'
     r'|下一关附近有其他提示，未点击|活动导航按钮位置异常|咖啡按键与制作阶段不匹配|按键与活动不匹配', _C, None, ''),
    (r'纠偏后咖啡柜台越过正前方（.*），已停止以免来回横移|纠偏后咖啡柜台偏差增大（.*），已停止', _S,
     '未能对正咖啡柜台', '手动正对咖啡机后再启动'),
    (r'纠偏连续 (?P<n>\d+) 次无进展（.*），已停止', _S, '对正咖啡柜台没有进展', '手动正对咖啡机后再启动'),
    (r'咖啡柜台纠偏已达 (?P<cap>\d+) 次，仍未对正，已停止', _S, '未能对正咖啡柜台', '手动正对咖啡机后再启动'),
    (r'咖啡柜台纠偏超过 [\d.]+ 秒，仍未对正，已停止', _O, '对正咖啡柜台超时', '手动正对咖啡机后再启动'),
    (r'咖啡机入口未变化，已停止', _S, '未确认进入咖啡工坊', '手动进入营业列表后再启动'),
    (r'当前停在结算页，不重复提交', _N, '停在结算页，未确认是本次完成的营业', '在游戏内处理完结算页，回到营业列表后再启动'),
    (r'奖励或行程未确认，(?P<head>已核验领取 \d+/\d+)，消耗 \d+ 点空闲行程', _N,
     '领奖按钮、价格或行程未确认，本笔未提交，{head}', '在结算页核对价格和空闲行程，再决定是否手动领取'),
    (r'咖啡工坊领奖记录缺失，未提交', _N, None, ''),
    (r'领取次数须为 0 到 10 的整数|末关额外次数须为 0 到 30 的整数', _N, None, SETTINGS),
    (r'旧版其他营业模式的领奖设置未迁移；请先把领取次数设为 0', _N, '旧版营业模式的领奖设置未迁移', '把「领取次数」设为 0 后再启动'),
    (r'领取次数已变更，停止本轮|已关闭下一关或调整领奖设置，停止自动连关', _S, None, '确认设置后再启动'),
    (r'活动导航模板不完整，请从活动现场启动', _S, '活动导航模板不完整', '从营业列表启动，或' + REINSTALL),
    (r'缺少活动识别模板，.*', _S, '缺少活动识别模板', REINSTALL),
    (r'已核验领取 (?P<n>\d+)/(?P<cap>\d+)，消耗 (?P<spent>\d+) 点空闲行程，末笔道具 \d+', Kind.VERIFIED,
     '领奖到账画面已核验，共消耗 {spent} 点空闲行程', ''),
    (r'到达结算页，未领取。本轮核验消耗 0 点空闲行程', Kind.FINISHED, '到达结算页，未领奖', ''),
    (r'已到末关「理论与实践」结算，未领奖(?:，成绩未确认)?', Kind.FINISHED, None, ''),
    (r'未发现已解锁且未通关的关卡，停止营业', Kind.FINISHED, None, ''),
))
# 与上表按同一顺序对应的次数写法。只有原文确实写了次数才显示。
_COUNTS = {'窗口被遮挡或不在前台，复核后仍未恢复': '窗口复核 {n}/{n} 次',
           '提交前复读与已确认页面不一致，未发送': '提交前复读 {n} 次',
           '按 Esc 后未确认离开原页': '补按 Esc {n} 次',
           '对正咖啡柜台没有进展': '纠偏无进展 {n} 次',
           '领奖到账画面已核验，共消耗 {spent} 点空闲行程': '已核验 {n}/{cap} 次'}
_TAILS = re.compile(r'(?:，(?:本项已停止|已回主界面，可继续下一项|窗口失焦或用户接管，未按 Esc 返回，本项已停止'
                    r'|领取结果不明，未重试)|[。，\s])+$')
_STAGE = re.compile(r'(?P<step>[\u4e00-\u9fff]{1,8})阶段停止：')
_MODE = re.compile(r'操作模式检查失败：(?P<rest>.+)', re.S)
EXCEPTION = re.compile(r'^\s*(?P<name>[A-Za-z_][A-Za-z0-9_.]*)\s*:\s(?P<text>.*)$', re.S)
_TYPES = {
    'WindowTemporarilyBlocked': (Kind.FOCUS, '窗口被遮挡或不在前台', ''),
    'RetryExhausted': (Kind.FOCUS, '窗口被遮挡或不在前台，复核后仍未恢复', ''),
    # 出错时可能已点过领取，只凭类型不能说没有提交。
    'PendingOperationError': (Kind.UNCLEAR, '待核验记录异常，无法确认操作是否已发出', ''),
    'LeaseBusy': (Kind.NOT_SUBMITTED, '已有任务正在操作游戏窗口', '等正在运行的任务结束后再启动'),
    'UnstableEvidence': (Kind.UNRECOGNIZED, '未取得连续一致的页面', ''),
    'TaskDisabledException': (Kind.TAKEOVER, '任务已手动停止', ''),
}


def _match(text) -> Cause | None:
    for pattern, kind, reason, action in KNOWN:
        found = pattern.fullmatch(text)
        if found is None:
            continue
        groups = {key: value for key, value in found.groupdict().items() if value is not None}
        counts = _COUNTS.get(reason, '')
        if pattern.pattern.startswith('咖啡柜台纠偏已达'):
            counts = '纠偏 {cap}/{cap} 次'
        return Cause(kind, (reason or text).format(**groups) if reason else text, groups.get('step', ''), action,
                     counts.format(**groups) if counts else '')
    return None


def known_cause(text) -> Cause | None:
    """按已知原文判断，先整句再逐个分句，取最先出现的一条（首次原因）。认不出返回 None。"""
    text = _TAILS.sub('', str(text or '')[:_INPUT_LIMIT].strip())
    if not text:
        return None
    stage = _STAGE.match(text)
    if stage:
        found = known_cause(text[stage.end():])
        return found and Cause(found.kind, found.reason, stage['step'], found.action, found.retries)
    mode = _MODE.fullmatch(text)
    if mode:
        found = known_cause(mode['rest'])
        return found and Cause(found.kind, found.reason, '检查操作模式', found.action, found.retries)
    whole = _match(text)
    if whole:
        return whole
    for part in re.split(r'[；;\n]+', text):
        part = _TAILS.sub('', part.strip()).removeprefix('初始化停止：')
        found = (_match(part) or type_cause(part)) if part else None
        if found:
            return found
    return None


def type_cause(name) -> Cause | None:
    known = _TYPES.get(str(name).rpartition('.')[2])
    return Cause(known[0], known[1], '', known[2]) if known else None


def safe_note(text) -> str:
    """模块说明的展示原文：异常只留已知固定原文或类型名，其余脱敏。"""
    text = str(text or '')[:_INPUT_LIMIT]
    error = EXCEPTION.match(text)
    if error:
        found = known_cause(error['text']) or type_cause(error['name'])
        return found.reason if found else f'运行异常（{redact(error["name"], 40)}）'
    parts = re.split(r'([；;\n]+)', redact(text))
    for index in range(0, len(parts), 2):  # 含名字、识别文字的分句整句不留，旁边的字也可能是同一段原文
        marker = next((mark for mark in _FREE_TEXT if mark in parts[index]), None)
        if marker:
            parts[index] = marker
    return ''.join(parts)


def note_cause(note) -> Cause | None:
    """模块说明的原因。「类型: 原文」先按原文，再按异常类型。"""
    error = EXCEPTION.match(str(note or ''))
    if error:
        return known_cause(error['text']) or type_cause(error['name'])
    return known_cause(note)


def error_cause(error) -> Cause:
    """异常的原因：先看类型，再看已知固定原文；都认不出就只给类型名。"""
    for cls in type(error).__mro__:
        found = type_cause(cls.__name__)
        if found:
            return known_cause(str(error)) or found if found.kind is Kind.FOCUS else found
    return known_cause(str(error)) or Cause(Kind.UNKNOWN, f'没有可识别的原因（{type(error).__name__}）')


def _chain(error):
    """异常本身、明确的起因和处理途中的原异常（__context__），由近到远。"""
    seen = []
    while error is not None and not any(error is item for item in seen):
        seen.append(error)
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return seen


# ---- 咖啡工坊 ----
COFFEE_KEPT = '咖啡工坊领奖结果不明，保留待核验记录，不重试'
# claim_once 点击领奖并看完全部新画面后才写这一句，是「已发出」的唯一证据。
COFFEE_WAITED = '未确认连续两帧一致的到账画面'
COFFEE_RECORD = 'daily-pending-coffee.json'
_RECORD_BROKEN = Cause(Kind.STOPPED, '待核验记录在领奖期间被改动或无法读取')


def _claim_began(chain) -> bool:
    """claim_once 已写下本次领奖记录。只读异常自带的调用现场，不依赖记录文件现在是否还在。"""
    from src.daily_flow.modules.coffee_reward import claim_once
    for error in chain:
        trace = error.__traceback__
        while trace is not None:
            if trace.tb_frame.f_code is claim_once.__code__ and trace.tb_frame.f_locals.get('token'):
                return True
            trace = trace.tb_next
    return False


def coffee_result(outcome, info=None, *, hard_stop=None, kept=False, start=()) -> Failure:
    """把 run_activity 的返回文字或抛出的异常整理成统一说明。

    info 为本轮任务信息（只取已发出操作后才写入的「当前操作」「活动导航」）；hard_stop 为本轮的手动停止信号；
    kept 表示本轮新出现、现在仍在的咖啡待核验记录；start 为启动时已有的记录文件名。
    「未提交」只在能证明没有发出时使用，有疑问一律写「提交结果不明」。"""
    info = info or {}
    done = next((str(info[key]) for key in ('当前操作', '活动导航') if info.get(key)), '')
    step = f'「{redact(done, 24)}」之后' if done else '启动阶段'
    if not isinstance(outcome, BaseException):
        found = known_cause(outcome)
        if found is None:
            found = Cause(Kind.UNKNOWN, safe_note(outcome) or '没有给出原因')
        return _coffee(found, step, kept)
    chain = _chain(outcome)
    stop = Cause(Kind.TAKEOVER, str(hard_stop).rstrip('。')) if hard_stop else None
    if kept or str(outcome) == COFFEE_KEPT or _claim_began(chain):
        sent = any(type(error) is RuntimeError and str(error) == COFFEE_WAITED for error in chain)
        origin = [error for error in chain if str(error) != COFFEE_KEPT]
        broken = [error for error in origin if isinstance(error, PendingOperationError)]
        first = stop or next((error_cause(error) for error in origin
                              if not isinstance(error, (PendingOperationError, OSError))
                              and not any(error is other.__cause__ for other in broken)), None)
        if first is None and origin:
            first = _RECORD_BROKEN if broken else error_cause(origin[-1])
        reason = '领奖已点击，未核验到账画面' if sent else '领奖过程中断，无法确认是否已点击'
        return Failure('咖啡工坊', '结算领奖', Kind.SUBMITTED if sent else Kind.UNCLEAR, reason,
                       '' if kept else NO_RECORD_ACTION,
                       first='' if sent or first is None else f'{first.kind.value}：{first.reason}',
                       retries=first.retries if first else '', record=COFFEE_RECORD if kept else None, pending=True)
    block = classify_block(str(outcome))
    if block.kind or any(isinstance(error, PendingOperationError) for error in chain[:1]):
        if block.file_name and block.file_name in start:  # 启动时就在，本轮因此没有开始
            return Failure('咖啡工坊', step, Kind.NOT_SUBMITTED, '已有操作尚未核验，没有继续操作', PENDING_ACTION,
                           record=block.file_name, pending=True)
        return Failure('咖啡工坊', step, Kind.UNCLEAR, '运行中发现待核验记录异常，无法确认相关操作是否已发出',
                       PENDING_ACTION if block.file_name else NO_RECORD_ACTION, record=block.file_name, pending=True)
    return _coffee(stop or error_cause(outcome), step, False)


def _coffee(found, step, kept):
    if found.step:
        step = f'「{found.step}」' if found.kind is Kind.TIMEOUT else f'「{found.step}」之后'
    if kept:
        return Failure('咖啡工坊', '结算领奖', Kind.UNCLEAR, '本轮保留了待核验记录，无法确认是否已点击',
                       first=f'{found.kind.value}：{found.reason}', retries=found.retries, record=COFFEE_RECORD,
                       pending=True)
    return Failure('咖啡工坊', '本轮结束' if found.kind in QUIET_KINDS else step, found.kind, found.reason,
                   found.action, found.retries)


def activity_view(failure, info=None, *, prompted=False) -> ResultView:
    """独立活动的结果窗口内容。"""
    lines = failure.report().split('\n')
    checked = re.match(r'\d+/\d+', str((info or {}).get('窗口遮挡复核', '')))
    if checked and '窗口复核' not in failure.retries:
        lines.append(f'窗口遮挡复核（最近一次）：{checked.group()} 次')
    for key in ('已核验领取', '本轮已核验行程消耗'):
        if info and info.get(key) not in (None, ''):
            lines.append(f'{key}：{redact(info[key], 40)}')
    return ResultView(failure.task, headline=failure.headline(), detail='\n'.join(lines), record=failure.record,
                      first=redact(failure.first, DETAIL_LIMIT), pending=failure.pending, prompted=prompted)
