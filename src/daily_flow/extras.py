"""按一键日常的顺序运行勾选的单独任务。

每个任务照它自己的设置、检查和停手条件跑，和单独点「运行」一样。这里只管三件事：先后、上一个做完退回大世界、
还能不能往下做。按 F10、动了键鼠、窗口没有恢复、结果不明且无法确认返回，或者没能退回大世界，后面的都不再做。
某一个自己没做成（例如没认出页面），只要能退回大世界，就接着做下一个。"""
from src.daily_flow import daily_order
from src.daily_flow.actions import acquire_window_lease, task_input
from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.daily_catalog import CLAIM_LOCKS, EXTRA_SCOPES, UNCLAIMED
from src.daily_flow.failure import Kind, redact
from src.daily_flow.journal import ActionJournal, lock_for
from src.daily_flow.window_retry import INTERRUPTIONS

TASKS = {'咖啡工坊': 'CoffeeTask', '速清空闲行程': 'CoffeeIdleTask', '红藤秘弈': 'VineTask',
         '自动刷狼人': 'StreetHuntTask', '希尔伯特旅馆': 'HotelTask', '自动悬赏': 'BountyTask'}
IDS = {key: module for module, key in daily_order.EXTRAS.items()}
STOPPED = '前面停下了，没有执行。'
DESCRIPTIONS = {key: '按日常清单中的顺序运行，用它自己的设置。' for key in TASKS}
STATUS = {Kind.VERIFIED: ModuleStatus.COMPLETED, Kind.FINISHED: ModuleStatus.COMPLETED,
          Kind.PARTIAL: ModuleStatus.PARTIAL, Kind.NOT_RUN: ModuleStatus.SKIPPED_NO_WORK,
          Kind.SUBMITTED: ModuleStatus.UNCERTAIN, Kind.UNCLEAR: ModuleStatus.UNCERTAIN}
HOTEL_UNFINISHED = ('旅馆战斗失败，未终止结算或重新挑战', '住宿中止，不视为通关，未退出或重新挑战')


def chosen(config):
    """勾上的，按排好的先后。"""
    return [key for key in daily_order.arranged(config) if key in TASKS and config.get(key) is True]


class Schedule:
    """按实际启用的日常项分段，相邻的单独任务共用一次回大世界。末尾沿用原来的收尾流程。"""
    def __init__(self, keys: list[str]):
        self.tail = keys

    def split(self, enabled, config) -> dict[str, list[str]]:
        """整轮通过预检后调用一次，返回各模块前的任务，剩余的留在 tail。"""
        anchors = {daily_order.MODULES.get(m.module_id): m.module_id for m in enabled}
        before, batch = {}, []
        for key in daily_order.arranged(config):
            if key in self.tail:
                batch.append(key)
            elif key in anchors and batch:
                before[anchors[key]], batch = batch, []
        self.tail = batch
        return before


def task_of(daily, key):
    """已经登记的那个任务，用户的设置就在它上面。"""
    return next((task for task in getattr(getattr(daily, 'executor', None), 'onetime_tasks', None) or ()
                 if type(task).__name__ == TASKS[key]), None)


def go_home(daily, leave=True, *, skip_coffee=False):
    from src.daily_flow.modules.go_home import HomeRun
    journal = getattr(daily, 'checkpoint_journal', None) or ActionJournal()
    with acquire_window_lease() as lease:
        with task_input(daily) as native:
            HomeRun(daily, native, lease, journal, leave, skip_coffee=skip_coffee).run()


def hotel_unfinished(ended):
    """旅馆战败或住宿中止。没有待领的奖励，可以点「退出」离开结算页。原因前面可能补了「未找到宝箱」。"""
    return ended is not None and ended.kind is Kind.FINISHED and ended.reason.endswith(HOTEL_UNFINISHED)


def result(key, status, note):
    return ModuleResult(IDS[key], status, key, EvidenceLevel.LIVE_PARTIAL, note=note)


def notify_started(task):
    """追加任务自己取得窗口租约并通过待核检查后才通知日常。返回大世界的租约不算。"""
    daily = getattr(task, 'within', None)
    started = getattr(daily, '_extra_started', None)
    if getattr(daily, '_started_extras', None) is not None:
        daily._started_extras.add(type(task).__name__)
    if callable(started):
        started()


def run_one(daily, key, *, task=None):
    """跑一个，返回（结果，还能不能往下做）。"""
    if task is None:
        task = task_of(daily, key)
    if task is None:
        return result(key, ModuleStatus.NOT_IMPLEMENTED, '没有找到这个任务'), True
    task.outcome, task.within, task.coffee_played = None, daily, False
    try:
        task.run()
    except Exception as error:
        if type(error).__name__ in ('TaskDisabledException', 'FinishedException'):
            raise       # 用户停了一键日常，或助手正在退出
        if task.outcome is None:
            return result(key, ModuleStatus.FAILED, f'出错：{type(error).__name__}'), False
    finally:
        task.within = None
    ended = task.outcome
    if ended is None:
        return result(key, ModuleStatus.FAILED, '没有得到结果'), False
    if ended.pending:
        status = ModuleStatus.UNCERTAIN
    elif hotel_unfinished(ended):
        status = ModuleStatus.FAILED
    else:
        status = STATUS.get(ended.kind, ModuleStatus.FAILED)
    onward = status is not ModuleStatus.UNCERTAIN and ended.kind not in (Kind.TAKEOVER, Kind.FOCUS)
    return result(key, status, redact(ended.reason, 80) if ended.quiet else ended.brief()), onward


def stopped(report, locks=()):
    """日常已经停手（F10、手动操作、窗口没恢复、结果不明、没开始）时，后面的不再做。"""
    return bool(report.round_stopped or INTERRUPTIONS.hard_stop
                or (report.pending and not report.unconfirmed_modules and (not locks or len(locks) != len(report.locks)))
                or report.overall_status in ('busy', 'not_authorized', 'not_returned', 'timed_out')
                or any(module.status in (ModuleStatus.PENDING, ModuleStatus.NOT_RETURNED, ModuleStatus.UNCERTAIN)
                       for module in report.modules))


def run(daily, report, keys, *, on_progress=None, active_locks=None, expired=None):
    """依次跑 keys。插在日常中途时沿用当前的操作回执与截止时间，返回能否交还给日常。"""
    cb = on_progress if callable(on_progress) else getattr(daily, '_checkpoint_progress', None)
    def _notify(stage, exc=None):
        if callable(cb):
            cb(report, stage, exc)
    # 跨段沿用本轮已有的锁，追加任务不能开启新一轮归档。
    between = active_locks is not None
    locks = active_locks if between else {
        k: r for k, r in (report.initial_locks or {}).items() if r.kind in report.locks}
    first, halt, quiet = report.overall_status, STOPPED if stopped(report, locks) else '', True
    journal = getattr(daily, 'checkpoint_journal', None) if report.initial_locks is not None else None

    live = getattr(journal, 'daily_active', False) is True

    def changed():
        return journal is not None and (journal.has_pending() or journal.orchestration_locks() != locks)

    def timeout():
        return expired is not None and expired()

    def back(when):
        try:
            shop = task_of(daily, '咖啡工坊') if found is not None and found.module_id == 'extra_coffee' else None
            # 本轮见过制作画面，停着的才是本轮的结算。没开始、没认出入口时，可能是上次遗留的。
            leave, coffee = quiet and not locks, getattr(shop, 'coffee_played', False) is True
            if coffee and found.status is not ModuleStatus.UNCERTAIN and getattr(shop, 'will_claim', None) is False:
                # 设了不领奖就没有奖励可丢：咖啡没正常结束、别的项目待核，都不耽误离开结算页接着做后面的。
                leave = True
            # 首通页只有本轮刚打完的咖啡能点「跳过」，不碰启动前遗留的结算。
            if leave and coffee:
                go_home(daily, skip_coffee=True)
            else:
                go_home(daily, leave)
            if between and found is not None:
                found.returned_home = True
            return ''
        except RuntimeError as error:
            report.returned_home = report.returned_menu = False
            if between and found is not None:
                found.returned_home = False
            if locks and str(error) == UNCLAIMED:
                report.lock_note += '。' + UNCLAIMED
            return f'{when}没有回到大世界：{error}'

    found = None
    for key in keys:
        daily.check_runtime()
        if not halt and timeout():
            halt = '超过总超时，未执行。'
        if not halt and changed():
            report.pending, first, halt = True, 'uncertain', STOPPED
        scope = EXTRA_SCOPES[IDS[key]]
        if not halt and (locks or live):
            record = locks.get(scope)
            claiming = getattr(task_of(daily, key), 'will_claim', False)
            if not record and claiming:
                record = lock_for(locks, scope)
                if not live and not record:
                    record = locks.get(CLAIM_LOCKS.get(IDS[key]))
            if record or (live and claiming and journal.skipped(scope)):
                note = '本轮有未确认的同类消费，跳过该项。' if not record else f'{record.title.removesuffix("记录")}有一笔没核清'
                status = ModuleStatus.SKIPPED_PENDING if between or live else ModuleStatus.PENDING
                report.modules.append(result(key, status, note))
                continue
        if not halt:
            daily_order.begin(daily, IDS[key])
            daily.info_set('当前模块', key)
            halt = back('开始前')
            if not halt and timeout():
                halt = '超过总超时，未执行。'
        if halt:
            report.modules.append(result(key, ModuleStatus.PENDING, halt))
            halt = STOPPED
            continue
        report.returned_home, report.returned_menu = None, False     # 之后停在哪，退回大世界时才知道
        found, onward = run_one(daily, key)
        report.modules.append(found)
        if found.status is ModuleStatus.UNCERTAIN:
            report.pending = True
            outcome = getattr(task_of(daily, key), 'outcome', None)
            interrupted = getattr(outcome, 'kind', None) in (Kind.TAKEOVER, Kind.FOCUS)
            if live and not (interrupted or timeout() or INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked or journal.has_pending()):
                current = journal.orchestration_locks()
                new = {k: v for k, v in current.items() if k not in locks}
                # 本轮回执若发生意外变化或无法安全返回，停止整轮。
                expected = {scope}
                if scope == 'hotel':
                    expected.update(('hotel_perks', 'hotel_points', 'hotel_weekly'))
                if (current == {**locks, **new} and new.keys() <= expected
                        and all(journal.submitted(r) for r in new.values())):
                    locks.update(new)
                    for kind in new:
                        journal.skip(kind)
                    if not new:
                        held = journal.scoped_records()
                        if not any(k in held and held[k].kind == getattr(outcome, 'record', None)
                                   for k in ('vine_shop', 'hotel_refresh')):
                            journal.skip(scope)
                    quiet = False
                    problem = back('结果未确认后')
                    if (not problem and not changed() and not timeout()
                            and not INTERRUPTIONS.hard_stop and not INTERRUPTIONS.blocked):
                        report.mark_unconfirmed(found.module_id)
                        found.status, found.returned_home = ModuleStatus.PARTIAL, True
                        found.note += '；已安全返回，本轮不再重复。'
                        onward = True
        # 旅馆没打过只算这一项失败，退出结算页，后面的照常做。
        quiet = (found.status is ModuleStatus.COMPLETED
                 or onward and hotel_unfinished(getattr(task_of(daily, key), 'outcome', None)))
        daily_order.finish(daily)
        _notify('extra_done')
        if not onward or INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked:
            halt = STOPPED
            report.round_stopped = True
    if not halt and changed():
        report.pending, first, halt = True, 'uncertain', STOPPED
    if not halt and found and not timeout():
        halt = back('做完后')
        if not halt:
            report.returned_home, report.returned_menu = True, False
        else:
            found.note += f'；{halt}'       # 它自己的结果留着
            if found.status in (ModuleStatus.COMPLETED, ModuleStatus.SKIPPED_NO_WORK):
                found.status = ModuleStatus.PARTIAL
    if between:
        # 只被旧记录跳过不影响无关模块。整轮状态由日常编排器汇总。
        return not halt
    mine = {module.status for module in report.modules if module.module_id in daily_order.EXTRAS}
    report.notes[:] = [note for note in report.notes if note != '没有启用任何模块，未执行。']
    if first == 'no_work':      # 日常一项没勾，只跑这几个
        first = 'completed'
    if ModuleStatus.UNCERTAIN in mine:
        report.pending, first = True, 'uncertain'
    elif first == 'completed' and mine - {ModuleStatus.COMPLETED, ModuleStatus.SKIPPED_NO_WORK}:
        first = 'not_returned' if report.returned_home is False else 'partial'
    report.finish(first)
    _notify('extras_done')
    return not halt and found is not None
