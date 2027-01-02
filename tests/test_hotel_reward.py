"""旅馆住宿激励的单次领奖和按局计数。只替换画面文字和输入，不连接游戏。"""
from tests.test_pending_records import snapshot, next_round
from itertools import cycle
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow import failure
from src.daily_flow.journal import ActionJournal, PendingOperationError
from src.daily_flow.modules import hotel, hotel_fight, hotel_reward as reward, hotel_special as special, hotel_walk
from src.daily_flow.modules.hotel_progress import HotelRound
from tests import test_hotel_flow as flows

SINGLE, DOUBLE = special.REWARD_MULT_OPTIONS


def offer(energy=179, **changes):
    page = {special.MODAL_TITLE: '住宿激励', reward.BODY: '消耗精力获得住宿激励', reward.GIVE_UP: '放弃'}
    for name, (cost, price, button) in reward.BUTTONS.items():
        page[price], page[button] = f'x{cost}', name
    names = {'title': special.MODAL_TITLE, 'body': reward.BODY, 'price': reward.BUTTONS[SINGLE][1],
             'button': reward.BUTTONS[SINGLE][2]}
    page.update({names[key]: value for key, value in changes.items()})
    return {**page, 'energy': f'{energy}/240'}


def energy(value):
    return {'energy': f'{value}/240'}


GOT = {reward.RECEIVED: '已获得'}


class ClaimOnceTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.journal = ActionJournal(Path(folder.name)/'pending.json', Path(folder.name)/'estate.txt')
        self.pressed = []
        self.native = NS(point=None, click_client=Mock(side_effect=self.click))
        self.config = {special.CFG_CLAIM_REWARD: True}

    def click(self, label, point, guard):
        """照真实输入的顺序：先核对，光标落稳后再核对一次，都过了才按下。"""
        self.native.point = None
        guard()
        self.native.point = point
        guard()
        self.pressed.append((label, point))

    def claim(self, *pages, last=None, seconds=.125, lease=None, settings=None):
        """依次给出各帧；用完后一直停在 last。"""
        shown = [*pages, last or {}]
        order = iter(range(len(pages)))

        self.frames = 0

        def read():
            if self.pressed:
                self.frames += 1
            return np.broadcast_to(np.uint8(100+next(order, len(pages))), (1080, 1920, 3))   # 亮度就是第几帧

        def line(crop, det):
            self.assertFalse(det)
            return [[(shown[crop[0, 0, 0]-100].get('energy', ''), .99)]]
        task = NS(config=self.config, sleep=Mock(), executor=NS(ocr_lib=lambda name: NS(ocr=line)))
        task.info_set = Mock()
        if settings:
            task.energy_config = settings
        with patch.object(reward, 'monotonic', new=lambda: self.frames*seconds), \
             patch.object(reward, '_read', new=lambda frame, _, *box: tuple(
                filter(None, [shown[frame[0, 0, 0]-100].get(box, '')]))):
            return reward.claim_once(task, self.native, self.journal, read, Mock(), lease=lease)

    def test_hotel_refills_one_at_a_time_and_rechecks_offer(self):
        er = reward.energy_refill
        for mode, start, count in ((SINGLE, 1, 1), (DOUBLE, 61, 1), (DOUBLE, 1, 2)):
            with self.subTest(mode=mode, start=start):
                self.pressed.clear()
                self.config[special.CFG_REWARD_MULT] = mode
                lease = NS()
                pages = [offer(start)]*3
                views = []
                for i in range(count):
                    value = start + 60*i
                    views += [er.Refill('choose', 3-i, er.Balance(value, 240))]*4 + [er.Refill()]*2
                    pages += [offer(value+60)]*3
                pages += [offer(start+60*count), GOT, GOT]
                screens = iter([np.broadcast_to(np.uint8(100+3*i), (1080, 1920, 3))
                                for i in range(count+1)])
                frames = [next(screens)]
                for i in range(count):
                    frames += [frames[-1]]*5 + [next(screens)]*2
                    if i+1 < count:
                        frames.append(frames[-1])
                with (patch.object(er, 'reader', return_value=Mock(side_effect=frames)),
                      patch.object(er, 'read', side_effect=views)):
                    result = self.claim(*pages, lease=lease, settings={er.LIMIT: 2})
                self.assertEqual(result, (reward.BUTTONS[mode][0], ''))
                self.assertEqual(lease._sp_bottles, count)
                self.assertEqual([label for label, point in self.pressed],
                                 ['energy_reward_open', 'energy_choose']*count + ['hotel_'+mode])
                self.assertFalse(self.journal.has_pending())

    def test_hotel_rejects_insufficient_stock_and_changed_selection(self):
        er = reward.energy_refill
        self.config[special.CFG_REWARD_MULT] = DOUBLE
        frame = np.broadcast_to(np.uint8(100), (1080, 1920, 3))
        for owned in (1, 2):
            with self.subTest(owned=owned):
                self.pressed.clear()
                views = [er.Refill('choose', owned, er.Balance(1, 240))]*3 + [er.Refill()]
                with (patch.object(er, 'reader', return_value=lambda: frame),
                      patch.object(er, 'read', side_effect=views),
                      patch.object(reward, 'read_offer', side_effect=lambda *_: None if len(self.pressed) else
                                   reward.Offer(1, 240, 120, (1355, 760))),
                      self.assertRaisesRegex(RuntimeError, '库存|选择')):
                    self.claim(*[offer(1)]*3, lease=NS(), settings={er.LIMIT: 2})
                self.assertEqual(self.pressed, [('energy_reward_open', (1355, 760))])

    def test_hotel_allows_only_one_recovered_point_after_refill(self):
        er = reward.energy_refill
        self.config[special.CFG_REWARD_MULT] = DOUBLE
        for seen, ok in ((125, True), (126, True), (127, False)):
            with self.subTest(seen=seen):
                self.pressed.clear()
                pages = [offer(65)]*3 + [offer(seen)]*4 + [GOT, GOT]
                with patch.object(er, 'replenish', return_value=125) as use:
                    if ok:
                        self.assertEqual(self.claim(*pages, lease=NS(), settings={er.LIMIT: 1}), (120, ''))
                    else:
                        with self.assertRaisesRegex(RuntimeError, '用药后未确认'):
                            self.claim(*pages, lease=NS(), settings={er.LIMIT: 1})
                use.assert_called_once()

    def test_hotel_no_partial_refill(self):
        er = reward.energy_refill
        self.config[special.CFG_REWARD_MULT] = DOUBLE
        for limit, used in ((0, 0), (2, 1)):
            with self.subTest(limit=limit, used=used):
                result = self.claim(*[offer(1)]*3, lease=NS(_sp_bottles=used),
                                    settings={er.LIMIT: limit})
                self.assertIsNone(result[0])
                self.assertFalse(self.pressed)

    def test_hotel_65_energy_double_120_drinks_first_then_fallback_one_way_only(self):
        """65 精力、双倍 120：允许喝药时先喝 1 瓶领双倍；瓶数或上限不允许才改领单倍；喝药失败直接停下，同一次领奖只走一种。"""
        from src.daily_flow import reward_budget as rb
        er = reward.energy_refill

        def run_case(*pages, energy_cfg, lease=None, receipt=None, refill_views=None, frames=None):
            self.pressed.clear()
            self.journal = ActionJournal().for_module('hotel')
            self.frames = 0
            self.config[special.CFG_REWARD_MULT] = DOUBLE
            self.config[special.CFG_SINGLE_FALLBACK] = True
            shown = list(pages)
            order = iter(range(len(pages)))

            def read():
                self.frames += 1
                return np.broadcast_to(np.uint8(100+next(order, len(pages)-1)), (1080, 1920, 3))

            def line(crop, det):
                return [[(shown[crop[0, 0, 0]-100].get('energy', ''), .99)]]

            task = NS(config=self.config, energy_config=energy_cfg,
                      shared_budget=rb.SharedBudget.start(energy_cfg),
                      sleep=Mock(), info_set=Mock(),
                      executor=NS(ocr_lib=lambda name: NS(ocr=line)))
            ctx = [
                patch.object(reward, 'monotonic', new=lambda: self.frames*.18),
                patch.object(reward, '_read', new=lambda frame, _, *box: tuple(
                    filter(None, [shown[frame[0, 0, 0]-100].get(box, '')]))),
            ]
            if refill_views is not None:
                ctx.append(patch.object(er, 'reader', return_value=Mock(side_effect=frames)))
                ctx.append(patch.object(er, 'read', side_effect=refill_views))
            with ctx[0], ctx[1]:
                if refill_views is not None:
                    with ctx[2], ctx[3]:
                        return task, reward.claim_once(task, self.native, self.journal, read, Mock(),
                                                       receipt=receipt, lease=lease)
                return task, reward.claim_once(task, self.native, self.journal, read, Mock(),
                                               receipt=receipt, lease=lease)

        # 1) 允许喝药且额度够 120：先喝 1 瓶（65 -> 125），直接领双倍 120，不降档。
        cfg_ok = {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 2}
        lease = NS(_sp_bottles=0)
        f0 = np.broadcast_to(np.uint8(100), (1080, 1920, 3))
        f1 = np.broadcast_to(np.uint8(103), (1080, 1920, 3))
        views = [er.Refill('choose', 3, er.Balance(65, 240))]*4 + [er.Refill()]*2
        pages = [offer(65)]*3 + [offer(125)]*4 + [GOT, GOT]
        task, result = run_case(*pages, energy_cfg=cfg_ok, lease=lease,
                                refill_views=views, frames=[f0]*6 + [f1]*2)
        self.assertEqual(result, (120, ''))
        self.assertEqual([label for label, _ in self.pressed],
                         ['energy_reward_open', 'energy_choose', 'hotel_'+DOUBLE])
        self.assertEqual(lease._sp_bottles, 1)
        self.assertEqual(task.shared_budget.energy.spent, 120)

        # 2) 设为不喝 / 瓶数到顶 / 共享剩余上限只有 60：一瓶都不喝，改领单倍 60。
        for name, cfg, used in (
            ('不喝', {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 0}, 0),
            ('瓶数到顶', {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 2}, 2),
            ('上限仅剩60', {rb.ENABLED: True, rb.ENERGY_LIMIT: 60, er.LIMIT: 2}, 0),
        ):
            with self.subTest(case=name):
                single_offer = {**offer(65), reward.BUTTONS[SINGLE][1]: 'x60', reward.BUTTONS[SINGLE][2]: SINGLE}
                task, result = run_case(*[offer(65)]*2, *[single_offer]*3, energy(5), GOT, GOT,
                                        energy_cfg=cfg, lease=NS(_sp_bottles=used))
                self.assertEqual(result, (60, ''))
                self.assertEqual([label for label, _ in self.pressed], ['hotel_'+SINGLE])
                self.assertEqual(task.shared_budget.energy.spent, 60)

        # 3) 尝试喝药但背包药不够（owned=0）：直接停下，不改领单倍，不点确认。
        with self.assertRaisesRegex(RuntimeError, '库存'):
            run_case(*[offer(65)]*3, energy_cfg=cfg_ok, lease=NS(_sp_bottles=0),
                     refill_views=[er.Refill('choose', 0, er.Balance(65, 240))]*3,
                     frames=[f0]*10)
        self.assertEqual([label for label, _ in self.pressed], ['energy_reward_open'])

        # 4) 尝试喝药但点开后结果没看清：停下并保留待核，绝不改领单倍。
        clock = [0.]
        with (patch.object(er, 'monotonic', new=lambda: clock[0]),
              self.assertRaisesRegex(RuntimeError, '未确认')):
            self.pressed.clear()
            self.journal = ActionJournal().for_module('hotel')
            self.frames = 0
            self.config[special.CFG_REWARD_MULT] = DOUBLE
            self.config[special.CFG_SINGLE_FALLBACK] = True
            pages_unclear = [offer(65)]*3
            order_u = iter(range(len(pages_unclear)))
            task_u = NS(config=self.config, energy_config=cfg_ok,
                        shared_budget=rb.SharedBudget.start(cfg_ok),
                        sleep=lambda s: clock.__setitem__(0, clock[0]+s), info_set=Mock(),
                        executor=NS(ocr_lib=lambda name: NS(ocr=lambda crop, det: [[(pages_unclear[crop[0, 0, 0]-100].get('energy', ''), .99)]])))
            with (patch.object(reward, 'monotonic', new=lambda: self.frames*.18),
                  patch.object(reward, '_read', new=lambda frame, _, *box: tuple(
                      filter(None, [pages_unclear[frame[0, 0, 0]-100].get(box, '')]))),
                  patch.object(er, 'reader', return_value=lambda: f0),
                  patch.object(er, 'read', return_value=er.Refill())):
                reward.claim_once(
                    task_u, self.native, self.journal,
                    lambda: (setattr(self, 'frames', self.frames+1),
                             np.broadcast_to(np.uint8(100+next(order_u, 2)), (1080, 1920, 3)))[1],
                    Mock(), lease=NS(_sp_bottles=0))
        self.assertEqual([label for label, _ in self.pressed], ['energy_reward_open'])
        self.assertTrue(self.journal.for_module('training').has_pending())

        # 5) 50 精力、双倍 120、只剩 1 瓶：不够补到双倍，绝不喝 1 瓶再去改领单倍。
        _, result = run_case(*[offer(50)]*3,
                             energy_cfg={rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 1},
                             lease=NS(_sp_bottles=0))
        self.assertIsNone(result[0])
        self.assertEqual(self.pressed, [])

    def test_hotel_full_240_limit_360_spends_360_and_drinks_2_bottles(self):
        """从满 240 开始、上限 360（2 瓶）：前两箱花自带 240 不喝药，第三箱喝 2 瓶凑 120 领双倍，共花 360 后停下。"""
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.modules.hotel_progress import HotelRound
        er = reward.energy_refill
        cfg = {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 2}
        shared = rb.SharedBudget.start(cfg)
        self.config[special.CFG_REWARD_MULT] = DOUBLE
        self.config[special.CFG_SINGLE_FALLBACK] = False
        lease = NS()
        task = NS(config=self.config, energy_config=cfg, shared_budget=shared, _sp_bottles=0,
                  sleep=Mock(), info_set=Mock())

        def claim_chest(pages, *, receipt, refill_views=None, frames=None):
            self.pressed.clear()
            self.journal = ActionJournal().for_module('hotel')
            self.frames = 0
            shown = list(pages)
            order = iter(range(len(pages)))
            task.executor = NS(ocr_lib=lambda name: NS(ocr=lambda crop, det: [[(shown[crop[0, 0, 0]-100].get('energy', ''), .99)]]))

            def read():
                self.frames += 1
                return np.broadcast_to(np.uint8(100+next(order, len(pages)-1)), (1080, 1920, 3))

            with (patch.object(reward, 'monotonic', new=lambda: self.frames*.18),
                  patch.object(reward, '_read', new=lambda frame, _, *box: tuple(
                      filter(None, [shown[frame[0, 0, 0]-100].get(box, '')])))):
                if refill_views is not None:
                    with (patch.object(er, 'reader', return_value=Mock(side_effect=frames)),
                          patch.object(er, 'read', side_effect=refill_views)):
                        return reward.claim_once(task, self.native, self.journal, read, Mock(),
                                                 receipt=receipt, lease=lease)
                return reward.claim_once(task, self.native, self.journal, read, Mock(),
                                         receipt=receipt, lease=lease)

        # 第 1 箱：240 -> 120（自带，0 瓶）
        r1 = HotelRound(until_empty=True)
        self.assertEqual(claim_chest([offer(240)]*3 + [energy(120), GOT, GOT], receipt=r1), (120, ''))
        self.assertEqual((task._sp_bottles, shared.energy.spent, r1.next_short), (0, 120, ''))

        # 第 2 箱：120 -> 0（自带，0 瓶；剩余 2 瓶可覆盖下一箱 120，所以 next_short 为空继续打）
        r2 = HotelRound(until_empty=True)
        self.assertEqual(claim_chest([offer(120)]*3 + [energy(0), GOT, GOT], receipt=r2), (120, ''))
        self.assertEqual((task._sp_bottles, shared.energy.spent, r2.next_short), (0, 240, ''))

        # 第 3 箱：0 -> 喝 2 瓶补到 120 -> 领双倍 120 -> 0（共花 360、喝 2 瓶，随后 next_short 停手）
        r3 = HotelRound(until_empty=True)
        f0 = np.broadcast_to(np.uint8(100), (1080, 1920, 3))
        f1 = np.broadcast_to(np.uint8(103), (1080, 1920, 3))
        f2 = np.broadcast_to(np.uint8(106), (1080, 1920, 3))
        views = ([er.Refill('choose', 5, er.Balance(0, 240))]*4 + [er.Refill()]*2
                 + [er.Refill('choose', 4, er.Balance(60, 240))]*4 + [er.Refill()]*2)
        frames = [f0]*6 + [f1]*2 + [f1]*6 + [f2]*2
        pages = [offer(0)]*3 + [offer(60)]*3 + [offer(120)]*4 + [energy(0), GOT, GOT]
        self.assertEqual(claim_chest(pages, receipt=r3, refill_views=views, frames=frames), (120, ''))
        self.assertEqual((task._sp_bottles, shared.energy.spent), (2, 360))
        self.assertTrue(r3.next_short)

    def test_hotel_refill_contradiction_before_claim_never_refills_twice(self):
        """65 精力喝药确认 125 后，领奖前若连续误读回 65 或空白，须保留已确认补药余额并停止，绝不对同一宝箱再喝第二瓶。"""
        from src.daily_flow import reward_budget as rb
        er = reward.energy_refill
        cfg = {rb.ENABLED: True, rb.ENERGY_LIMIT: 360, er.LIMIT: 2}
        f0 = np.broadcast_to(np.uint8(100), (1080, 1920, 3))
        f1 = np.broadcast_to(np.uint8(103), (1080, 1920, 3))
        f2 = np.broadcast_to(np.uint8(108), (1080, 1920, 3))

        def run_case(pages, refill_views, refill_frames):
            self.pressed.clear()
            self.journal = ActionJournal().for_module('hotel')
            self.frames = 0
            self.config[special.CFG_REWARD_MULT] = DOUBLE
            self.config[special.CFG_SINGLE_FALLBACK] = True
            shown = list(pages)
            order = iter(range(len(pages)))
            shared = rb.SharedBudget.start(cfg)
            lease = NS(_sp_bottles=0)
            clock = [0.]
            task = NS(config=self.config, energy_config=cfg, shared_budget=shared,
                      sleep=lambda s: clock.__setitem__(0, clock[0]+s), info_set=Mock(),
                      executor=NS(ocr_lib=lambda name: NS(ocr=lambda crop, det: [
                          [(shown[crop[0, 0, 0]-100].get('energy', ''), .99)]])))

            def read():
                self.frames += 1
                return np.broadcast_to(np.uint8(100+next(order, len(pages)-1)), (1080, 1920, 3))

            views_iter = iter(refill_views)
            frames_iter = iter(refill_frames)
            last_view = refill_views[-1] if refill_views else er.Refill()
            last_frame = refill_frames[-1] if refill_frames else f0

            with (patch.object(reward, 'monotonic', new=lambda: self.frames*.18),
                  patch.object(er, 'monotonic', new=lambda: clock[0]),
                  patch.object(reward, '_read', new=lambda frame, _, *box: tuple(
                      filter(None, [shown[frame[0, 0, 0]-100].get(box, '')]))),
                  patch.object(er, 'reader', return_value=lambda: next(frames_iter, last_frame)),
                  patch.object(er, 'read', side_effect=lambda *_: next(views_iter, last_view))):
                return lease, shared, reward.claim_once(
                    task, self.native, self.journal, read, Mock(), lease=lease)

        one_bottle_views = [er.Refill('choose', 3, er.Balance(65, 240))]*4 + [er.Refill()]*2
        one_bottle_frames = [f0]*6 + [f1]*2

        # 1) 对照：点击前漏读一帧后恢复 125（或自然恢复到 126），仍只喝 1 瓶并正常领双倍。
        for recovered in (125, 126):
            with self.subTest(recovered=recovered):
                pages = [offer(65)]*3 + [offer(125)]*2 + [{}, offer(recovered), offer(recovered), offer(recovered),
                                                          energy(recovered - 120), GOT, GOT]
                lease, shared, result = run_case(pages, one_bottle_views, one_bottle_frames)
                self.assertEqual(result, (120, ''))
                self.assertEqual(lease._sp_bottles, 1)
                self.assertEqual(shared.energy.spent, 120)
                self.assertEqual([label for label, _ in self.pressed],
                                 ['energy_reward_open', 'energy_choose', 'hotel_'+DOUBLE])
                self.assertFalse(self.journal.has_pending())

        # 2) 回归：已确认补到 125，点击前连续误读回 65，无论后续空白还是再次出现选药页，
        # 都不得再次点击补药入口或确认第二瓶，且不改领单倍、不留未核领奖记录。
        two_bottle_views = (one_bottle_views
                            + [er.Refill('choose', 2, er.Balance(65, 240))]*4 + [er.Refill()]*2)
        two_bottle_frames = one_bottle_frames + [f0]*6 + [f2]*2
        for name, tail, views, frames in (
            ('连续误读回65后空白', [offer(65)]*3 + [{}]*16, one_bottle_views + [er.Refill()], one_bottle_frames + [f0]),
            ('连续误读回65后选药页', [offer(65)]*3 + [offer(125)]*3 + [energy(5), GOT, GOT], two_bottle_views, two_bottle_frames),
            ('补药后弹窗持续空白', [{}]*16, one_bottle_views, one_bottle_frames),
            ('补药后每次按下前都漏读', [{}, offer(125), offer(125), {}, offer(125), offer(125), {}],
             one_bottle_views, one_bottle_frames),
        ):
            with self.subTest(blocked=name):
                pages = [offer(65)]*3 + [offer(125)]*2 + tail
                with self.assertRaisesRegex(RuntimeError, '用药后未确认原住宿激励'):
                    run_case(pages, views, frames)
                self.assertEqual([label for label, _ in self.pressed],
                                 ['energy_reward_open', 'energy_choose'])
                self.assertFalse(self.journal.has_pending())
                self.assertFalse(self.journal.for_module('training').has_pending())

        # 3) 明确核对 shared.energy.spent 和 lease._sp_bottles 未被扣费/未喝第二瓶。
        self.pressed.clear()
        self.journal = ActionJournal().for_module('hotel')
        self.frames = 0
        self.config[special.CFG_REWARD_MULT] = DOUBLE
        self.config[special.CFG_SINGLE_FALLBACK] = True
        pages = [offer(65)]*3 + [offer(125)]*2 + [offer(65)]*3 + [offer(125)]*3 + [energy(5), GOT, GOT]
        order = iter(range(len(pages)))
        shared = rb.SharedBudget.start(cfg)
        lease = NS(_sp_bottles=0)
        clock = [0.]
        task = NS(config=self.config, energy_config=cfg, shared_budget=shared,
                  sleep=lambda s: clock.__setitem__(0, clock[0]+s), info_set=Mock(),
                  executor=NS(ocr_lib=lambda name: NS(ocr=lambda crop, det: [
                      [(pages[crop[0, 0, 0]-100].get('energy', ''), .99)]])))
        views_iter = iter(two_bottle_views)
        frames_iter = iter(two_bottle_frames)
        with (patch.object(reward, 'monotonic', new=lambda: self.frames*.18),
              patch.object(er, 'monotonic', new=lambda: clock[0]),
              patch.object(reward, '_read', new=lambda frame, _, *box: tuple(
                  filter(None, [pages[frame[0, 0, 0]-100].get(box, '')]))),
              patch.object(er, 'reader', return_value=lambda: next(frames_iter, f2)),
              patch.object(er, 'read', side_effect=lambda *_: next(views_iter, er.Refill())),
              self.assertRaisesRegex(RuntimeError, '用药后未确认原住宿激励')):
            reward.claim_once(
                task, self.native, self.journal,
                lambda: (setattr(self, 'frames', self.frames+1),
                         np.broadcast_to(np.uint8(100+next(order, len(pages)-1)), (1080, 1920, 3)))[1],
                Mock(), lease=lease)
        self.assertEqual(lease._sp_bottles, 1)
        self.assertEqual(shared.energy.spent, 0)
        self.assertIsNone(shared.energy.pending)
        self.assertEqual([label for label, _ in self.pressed], ['energy_reward_open', 'energy_choose'])
        explained = failure.error_cause(RuntimeError('用药后未确认原住宿激励、费用和精力，停止领取'))
        self.assertEqual(explained.kind, failure.Kind.CONFLICT)

    def test_single_and_double_with_deduction_and_receipt(self):
        for name, cost, x in ((SINGLE, 60, 1007), (DOUBLE, 120, 1355)):
            with self.subTest(name):
                self.config[special.CFG_REWARD_MULT] = name
                self.pressed.clear()
                # 弹窗淡入时先漏读一帧；按下前再核对一帧；点击后旧数字还会留一两帧，领取期间也可能恢复 1 点。
                self.assertEqual(self.claim({}, *[offer()]*3, energy(179), {}, energy(180-cost), GOT, GOT), (cost, ''))
                self.assertEqual(self.pressed, [('hotel_'+name, (x, 760))])
                self.assertFalse(self.journal.has_pending())

    def test_changed_cap_is_not_a_deduction(self):
        with self.assertRaisesRegex(RuntimeError, '结果不明') as error:
            self.claim(*[offer()]*3, {'energy': '119/350'}, GOT, GOT)
        self.assertEqual(str(error.exception.__cause__), '精力上限前后不一致')
        self.assertEqual(self.frames, 80)
        self.assertEqual(len(self.pressed), 1)
        self.assertTrue(self.journal.has_pending())

    def test_single_cap_misread_recovers_after_verified_cap_without_reclick(self):
        """单帧精力上限误读后，须重新连续核对到正确上限和扣减后余额才确认，绝不补领。"""
        for after in (
            [{'energy': '119/210'}, energy(119), energy(119), GOT, GOT],
            [{'energy': '119/350'}, GOT, energy(119) | GOT, energy(119) | GOT],
            [{'energy': '119/350'}, GOT, GOT, energy(119), energy(119)],
            [{'energy': '119/350'}, GOT, GOT, energy(119), energy(120)],
        ):
            with self.subTest(after=after):
                self.pressed.clear()
                self.assertEqual(self.claim(*[offer()]*3, *after), (60, ''))
                self.assertEqual(self.frames, len(after))
                self.assertEqual(len(self.pressed), 1)
                self.assertFalse(self.journal.has_pending())
            next_round(self.journal)

    def test_energy_contradiction_invalidates_prior_deduction_and_requires_consecutive_recheck(self):
        """精力读数出现矛盾时作废旧扣减证据，未重新连续核对到正确上限和扣减后余额绝不确认、绝不补领。"""
        blocked = (
            ('先扣减再错上限后未扣减', [energy(119), {'energy': '119/350'}, GOT, GOT, energy(179)], energy(179)),
            ('先扣减再余额异常后未扣减', [energy(119), GOT, energy(59) | GOT, energy(179)], energy(179)),
            ('先扣减再余额异常后仅有已获得且最终未扣减', [energy(119), energy(59), GOT, GOT, energy(179)], energy(179)),
            ('先扣减再错上限后见未扣减再见已获得', [energy(119), {'energy': '119/350'}, energy(179), GOT, GOT], energy(179)),
            ('先扣减后变回未扣减精力', [energy(119), energy(179), GOT, GOT], energy(179)),
            ('上限矛盾后仅单帧扣减即变回未扣减', [energy(119), {'energy': '119/350'}, GOT, GOT, energy(119), energy(179)], energy(179)),
            ('余额矛盾后仅单帧扣减即变回未扣减', [energy(119), GOT, energy(59) | GOT, energy(119), energy(179)], energy(179)),
            ('矛盾后两帧扣减被空帧打断不算连续', [energy(119), {'energy': '119/350'}, energy(119), {}, energy(119), GOT, GOT], {}),
            ('错上限后只读到未扣减再见已获得', [{'energy': '179/210'}, energy(179), GOT, GOT], {}),
        )
        for name, after, last in blocked:
            with self.subTest(blocked=name):
                self.pressed.clear()
                with self.assertRaisesRegex(RuntimeError, '结果不明，已保留记录，不重试') as error:
                    self.claim(*[offer()]*3, *after, last=last)
                self.assertEqual(str(error.exception.__cause__), '未读到精力扣减')
                self.assertEqual(self.frames, 80)
                self.assertEqual(len(self.pressed), 1)
                self.assertTrue(self.journal.has_pending())
            next_round(self.journal)

        recovered = (
            [energy(119), {'energy': '119/350'}, GOT, GOT, energy(119), energy(119)],
            [energy(119), GOT, energy(59) | GOT, energy(119), energy(120)],
            [energy(119), energy(59), energy(119), energy(119), GOT, GOT],
            [energy(119), energy(179), energy(119), energy(119), GOT, GOT],
        )
        for after in recovered:
            with self.subTest(recovered=after):
                self.pressed.clear()
                self.assertEqual(self.claim(*[offer()]*3, *after), (60, ''))
                self.assertEqual(self.frames, len(after))
                self.assertEqual(len(self.pressed), 1)
                self.assertFalse(self.journal.has_pending())
            next_round(self.journal)

    def test_persistent_cap_mismatch_waits_full_timeout_and_never_confirms_on_got_alone(self):
        """上限异常继续读满 10 秒；未重新核对到正确上限与合理余额时不能仅凭「已获得」确认，绝不补领。"""
        cases = (
            ('持续错上限带已获得', [], {'energy': '119/350'} | GOT, '精力上限前后不一致'),
            ('错上限后仅有已获得', [{'energy': '119/210'}, GOT, GOT], GOT, '精力上限前后不一致'),
            ('错上限后余额异常的帧不能解除矛盾', [{'energy': '119/210'}, energy(59), GOT, GOT], {}, '精力上限前后不一致'),
            ('错上限后已获得消失再见未扣减精力', [{'energy': '119/210'}, GOT, GOT, energy(179)], {}, '未读到精力扣减'),
        )
        for name, after, last, cause in cases:
            with self.subTest(name):
                self.pressed.clear()
                with self.assertRaisesRegex(RuntimeError, '结果不明，已保留记录，不重试') as error:
                    self.claim(*[offer()]*3, *after, last=last)
                self.assertEqual(str(error.exception.__cause__), cause)
                self.assertEqual(self.frames, 80)
                self.assertEqual(len(self.pressed), 1)
                self.assertTrue(self.journal.has_pending())
            next_round(self.journal)

    def test_settlement_during_claim_keeps_the_reason_and_record(self):
        reason = special.MODALS['客房寻珍']
        self.native.click_client.side_effect = RuntimeError(reason)
        with self.assertRaisesRegex(RuntimeError, reason):
            self.claim(*[offer()]*3)
        self.assertTrue(self.journal.has_pending())

    def test_receipt_confirms_even_if_the_deduction_was_missed(self):
        """奖励页盖住了余额，读不到；或者只读错过一次、几次读到的都不一样，后来又读对了。"""
        for after in ([GOT, GOT], [energy(59), GOT, GOT], [energy(59), energy(58), energy(59), GOT, GOT],
                      [energy(119) | GOT, GOT], [energy(59), energy(59), energy(119), GOT, GOT], [GOT, energy(59) | GOT, GOT]):
            with self.subTest(after=after):
                self.pressed.clear()
                self.assertEqual(self.claim(*[offer()]*3, *after), (60, ''))
                self.assertEqual(self.frames, len(after))
                self.assertEqual(len(self.pressed), 1)
                self.assertFalse(self.journal.has_pending())
            next_round(self.journal)

    def test_slow_reader_catches_the_receipt_before_timeout(self):
        self.assertEqual(self.claim(*[offer()]*3, *[{}]*37, GOT, GOT, seconds=.25), (60, ''))
        self.assertEqual(len(self.pressed), 1)
        self.assertFalse(self.journal.has_pending())

    def test_popup_that_changes_after_the_check_gets_no_click(self):
        """两张核对过以后、真正按下之前，弹窗关了或内容变了：一次都不按，也不留操作回执。"""
        for name, now in (('弹窗关了', {}), ('换成别的弹窗', offer(title='客房寻珍')), ('费用变了', offer(price='x80')),
                          ('按钮变了', offer(button='')), ('精力少了', offer(119)), ('精力多出不止 1 点', offer(181))):
            with self.subTest(name):
                self.native.click_client.reset_mock()
                spent, reason = self.claim(*[offer()]*2, now, last={})
                self.assertEqual((spent, self.pressed, self.native.click_client.call_count), (None, [], 1))
                self.assertIn('没有核对上，未领取', reason)
                self.assertFalse(self.journal.has_pending())

    def test_one_point_of_recovery_before_the_click_is_fine(self):
        self.assertEqual(self.claim(*[offer(179)]*2, offer(180), energy(180), energy(120), last=GOT), (60, ''))
        self.assertEqual(len(self.pressed), 1)

    def test_a_frame_misread_at_the_last_moment_only_starts_the_check_again(self):
        ready = [offer()]*2
        self.assertEqual(self.claim(*ready, offer(price=''), *ready, offer(), energy(119), last=GOT), (60, ''))
        self.assertEqual((len(self.pressed), self.native.click_client.call_count), (1, 2))
        self.pressed.clear()
        spent, reason = self.claim(*[*ready, {}]*3, last=offer())     # 一直在变：三次以后停下
        self.assertEqual((spent, self.pressed), (None, []))
        self.assertIn('一直在变，没有点击', reason)
        self.assertFalse(self.journal.has_pending())

    def test_record_that_cannot_be_withdrawn_stops_the_claim(self):
        with patch.object(self.journal, 'withdraw_unsent', return_value=False), \
             self.assertRaisesRegex(RuntimeError, '记录未能撤回'):
            self.claim(*[offer()]*2, last={})
        self.assertEqual(self.pressed, [])
        self.assertTrue(self.journal.has_pending())

    def test_unknown_price_button_or_page_is_never_clicked(self):
        for changes in ({'price': 'x80'}, {'price': ''}, {'price': 'x600'}, {'button': '领取'}, {'button': ''},
                        {'title': '客房寻珍'}, {'body': '确认购买'}):
            with self.subTest(changes):
                spent, reason = self.claim(last=offer(**changes))
                self.assertIsNone(spent)
                self.assertIn('没有核对上，未领取', reason)
                self.assertIn(reason, reward.UNREAD)
        self.assertIsNone(self.claim(last={**offer(), 'energy': '179'})[0])  # 读不出精力
        self.native.click_client.assert_not_called()
        self.assertFalse(self.journal.has_pending())

    def test_every_digit_is_inside_the_strip_that_is_read(self):
        """数字靠右排：位数多一位就往左多伸十来个像素，左边的图标不能截进来。"""
        seen = []

        def ocr(strip, det):
            seen.append(strip)
            return [[('150/240', .99)]]

        task = NS(executor=NS(ocr_lib=lambda name: NS(ocr=ocr)))
        for digits, icon, text in ((2, 1718, 1760), (3, 1705, 1750), (4, 1693, 1738)):
            for light in (230, 120):        # 淡出时字变暗
                with self.subTest(digits=digits, light=light):
                    frame = np.zeros((1080, 1920, 3), np.uint8)
                    frame[46:72, icon:icon+31] = frame[46:72, 1844:1862] = light
                    frame[46:72, text:1830:8] = frame[46:72, text+1:1830:8] = light
                    self.assertEqual(reward.energy(frame, task), (150, 240))
                    strip = seen.pop()
                    self.assertEqual(strip.shape[1], 1841-text+6)
                    self.assertFalse(strip[:, :6].any())
        self.assertIsNone(reward.energy(np.zeros((1080, 1920, 3), np.uint8), task))
        self.assertFalse(seen)

    def test_fallback_rechecks_single_offer_and_uses_its_price_only(self):
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        self.assertEqual(self.claim(*[offer(65)]*5, energy(5), GOT, GOT), (60, ''))
        self.assertEqual(self.pressed, [('hotel_'+SINGLE, (1007, 760))])
        self.assertFalse(self.journal.has_pending())

    def test_fallback_does_not_guess_if_single_price_is_missing(self):
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        self.assertEqual(self.claim(last=offer(65, price='')), (None, reward.UNREAD[0]))
        self.native.click_client.assert_not_called()

    def test_retry_after_changed_frame_needs_a_fresh_double_quote(self):
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        missing = offer(65)
        del missing[reward.BUTTONS[DOUBLE][1]]
        # 首次提交前画面变化；再读只看得见单倍价格，不能沿用上一次的降档决定。
        self.assertEqual(self.claim(*[offer(65)]*4, {}, *[missing]*4, energy(5), GOT, GOT), (None, reward.UNREAD[0]))
        self.assertFalse(self.pressed)
        self.assertFalse(self.journal.has_pending())

    def test_fallback_rechecks_double_when_energy_recovers_to_120(self):
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        for before in (2, 3, 4):
            with self.subTest(frames_before_recovery=before):
                self.pressed.clear()
                pages = [offer(119)]*before + [offer(120)]*(11-before)
                self.assertEqual(self.claim(*pages, energy(0), GOT, GOT), (120, ''))
                self.assertEqual(self.pressed, [('hotel_'+DOUBLE, (1355, 760))])

    def test_unread_frames_between_the_checks_do_not_lose_the_chest(self):
        """精力、单倍报价漏读一张接着看，连着两张一致就够；每四张漏一张也领得到。"""
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        good, no_energy, no_price = offer(65), {**offer(65), 'energy': ''}, offer(65, price='')
        for name, pages in (
                ('单倍报价漏读一张', [good, good, good, no_price, good, good]),
                ('精力漏读一张', [good, no_energy, good, good, good, good]),
                ('按下前漏读一张', [good]*4 + [no_price] + [good]*4),
                ('每四张漏一张', [good, good, good, no_price, good, good])):
            with self.subTest(name):
                self.pressed.clear()
                self.assertEqual(self.claim(*pages, good, energy(5), GOT, GOT), (60, ''))
                self.assertEqual(self.pressed, [('hotel_'+SINGLE, (1007, 760))])
                self.assertFalse(self.journal.has_pending())

    def test_stop_or_lost_focus_while_looking_again_is_not_an_unread_chest(self):
        from src.daily_flow.window_retry import WindowTemporarilyBlocked
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        for stop in (RuntimeError('已按 F10 停止'), WindowTemporarilyBlocked('窗口失焦')):
            with self.subTest(str(stop)), patch.object(reward, 'read_offer', side_effect=[None, stop]), \
                 self.assertRaises(type(stop)) as raised:
                self.claim()
            self.assertIs(raised.exception, stop)
        self.assertEqual((self.pressed, self.journal.has_pending()), ([], False))

    def test_contradictory_energy_before_the_single_claim_starts_the_check_again(self):
        """降档前两次核对的精力对不上，还没有点击：从双倍重新核对，不按先读到的低余额降档，也不直接停。"""
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        for name, second, after, cost in (
                ('先漏读百位', [offer(165)]*2, [*[offer(165)]*3, energy(45)], 120),
                ('前后都不够双倍', [offer(95)]*2, [*[offer(95)]*5, energy(35)], 60),
                ('上限读得不一样', [{**offer(65), 'energy': '65/210'}]*2, [*[offer(65)]*5, energy(5)], 60)):
            with self.subTest(name):
                self.pressed.clear()
                self.assertEqual(self.claim(*[offer(65)]*2, *second, *after, GOT, GOT), (cost, ''))
                self.assertEqual(self.pressed, [('hotel_'+DOUBLE, (1355, 760)) if cost == 120 else
                                                ('hotel_'+SINGLE, (1007, 760))])
                self.assertFalse(self.journal.has_pending())
        self.pressed.clear()
        self.assertEqual(self.claim(*([offer(65)]*2 + [offer(95)]*2)*reward.TRIES, last=offer(65)),
                         (None, reward.UNREAD[1]))      # 一直对不上就放手，次数有上限
        self.assertFalse(self.pressed)

    def test_fallback_keeps_double_while_energy_can_pay_it(self):
        """精力够双倍时只按双倍，一帧读低不降档；余额不够单倍也不点。"""
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        for amount, before in ((120, []), (179, [offer(79)]), (179, [offer(79), {}, offer(79)])):
            with self.subTest(amount=amount, before=len(before)):
                self.pressed.clear()
                self.assertEqual(self.claim(*before, *[offer(amount)]*3, energy(amount-120), GOT, GOT), (120, ''))
                self.assertEqual(self.pressed, [('hotel_'+DOUBLE, (1355, 760))])
        self.pressed.clear()
        self.assertEqual(self.claim(last=offer(59)), (None, '精力 59 不够双倍领取的 120，未领取住宿激励'))
        self.assertFalse(self.pressed)

    def test_unclear_single_fallback_is_never_resent(self):
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        with self.assertRaisesRegex(RuntimeError, '结果不明，已保留记录，不重试'):
            self.claim(*[offer(65)]*5, last=offer(65))
        self.assertEqual(self.pressed, [('hotel_'+SINGLE, (1007, 760))])
        with self.assertRaises(PendingOperationError):
            self.claim(*[offer(65)]*5, energy(5), GOT, GOT)
        self.assertEqual(len(self.pressed), 1)

    def test_claim_switched_off_blocks_single_fallback_even_before_the_press(self):
        self.config.update({special.CFG_CLAIM_REWARD: False, special.CFG_REWARD_MULT: DOUBLE,
                            special.CFG_SINGLE_FALLBACK: True})
        with self.assertRaisesRegex(RuntimeError, '领奖设置已变化'):
            self.claim(last=offer(65))
        for key in (special.CFG_CLAIM_REWARD, special.CFG_SINGLE_FALLBACK):     # 光标落稳前关掉
            self.config.update({special.CFG_CLAIM_REWARD: True, special.CFG_SINGLE_FALLBACK: True})

            def click(label, point, guard):
                self.config[key] = False
                self.click(label, point, guard)
            self.native.click_client.side_effect = click
            with self.subTest(key), self.assertRaisesRegex(RuntimeError, '结果不明'):
                self.claim(last=offer(65))
            next_round(self.journal)
        self.assertFalse(self.pressed)

    def test_fallback_respects_shared_reserve(self):
        self.config.update({special.CFG_REWARD_MULT: DOUBLE, special.CFG_SINGLE_FALLBACK: True})
        budget = reward.reward_budget.ResourceBudget(120, 10)
        with patch.object(reward.reward_budget, 'shared_resource', return_value=budget):
            self.assertIsNone(self.claim(last=offer(65))[0])
        self.native.click_client.assert_not_called()
        self.assertEqual(budget.remaining, 120)

    def test_not_enough_energy_is_reported_without_a_click(self):
        self.config[special.CFG_REWARD_MULT] = DOUBLE
        self.assertEqual(self.claim(last=offer(119)), (None, '精力 119 不够双倍领取的 120，未领取住宿激励'))
        self.native.click_client.assert_not_called()

    OURS = {special.MODAL_TITLE: '住宿激励', reward.BODY: '消耗精力获得住宿激励', reward.GIVE_UP: '放弃'}
    ROOM = {'room': True}

    def give_up(self, pages, hover=None, epochs=None):
        """pages(点过几次, 第几张) 给出这张画面上的字。hover：光标落稳后换成的画面。返回（算不算关掉，点了哪里，看了几张）。"""
        clicks, looks = [], []

        def read():
            looks.append(1)
            return hover if native.point and hover is not None else pages(len(clicks), len(looks))

        def click(label, point, check):
            native.point = None
            check()
            native.point = point
            try:
                check()
            finally:
                native.point = None
            clicks.append((label, point))
        native = NS(click_client=click, point=None)
        with patch.object(reward, 'popup', side_effect=lambda f, t: f.get(special.MODAL_TITLE) == '住宿激励'), \
             patch.object(reward, '_text', side_effect=lambda f, t, box: f.get(box, '')), \
             patch.object(reward, 'recoveries', side_effect=lambda: epochs(len(looks)) if epochs else 0):
            closed = reward.decline(NS(sleep=lambda s: None), native, read, lambda: None, lambda f: f.get('room', False))
        return closed, clicks, len(looks)

    def test_giving_up_repeats_a_lost_click_and_never_touches_another_button(self):
        for lost, closed in ((0, True), (2, True), (3, False)):
            with self.subTest(lost=lost):
                result = self.give_up(lambda clicks, look: self.OURS if clicks <= lost else self.ROOM)
                self.assertEqual(result[:2], (closed, [('hotel_放弃', (620, 760))]*min(lost+1, 3)))

    def test_one_unread_title_does_not_count_as_closed(self):
        """弹窗还开着，标题隔一张漏读一次，哪怕背后的房号读得到：不能当作已经关掉。"""
        blurred = {**self.OURS, **self.ROOM, special.MODAL_TITLE: ''}
        for page in (blurred, {**self.ROOM, reward.BODY: '消耗精力获得住宿激励'}):
            self.assertEqual(self.give_up(lambda clicks, look: page if look % 2 else self.OURS)[0], False)
        self.assertEqual(self.give_up(lambda clicks, look: blurred), (False, [], reward.CLOSE_LOOKS))

    def test_another_page_with_a_give_up_button_is_never_clicked(self):
        """弹窗换成了别的、也写着「放弃」的页面：一开始就是，或光标移过去时才换的，都不点。"""
        for other in ({reward.GIVE_UP: '放弃'}, {special.MODAL_TITLE: '放弃挑战', reward.GIVE_UP: '放弃'},
                      {**self.OURS, reward.BODY: '放弃后本局奖励不再保留'}):
            with self.subTest(other):
                self.assertEqual(self.give_up(lambda clicks, look: other)[:2], (False, []))
                self.assertEqual(self.give_up(lambda clicks, look: self.OURS if look == 1 else other, hover=other)[:2],
                                 (False, []))

    def test_unknown_pages_are_not_a_closed_popup(self):
        """什么都认不出的画面看多少张都不算关掉；读到旅馆的房号才算，断线前后的两张也不算连着。"""
        self.assertEqual(self.give_up(lambda clicks, look: {} if clicks else self.OURS)[0], False)
        self.assertEqual(self.give_up(lambda clicks, look: self.OURS if not clicks else {} if look < 20 else self.ROOM)[0], True)
        room = [3, 5, 6]
        for epochs, looks in ((None, 6), (lambda look: int(look >= 6), 7)):
            closed, _, seen = self.give_up(
                lambda clicks, look: self.ROOM if look in room or look > 6 else {} if clicks else self.OURS, epochs=epochs)
            self.assertEqual((closed, seen), (True, looks))


    def test_focus_lost_after_claim_cannot_resubmit(self):
        from src.daily_flow.window_retry import WindowTemporarilyBlocked

        def interrupted(*args):
            self.click(*args)
            raise WindowTemporarilyBlocked('领奖后失焦')

        self.native.click_client.side_effect = interrupted
        with self.assertRaisesRegex(RuntimeError, '结果不明，已保留记录，不重试'):
            self.claim(*[offer()] * 3)
        self.assertTrue(self.journal.has_pending())
        with self.assertRaises(RuntimeError):
            self.claim(*[offer()] * 3)
        self.assertEqual(len(self.pressed), 1)

    def test_unclear_result_keeps_the_record_and_is_never_resent(self):
        ready = [offer()]*3
        for after, last, frames, cause in (
                ([], offer(), 80, '未读到精力扣减'),
                ([energy(59), {}, energy(59)], energy(59), 4, '精力变为 59，与费用不符'),
                # 明明白白读到了不对的余额：「已获得」同时出现、在它前面或后面出现，都不能算领到
                ([], energy(59) | GOT, 2, '精力变为 59，与费用不符'),
                ([GOT], energy(59) | GOT, 3, '精力变为 59，与费用不符'),
                ([energy(59), energy(59)], GOT, 4, '精力变为 59，与费用不符'),
                ([GOT, *[energy(59)]*3], GOT, 4, '精力变为 59，与费用不符'),
                ([energy(119), GOT, {}, GOT], {}, 80, '未读到连续两帧「已获得」')):
            with self.subTest(cause, after=after, last=last):
                self.pressed.clear()
                with self.assertRaisesRegex(RuntimeError, '结果不明，已保留记录，不重试') as error:
                    self.claim(*ready, *after, last=last)
                self.assertEqual(str(error.exception.__cause__), cause)
                self.assertEqual(self.frames, frames)
                self.assertIn('住宿激励领奖未核验', snapshot(self.journal)['uncertain'])
                with self.assertRaises(PendingOperationError):
                    self.claim(*ready, energy(119), last=GOT)
                self.assertEqual(len(self.pressed), 1)
            next_round(self.journal)

    def test_setting_changed_before_the_click_sends_nothing(self):
        def click(label, point, guard):
            self.config[special.CFG_REWARD_MULT] = DOUBLE
            guard()
            self.fail('设置已变化，不应继续点击')
        self.native.click_client.side_effect = click
        with self.assertRaisesRegex(RuntimeError, '结果不明'):
            self.claim(*[offer()]*2, energy(119), last=GOT)


def after_popup(result, *, next_short=''):
    """领奖替身：读到弹窗关掉为止，再给出结果。"""
    def claim_once(task, native, journal, read, guard, *, receipt=None, lease=None):
        while read()[0] == 'popup':
            pass
        if isinstance(result, Exception):
            raise result
        if next_short:
            receipt.next_short = next_short
        return result
    return Mock(side_effect=claim_once)


class ResumeChestTests(TestCase):
    def setUp(self):
        self.case = flows.HotelFlowTests()
        self.case.direction = lambda f: ('靠近战斗门', 'w') if f[0] == 'seen' and f[1] == (5, 12) else None
        self.case.near = {'住宿激励': ('chest',)}
        self.case.event_mark = lambda f: '住宿激励' if f[0] == 'mark' else None
        self.claim = after_popup((120, ''))
        rate = hotel_walk.turn_rate.TurnRate()
        rate.learn(1, hotel_walk.turn_rate.START)
        self.enterContext(patch.object(hotel_walk.turn_rate, 'TURN', rate))
        self.enterContext(patch.object(reward, 'claim_once', self.claim))
        self.enterContext(patch.object(reward, 'popup', lambda f, t: f[0] == 'popup'))
        self.enterContext(patch.object(special, 'reward_interact_action', lambda f, t:
                                     ('领取宝箱奖励', 'f') if f[0] == 'chest' else None))
        self.enterContext(patch.object(special, 'reward_hud_visible', lambda f, t: f[0] in ('seen', 'chest', 'mark')))
        self.enterContext(patch.object(special, 'checkout_prompt', lambda f, t:
                                     f[1] == (12, 12) and f[0] in ('seen', 'chest', 'mark')))
        self.enterContext(patch.object(special, 'checkout_action', lambda f, t:
                                     ('退房离店', 'f') if f[0] == 'seen' else None))
        self.enterContext(patch.object(special, 'summary_exit', lambda f, *a: f[0] == 'end' and special.SUMMARY_EXIT))

    def play(self, room, pages, receipt):
        scenes = [flows.scene(page, room, 'IV') if page in ('seen', 'mark', 'chest', 'blind')
                  else flows.scene(page) for page in pages]
        return self.case.simulate(scenes, receipt=receipt, config={
            special.CFG_CLAIM_REWARD: True, hotel.hotel_difficulty.MODE: '难度 IV'})

    def test_restart_after_claim_uses_the_exit_even_when_the_optional_line_remains(self):
        for room in ((5, 12), (12, 12)):
            with self.subTest(room=room):
                first, resumed = HotelRound(), HotelRound()
                self.claim.reset_mock()
                self.play(room, ['chest', 'popup', 'paid'], first)
                self.assertEqual(first.claimed, {room: 120})
                after = ['paid'] if room == (5, 12) else ['end', 'unknown', 'register']
                _, actions = self.play(room, ['seen']*18 + after, resumed)
                self.assertEqual(actions, [('to', '住宿激励')] + (
                    ['w'] if room == (5, 12) else ['f', 'hotel_退出退房结算']))
                self.assertEqual((resumed.claimed, resumed.skipped), ({}, {room}))
                note = '未找到宝箱，继续走门' if room == (5, 12) else '未找到宝箱，继续退房'
                self.case.info.assert_any_call('旅馆奖励', note)
                self.assertIn(note, self.case.logs)
                self.assertNotIn('没有住宿激励宝箱', str(self.case.info.call_args_list))
                self.assertNotIn('已领取', str(self.case.info.call_args_list))
                self.claim.assert_called_once()
                if room == (12, 12):
                    self.assertTrue(resumed.complete)

    def test_search_then_renew_enters_next_room_without_claiming(self):
        room, receipt = (5, 12), HotelRound()
        scene = flows.scene
        frames = [scene('seen', room, 'IV')]*90 + [scene('lost', room, 'IV')]*5
        frames += [scene('pause')]*5 + [scene('renew')]*5 + [scene('start', (6, 12), 'IV')]*6 + [scene('paid')]*3
        _, actions = self.case.renew(frames, receipt=receipt, config={
            special.CFG_CLAIM_REWARD: True, hotel.hotel_difficulty.MODE: '难度 IV'})
        self.assertEqual(actions, [('to', '住宿激励'), 'w', 'esc', 'hotel_保留进度', 'hotel_续订客房', 'f'])
        self.assertEqual(self.case.rooms(), ['5/12', '6/12'])
        self.case.info.assert_any_call('旅馆奖励', '未找到宝箱，继续走门')
        self.assertEqual((receipt.claimed, receipt.skipped), ({}, {room}))
        self.claim.assert_not_called()

    def test_only_the_same_round_remembers_the_claim(self):
        room, receipt = (5, 12), HotelRound()
        self.play(room, ['chest', 'popup', 'paid'], receipt)
        _, actions = self.play(room, ['seen']*2 + ['paid'], receipt)
        self.assertEqual(actions, ['w'])
        self.claim.assert_called_once()
        other = HotelRound()
        _, actions = self.play(room, ['seen']*5 + ['mark', 'chest', 'popup', 'paid'], other)
        self.assertEqual(actions, [('to', '住宿激励'), 'f'])
        self.assertEqual((self.claim.call_count, other.claimed), (2, {room: 120}))

    def test_last_affordable_chest_on_floor_five_skips_the_final_chest(self):
        scene, receipt = flows.scene, HotelRound(until_empty=True)
        self.case.direction = flows.HotelFlowTests.direction
        self.claim.side_effect = after_popup((120, ''), next_short='共享额度剩余 0，不足 120').side_effect
        pages = [scene('chest', (5, 12), 'IV'), scene('popup')]
        for room in range(5, 12):
            pages.extend([scene('door', (room, 12), 'IV'), scene('unknown')])
        pages.extend([scene('start', (12, 12), 'IV'), scene('battle'), scene('seen', (12, 12), 'IV'),
                      scene('end'), scene('unknown'), scene('register')])
        self.case.simulate(pages, receipt=receipt, config={
            special.CFG_CLAIM_REWARD: True, special.CFG_REWARD_MULT: DOUBLE,
            hotel.hotel_difficulty.MODE: '难度 IV', hotel.hotel_free.CFG_FREE: False})
        self.claim.assert_called_once()
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.claimed, {(5, 12): 120})
        self.assertEqual(receipt.skipped, {(12, 12)})

    def test_mark_seen_once_then_lost_is_not_an_empty_room(self):
        for before in (0, 4):
            with self.subTest(before=before):
                receipt = HotelRound()
                message, actions = self.play((12, 12), ['seen']*before + ['mark'] + ['seen']*40, receipt)
                self.assertIn('没有走到住宿激励宝箱旁', message)
                self.assertEqual(actions, [('to', '住宿激励')])
                self.assertFalse(receipt.skipped)
                self.claim.assert_not_called()
                if before:
                    self.assertGreaterEqual(self.case.taken[-1], 60.)

    def test_lost_checkout_prompt_does_not_confirm_an_empty_room(self):
        receipt = HotelRound()
        message, actions = self.play((12, 12), ['seen']*2 + ['blind']*40, receipt)
        self.assertIn('已读到末房，未核实成功结算或领奖', message)
        self.assertFalse(receipt.skipped)
        self.assertEqual(actions, [('to', '住宿激励')])
        self.claim.assert_not_called()


class RoundTests(TestCase):
    """第四层精英房（5/12）从进门到退出。画面、战斗和领奖结果都是替身。"""
    QUIT = [('pause', None), ('confirm', None), ('ended', None), ('unknown', None), ('register', None)]

    def setUp(self):
        self.decline = Mock(return_value=True)

    def play(self, after, *, claim=True, claimed=(60, ''), battle='看到战斗胜利横幅，已松键，交回旅馆复核', walk_in=True):
        scene, room, case = flows.scene, (5, 12), flows.HotelFlowTests()

        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door' and frame[1] == (4, 12):
                if track is not None:
                    track.kind, track.x, track.y = '精英门', 950, 230
                return '靠近精英门', 'w'

        def chest(frame, task):
            return ('领取宝箱奖励', 'f') if frame[0] == 'chest' else None
        case.near = {'住宿激励': ('chest',)}
        self.receipt = HotelRound()
        self.claims = claimed if isinstance(claimed, Mock) else after_popup(claimed)
        config = {special.CFG_FOUR_FLOOR: True, special.CFG_CLAIM_REWARD: claim}
        scenes = [scene('door', (4, 12), 'I')]*walk_in + [scene('start', room, 'I')] + [
            scene(kind, room if where else None, 'I' if where else None) for kind, where in after]
        real, case.direction = hotel.run_hotel, direction
        with patch.object(hotel, 'run_hotel', lambda *a: real(*a, self.receipt)), \
             patch.object(special, 'reward_interact_action', side_effect=chest), \
             patch.object(special, 'reward_hud_visible', side_effect=lambda f, *a: f[0] in ('chest', 'seen')), \
             patch.object(special, 'pause_quit_action', side_effect=lambda f, *a: f[0] == 'pause' and ('退出战斗', (210, 987))), \
             patch.object(special, 'quit_confirm_action', new=self.confirm), \
             patch.object(special, 'abort_summary_exit', side_effect=lambda f, *a: f[0] == 'ended' and special.ABORT_EXIT), \
             patch.object(hotel.hotel_reward, 'popup', side_effect=lambda f, *a: f[0] == 'popup'), \
             patch.object(hotel.hotel_reward, 'claim_once', self.claims), \
             patch.object(hotel.hotel_reward, 'decline', self.decline):
            result = case.simulate(scenes, config=config, battle_result=battle)
            self.info = case.info
            return result

    def confirm(self, frame, task):
        if frame[0] == 'confirm':
            return '确认', (1130, 760)

    def test_quit_confirmation_disappears_during_hover(self):
        shown = iter((True,))
        self.confirm = lambda f, t: ('确认', (1130, 760)) if f[0] == 'confirm' and next(shown, False) else None
        message, actions = self.play([('battle', None), ('chest', 1), ('popup', None), ('seen', 1),
                                      *self.QUIT])
        self.assertIn('四层速刷完成', message)
        self.assertNotIn('hotel_确认退出战斗', actions)

    def test_four_floor_speedrun_exception_allows_quit_settlement_dialog(self):
        """保留四层速刷例外：点击「退出战斗」后出现真实「客房寻珍」弹窗时正常确认退出，不触发硬停。"""
        from src.daily_flow.window_retry import INTERRUPTIONS
        self.addCleanup(INTERRUPTIONS.clear)
        INTERRUPTIONS.clear()
        confirmed = [False]
        orig_confirm = self.confirm

        def confirm(frame, task):
            hit = orig_confirm(frame, task)
            if hit:
                confirmed[0] = True
            return hit

        self.confirm = confirm
        with patch.object(special, 'is_settlement', side_effect=lambda f, t: f[0] == 'confirm' and not confirmed[0]):
            message, actions = self.play([('battle', None), ('chest', 1), ('popup', None), ('seen', 1),
                                          *self.QUIT])
        self.assertIn('四层速刷完成', message)
        self.assertIn('hotel_确认退出战斗', actions)
        self.assertIsNone(INTERRUPTIONS.hard_stop)

    def test_quit_confirmation_wobbles_during_hover(self):
        """光标停上去后文字框会差几个像素，仍在同一个按钮上就照点，挪远了不点。"""
        for shift, clicked in (((1, 0), True), ((-8, 8), True), ((9, 0), False), ((0, 40), False)):
            with self.subTest(shift=shift):
                spots = cycle(((1130, 760), (1130+shift[0], 760+shift[1])))
                self.confirm = lambda f, t: ('确认退出战斗', next(spots)) if f[0] == 'confirm' else None
                message, actions = self.play([('battle', None), ('chest', 1), ('popup', None), ('seen', 1),
                                              *self.QUIT])
                self.assertIn('四层速刷完成', message)
                self.assertEqual('hotel_确认退出战斗' in actions, clicked)

    def test_elite_claim_and_confirmed_exit_is_one_round(self):
        message, actions = self.play([('battle', None), ('chest', 1), ('popup', None), ('seen', 1), *self.QUIT])
        self.assertIn('四层速刷完成', message)
        self.assertEqual(actions, ['w', 'f', 'combat', 'f', 'esc', 'hotel_退出战斗', 'hotel_确认退出战斗', 'hotel_四层速刷退出'])
        self.assertEqual((self.receipt.won, self.receipt.claimed, self.receipt.skipped), ({(5, 12)}, {(5, 12): 60}, set()))
        self.assertTrue(self.receipt.complete)
        self.claims.assert_called_once()
        self.info.assert_any_call('旅馆奖励', '5/12 住宿激励已领取，费用为 60 精力')

    def after_claim(self, pages):
        with (patch.object(special, 'blank_overlay_action', new=lambda f, *a:
                           special.BLANK_CONTINUE if f[0] == 'gift' else None),
              patch.object(special, 'pause_texts', new=lambda f, *a: (f[0] == 'partial',)),
              patch.object(special, 'pause_cover', new=lambda f, *a:
                           {'tutorial': '教学提示', 'unlock': '解锁提示', 'got': '奖励展示'}.get(f[0], ''))):
            message, actions = self.play([('battle', None), ('chest', 1), ('popup', None)] + pages)
        self.claims.assert_called_once()
        self.assertEqual(self.receipt.claimed, {(5, 12): 60})
        self.assertEqual(actions[:4], ['w', 'f', 'combat', 'f'])
        return message, actions[4:]

    def test_wait_for_room_or_pause_after_claim(self):
        room, gift, dim = ('seen', 1), ('gift', None), ('dim', None)
        close = 'hotel_点击空白处关闭'
        for name, pages, sent in (
                ('奖励窗先出现', [gift, room], [close, 'esc']),
                ('先读到已获得，稍后才有关闭提示', [('got', 1), gift, room], [close, 'esc']),
                ('按键后才弹出奖励', [room, gift, room], ['esc', close, 'esc']),
                ('弹窗接连出现', [room, gift, room, gift, room], ['esc', close, 'esc', close, 'esc']),
                ('Esc 只关掉奖励', [room, ('got', 1), room], ['esc', 'esc']),
                ('教学和解锁盖住房号', [('tutorial', 1), ('unlock', 1), room], ['esc']),
                ('按键后弹出教学', [room, ('tutorial', 1), room], ['esc', 'esc']),
                ('过场和漏读', [dim]*6 + [room] + [dim]*5, ['esc']),
                ('暂停菜单已打开', [('partial', 1), dim, room], []),
                ('菜单淡入时透出房号', [room, ('partial', None), dim, room]*3, ['esc']),
                ('完整菜单已打开', [('pause', None)], [])):
            with self.subTest(name):
                message, actions = self.after_claim(pages + self.QUIT)
                self.assertIn('四层速刷完成', message)
                self.assertEqual(actions, sent + ['hotel_退出战斗', 'hotel_确认退出战斗', 'hotel_四层速刷退出'])
                self.assertTrue(self.receipt.complete)

    def test_pause_timeout_keeps_claim_and_describes_last_page(self):
        for kind, room, last in (('partial', 1, '暂停菜单文字不全'), ('unknown', None, '画面读不清'),
                                 ('tutorial', 1, '教学提示'), ('unlock', 1, '解锁提示'),
                                 ('got', 1, '奖励展示'), ('seen', 1, '房间 5/12'), ('popup', 1, '其他弹窗')):
            with self.subTest(kind):
                message, actions = self.after_claim([('seen', 1)] + [(kind, room)]*24)
                # 房号一直清楚、暂停页始终没露面，说明按键没被收下，隔 3.5 秒再按。
                self.assertEqual(actions, ['esc']*(5 if kind == 'seen' else 1))
                self.assertFalse(self.receipt.complete)
                cause = failure.known_cause(message)
                self.assertEqual(cause.kind, failure.Kind.UNRECOGNIZED)
                self.assertIn('最后画面：'+last, cause.reason)

    def test_walks_to_the_chest_before_claiming(self):
        message, actions = self.play([('battle', None), ('seen', 1), ('chest', 1), ('popup', None), ('seen', 1), *self.QUIT])
        self.assertIn('四层速刷完成', message)
        self.assertEqual(actions[2:6], ['combat', ('to', '住宿激励'), 'f', 'esc'])
        self.assertTrue(self.receipt.complete)

    def test_started_inside_the_elite_room_it_still_leaves_after_the_claim(self):
        message, actions = self.play([('battle', None), ('chest', 1), ('popup', None), ('seen', 1), *self.QUIT],
                                     walk_in=False)
        self.assertIn('四层速刷完成', message)
        self.assertEqual(actions[:4], ['f', 'combat', 'f', 'esc'])
        self.assertTrue(self.receipt.complete)

    def test_claim_switched_off_is_recorded_as_skipped(self):
        message, actions = self.play([('battle', None), ('chest', 1), ('seen', 1), *self.QUIT], claim=False)
        self.assertIn('四层速刷完成', message)
        self.assertEqual((self.receipt.claimed, self.receipt.skipped), ({}, {(5, 12)}))
        self.assertTrue(self.receipt.complete)
        self.claims.assert_not_called()

    def test_just_won_room_without_a_chest_keeps_its_message(self):
        _, actions = self.play([('battle', None)] + [('door', 1)]*4 + self.QUIT)
        self.assertIn('combat', actions)
        self.info.assert_any_call('旅馆奖励', '这间没有住宿激励宝箱，继续流程')
        self.assertEqual((self.receipt.claimed, self.receipt.skipped), ({}, {(5, 12)}))
        self.claims.assert_not_called()

    def test_full_run_counts_after_leaving_the_checkout_page(self):
        for gift in ((), (flows.scene('gift'),)):     # 首次通关先弹一页「已获得」，关掉才是结算页
            with self.subTest(gift=len(gift)):
                self.leave_checkout(gift)

    def test_free_rewards_only_after_proven_checkout(self):
        def collect(task, native, journal, read, guard):
            self.assertEqual(read()[0], 'register')
            return '没认出旅馆大厅，未领免费奖励'
        with patch.object(hotel.hotel_free, 'collect', collect):
            self.leave_checkout((), collect_free=True)
            self.leave_checkout((), until_empty=True)

            self.leave_checkout((), claimed=(None, reward.UNREAD[0]), collect_free=True)     # 没认清的宝箱不连累免费奖励

    def leave_checkout(self, gift, claimed=(60, ''), collect_free=False, until_empty=False):
        scene, room, case = flows.scene, (12, 12), flows.HotelFlowTests()
        receipt, real = HotelRound(collect_free=collect_free, until_empty=until_empty), hotel.run_hotel
        claim = after_popup(claimed, next_short='共享额度剩余 0，不足 60' if until_empty else '')
        with patch.object(hotel, 'run_hotel', lambda *a: real(*a, receipt)), \
             patch.object(special, 'reward_interact_action', side_effect=lambda f, *a, **k: (
                 ('领取宝箱奖励', 'f') if f[0] == 'chest' else None)), \
             patch.object(special, 'checkout_prompt', side_effect=lambda f, *a: f[0] in ('chest', 'check')), \
             patch.object(special, 'reward_hud_visible', side_effect=lambda f, *a: f[0] == 'chest'), \
             patch.object(special, 'checkout_action', side_effect=lambda f, *a, **k: f[0] == 'check' and ('退房离店', 'f')), \
             patch.object(special, 'summary_exit', side_effect=lambda f, *a: f[0] == 'end' and special.SUMMARY_EXIT), \
             patch.object(special, 'blank_overlay_action', side_effect=lambda f, *a: f[0] == 'gift' and special.BLANK_CONTINUE), \
             patch.object(hotel.hotel_reward, 'popup', side_effect=lambda f, *a: f[0] == 'popup'), \
             patch.object(hotel.hotel_reward, 'claim_once', claim), \
             patch.object(hotel.hotel_reward, 'decline', self.decline):
            message, actions = case.simulate(
                [scene('start', room, 'I'), scene('battle'), scene('chest', room, 'I'), scene('popup')]
                + [scene('check', room, 'I'), *gift, scene('end'), scene('unknown'), scene('register')],
                config={special.CFG_CLAIM_REWARD: True})
        paid, reason = claimed
        end = '住宿激励已领取 1 次。' if paid else reason+'。'
        self.assertEqual(message, '旅馆已完成，没认出旅馆大厅，未领免费奖励。'+end if collect_free or until_empty else
                         '已点击退房结算页退出，住宿激励已领取 1 次，未重新挑战。')
        self.assertEqual(actions, ['f', 'combat', 'f', 'f'] + ['hotel_点击空白处关闭']*len(gift) + ['hotel_退出退房结算'])
        self.assertEqual((receipt.won, receipt.claimed, receipt.complete), ({room}, {room: paid} if paid else {}, True))

    def test_battle_timeout_is_not_a_win(self):
        message, actions = self.play([('battle', None)]*4 + [('unknown', 1)]*60, battle=hotel_fight.HUD_TIMEOUT)
        self.assertIn('停止', message)
        self.assertNotIn('hotel_退出战斗', actions)
        self.assertEqual((self.receipt.won, self.receipt.complete), (set(), False))

    def test_chest_out_of_reach_only_saves_the_run_to_come_back(self):
        message, actions = self.play([('battle', None)] + [('seen', 1)]*40)
        self.assertIn('无法保留进度重进', message)
        self.assertEqual(actions[:5], ['w', 'f', 'combat', ('to', '住宿激励'), 'esc'])
        self.assertEqual((self.receipt.won, self.receipt.complete), ({(5, 12)}, False))

    def test_too_little_energy_goes_on_but_is_no_complete_round(self):
        pages, short = [('battle', None), ('chest', 1), ('popup', None), ('seen', 1), *self.QUIT], '精力 19 不够单倍领取的 60，未领取住宿激励'
        message, actions = self.play(pages, claimed=(None, short))
        self.assertEqual(message, f'四层速刷完成：{short}，已退出结算页。')
        self.assertEqual(actions[-3:], ['hotel_退出战斗', 'hotel_确认退出战斗', 'hotel_四层速刷退出'])
        self.assertEqual((self.receipt.left, self.receipt.claimed, self.receipt.complete), (True, {}, False))
        self.decline.return_value = False       # 弹窗关不掉，就停在弹窗前
        message, actions = self.play(pages, claimed=(None, short))
        self.assertIn(short, message)
        self.assertEqual((actions[-1], self.receipt.left), ('f', False))

    def test_unread_offer_gives_up_only_the_chest(self):
        """真的核对和关弹窗都走一遍：一直读不清就点「放弃」，不点领取，接着退出，这一局照常算打完。"""
        pages = [('battle', None), ('chest', 1), *[('popup', None)]*4, ('seen', 1), *self.QUIT]
        self.decline = Mock(side_effect=reward.decline)
        with patch.object(reward, 'read_offer', return_value=None), \
             patch.object(reward, '_text', side_effect=lambda f, t, box: ClaimOnceTests.OURS.get(box, '') if f[0] == 'popup' else ''):
            message, actions = self.play(pages, claimed=Mock(side_effect=reward.claim_once))
        self.assertEqual(message, f'四层速刷完成：{reward.UNREAD[0]}，已退出结算页。')
        self.assertEqual(actions, ['w', 'f', 'combat', 'f', 'hotel_放弃', 'esc', 'hotel_退出战斗', 'hotel_确认退出战斗',
                                   'hotel_四层速刷退出'])
        self.assertEqual((self.receipt.claimed, self.receipt.unread, self.receipt.complete), ({}, {(5, 12)}, True))
        self.decline = Mock(return_value=True)
        for reason in reward.UNREAD:
            message, _ = self.play(pages, claimed=(None, reason))
            self.assertIn(reason, failure.known_cause(message).reason)
            self.assertIs(failure.known_cause(message).kind, failure.Kind.FINISHED)
        self.decline = Mock(return_value=False)     # 弹窗关不掉，就停在弹窗前
        message, actions = self.play(pages, claimed=(None, reward.UNREAD[0]))
        self.assertEqual((message, actions[-1], self.receipt.complete), (reward.UNREAD[0], 'f', False))

    def test_refused_or_unclear_claim_stops_the_round(self):
        pages = [('battle', None), ('chest', 1), ('popup', None), ('seen', 1), *self.QUIT]
        message, actions = self.play(pages, claimed=(0, '上笔消费未确认，未领取住宿激励'))
        self.assertIn('上笔消费未确认', message)
        self.assertEqual((actions[-1], self.receipt.complete), ('f', False))
        self.decline.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, '结果不明'):
            self.play(pages, claimed=RuntimeError('住宿激励领奖结果不明，已保留记录，不重试'))
        self.assertEqual((self.receipt.claimed, self.receipt.complete), ({}, False))

    def test_popup_we_did_not_open_is_left_alone(self):
        message, _ = self.play([('battle', None), ('door', 1), ('popup', None)])
        self.assertEqual(message, special.MODALS['住宿激励'])
        self.claims.assert_not_called()

    def test_exit_must_reach_a_page_outside_the_run(self):
        message, _ = self.play([('battle', None), ('chest', 1), ('popup', None), ('seen', 1), ('pause', None),
                                ('confirm', None), ('ended', None)] + [('unknown', None)]*90)
        self.assertIn('未确认回到旅馆或大世界，本局不计入完成', message)
        self.info.assert_any_call('旅馆速刷', '已确认退出战斗，等待结算或返回大厅')
        self.info.assert_any_call('旅馆复核', '等待返回旅馆或大世界')
        self.assertFalse(self.receipt.complete)

    def test_speedrun_retries_swallowed_quit_click_on_pause_menu(self):
        pages = [('battle', None), ('chest', 1), ('popup', None), ('seen', 1)] + [('pause', None)]*20 + [
            ('confirm', None), ('ended', None), ('unknown', None), ('register', None)]
        message, actions = self.play(pages)
        self.assertIn('四层速刷完成', message)
        self.assertGreaterEqual(actions.count('hotel_退出战斗'), 2)
        self.assertEqual(actions[-2:], ['hotel_确认退出战斗', 'hotel_四层速刷退出'])
        self.assertTrue(self.receipt.complete)

    def test_speedrun_stops_retrying_quit_after_pause_menu_closes(self):
        pages = [('battle', None), ('chest', 1), ('popup', None), ('seen', 1), ('pause', None)] + [
            ('unknown', None)]*3 + [('pause', None)]*20 + [
            ('confirm', None), ('ended', None), ('unknown', None), ('register', None)]
        message, actions = self.play(pages)
        self.assertIn('四层速刷完成', message)
        self.assertEqual(actions.count('hotel_退出战斗'), 1)
        self.assertEqual(actions[-2:], ['hotel_确认退出战斗', 'hotel_四层速刷退出'])
        self.assertTrue(self.receipt.complete)

    def test_speedrun_caps_quit_retries_at_three(self):
        pages = [('battle', None), ('chest', 1), ('popup', None), ('seen', 1)] + [('pause', None)]*550
        message, actions = self.play(pages)
        self.assertIn('四层速刷退出超时', message)
        self.assertEqual(actions.count('hotel_退出战斗'), 4)
        self.assertFalse(self.receipt.complete)

    def test_multi_round_short_after_first_round_collects_free_rewards_on_checkout(self):
        # 设 2 轮但共享额度/精力只够 1 轮时，第 1 轮退房即判定无法续跑并立即领掉末轮免费奖，不再开第 2 轮。
        from src.tasks import HotelTask as hotel_task_mod

        for mode, free_enabled, expected_collect in (
            ('shared_short', True, 1),
            ('next_short', True, 1),
            ('shared_short', False, 0),
        ):
            with self.subTest(mode=mode, free_enabled=free_enabled):
                scene, room, case = flows.scene, (12, 12), flows.HotelFlowTests()
                collected = []
                rounds_started = []

                def collect(task, native, journal, read, guard):
                    collected.append(read()[0])
                    return '每周报酬已领取'

                pages = [
                    scene('start', room, 'I'), scene('battle'), scene('chest', room, 'I'),
                    scene('popup'), scene('check', room, 'I'), scene('end'),
                    scene('unknown'), scene('register'),
                ]
                short_reason = '共享额度剩余 0，不足 60' if mode == 'shared_short' else '预计还剩 20 精力，不够下一箱的 60'
                claim = after_popup((60, ''), next_short=short_reason if mode == 'next_short' else '')

                task = object.__new__(hotel_task_mod.HotelTask)
                task.config = {
                    hotel_task_mod.CFG_RUN_COUNT: 2,
                    hotel_task_mod.CFG_FREE: free_enabled,
                    special.CFG_CLAIM_REWARD: True,
                    special.CFG_REWARD_MULT: special.REWARD_MULT_SINGLE,
                    special.CFG_SINGLE_FALLBACK: True,
                    '总超时（秒）': 1800,
                }
                task._hotel_deadline = None
                task.info_set = Mock()
                task.sleep = Mock()
                task.shared_short = Mock(side_effect=lambda: short_reason if (mode == 'shared_short' and rounds_started and rounds_started[-1].claimed) else '')

                native = Mock()
                lease = Mock()
                journal = Mock()

                def sim_run(t, n, lease_arg, j, receipt):
                    rounds_started.append(receipt)
                    real = hotel.run_hotel
                    with patch.object(hotel, 'run_hotel', lambda *a: real(*a, receipt)), \
                         patch.object(special, 'reward_interact_action', side_effect=lambda f, *a, **k: (
                             ('领取宝箱奖励', 'f') if f[0] == 'chest' else None)), \
                         patch.object(special, 'checkout_prompt', side_effect=lambda f, *a: f[0] in ('chest', 'check')), \
                         patch.object(special, 'reward_hud_visible', side_effect=lambda f, *a: f[0] == 'chest'), \
                         patch.object(special, 'checkout_action', side_effect=lambda f, *a, **k: f[0] == 'check' and ('退房离店', 'f')), \
                         patch.object(special, 'summary_exit', side_effect=lambda f, *a: f[0] == 'end' and special.SUMMARY_EXIT), \
                         patch.object(hotel.hotel_reward, 'popup', side_effect=lambda f, *a: f[0] == 'popup'), \
                         patch.object(hotel.hotel_reward, 'claim_once', claim), \
                         patch.object(hotel.hotel_reward, 'decline', self.decline), \
                         patch.object(hotel.hotel_free, 'collect', collect):
                        msg, _ = case.simulate(pages, config=t.config)
                    return msg

                with patch.object(hotel_task_mod, 'run_hotel', side_effect=sim_run):
                    result = task.run_flow(native, lease, journal)

                self.assertEqual(len(rounds_started), 1)
                self.assertEqual(len(collected), expected_collect)
                self.assertIn('已完成 1/2 轮旅馆', result)
                self.assertIn(short_reason, result)
                self.assertIn('不再开下一轮', result)
                if free_enabled:
                    self.assertIn('每周报酬已领取', result)
                else:
                    self.assertNotIn('每周报酬已领取', result)
