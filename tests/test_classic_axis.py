"""经典打轴复用同尺寸匹配，但不能续用旧画面的派发期限。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src import template_scale
from src.daily_flow import axis
from src.daily_flow.axis_play import Play
from src.daily_flow.axis_sender import Replay
from src.daily_flow.modules import combat
from tests import test_combat_entries as entries


class ClassicAxisTests(unittest.TestCase):
    def player(self, *, watch=False):
        try:
            from src.tasks.AxisTask import AxisPlayer
        except ImportError as error:
            self.skipTest(str(error))
        player = AxisPlayer(untimed=True)
        if not watch:
            player.defence_watch = None
        return player

    def test_rounding_only_skips_identical_sizes_in_classic_axis(self):
        player = self.player()
        import cv2
        from tests import test_template_scales as scales
        if scales.FeatureSet is None:
            self.skipTest('需要 OK 运行库')
        template_scale.install()
        self.addCleanup(template_scale.uninstall)
        self.addCleanup(scales.res._LAST_SOURCE.__setitem__, 0, scales.res.source_size())
        scales.as_source((3840, 2160))
        assets = scales.ASSETS
        fs = scales.FeatureSet(False, str(assets/'features.json'), 0, 0, template_folder=str(assets/'templates'))
        frame = entries.picture_buffers()[0].copy()
        frame.fill(0)
        fs.check_size(frame)
        name = 'sp_auto_combat_e_key'
        self.assertTrue(fs.feature_exists(name))
        icon = fs.feature_dict[name].mat
        frame[887:887+len(icon), 1758:1758+icon.shape[1]] = icon
        hit = combat.frame_hit(frame, fs)
        calls = []

        def read(*args):
            with patch.object(cv2, 'matchTemplate', wraps=cv2.matchTemplate) as match:
                self.assertIsNotNone(hit('combat_e_key', 1740, 870, 1855, 928, threshold=.71))
                calls.append(match.call_count)
            return dict(page='unknown')

        with patch.object(combat.Player, 'step', read):
            player.step(frame, SimpleNamespace(), hit)
            player.simple_seen = True
            player.step(frame, SimpleNamespace(), hit)
        # 20×21 的 E 键缩放 ±1%、±2% 仍是原图。±3% 改了尺寸，仍要找第二处。
        self.assertEqual(calls, [3, 7])

    def test_prompt_only_confirmation_keeps_original_deadline(self):
        seen = []
        sender = SimpleNamespace(start=lambda guard: None, check=lambda: None, pause=lambda: None,
                                 close=lambda: None, live=lambda: False, defended=lambda: None,
                                 attacks=0, presses=0)
        config = {'总超时（秒）': 90, **dict.fromkeys(combat.OPTIONAL.values(), True)}
        _, result, _ = entries.play('打轴', entries.frames('2P 1J 1U 1W'), config=config,
                                    player=self.player(), sender=sender, untimed=True,
                                    watch=lambda state, now: seen.append(state.get('input_until')))
        self.assertNotIsInstance(result, Exception, result)
        self.assertEqual(seen, [.35, .35, None, None, None])

    def test_gap_before_end_animation_menu_or_window_change_does_not_extend_input(self):
        self.player()
        from src.tasks import AxisTask as module
        from threading import RLock
        for scene, event in [('W', None), ('J', None), ('U', None), ('A', 'window')]:
            with self.subTest(scene=scene, event=event):
                sim = entries.Sim()
                sender = Replay(Play(axis.parse('队伍: 灰姑娘, 汀思黎\n1 普攻 2秒')))
                sender.clock, sender.timer_factory = sim, sim.timer
                task = SimpleNamespace(_sender=sender, _play=sender.play, _lock=RLock(), _simple=False,
                                       _look_mode=lambda _: None, _slot=lambda *_: 1, _red_at=-1.,
                                       _recovered=module.reconnect.recoveries(),
                                       _hands=SimpleNamespace(take_click=lambda: False),
                                       _follow=SimpleNamespace(icons=lambda *_: None))

                def choose(frame, state, now):
                    return module.AxisAssist.act(task, frame, state, now)

                # 第二张图之后卡顿 610 毫秒。即使还没拿到下一张，旧计划也得停。
                with (patch.object(module, 'monotonic', sender.now),
                      patch.object(module.team_wheel, 'charged', return_value=False),
                      patch.object(entries, 'Sim', return_value=sim)):
                    _, result, _ = entries.play(
                        '打轴', [(0., 'A'), (.04, 'A'), (.65, scene), (.7, 'W')],
                        config={'总超时（秒）': 90}, player=self.player(), sender=sender, untimed=True,
                        choose_attack=choose, at=.65, event=event)
                if event:
                    self.assertIn('窗口', str(result))
                else:
                    self.assertNotIsInstance(result, Exception, result)
                self.assertTrue(any(e.down for e in sender.events))
                self.assertFalse(sender.keys)
                self.assertLessEqual(max(e.at for e in sender.events), .04+.35)

    def test_waiting_for_manual_input_cannot_send_late_defence(self):
        sim, sent = entries.Sim(), []

        def delayed(native, flag, guard, **kwargs):
            sim.advance(.37)
            guard()
            sent.append(flag)

        config = {'总超时（秒）': 90, **dict.fromkeys(combat.OPTIONAL.values(), True)}
        sender = Replay(Play(axis.parse('队伍: 灰姑娘, 汀思黎\n1 普攻 2秒')))
        with (patch.object(entries, 'Sim', return_value=sim),
              patch.object(combat, 'send_action', side_effect=delayed) as attempt):
            _, result, _ = entries.play('打轴', entries.frames('2P W'), config=config,
                                        player=self.player(), sender=sender, untimed=True)
        self.assertNotIsInstance(result, Exception, result)
        attempt.assert_called_once()
        self.assertFalse(sent)

    def test_simple_prompts_keep_separate_parries_inside_flash_cooldown(self):
        player = self.player(watch=True)
        player.simple_seen = True
        sender = Replay(Play(axis.parse('队伍: 灰姑娘\n1 普攻 2秒')))
        config = {'总超时（秒）': 90, **dict.fromkeys(combat.OPTIONAL.values(), True)}
        sim, result, _ = entries.play('打轴', entries.frames('2P 2D 2P W'), config=config,
                                      player=player, sender=sender, untimed=True)
        self.assertNotIsInstance(result, Exception, result)
        self.assertEqual([key for _, key in entries.answers(sim)], ['right', 'shift', 'right'])
