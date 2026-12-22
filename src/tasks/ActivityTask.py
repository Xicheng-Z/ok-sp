"""独立活动入口。支持大世界、主菜单或现场接手。"""
from ok import BaseTask
from ok.ui.qt.kit import icon

from src import task_settings
from src.daily_flow.actions import acquire_window_lease
from src.daily_flow.activities import run_activity
from src.daily_flow.failure import activity_view, coffee_result
from src.daily_flow.journal import ActionJournal, is_pending_block, list_pending_records
from src.daily_flow.modules import coffee, vine
from src.daily_flow.window_retry import INTERRUPTIONS


TIMEOUT = '总超时（秒）'
CLAIMS = '领取次数'
NEXT = '通关后进入下一关'
LAST = '当前关为末关'
EXTRA = '末关额外次数'


class _ActivityTask(BaseTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = self.title
        self.icon = icon('scan')
        self.description = f'从大世界、主菜单、{self.start_page}启动。结算不领取消耗空闲行程的奖励。'
        self.default_config.update({CLAIMS: 0, NEXT: True, LAST: False, EXTRA: 0, TIMEOUT: 900})
        self.config_type[CLAIMS] = {'min': 0, 'max': 10}
        self.config_type[LAST] = {'sub_configs': {True: [EXTRA]}}
        self.config_type[EXTRA] = {'min': 0, 'max': 30}
        self.config_type[TIMEOUT] = {'min': 30, 'max': 7200}

    def load_config(self):
        task_settings.load(self, super().load_config)

    def run(self):
        journal = ActionJournal()
        with acquire_window_lease() as lease:
            self.on_start(journal)
            journal.assert_clear()
            native = self.executor.interaction.foreground_input()
            try:
                status = run_activity(self, native, lease, journal, self.mode,
                                      self.player, self.templates)
                self.show_status(status)
            finally:
                monitors = native.hwnd_window.visible_monitors
                if native in monitors:
                    monitors.remove(native)

    def on_start(self, journal):
        """取得窗口租约后、任何检查和输入之前。只供结果展示记下起始状态。"""

    def show_status(self, status):
        self.info_set('结果', status)
        self.log_info(status)


class CoffeeTask(_ActivityTask):
    title, mode, player = '咖啡工坊', 'coffee', coffee.Player
    start_page = '营业列表或制作中'
    templates = coffee.templates(required_only=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.description = '从咖啡机、营业列表或制作中启动，可连续挑战到「理论与实践」。默认不领奖。按住 F10 停止。'
        self.instructions = ('可从咖啡机、营业列表或制作中启动。选中前置关卡后可连续挑战到「理论与实践」。'
                             '默认不领奖；领奖每次消耗 20 点空闲行程，须核验到账。按住 F10 停止。')
        self.default_config[TIMEOUT] = 1800
        task_settings.arrange(self, [CLAIMS, NEXT], [LAST, TIMEOUT], descriptions={
            CLAIMS: '0 不领奖，每次领取消耗 20 点行程。',
            NEXT: '领取次数为 0 时仍可免费连关。',
        }, tips={
            CLAIMS: '大于 0 时按已核验次数重开当前关，达到次数即停；每笔只允许消耗 20 点行程，须核验到账。',
            NEXT: '从选中的前置关开始，确认解锁后继续下一关，末关结算后停。只在不领奖时生效。',
        })

    # #149：只在边界上把返回文字或异常整理成统一说明，不改流程；异常照常抛出，由 OK 和 #143 的提示处理。
    _coffee_record = None

    def run(self):
        self._coffee_record = None
        try:
            super().run()
        except Exception as error:
            if type(error).__name__ != 'FinishedException':  # 助手正在退出时不再显示
                self.show_outcome(error)
            raise

    def on_start(self, journal):
        INTERRUPTIONS.clear()  # 只用于区分本轮是否手动停止；租约内没有其他任务
        path, names = None, ()
        try:
            path = journal.coffee_reward().path  # 旧版写在共用文件里的咖啡记录会先归位，与紧接着的检查相同
            names = [record.file_name for record in list_pending_records(journal)]
        except (OSError, ValueError):  # 读不全就当作启动时没有，之后有疑问写「提交结果不明」
            pass
        self._coffee_record = path, frozenset(names)

    def show_status(self, status):
        self.show_outcome(status)

    def show_outcome(self, outcome):
        """任务页一行、日志一行和结果窗口用同一份脱敏说明。展示失败不影响任务结果或原异常。"""
        try:
            path, start = self._coffee_record or (None, frozenset())
            result = coffee_result(outcome, self.info, start=start,
                                   hard_stop=INTERRUPTIONS.hard_stop if self._coffee_record else None,
                                   kept=path is not None and path.name not in start and path.exists())
            line = result.headline()
            self.info_set('结果', line)
            self.log_info(line)
            # 手动停用任务时不弹窗；待核验记录引起的报错会弹出 #143 的提示，详情交给那个窗口。
            if type(outcome).__name__ == 'TaskDisabledException' or result.quiet:
                return
            from ok import og
            og.my_app.ready.emit(None, activity_view(
                result, self.info, prompted=isinstance(outcome, BaseException) and is_pending_block(str(outcome))))
        except Exception as error:
            self.log_warning(f'结果说明未显示：{type(error).__name__}', screenshot=False)


class VineTask(_ActivityTask):
    title, mode, player = '红藤秘弈', 'vine', vine.Player
    start_page = '当前已解锁挑战的关卡选择或牌局中'
    templates = ['sp_auto_'+key for key in vine.NEEDS]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.description = '从大世界、主菜单或已解锁挑战启动，优先续局。默认不领奖。按住 F10 停止。'
        self.instructions = ('从大世界、主菜单或当前已解锁挑战启动，优先续局。默认不领奖；'
                             '领奖每次消耗 5 点空闲行程，失败结算也会领取。局内线索商店只用本局线索，不刷新、不消耗行程。'
                             '出售知情者不可撤销。按住 F10 停止。')
        from src.daily_flow.modules.vine_plan import ES_POLICY, POLICIES, POLICY_OPTION
        from src.daily_flow.modules.vine_sale import SALE_OPTION
        from src.daily_flow.modules.vine_roles import AUTO_ROLE_OPTION
        from src.daily_flow.modules.vine_shop import OPTION as SHOP_OPTION
        self.default_config.update({POLICY_OPTION: ES_POLICY, SHOP_OPTION: True, SALE_OPTION: True,
                                    AUTO_ROLE_OPTION: True, vine.PAID_ADVANCE_OPTION: True, vine.RETRY_OPTION: 3})
        self.config_type[POLICY_OPTION] = {'options': list(POLICIES)}
        self.config_type[vine.RETRY_OPTION] = {'min': 0, 'max': 4}
        task_settings.arrange(
            self, [CLAIMS],
            [POLICY_OPTION, SHOP_OPTION, SALE_OPTION, AUTO_ROLE_OPTION, vine.PAID_ADVANCE_OPTION,
             vine.RETRY_OPTION, NEXT, LAST, TIMEOUT],
            descriptions={
                CLAIMS: '0 不领奖，每次领取消耗 5 点行程。',
                POLICY_OPTION: '默认 E_s。',
                SHOP_OPTION: '只用本局线索，不刷新商店，不消耗行程。',
                SALE_OPTION: '出售不可撤销。',
                AUTO_ROLE_OPTION: '全部通关后切换下一位已解锁角色。',
                vine.PAID_ADVANCE_OPTION: '胜利到账后继续，达到领取次数即停。',
                vine.RETRY_OPTION: '领取次数为 0 时生效，0 关闭。',
                NEXT: '免费模式胜利后前往下一关。',
            },
            tips={
                CLAIMS: '失败结算也会领取。大于 0 时按已核验次数重开当前关，达到次数即停。',
                SALE_OPTION: '仅 E_s 和线索商店同时开启时生效。',
                vine.RETRY_OPTION: '失败后最多免费重开几次；通关后重新计数。',
                NEXT: '免费模式胜利后跳过奖励并前往下一关；付费模式由「胜利领奖后继续下一关」控制。标记末关不切关。',
            })

    def run(self):
        from ok import og
        from src.daily_flow.modules import vine_reward, vine_shop
        self.vine_retry = og.global_config.get_config('高级')
        self.templates = ['sp_auto_'+key for key in vine.NEEDS + (
            vine_reward.NEEDS if self.config['领取次数'] else ()) + (
            vine_shop.NEEDS if self.config.get(vine_shop.OPTION) is True else ())]
        super().run()
