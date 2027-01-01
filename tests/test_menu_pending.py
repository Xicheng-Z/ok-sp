"""#143：声望和成就停在翻页或选级时留下的记录，下次运行回到主菜单后归档。

真的一键日常任务、总调度、领奖流程、页面识别、网关和记录文件，只替换模板匹配、文字和键鼠。合成测试，不连接游戏。"""
import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.daily_flow import click_policy
from src.daily_flow.modules import menu_rewards
from src.daily_flow.modules.menu_rewards import (ACHIEVEMENT, REPUTATION, SECOND, TURNS)
from src.daily_flow.modules.reward_types import CLOSE, ESC, HOME, MENU, OVERLAY
from src.daily_flow.window_retry import INTERRUPTIONS, hard_stop
from tests import test_roam_pending as base
from tests.test_pending_records import Fixture

NOW, Refused, lost_focus = base.NOW, base.Refused, base.lost_focus
REP, ACH = 'reputation', 'achievement'
SWITCH = {REP: '声望奖励', ACH: '成就奖励'}
ALL = [(mode, key) for mode, turns in TURNS.items() for key in sorted(key for _, key in turns)]


class Game(base.Game):
    """主菜单两页、履迹和成就总览。"""

    def __init__(self):
        super().__init__()
        self.level = self.selected = 38
        self.unseen, self.ready, self.bulk = {37}, set(), False    # 没打勾的等级、可领的等级、成就按钮亮着
        self.back, self.twice = MENU, 0                            # 弹层关掉后回到哪页；第几次按键被游戏算成两下

    def hit(self, frame, features, spec, *_, **__):
        name = spec.name[len('sp_auto_'):]
        x, y, right, bottom = (round(v*n) for v, n in zip(spec.region, (1920, 1080)*2))
        center = (x+right)//2, (y+bottom)//2
        if self.blank:
            return None
        if name == 'menu_arrow':
            mirrored = frame.strides[1] < 0
            shown = self.page == (MENU if mirrored else SECOND) and self.entry == 'shown'
            return center if shown else None
        if name == 'rep_tick':
            level = self.selected - 1 - (698, 758, 818, 878).index(center[1])
            return center if self.page == REPUTATION and level not in self.unseen else None
        shown = {HOME: {'hud_h', 'hud_tab', 'hud_esc'}, OVERLAY: {'obtained', 'close_text'},
                 MENU: {'menu_anchor', 'pass_entry'} | ({'rep_entry'} if self.entry == 'shown' else set()),
                 SECOND: {'menu_anchor', 'achievement_entry'}, REPUTATION: {'rep_title', 'rep_current'},
                 ACHIEVEMENT: {'achievement_title', 'achievement_total'}}.get(self.page, set())
        return center if name in shown else None

    def look(self):
        return self.page in (REPUTATION, ACHIEVEMENT) and (self.page, self.selected in self.ready, self.bulk)

    def paint(self, frame):
        if self.page not in (REPUTATION, ACHIEVEMENT):
            return
        frame[51:81, 108:162] = 240
        frame[440, 0, :2], frame[440, 760, :2], frame[0, 760, :2] = (0, 1), (1, 1), (1, 0)  # 标出分区
        if self.page == REPUTATION:
            frame[960:1020, 1380:1700] = 230 if self.selected in self.ready else 40
        elif self.bulk:
            frame[960:1020, 1380:1700] = 230

    def words(self, frame, **_):
        height, width = frame.shape[:2]

        def one(text, x=None, y=None):
            return SimpleNamespace(name=str(text), x=width/2 if x is None else x, y=height/2 if y is None else y,
                                   width=0, height=0)
        if (height, width) == (640, 1160):
            x, y = 760*int(frame[0, 0, 0]), 440*int(frame[0, 0, 1])
            found = [('达成总数', 170, 955)] + ([('全部领取', 1540, 990)] if self.bulk else [])
            return [one(text, a-x, b-y) for text, a, b in found if x <= a < x+1160 and y <= b < y+640]
        if (height, width) == (89, 160):
            return [one(self.level + self.total - 60)]     # 主菜单的等级，total 跳动时跟着跳
        if (height, width) == (72, 103):
            return [one(self.level)]
        if (height, width) == (103, 130):
            return [one(self.selected)]
        if (height, width) == (56, 71):
            return [one(max((n for n in self.unseen if n < self.selected), default=1))]
        if (height, width) == (60, 320):
            return [one('全部领取' if self.page == ACHIEVEMENT else '领取' if self.selected in self.ready else '已领取')]
        return []

    def act(self, key):
        times = 2 if self.twice == len(self.sent) else 1
        for _ in range(times):
            if key == ESC:
                self.page = {HOME: MENU, MENU: HOME, SECOND: HOME, REPUTATION: MENU, ACHIEVEMENT: SECOND}.get(self.page, self.page)
            elif key == CLOSE:
                self.page = self.back
            elif key == 'rep_claim':
                self.ready.discard(self.selected)
                self.back, self.page = REPUTATION, OVERLAY
            elif key == 'achievement_claim':
                self.bulk, self.back, self.page = False, ACHIEVEMENT, OVERLAY
            elif key == 'rep_level':
                self.selected = max(n for n in self.unseen if n < self.selected)
                self.unseen.discard(self.selected)
            else:
                self.page = {'rep_entry': REPUTATION, 'menu_arrow': SECOND, 'achievement_entry': ACHIEVEMENT,
                             'menu_back': MENU, 'pass_entry': 'pass'}[key]
                if key == 'rep_entry':
                    self.selected = self.level


def play(game, folder, *modes, now=NOW, **config):
    return base.play(game, folder, lambda: now, **{'城中漫游/足迹': False, **{SWITCH[m]: True for m in modes}, **config})


class Cases:
    """用简单驱动和真的 LiveInput 各跑一遍。"""

    def setUp(self):
        super().setUp()
        self.addCleanup(INTERRUPTIONS.clear)

    def play(self, game, *modes, **config):
        return play(game, self.dir, *modes, **config)

    def path(self, mode):
        return self.dir / f'daily-pending-{mode}.json'

    def test_without_a_record_the_same_keys_are_sent_as_before(self):
        for start, keys in ((HOME, [ESC, 'rep_entry', 'rep_claim', CLOSE, 'rep_level', ESC, 'menu_arrow', 'achievement_entry',
                                    'achievement_claim', CLOSE, ESC, 'menu_back']),
                            (MENU, ['rep_entry', 'rep_claim', CLOSE, 'rep_level', ESC, 'menu_arrow', 'achievement_entry',
                                    'achievement_claim', CLOSE, ESC, 'menu_back'])):
            with self.subTest(start=start):
                game = Game()
                game.page, game.ready, game.bulk = start, {38}, True
                report = self.play(game, REP, ACH)
                self.assertEqual((game.sent, report.verified_count, report.pending), (keys, 2, False))


@unittest.skipIf(base.np is None, '需要 NumPy')
class MenuPendingTests(Cases, Fixture):
    """加上只看记录和归档的用例，与用哪种驱动无关，只跑一遍。"""

    def test_unconfirmed_reputation_does_not_block_achievement_claim(self):
        game = Game()
        game.page, game.ready, game.bulk = MENU, {38}, True
        game.native = base.Native(game)
        game.native.clickable = game.native.check
        game.late[2] = None  # 点击后按钮一直亮着，没有弹窗或到账证据。
        with patch('src.daily_flow.modules.go_home.full_page',
                   lambda *_: '履迹' if game.page == REPUTATION else None):
            report = self.play(game, REP, ACH)
        self.assertEqual(game.sent, ['rep_entry', 'rep_claim', ESC, 'menu_arrow', 'achievement_entry',
                                     'achievement_claim', CLOSE, ESC, 'menu_back'])
        self.assertEqual(report.unconfirmed_modules, [REP])
        self.assertEqual(report.modules[1].verified_actions, 1)
        self.assertEqual(set(game.journal.scoped_records()), {REP})
        self.assertFalse(report.round_stopped)

    def test_focus_loss_after_verified_claim_does_not_reopen_the_module(self):
        for mode, back in ((ACH, HOME), (REP, MENU), (REP, OVERLAY)):
            with self.subTest(mode=mode, back=back):
                game = Game()
                game.page, game.recovers = MENU, True
                game.bulk, game.ready = mode == ACH, {38}
                game.unseen.clear()
                after = []

                def interrupt(number):
                    if game.sent and game.sent[-1] == CLOSE:
                        after.append(number)
                        if len(after) == 3:  # 两帧已核验，准备返回时切窗
                            game.page = back
                            raise lost_focus()

                game.on_shot = interrupt
                if mode == ACH:
                    report = self.play(game, ACH)
                    expected = ['menu_arrow', 'achievement_entry', 'achievement_claim', CLOSE]
                else:
                    report = self.play(game, REP, ACH)
                    expected = ['rep_entry', 'rep_claim', CLOSE]
                    if back == MENU:
                        expected += ['menu_arrow', 'achievement_entry', ESC, 'menu_back']
                self.assertEqual(game.sent, expected)
                self.assertTrue(game.journal.skipped(mode))
                self.assertEqual(report.verified_count, 1)
                self.assertEqual(report.round_stopped, back == OVERLAY)
                self.assertFalse(report.pending)

    def test_missing_text_recovers_once_at_the_pre_press_intercept(self):
        for mode, missing in ((ACH, '达成总数'), (ACH, '全部领取'), (REP, '领取')):
            with self.subTest(mode=mode, missing=missing):
                game = Game()
                game.page, game.ready, game.bulk = MENU, {38}, True
                game.unseen.clear()
                game.native = base.Native(game)
                shots, intercepted = [], []
                words, send = game.words, game.native.send_reward_point

                def count(number):
                    if game.page in (ACHIEVEMENT, REPUTATION):
                        shots.append(number)

                def read(frame, **kwargs):
                    boxes = words(frame, **kwargs)
                    return [b for b in boxes if b.name != missing] if len(shots) == 3 else boxes

                def intercept(key, point, guard):
                    if key.endswith('_claim'):
                        guard()
                        record = game.journal.for_module(mode).current
                        intercepted.append((key, point, len(shots), record.target))
                        raise hard_stop('测试拦截，未按下')
                    send(key, point, guard)

                game.on_shot, game.words, game.native.send_reward_point = count, read, intercept
                report = self.play(game, mode)
                key = 'achievement_claim' if mode == ACH else 'rep_claim'
                self.assertEqual(intercepted, [(key, (1540, 990), 6, key)])
                self.assertNotIn(key, game.sent)
                self.assertEqual(report.verified_count, 0)
                self.assertTrue(report.round_stopped)
                self.assertTrue(game.journal.for_module(mode).has_pending())

    def test_page_turn_targets_are_not_on_the_claim_button_of_the_same_page(self):
        areas = click_policy._REWARD_AREAS
        x0, y0, x1, y1 = areas['rep_claim']
        for key in {key for _, key in ALL}:
            a0, b0, a1, b1 = areas[key]
            self.assertTrue(a1 <= x0 or x1 <= a0 or b1 <= y0 or y1 <= b0, key)
        self.assertNotIn((ACHIEVEMENT, 'achievement_claim'), TURNS[ACH])
        self.assertFalse([turn for turns in TURNS.values() for turn in turns if turn[0] == ACHIEVEMENT])


@unittest.skipIf(base.np is None or not importlib.util.find_spec('ok'), '需要 NumPy 和 OK 输入库')
class RealDriverTests(base.RealDriver, Cases, Fixture):
    pass


if __name__ == '__main__':
    unittest.main()
