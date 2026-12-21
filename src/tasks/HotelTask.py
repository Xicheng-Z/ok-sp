"""希尔伯特旅馆独立实验入口。"""
from time import monotonic

from src.tasks.CombatTask import CombatTask
from src.daily_flow.modules import combat, hotel_difficulty, hotel_roster, hotel_strategy, hotel_policy
from src.daily_flow.modules.hotel import run_hotel


class HotelTask(CombatTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '希尔伯特旅馆（实验）'
        self.description = ('实验功能，自动选人默认关闭。支持从大世界、主菜单、旅馆大厅、选卡、战斗或房间内接手；'
                            '从选人页直接接手时未核实难度不会自动登记。'
                            '按设置选择辉煌岁月难度，优先走战斗门，并按主控与流派智能选择催化剂、'
                            '礼宾卡和免费纪念品。跳过补给商人，已进店则退出，不购买。识别到退房结算页后退出，不重新挑战。按住 F10 停止。')
        for option in (combat.SINGLE, combat.OPTIONAL['dodge'], '大招 Q', '技能 E'):
            self.default_config.pop(option, None)
        hotel_difficulty.configure(self)
        hotel_roster.configure(self)
        hotel_policy.configure(self)
        self.default_config[combat.HOTEL_DODGE] = True
        self.config_description[combat.HOTEL_DODGE] = '核对战斗中的中央 Shift 和闪避提示。'
        self.default_config[hotel_strategy.CFG_SMART_CARDS] = True
        self.default_config[combat.OPTIONAL['parry']] = True
        self.default_config['总超时（秒）'] = 1800
        self.config_type['总超时（秒）'] = {'min': 60, 'max': 5400}
        self._hotel_deadline = None

    def run(self):
        # WGC 可能在任务排队期间换过交互实例，首次输入前重新标记绑定。
        self.executor.interaction.on_run()
        return super().run()

    def check_exit_policy(self):
        super().check_exit_policy()
        if self._hotel_deadline is not None and monotonic() >= self._hotel_deadline:
            raise RuntimeError('旅馆任务达到总超时')

    def run_flow(self, native, lease, journal):
        self._hotel_deadline = monotonic() + int(self.config['总超时（秒）'])
        try:
            return run_hotel(self, native, lease, journal)
        finally:
            self._hotel_deadline = None
