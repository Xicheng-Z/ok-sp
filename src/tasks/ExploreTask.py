"""从路线页明确启动的普通宝箱巡查。定位、输入与存档交由探索模块处理。"""
from ok import BaseTask
from ok.task.exceptions import TaskDisabledException
from ok.ui.qt.kit import icon

from src.daily_flow.modules.exploration.explore_options import REGIONS, availability
from src.tasks.BaseSPTask import BaseSPTask

REGION = '探索区域'
CONTENT = '探索内容'
LIMIT = '开箱数量上限'
MINUTES = '运行时限（分钟）'
RESUME = '继续上次探索'
ORDINARY = '普通宝箱'


class ExploreTask(BaseSPTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '自动探索'
        self.icon = icon('scan')
        self.description = '沿已核实的同层短线巡查普通宝箱，按 F10 停止'
        supported = availability()
        self.instructions = (
            f'{supported}\n'
            '从已核实的短线起点开始，客户区 1920×1080。后台需保持其他应用在前台，前台请在启动后 8 秒内切回游戏。\n'
            '只处理唯一且已确认免费的普通宝箱。遇到其他交互、未核实的结果或位置不明时停止。'
            '在「本次进度」中查看已确认的开箱和待核验记录。'
        )
        self.review_request: tuple[str, str] | None = None
        self.approved_review = ''
        self.default_config.update({REGION: REGIONS[0], CONTENT: ORDINARY, LIMIT: 2, MINUTES: 10, RESUME: True})
        self.config_type.update({
            REGION: {'type': 'drop_down', 'options': list(REGIONS)},
            CONTENT: {'type': 'drop_down', 'options': [ORDINARY]},
            LIMIT: {'min': 1, 'max': 20},
            MINUTES: {'min': 1, 'max': 60},
        })
        self.config_description.update({
            REGION: supported,
            CONTENT: '仅支持已验证的免费普通箱，机关箱和守卫箱暂不处理。',
            LIMIT: '只统计本轮已确认开箱并收到奖励的目标。',
            RESUME: '仅沿用当前账号和相同地图、路线的进度。关闭不会删除记录或重试待核验交互。',
        })

    def exploration_summary(self) -> str:
        config = self.config
        if self.approved_review:
            return '仅核对探索进度，不走位或开箱'
        return (f'{config.get(REGION)} · {config.get(CONTENT)} · '
                f'最多 {config.get(LIMIT)} 箱 · {config.get(MINUTES)} 分钟')

    def next_frame(self):
        """探索要看到原始弹窗，不在取帧过程中自动点击模式切换。"""
        return BaseTask.next_frame(self)

    def run(self):
        from src.daily_flow.modules.exploration.explore_run import run_exploration

        review, self.approved_review = self.approved_review, ''
        self.review_request = None
        config = self.config
        region, content = config.get(REGION), config.get(CONTENT)
        limit, minutes, resume = config.get(LIMIT), config.get(MINUTES), config.get(RESUME)
        if (region not in REGIONS or content != ORDINARY or type(resume) is not bool
                or type(limit) is not int or not 1 <= limit <= 20
                or type(minutes) is not int or not 1 <= minutes <= 60):
            self.stop_exploration('探索设置已变化，请重新选择区域、内容、数量和时限。')
        self.info_set('探索进度', f'{region} · 核对地图和线路')
        result = run_exploration(self, region=region, content=content, limit=limit, minutes=minutes,
                                 resume=resume, review=review)
        self.info_set('结果', result)

    def stop_exploration(self, message: str):
        self.info_set('结果', message)
        self.log_warning(message, screenshot=False)
        raise TaskDisabledException()
