"""一键日常的城市地产。模板命中后直接使用同一帧的按钮。"""
from src.daily_flow.actions import check_task_runtime
from src.daily_flow.contracts import ActionPlan, EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.estate_runner import estate_error_types
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.modules import pc_ui, reward_ui
from src.daily_flow.window_retry import INTERRUPTIONS
from src.estate import CITY, ESTATE, HOME, MENU, View
from src.estate_run import BONUS, ESC, INCOME, NEXT_PAGE, TAKEOVER, button


class EstateModule:
    module_id = 'estate'
    title = config_key = '城市地产'
    order = 10
    evidence_level = EvidenceLevel.LIVE_PARTIAL

    def __init__(self):
        self._resume = None

    def run(self, task, lease, gateway) -> ModuleResult:
        result = ModuleResult(self.module_id, ModuleStatus.FAILED, self.title,
                              self.evidence_level, returned_home=False)
        self.task, self.lease, self.gateway = task, lease, gateway
        self.result, self.gate, self.driver = result, FrameGate(), None
        try:
            gateway.journal.assert_clear()
            self.driver = task.executor.interaction.estate_input()
            if self._resume and self._resume[:2] == (lease, gateway):
                # 返回途中失焦，恢复后只等上一次 Esc 的目标页，不再进地产。
                _, _, page, result.status, result.note = self._resume
                current = self.wait_page(page)
            else:
                self._resume = None
                current = self.wait_page(HOME, MENU)
                current = self.enter_estate(current)
                if result.status != ModuleStatus.UNCONFIRMED:
                    current = self.collect(current)
            self.ensure_home(current)
            result.returned_home = True
        except estate_error_types() as error:
            result.note = str(error)
            if getattr(self.driver, 'pending', None) or gateway.journal.has_pending():
                result.status = ModuleStatus.UNCERTAIN
            elif isinstance(error, TimeoutError):
                result.status = ModuleStatus.NOT_RETURNED
            else:
                result.status = ModuleStatus.PARTIAL if result.verified_actions else ModuleStatus.FAILED
        finally:
            if not INTERRUPTIONS.resumable() or result.returned_home:
                self._resume = None
            if self.driver is not None:
                monitors = self.driver.hwnd_window.visible_monitors
                if self.driver in monitors:
                    monitors.remove(self.driver)
            self.task = self.lease = self.gateway = self.gate = self.driver = None
        return result

    def enter_estate(self, current):
        view, _ = current
        if view.page == HOME:
            self.send(ESC, current)
            current = self.wait_page(MENU)
        self.send(CITY, current)
        self.send('地产', self.wait_page(CITY))
        return self.wait_page(ESTATE, timeout=25)

    def collect(self, current):
        view, _ = current
        milestone = view.milestone_ready
        if milestone:
            current = self.claim(BONUS, current, lambda v: v.milestone_ready is False)
            view, _ = current
        if view.available:
            current = self.claim(INCOME, current, lambda v: not v.available)

        result = self.result
        if milestone is None:
            result.status = ModuleStatus.PARTIAL if result.verified_actions else ModuleStatus.UNCONFIRMED
            result.note += '里程碑状态不明，跳过。'
        elif result.verified_actions:
            result.status = ModuleStatus.COMPLETED
        else:
            result.status = ModuleStatus.SKIPPED_COOLDOWN
            result.note = '普通收益冷却中，跳过。'
        return current

    def claim(self, action, current, confirmed):
        self.send(action, current)
        after = self.wait_page(ESTATE, check=confirmed)
        self.driver.confirmed(action)
        self.result.verified_actions += 1
        self.result.note += f'{action}已确认。'
        return after

    def ensure_home(self, current):
        view, _ = current
        while view.page != HOME:
            page = NEXT_PAGE[view.page]
            self.send(ESC, current)
            self._resume = (self.lease, self.gateway, page, self.result.status, self.result.note)
            current = self.wait_page(page)
            view, _ = current

    def send(self, action, current):
        view, _ = current
        claim = action in (BONUS, INCOME)
        plan = ActionPlan(self.module_id, f'estate-{self.result.actions+1}-{action}', view.page, action,
                          '确认领取状态' if claim else '确认切页', mutating=claim)
        self.gateway.dispatch(plan, self.lease, driver=self.driver, observe_fresh=lambda: current,
                              target_ok=lambda _, found: action == ESC or button(action, found) is not None,
                              driver_managed_pending=True)
        self.result.actions += 1

    def wait_page(self, *pages, check=None, timeout=10):
        """只在等待时取帧，未命中不发送输入。"""
        task, driver = self.task, self.driver
        last, reason = None, ''

        def match():
            nonlocal last, reason
            self.lease.assert_valid()
            if self.gateway.expired():
                raise RuntimeError('超过总超时，未发送输入。')
            driver.check()
            window = task.executor.method.hwnd_window
            if window is not driver.hwnd_window or window.hwnd != driver.target:
                raise RuntimeError('窗口绑定发生变化。')
            frame = self.gate.accept(task.frame, task.executor, client_size=driver.size)
            view, boxes, reason = _read_estate(task, frame)
            check_task_runtime(task)
            last = view, boxes
            if reason:
                task.info_set('地产识别诊断', reason)
            elif view.page in pages and (check is None or check(view)):
                return last

        result = task.wait_until(match, time_out=timeout, settle_time=0, post_action=lambda: task.sleep(.15))
        if self.gateway.expired():
            raise RuntimeError('超过总超时，未发送输入。')
        if result:
            return result
        if check:
            raise TimeoutError('领取结果不明，停止领取，不再提交。')
        if pages == (ESTATE,) and last and last[0].page in (CITY, ESTATE):
            self.result.status = ModuleStatus.UNCONFIRMED
            self.result.note = f'读数不全（{reason}），未领取。' if reason else '页面未切换，未领取。'
            return last
        raise TimeoutError(f'未确认{"或".join(pages)}，{reason or "页面未切换"}。{TAKEOVER}')


def _read_estate(task, image):
    """模板文件名提供参考位置，所有匹配都使用同一帧。"""
    from src.estate_reader import _income_flying

    def hit(name, vertical=.02):
        matches = task.find_feature('sp_auto_estate_' + name, frame=image, threshold=.92,
                                    horizontal_variance=.02, vertical_variance=vertical, limit=2)
        if len(matches) > 1:
            raise RuntimeError(f'地产模板 {name} 匹配不唯一。')
        return matches[0] if matches else None

    # 复用 PC 界面的主界面判定，task=None 关闭 OCR 回退。
    pc = pc_ui.read_pc(image, None, task.executor.feature_set, mode='mail')
    if pc.page not in (pc_ui.HOME, pc_ui.MENU, reward_ui.UNKNOWN):
        return View(), [], '页面标志不明'
    home = pc.page == pc_ui.HOME
    menu, city, title = hit('menu'), hit('city_entry'), hit('title')
    if sum((home, menu is not None, city is not None, title is not None)) != 1:
        return View(), [], '页面标志不明'
    if home:
        return View(HOME), [], ''
    if menu:
        return View(MENU), [menu.copy(name=CITY)], ''
    if city:
        return View(CITY), [city.copy(name='地产', y_offset=.046*image.shape[0])], ''

    # 只接受可领和冷却图标恰好命中一个的画面，排除暗场和收益动画。
    w = image.shape[1]
    if (image[42:88, 107:227].min(axis=2) > 214).sum() < 60:
        return View(), [], '页面标志不明'
    ready, cooldown = hit('ready'), hit('cooldown')
    if _income_flying(image, ready is not None) or (ready and cooldown):
        return View(), [], '动画中或领取标志冲突'
    if not ready and not cooldown:
        return View(ESTATE), [], '未确认可领或冷却图标'
    boxes = [ready.copy(name=INCOME, x_offset=.04*w)] if ready else []
    reward = hit('reward', vertical=.10)
    if reward:
        boxes.append(reward.copy(name=BONUS, x_offset=.038*w))
    point = button(BONUS, boxes)
    bonus = _milestone_ready(image, point[1]) if point else None
    return View(ESTATE, available=ready is not None, milestone_ready=bonus), boxes, ''


def _milestone_ready(image, y):
    """只看奖励行的红点和金色高亮，两者不一致时跳过。"""
    import cv2
    dots = cv2.countNonZero(cv2.inRange(image[y-15:y+15, 177:221], (0, 0, 175), (100, 110, 255)))
    band = image[y+14:y+31, 78:335].astype('int16')
    gold = ((band[:, :, 2] > 130) & (band[:, :, 2] - band[:, :, 0] > 23)).mean()
    if dots > 60 and gold > .06:
        return True
    if dots < 6 and gold < .03:
        return False
    return None
