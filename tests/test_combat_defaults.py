"""#142 普攻、格挡、闪避默认开启并在一键日常历练、自动战斗、自动历练和旅馆的执行链上生效。

合成测试：直接把各任务的默认设置交给同一个 Decision / run_combat，不连接游戏。
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

from src import combat_preferences as prefs

try:
    from src.daily_flow.modules import combat, hotel_fight
    from tests import test_hotel_combat_regression as hotel_tests
except ModuleNotFoundError as error:
    if error.name != 'numpy':
        raise
    combat = None

HAS_OK = combat is not None and importlib.util.find_spec('ok') is not None
ROOT = Path(__file__).resolve().parents[1]


def defaults(name):
    from tests.test_task_settings import make
    task = make(name)
    task.config = dict(task.default_config)
    task.shared_preferences = prefs.DEFAULTS.copy()
    return prefs.effective(task)


def state(**flags):
    base = dict(page='combat', label='限时战斗', timed=True, layout=0, lock_hint=True, parry=False, dodge=False,
                ultimate_ready=False, skill_ready=False, ultimate_dim=True, skill_dim=True)
    return dict(base, **flags)


class PreferencesTests(unittest.TestCase):
    def test_fresh_defaults_enable_defense_and_finish_without_changing_hotel_or_opt_ins(self):
        self.assertEqual(prefs.migrate({}, {}), prefs.DEFAULTS)
        for key in (prefs.ATTACK, prefs.PARRY, prefs.DODGE, prefs.FINISH, prefs.SKILL, prefs.ULTIMATE, prefs.SINGLE):
            self.assertIs(prefs.DEFAULTS[key], True, key)
        for key in (prefs.LOCK_ONCE, prefs.RESTORE):
            self.assertIs(prefs.DEFAULTS[key], False, key)
        hotel = prefs.for_task('HotelTask', prefs.DEFAULTS)
        self.assertNotIn(prefs.FINISH, hotel)
        self.assertIs(hotel[prefs.PARRY], True)
        self.assertIs(hotel[prefs.HOTEL_DODGE], True)
        self.assertIs(prefs.for_task('CombatTask', prefs.DEFAULTS)[prefs.FINISH], True)

    def test_saved_global_wins_and_single_task_off_does_not_disable_defense(self):
        old = {'CombatTask': {prefs.ATTACK: False, prefs.PARRY: False, prefs.OLD_DODGE: False, prefs.FINISH: False},
               'DailyUnifiedTask': {prefs.ATTACK: True, prefs.SKILL: False, prefs.ULTIMATE: False, prefs.FINISH: False},
               'HotelTask': {prefs.HOTEL_DODGE: False, prefs.LOCK_ONCE: True},
               'AxisTask': {prefs.PARRY: False}}
        migrated = prefs.migrate({prefs.SKILL: False}, old)
        self.assertEqual(migrated, {**prefs.DEFAULTS, prefs.ATTACK: False, prefs.SKILL: False})
        self.assertTrue(prefs.for_task('HotelTask', migrated)[prefs.HOTEL_DODGE])
        self.assertEqual(prefs.migrate(migrated, {'CombatTask': {prefs.PARRY: False}}), migrated)
        # 所有适用任务都明确关闭格挡或闪避时沿用关闭；少一个任务则保持开启。
        all_parry_off = {name: {prefs.PARRY: False} for name in prefs.TASKS}
        self.assertFalse(prefs.migrate({}, all_parry_off)[prefs.PARRY])
        all_parry_off['HotelTask'] = {prefs.PARRY: True}
        self.assertTrue(prefs.migrate({}, all_parry_off)[prefs.PARRY])
        all_dodge_off = {name: {prefs.HOTEL_DODGE if name == 'HotelTask' else prefs.OLD_DODGE: False}
                         for name in prefs.TASKS}
        self.assertFalse(prefs.migrate({}, all_dodge_off)[prefs.DODGE])
        self.assertFalse(prefs.for_task('HotelTask', prefs.migrate({}, all_dodge_off))[prefs.HOTEL_DODGE])
        del all_dodge_off['BountyTask']
        self.assertTrue(prefs.migrate({}, all_dodge_off)[prefs.DODGE])

    def test_finish_uses_new_default_and_only_unanimous_opt_ins_become_global(self):
        old = {'BountyTask': {prefs.FINISH: False, prefs.RESTORE: True},
               'DailyUnifiedTask': {prefs.FINISH: False, prefs.RESTORE: False},
               'CombatAssist': {prefs.SINGLE: False, prefs.LOCK_ONCE: True}}
        self.assertEqual(prefs.migrate({}, old), prefs.DEFAULTS)
        self.assertFalse(prefs.migrate({prefs.FINISH: False}, old)[prefs.FINISH])
        all_finish_off = {name: {prefs.FINISH: False} for name in prefs.TASKS if name != 'HotelTask'}
        self.assertTrue(prefs.migrate({}, all_finish_off)[prefs.FINISH])
        all_lock_on = {name: {prefs.LOCK_ONCE: True} for name in prefs.TASKS}
        self.assertTrue(prefs.migrate({}, all_lock_on)[prefs.LOCK_ONCE])
        all_restore_on = {name: {prefs.RESTORE: True} for name in prefs.TASKS
                          if name not in ('CombatAssist', 'GatherTask', 'HerdTask')}
        self.assertTrue(prefs.migrate({}, all_restore_on)[prefs.RESTORE])
        self.assertEqual(prefs.migrate({}, {}), prefs.DEFAULTS)


@unittest.skipIf(combat is None, '需要 NumPy')
class BundledTemplatesTests(unittest.TestCase):
    def test_default_prompts_need_no_local_warning_template(self):
        manifest = (ROOT / 'assets/templates.sha256').read_text(encoding='utf-8')
        for part in (*combat.PARRY_PARTS, *combat.DODGE_PARTS):
            self.assertIn('sp_auto_' + part + '_', manifest)
        features = SimpleNamespace(feature_exists=lambda key: key.removeprefix('sp_auto_') in (
            *combat.PARRY_PARTS, *combat.DODGE_PARTS))
        config = {combat.OPTIONAL['parry']: True, combat.OPTIONAL['dodge']: True}
        self.assertEqual(combat.prompt_regions(features, config), {})


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class DefaultDecisionTests(unittest.TestCase):
    """同一 Decision 在四条链的默认设置下：普攻、格挡、闪避都会派发，同一提示只派发一次。"""

    def play(self, config, frames):
        decision = combat.Decision()
        return [decision.next_action(frame, config, now) for now, frame in frames]

    def configs(self):
        hotel = defaults('HotelTask')
        hotel[combat.OPTIONAL['dodge']] = hotel[hotel_fight.DODGE]  # RoomPlayer.options 的同一换算
        return {'一键日常历练': defaults('DailyUnifiedTask'), '自动战斗': defaults('CombatTask'),
                '自动历练': defaults('TrainingTask'), '旅馆': hotel}

    def test_attack_parry_and_dodge_are_dispatched_once_per_prompt(self):
        for chain, config in self.configs().items():
            for flag in ('parry', 'dodge'):
                with self.subTest(chain=chain, prompt=flag):
                    actions = self.play(config, [
                        (0, state()), (.05, state()), (.10, state(**{flag: True})), (.15, state(**{flag: True})),
                        (.20, state(**{flag: True})), (.25, state(**{flag: True})), (.30, state()), (.35, state()),
                        (.50, state()), (.60, state())])
                    self.assertEqual(actions.count(flag), 1)
                    self.assertEqual(actions[3], flag)
                    self.assertIn('attack', actions[:2] + actions[-2:])
                    # 技能未就绪，不盲按。
                    self.assertFalse({'lock', 'ultimate_ready', 'skill_ready'} & set(actions))

    def test_skills_dispatch_after_two_confirmed_frames(self):
        for chain, config in self.configs().items():
            for flag in ('ultimate_ready', 'skill_ready'):
                with self.subTest(chain=chain, flag=flag):
                    ready = state(**{flag: True, flag.replace('ready', 'dim'): False})
                    self.assertEqual(self.play(config, [(0, ready), (.05, ready)]), [None, flag])

    def test_finish_dispatches_by_default_except_in_hotel(self):
        for chain, config in self.configs().items():
            with self.subTest(chain=chain):
                ready = state(finish=True)
                expected = [None, 'attack'] if chain == '旅馆' else [None, 'finish']
                self.assertEqual(self.play(config, [(0, ready), (.05, ready)]), expected)

    def test_shared_choices_override_task_and_preset_values_but_not_axes(self):
        from tests.test_task_settings import make
        from src.tasks.AssistTask import AxisTask, CombatAssist
        shared = prefs.DEFAULTS.copy()
        for name in (*prefs.TASKS, 'AxisTask'):
            with self.subTest(name=name):
                if name in ('AxisTask', 'CombatAssist'):
                    cls = AxisTask if name == 'AxisTask' else CombatAssist
                    task = cls(executor=SimpleNamespace(scene=None), app=None)
                else:
                    task = make(name)
                task.config = {prefs.PARRY: False, prefs.ULTIMATE: False, prefs.SKILL: True}
                task.shared_preferences = shared
                if name == 'AxisTask':
                    self.assertEqual(combat.Player().options(task), task.config)
                    continue
                shared[prefs.SKILL] = False
                options = combat.Player().options(task)
                self.assertTrue(options[prefs.ULTIMATE])
                self.assertTrue(options[prefs.PARRY])
                self.assertFalse(options[prefs.SKILL])
                shared[prefs.SKILL] = True
                self.assertTrue(combat.Player().options(task)[prefs.SKILL])
                self.assertFalse(task.config[prefs.PARRY])

    def test_parry_and_dodge_never_fire_together(self):
        for chain, config in self.configs().items():
            with self.subTest(chain=chain):
                both = self.play(config, [(0, state()), (.05, state(parry=True, dodge=True)),
                                          (.10, state(parry=True, dodge=True))])
                self.assertEqual(both[1:], [None, None])
                alternate = self.play(config, [(0, state()), (.05, state(parry=True)), (.10, state(dodge=True)),
                                               (.15, state(parry=True)), (.20, state(dodge=True))])
                self.assertFalse({'parry', 'dodge'} & set(alternate))

    def test_switches_turned_off_are_respected(self):
        for chain, config in self.configs().items():
            off = dict(config, **{combat.ATTACK: False, combat.OPTIONAL['parry']: False,
                                  combat.OPTIONAL['dodge']: False})
            with self.subTest(chain=chain):
                actions = self.play(off, [(0, state()), (.05, state(parry=True)), (.10, state(parry=True)),
                                          (.15, state(dodge=True)), (.20, state(dodge=True)), (.25, state())])
                self.assertEqual(set(actions), {None})


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class HotelDefaultsTests(unittest.TestCase):
    """旅馆实际执行链：只用 HotelTask 的默认设置，沿用旅馆专用闪避识别。"""
    # 复用旅馆回归用例的替身；在方法里取，缺 NumPy 时模块仍可导入并跳过。
    def setUp(self):
        hotel_tests.HotelCombatTests.setUp(self)

    def play(self, sequence):
        return hotel_tests.HotelCombatTests.play(self, sequence)

    def prepare_defense(self):
        hotel_tests.HotelCombatTests.prepare_defense(self)

    def use_defaults(self):
        self.prepare_defense()
        self.task.config = dict(defaults('HotelTask'), **{'总超时（秒）': 90})

    def test_default_hotel_config_attacks_parries_and_dodges_once_each(self):
        self.use_defaults()
        self.task.shared_preferences = prefs.DEFAULTS.copy()
        self.assertIs(hotel_fight.RoomPlayer(task=self.task).options(self.task)[combat.FINISH], False)
        self.play([(0,'combat'), (.04,'combat'), (.08,'dodge'), (.14,'dodge'), (.20,'dodge'),
                   (.26,'parry'), (.31,'parry'), (.37,'parry'), (.41,'combat'), (.47,'combat'),
                   (.51,'combat'), (.7,'win')])
        downs = [key for _, op, key in self.events if op == 'down']
        self.assertEqual(downs, ['left', 'shift', 'right', 'left'])
        self.assertEqual([op for _, op, _ in self.events].count('up'), 4)
        self.task.info_set.assert_any_call('闪避提示', '随包模板，文字识别补充')

    def test_focus_loss_releases_attack(self):
        self.use_defaults()
        with self.assertRaisesRegex(RuntimeError, '失焦'):
            self.play([(0,'combat'), (.04,'combat'), (.08,'focus')])
        self.assertEqual(self.events[-1][1:], ('up', 'left'))


if __name__ == '__main__':
    unittest.main()
