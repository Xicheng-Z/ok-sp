"""自动刷狼人独立入口。只抓时什么都不花；设了领取次数才花空闲行程领古董币。"""
from src import task_settings
from src.daily_flow import minimap_lock, stop_outcome
from src.daily_flow.modules import street_hunt
from src.daily_flow.modules.street_ui import SPOTS
from src.daily_flow.player_input import PlayerInput
from src.tasks.CombatTask import TIMEOUT, CombatTask


class StreetHuntTask(CombatTask):
    needs_camera = True

    evidence = ((street_hunt.WALKED, '走过'), (street_hunt.DONE, '抓到'), (street_hunt.CLAIMED, '领奖'),
                (street_hunt.PROGRESS, '最后进度'), *CombatTask.evidence)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '自动刷狼人（实验）'
        self.description = '去地图上的巡逻点找装成路人的狼人、蜡尸、女妖，揭发并打完。按 F10 停止。'
        self.instructions = ('从大世界或主菜单开始，先把要打的队伍配好。照「侦破高危人员」的地图一个巡逻点接一个走，'
                             '小地图外圈变红就追过去，按住右键把人对上后揭发，再打完。'
                             '默认只抓，什么都不花；领取次数大于 0 时，打完会走到奖励跟前，花 10 或 20 点空闲行程领古董币。'
                             '一个点附近最多找一分半，没有就去下一个；路上有敌人扑上来就先打完；打不过或认不出画面时停下并写明原因。'
                             '启动时设置按钮被遮挡会暂停，窗口恢复后重新识别。走路和打斗中失焦、遮挡，'
                             '手动操作或按 F10 停止并松开按键。只能在前台运行。')
        self.default_config.update({**street_hunt.DEFAULTS, TIMEOUT: 600})
        self.config_type.update({street_hunt.LIMIT: {'min': 0, 'max': 99}, street_hunt.CLAIMS: {'min': 0, 'max': 30},
                                 street_hunt.WHERE: {'type': 'multi_selection', 'options': sorted(map(str, SPOTS))}})    # 按街区排在一起
        self.arrange_settings()

    def arrange_settings(self):
        common = [*street_hunt.DEFAULTS]
        task_settings.arrange(
            self, common, [TIMEOUT],
            descriptions={**street_hunt.DESCRIPTIONS, TIMEOUT: '一场战斗最多打多久。'})

    def describe(self, outcome, info, run):
        return stop_outcome.hunt_result(self.name, outcome, info, run)

    @property
    def will_claim(self):
        return street_hunt.settings(self.config).claims > 0

    def task_journal(self, journal):
        return journal.for_module('street') if self.will_claim else journal

    def run_flow(self, native, lease, journal):
        if getattr(native, 'is_child_session', False):
            raise RuntimeError('自动刷狼人只能在前台运行，不支持子会话')
        # 处理遮挡时在其他窗口的操作不属于游戏接管，切回后仍须等松手并复核。
        with PlayerInput(foreground_target=native.target) as person:
            run = street_hunt.HuntRun(self, native, lease, journal, street_hunt.settings(self.config), person=person)
            minimap_lock.prepare(run, send_click=run.send)
            return run.run()
