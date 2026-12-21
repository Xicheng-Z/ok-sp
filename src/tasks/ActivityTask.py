"""独立活动入口。支持大世界、主菜单或现场接手。"""
from ok import BaseTask
from ok.ui.qt.kit import icon

from src.daily_flow.actions import acquire_window_lease
from src.daily_flow.activities import run_activity
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import coffee, vine


class _ActivityTask(BaseTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = self.title
        self.icon = icon('scan')
        self.description = f'从大世界、主菜单、{self.start_page}启动。结算不领取消耗空闲行程的奖励。'
        self.default_config.update({'领取次数': 0, '通关后进入下一关': True, '当前关为末关': False,
                                    '末关额外次数': 0, '总超时（秒）': 900})
        self.config_type['领取次数'] = {'min': 0, 'max': 10}
        self.config_description['领取次数'] = '0 不领奖。大于 0 时按已核验次数重开当前关，达到次数即停。'
        self.config_type['末关额外次数'] = {'min': 0, 'max': 30}
        self.config_type['总超时（秒）'] = {'min': 30, 'max': 7200}

    def run(self):
        journal = ActionJournal()
        with acquire_window_lease() as lease:
            journal.assert_clear()
            native = self.executor.interaction.foreground_input()
            try:
                status = run_activity(self, native, lease, journal, self.mode,
                                      self.player, self.templates)
                self.info_set('结果', status)
                self.log_info(status)
            finally:
                monitors = native.hwnd_window.visible_monitors
                if native in monitors:
                    monitors.remove(native)


class CoffeeTask(_ActivityTask):
    title, mode, player = '咖啡工坊', 'coffee', coffee.Player
    start_page = '营业列表或制作中'
    templates = coffee.templates(required_only=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.description = '可从咖啡机、营业列表或制作中启动。选中前置关卡后可连续挑战到「理论与实践」。默认不领奖。'
        self.default_config['总超时（秒）'] = 1800
        self.config_description['通关后进入下一关'] = '从选中的前置关开始，确认解锁后继续下一关，末关结算后停。只在不领奖时生效。'
        self.config_type['当前关为末关'] = {'sub_configs': {True: ['末关额外次数']}}
        self.config_description['领取次数'] = '0 不领取。开启后每笔只允许消耗 20 点行程，须核验到账。'


class VineTask(_ActivityTask):
    title, mode, player = '红藤秘弈', 'vine', vine.Player
    start_page = '当前已解锁挑战的关卡选择或牌局中'
    templates = ['sp_auto_'+key for key in vine.NEEDS]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.description = '从大世界、主菜单或当前已解锁挑战启动，优先续局。每次领取消耗 5 点空闲行程，失败结算也会领取。'
        from src.daily_flow.modules.vine_plan import ES_POLICY, POLICIES, POLICY_OPTION
        self.default_config[POLICY_OPTION] = ES_POLICY
        self.config_type[POLICY_OPTION] = {'options': list(POLICIES)}
        self.config_description[POLICY_OPTION] = '默认 E_s，可切换其他策略。'
        self.default_config['使用秘密线索升级牌型'] = True
        from src.daily_flow.modules.vine_sale import SALE_OPTION
        self.default_config[SALE_OPTION] = True
        self.config_description[SALE_OPTION] = '仅 E_s 和线索商店同时开启时生效。出售不可撤销。'
        from src.daily_flow.modules.vine_roles import AUTO_ROLE_OPTION
        self.default_config[AUTO_ROLE_OPTION] = True
        self.config_description[AUTO_ROLE_OPTION] = '全部通关后切换下一位已解锁角色。'
        self.default_config[vine.PAID_ADVANCE_OPTION] = True
        self.config_description[vine.PAID_ADVANCE_OPTION] = '胜利到账后继续，达到领取上限即停。'
        self.default_config[vine.RETRY_OPTION] = 3
        self.config_type[vine.RETRY_OPTION] = {'min': 0, 'max': 4}
        self.config_description[vine.RETRY_OPTION] = '领取次数为 0 时，失败后最多免费重开几次。0 关闭；通关后重新计数。'
        self.config_description['通关后进入下一关'] = '免费模式胜利后跳过奖励并前往下一关；付费模式由「胜利领奖后继续下一关」控制。标记末关不切关。'
        self.config_description['使用秘密线索升级牌型'] = '只用本局线索购买，不刷新，不消耗行程。'

    def run(self):
        from ok import og
        from src.daily_flow.modules import vine_reward, vine_shop
        self.vine_retry = og.global_config.get_config('高级')
        self.templates = ['sp_auto_'+key for key in vine.NEEDS + (
            vine_reward.NEEDS if self.config['领取次数'] else ()) + (
            vine_shop.NEEDS if self.config.get(vine_shop.OPTION) is True else ())]
        super().run()
