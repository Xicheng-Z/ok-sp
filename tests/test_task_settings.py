"""#142 六个手动任务的设置：首屏常用项、默认收起的高级设置、默认值与旧配置迁移。

离屏界面测试用 OK 原生的 ConfigForm（需 PySide6 与 ok-script），不连接游戏、不发输入。
"""
import importlib
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src import combat_preferences as prefs
from src.task_registry import MAP_TASKS

try:
    from src import task_settings
except ImportError:  # 负对照：旧版没有共用设置组件，用例应在断言处失败
    task_settings = None

ADVANCED = '高级设置'
AUTO = '自动历练'
MAP_LOCK = '允许自动修改小地图锁定'

try:
    from src.daily_flow.modules import bounty, combat, hotel_fight, street_hunt, training_options, training_run as tr
    from src.daily_flow.modules.training_goal import GOAL, ONLY
except ModuleNotFoundError as error:
    if error.name != 'numpy':
        raise
    tr = None

HAS_OK = tr is not None and importlib.util.find_spec('ok') is not None
HAS_QT = HAS_OK and importlib.util.find_spec('PySide6') is not None
OLD_DODGE = 'Shift 闪避（需本地预警模板）'


def settings():
    assert task_settings is not None, '缺少共用设置组件 src.task_settings'
    return task_settings


def migrate(raw, config):
    function = getattr(tr, 'migrate_daily', None)
    assert function is not None, '缺少一键日常旧场数迁移'
    return function(raw, config)


def make(name):
    """真实 OK BaseTask 上构造任务；执行器只给日志需要的属性。"""
    from src.tasks.ActivityTask import CoffeeTask, VineTask
    from src.tasks.BountyTask import BountyTask
    from src.tasks.CombatTask import CombatTask
    from src.tasks.DailyUnifiedTask import DailyUnifiedTask
    from src.tasks.HotelTask import HotelTask
    from src.tasks.GatherTask import GatherTask
    from src.tasks.HerdTask import HerdTask
    from src.tasks.StreetHuntTask import StreetHuntTask
    from src.tasks.TrainingTask import TrainingTask
    from src.tasks.WeeklyReviewTask import WeeklyReviewTask
    cls = {'WeeklyReviewTask': WeeklyReviewTask, 'DailyUnifiedTask': DailyUnifiedTask, 'CombatTask': CombatTask, 'TrainingTask': TrainingTask,
           'CoffeeTask': CoffeeTask, 'VineTask': VineTask, 'HotelTask': HotelTask, 'BountyTask': BountyTask,
           'StreetHuntTask': StreetHuntTask, 'GatherTask': GatherTask, 'HerdTask': HerdTask}[name]
    return cls(executor=SimpleNamespace(scene=None), app=None)


ORDER = ('DailyUnifiedTask', 'CombatTask', 'TrainingTask', 'CoffeeTask', 'VineTask', 'HotelTask', 'BountyTask',
         'StreetHuntTask', 'GatherTask', 'HerdTask')


def first_screen():
    """卡片表格的「首屏常用设置」，展开前可见（子项按当前值另行显示）。"""
    hotel = __import__('src.daily_flow.modules.hotel_difficulty', fromlist=['MODE'])
    return {
        'DailyUnifiedTask': [AUTO],
        'CombatTask': [],
        'TrainingTask': [tr.TARGET, GOAL, tr.ALLOW, tr.RATE],
        'CoffeeTask': ['领取次数', '通关后进入下一关'],
        'VineTask': ['领取次数', '两倍速出牌'],
        'HotelTask': ['自动领取宝箱奖励', '刷取次数', hotel.LEVEL, hotel.MODE, '旅馆自动选人', '主 C', '旅馆选牌策略'],
        'GatherTask': ['操作方式'],
        'HerdTask': ['刷哪种材料', '打几处就停', '录一条去聚集区的路', '总超时（秒）'],
        'BountyTask': [bounty.LIMIT, bounty.WAIT, bounty.SKIP],
        'StreetHuntTask': [street_hunt.LIMIT, street_hunt.CLAIMS, street_hunt.WHERE],
    }


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class LayoutTests(unittest.TestCase):
    def test_all_tasks_put_common_settings_first_and_fold_the_rest(self):
        expected = first_screen()
        for name in ORDER:
            with self.subTest(task=name):
                task = make(name)
                keys = [k for k in task.default_config if not k.startswith('_') and not task.config_type.get(k,{}).get("hidden")]
                common = expected[name]
                self.assertEqual(keys[:len(common)+1], [*common, ADVANCED])
                self.assertIs(task.default_config[ADVANCED], False)
                folded = task.config_type[ADVANCED]['sub_configs'][True]
                self.assertEqual(tuple(folded), getattr(task, 'advanced_keys', ()))
                nested = {k for spec in task.config_type.values() if isinstance(spec, dict)
                          for ks in (spec.get('sub_configs') or {}).values() for k in ks}
                # 每个可见项要么在首屏，要么在高级设置，要么是某项的子项。
                for key in keys:
                    self.assertTrue(key in common or key == ADVANCED or key in folded or key in nested, key)
                self.assertFalse(set(common) & set(folded))

    def test_restore_classic_is_optional_for_tasks_switching_mode(self):
        from src.daily_flow.battle_mode import RESTORE
        for name in ('DailyUnifiedTask', 'TrainingTask', 'CombatTask', 'BountyTask', 'HotelTask', 'StreetHuntTask', 'WeeklyReviewTask'):
            task = make(name)
            self.assertNotIn(RESTORE, task.default_config)
            self.assertNotIn(RESTORE, task.advanced_keys)
            self.assertIs(prefs.for_task(name, prefs.DEFAULTS)[RESTORE], False)
            self.assertIs(prefs.for_task(name, {RESTORE: True})[RESTORE], True)
        self.assertLessEqual(len(settings().COMBAT_HELP[RESTORE]), 36)

    def test_table_items_land_in_advanced(self):
        vine_plan = __import__('src.daily_flow.modules.vine_plan', fromlist=['POLICY_OPTION'])
        must = {
            'DailyUnifiedTask': ['城市地产', '邮件', '声望奖励', '成就奖励', '城中漫游/足迹', '侦探行令',
                                 '保存执行报告', tr.RATE, '总超时（秒）'],
            'CombatTask': ['总超时（秒）'],
            'TrainingTask': [tr.RUNS, '启用历练队列', '历练队列', '总超时（秒）'],
            'CoffeeTask': ['当前关为末关', '总超时（秒）'],
            'VineTask': [vine_plan.POLICY_OPTION, '使用秘密线索升级牌型', 'E_s 自动出售知情者换卡',
                         '通关后切换下一位已解锁角色', '胜利领奖后继续下一关', '失败重挑战次数', '当前关为末关',
                         '总超时（秒）'],
            'HotelTask': ['旅馆目标阵容', '选人后自动登记', '旅馆智能选卡', '自动刷新三选一', '伤害类型偏向',
                          '优先牌名', '自动放支援技', '支援技顺序', '总超时（秒）'],
        }
        for name, keys in must.items():
            with self.subTest(task=name):
                task = make(name)
                for key in keys:
                    self.assertIn(key, getattr(task, 'advanced_keys', ()))
        # 一键日常的目标与授权只在开启自动历练后出现；两级联动保持原样。
        daily = make('DailyUnifiedTask')
        self.assertEqual(daily.config_type.get(AUTO, {}).get('sub_configs'), {True: [GOAL, tr.TARGET, tr.ALLOW]})
        for task in (daily, make('TrainingTask')):
            self.assertEqual(task.config_type[tr.TARGET]['sub_configs'],
                             {group: [group] for group in training_options.GROUPS})

    def test_texts_are_one_line_and_keep_required_notes(self):
        texts = {}
        for name in ORDER:
            task = make(name)
            texts[name] = task
            self.assertLessEqual(len(task.description), 50, task.description)
            self.assertIn('F10', task.description)
            self.assertNotIn('\n', task.description)
            self.assertTrue(getattr(task, 'instructions', None))
            shown = {k: v for k, v in task.config_description.items() if k in task.default_config}
            for key, text in shown.items():
                self.assertNotIn('\n', text, key)
                self.assertLessEqual(len(text), 36, (name, key, text))
            everything = ' '.join([*task.default_config, *shown.values(), *getattr(task, 'config_tooltip', {}).values(),
                                   task.description, getattr(task, 'instructions', None) or ''])
            self.assertNotIn('需本地预警模板', everything)
            self.assertNotIn('单场测试', task.name)
            self.assertNotIn('最高已解锁）', task.name)
        self.assertEqual([texts[n].name for n in ORDER],
                         ['一键日常', '自动战斗', '自动历练', '咖啡工坊', '红藤秘弈', '希尔伯特旅馆（实验）', '自动悬赏',
                          '自动刷狼人（实验）', '自动采集（实验）', '自动刷怪物材料（实验）'])
        coffee, vine = texts['CoffeeTask'], texts['VineTask']
        self.assertEqual(coffee.config_description['领取次数'], '0 不领奖，每次领取按关卡消耗 4～20 点行程。')
        self.assertEqual(vine.config_description['领取次数'], '按份数计，0 不领奖，每份消耗 5 点行程。')
        self.assertIn('下一局也会保留', vine.config_description['两倍速出牌'])
        self.assertIn('不可撤销', vine.config_description['E_s 自动出售知情者换卡'])
        self.assertIn('高分稳过', vine.config_tooltip['E_s 自动出售知情者换卡'])
        self.assertEqual(vine.config_description['自动更换商品'], '只花本局的秘密线索，每家店最多换两次。')
        self.assertIn('不消耗行程', vine.config_description['使用秘密线索升级牌型'])
        self.assertIn('不消耗精力', texts['DailyUnifiedTask'].config_description[tr.ALLOW])
        daily = texts['DailyUnifiedTask'].config_description
        self.assertIn('关闭或没有可打目标时用手选副本', daily[GOAL])
        self.assertIn('关闭看全部', daily[ONLY])
        self.assertIn('同步修改游戏内设置，结束后不改回', daily[ONLY])
        self.assertIn('不消耗精力', texts['TrainingTask'].config_description[tr.ALLOW])
        for name in ('DailyUnifiedTask', 'TrainingTask'):
            self.assertIn('消耗', getattr(texts[name], 'config_tooltip', {}).get(tr.ALLOW, ''))

    def test_card_defaults_for_new_configs(self):
        vine = __import__('src.daily_flow.modules.vine', fromlist=['RETRY_OPTION'])
        daily = make('DailyUnifiedTask').default_config
        for key in (AUTO, tr.ALLOW):
            self.assertIs(daily.get(key), False, key)
        for key in ('城市地产', '邮件', '声望奖励', '成就奖励', '城中漫游/足迹', '侦探行令', '保存执行报告'):
            self.assertIs(daily[key], True)
        self.assertEqual((daily[tr.RATE], daily[tr.RESERVE], daily[tr.BUDGET], daily['总超时（秒）']),
                         (tr.SINGLE, 0, 180, 600))
        self.assertNotIn(tr.RUNS, daily)
        for name in set(ORDER).intersection(prefs.TASKS):
            local = make(name).default_config
            self.assertTrue(local.keys().isdisjoint(prefs.DEFAULTS))
            self.assertTrue(local.keys().isdisjoint(prefs.ALIASES))
            config = prefs.for_task(name, prefs.DEFAULTS)
            dodge = hotel_fight.DODGE if name == 'HotelTask' else combat.OPTIONAL['dodge']
            for key in (combat.ATTACK, combat.OPTIONAL['parry'], dodge, '大招 Q', '技能 E'):
                self.assertIs(config[key], True, (name, key))
            self.assertIs(config.get(combat.FINISH, False), name != 'HotelTask', name)
            self.assertIs(config[combat.LOCK_ONCE], False)
            self.assertIs(config.get(prefs.RESTORE, False), False)
            self.assertIs(config.get(combat.SINGLE, False), name == 'CombatTask')
        training = make('TrainingTask').default_config
        self.assertEqual((training[tr.RUNS], training['启用历练队列']), (1, False))
        self.assertNotIn(tr.BUDGET, training)
        for name in ('CoffeeTask', 'VineTask'):
            config = make(name).default_config
            self.assertEqual(config['领取次数'], 0)
            self.assertIs(config['通关后进入下一关'], True)
        self.assertEqual(make('StreetHuntTask').default_config['领取次数'], 0)
        config = make('VineTask').default_config
        self.assertIs(config['两倍速出牌'], True)
        self.assertEqual(config['红藤出牌策略'], '上游新策略 E_s')
        for key in ('使用秘密线索升级牌型', 'E_s 自动出售知情者换卡', '通关后切换下一位已解锁角色', '胜利领奖后继续下一关'):
            self.assertIs(config[key], True)
        self.assertEqual((config[vine.RETRY_OPTION], config['当前关为末关'], config['末关额外次数']), (3, False, 0))
        hotel = make('HotelTask').default_config
        self.assertEqual((hotel['旅馆自动选人'], hotel['旅馆智能选卡']), (True, True))
        self.assertEqual((hotel['自动领取宝箱奖励'], hotel['领奖倍率'], hotel['精力不足双倍时改领单倍']),
                         (False, '单倍领取', True))

    def test_arrange_rejects_unclassified_or_duplicated_keys(self):
        def task():
            return SimpleNamespace(default_config={'a': 1, 'b': 2, 'c': 3, '_x': 0},
                                   config_type={'a': {'sub_configs': {1: ['c']}}}, config_description={})
        with self.assertRaisesRegex(ValueError, '未归类'):
            settings().arrange(task(), ['a'], [])
        with self.assertRaisesRegex(ValueError, '重复'):
            settings().arrange(task(), ['a', 'b'], ['b'])
        with self.assertRaisesRegex(ValueError, '子项'):
            settings().arrange(task(), ['a', 'c'], ['b'])
        one = task()
        settings().arrange(one, ['b'], ['a'])
        self.assertEqual(list(one.default_config), ['b', ADVANCED, 'a', 'c', '_x'])


class DailyMigrationTableTests(unittest.TestCase):
    """旧一键日常的场数折算进预算：同倍率下最多场数和精力都不超过旧版，旧预算 0 不解释为不限量。"""

    @unittest.skipIf(tr is None, '需要 NumPy')
    def test_documented_rows(self):
        base = {tr.TARGET: '日常筹备', '日常筹备': tr.EXERCISE, tr.ALLOW: True}
        rows = (  # 旧场数、旧预算、倍率 -> 新预算、授权
            (3, 180, tr.SINGLE, 90, True), (3, 180, tr.DOUBLE, 180, True), (1, 0, tr.SINGLE, 0, True),
            (1, 0, tr.DOUBLE, 0, True), (3, 0, tr.SINGLE, 0, False), (8, 480, tr.SINGLE, 240, True),
            (8, 480, tr.DOUBLE, 480, True), (3, 100, tr.DOUBLE, 60, True), (2, 20, tr.SINGLE, 20, True),
            (9, 180, tr.SINGLE, 180, False), (3, 500, tr.SINGLE, 500, False), (True, 180, tr.SINGLE, 180, False),
            (3, 180, '旧倍率', 90, True), (None, 180, tr.SINGLE, 180, False), (None, None, tr.DOUBLE, 180, False),
            (3.0, 180, tr.SINGLE, 90, True))
        for runs, budget, rate, new_budget, allow in rows:
            with self.subTest(runs=runs, budget=budget, rate=rate):
                # None 表示缺这个键。缺场数键的文件不按旧版折算（可能是手工删了开关的新文件），只关闭历练和授权。
                raw = {**base, tr.RATE: rate, **({} if runs is None else {tr.RUNS: runs}),
                       **({} if budget is None else {tr.BUDGET: budget})}
                config = {k: v for k, v in raw.items() if k != tr.RUNS}
                config.setdefault(tr.BUDGET, 180)  # 与 OK 加载结果一致
                self.assertTrue(migrate(raw, config))
                self.assertEqual((config[tr.BUDGET], config[tr.ALLOW]), (new_budget, allow))
        # 已迁移（带「自动历练」键）的文件不再改动，即使还残留场数键。
        for raw in ({**base, AUTO: True, tr.BUDGET: 300},
                    {**base, AUTO: False, tr.RUNS: 1, tr.BUDGET: 300}):
            config = {**base, tr.BUDGET: 300}
            self.assertEqual(migrate(raw, config), [])
            self.assertEqual(config, {**base, tr.BUDGET: 300})

    @unittest.skipIf(tr is None, '需要 NumPy')
    def test_never_widens_spending_for_any_old_setting(self):
        base = {tr.TARGET: '日常筹备', '日常筹备': tr.EXERCISE, tr.ALLOW: True, tr.RESERVE: 0}
        values = [*range(0, 481, 15), 1, 29, 31, 59, 61, 479, 481, -1, True, '180']
        for rate in (tr.SINGLE, tr.DOUBLE):
            for runs in (*range(0, 10), True, '3', 3.0):
                for budget in values:
                    raw = {**base, tr.RATE: rate, tr.RUNS: runs, tr.BUDGET: budget}
                    # 旧版一键日常与现在的独立入口共用同一套场数与预算规则（类型不符时 OK 补默认 3 场、180）。
                    old_runs = runs if isinstance(runs, int) else 3
                    old_budget = budget if isinstance(budget, int) else 180
                    old = tr.estimate({**raw, tr.RUNS: old_runs, tr.BUDGET: old_budget})
                    config = {**raw, tr.BUDGET: old_budget}
                    del config[tr.RUNS]
                    migrate(raw, config)
                    new = tr.estimate({**config, AUTO: True}, daily=True)
                    with self.subTest(rate=rate, runs=runs, budget=budget):
                        self.assertLessEqual(new.max_runs, old.max_runs)
                        self.assertLessEqual(new.max_energy, old.max_energy)
                        if old.max_runs:
                            self.assertEqual((new.max_runs, new.max_energy), (old.max_runs, old.max_energy))


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class SavedConfigTests(unittest.TestCase):
    """用 OK 真实的 Config 和任务的 load_config：迁移、保存、重启、重置。"""

    def setUp(self):
        from ok.util.config import Config
        self.folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(Config, 'config_folder', self.folder))
        # 旧版上限 1 场 30 精力。放在 setUp：缺 NumPy 时 tr 为 None，类定义阶段不能取其属性。
        self.OLD_SINGLE = {tr.TARGET: '日常筹备', '日常筹备': tr.EXERCISE, tr.ALLOW: True, tr.RATE: tr.SINGLE,
                           tr.RUNS: 1, tr.BUDGET: 180}

    def path(self, name):
        return Path(self.folder, f'{name}.json')

    def write(self, name, saved):
        self.path(name).write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')

    def load(self, name):
        task = make(name)
        task.load_config()
        return task

    def daily_cap(self, config):
        plan = tr.estimate(dict(config, **{AUTO: True}), daily=True)
        return plan.max_runs, plan.max_energy

    def test_gather_upgrade_preserves_patrol_and_explicit_modes(self):
        from src.tasks import GatherTask as g
        name = 'GatherTask'
        self.assertEqual(self.load(name).config[g.MODE], g.AUTO)  # 新装
        old = {g.gather.ROADS:['原巡逻路线'], g.gather.ROUNDS:3, g.gather.RECORD:False}
        self.write(name, old)
        with patch('src.daily_flow.modules.harvest_materials.require_catalog', side_effect=ValueError('无地图')):
            task = self.load(name)
            with patch.object(g.CombatTask, 'run') as patrol:
                task.run()
            patrol.assert_called_once_with()
        disk = json.loads(self.path(name).read_text(encoding='utf-8'))
        self.assertEqual(disk[g.MODE], g.PATROL)
        self.assertEqual({key:disk[key] for key in old}, old)
        self.assertEqual(self.load(name).config[g.MODE], g.PATROL)
        for explicit in (g.AUTO, g.JSON_MODE):
            self.write(name, {**old, g.MODE:explicit})
            self.assertEqual(self.load(name).config[g.MODE], explicit)

    def test_hotel_support_defaults_and_saved_choices(self):
        self.write('HotelTask', {combat.ATTACK: False, hotel_fight.DODGE: False})
        task = self.load('HotelTask')
        self.assertEqual(task.config_type['支援技顺序'], {
            'type': 'drop_down', 'options': ['轮流', '2 号优先', '3 号优先', '4 号优先']})
        effective = prefs.effective(task)
        for key, value in {combat.ATTACK: False, hotel_fight.DODGE: True, '大招 Q': True, '技能 E': True,
                           '自动放支援技': True, '支援技顺序': '轮流'}.items():
            self.assertEqual(effective[key], value)
        self.assertNotIn(combat.FINISH, effective)
        saved = {'自动放支援技': False, '支援技顺序': '4 号优先', '旅馆自动选人': False}
        self.write('HotelTask', saved)
        config = self.load('HotelTask').config
        self.assertEqual({k: config[k] for k in saved}, saved)

    def test_shared_combat_precedes_old_task_settings_and_persists_after_restart(self):
        updated = dict.fromkeys((prefs.SKILL, prefs.ULTIMATE, prefs.SINGLE, prefs.FINISH), False)
        self.write('CombatTask', updated)
        self.write('TrainingTask', {prefs.PARRY: False, prefs.SKILL: False, tr.ALLOW: False})
        self.write('HotelTask', {hotel_fight.DODGE: False})
        daily = self.load('DailyUnifiedTask')
        self.assertTrue(all(daily.shared_preferences[k] for k in updated))
        from src.tasks.TrainingTask import TrainingTask
        training = TrainingTask(executor=daily.executor, app=None)
        training.load_config()
        self.assertIs(training.shared_preferences, daily.shared_preferences)
        for task in (daily, training):
            self.assertTrue(prefs.effective(task)[prefs.PARRY])
            self.assertTrue(prefs.effective(task)[prefs.DODGE])
            self.assertTrue(prefs.effective(task)[prefs.FINISH])
            self.assertTrue(prefs.effective(task)[prefs.SKILL])
            self.assertTrue(prefs.effective(task)[prefs.ULTIMATE])
            self.assertFalse(task.config[tr.ALLOW])
        daily.shared_preferences[prefs.PARRY] = False
        for key in updated:
            daily.shared_preferences[key] = False
        self.assertFalse(prefs.effective(training)[prefs.PARRY])
        self.assertFalse(prefs.effective(training)[prefs.SKILL])
        self.write('TrainingTask', {prefs.PARRY: True, prefs.SKILL: True, tr.ALLOW: False})
        restored = self.load('TrainingTask')
        self.assertFalse(prefs.effective(restored)[prefs.PARRY])
        self.assertEqual({k: restored.shared_preferences[k] for k in updated}, updated)
        self.assertFalse(prefs.effective(restored)[prefs.SKILL])
        disk = json.loads(self.path('TrainingTask').read_text(encoding='utf-8'))
        self.assertTrue(disk.keys().isdisjoint(prefs.DEFAULTS))
        self.assertFalse(disk[tr.ALLOW])

    def test_fresh_install_enables_defense_and_finish_without_affecting_hotel(self):
        task = make('CombatTask')
        with patch.object(task, 'log_info') as log:
            task.load_config()
        log.assert_not_called()
        for key in (prefs.PARRY, prefs.DODGE, prefs.FINISH, prefs.ATTACK, prefs.SKILL, prefs.ULTIMATE, prefs.SINGLE):
            self.assertIs(task.shared_preferences[key], True, key)
        for key in (prefs.LOCK_ONCE, prefs.RESTORE):
            self.assertIs(task.shared_preferences[key], False, key)
        disk = json.loads(self.path(settings().COMBAT_SECTION).read_text(encoding='utf-8'))
        self.assertIs(disk[prefs.DEFENSE_CHECKED], True)
        hotel = self.load('HotelTask')
        self.assertNotIn(prefs.FINISH, prefs.effective(hotel))
        self.assertIs(hotel_fight.RoomPlayer().options(hotel)[combat.FINISH], False)
        self.assertIs(prefs.effective(hotel)[prefs.PARRY], True)
        self.assertIs(prefs.effective(hotel)[prefs.HOTEL_DODGE], True)

    def test_legacy_upgrade_requires_all_tasks_off_to_keep_defense_off(self):
        from ok.util.config import Config
        # 单个任务关过格挡和闪避，不影响全局；处决按新默认开启。
        with TemporaryDirectory() as folder, patch.object(Config, 'config_folder', folder), \
                patch.object(self, 'folder', folder):
            self.write('CombatTask', {prefs.PARRY: False, prefs.DODGE: False, prefs.FINISH: False})
            self.write('DailyUnifiedTask', {prefs.PARRY: True, prefs.DODGE: True, prefs.FINISH: False})
            task = make('CombatTask')
            with patch.object(task, 'log_info') as log:
                task.load_config()
            self.assertTrue(prefs.effective(task)[prefs.PARRY])
            self.assertTrue(prefs.effective(task)[prefs.DODGE])
            self.assertTrue(prefs.effective(task)[prefs.FINISH])
            log.assert_called_once()
            self.assertIn('红圈 F 追击', log.call_args.args[0])
            self.assertIn('格挡和闪避仅在所有适用任务都已关闭时沿用关闭', log.call_args.args[0])
        # 所有适用任务都明确关过格挡和闪避，才沿用关闭，且重启后保持关闭；处决仍按新默认开启。
        with TemporaryDirectory() as folder, patch.object(Config, 'config_folder', folder), \
                patch.object(self, 'folder', folder):
            for name in prefs.TASKS:
                dodge_key = prefs.HOTEL_DODGE if name == 'HotelTask' else (
                    OLD_DODGE if name == 'CombatTask' else prefs.DODGE)
                row = {prefs.PARRY: False, dodge_key: False}
                if name != 'HotelTask':
                    row[prefs.FINISH] = False
                self.write(name, row)
            first = self.load('DailyUnifiedTask')
            self.assertIs(first.shared_preferences[prefs.PARRY], False)
            self.assertIs(first.shared_preferences[prefs.DODGE], False)
            self.assertIs(first.shared_preferences[prefs.FINISH], True)
            restarted = self.load('CombatTask')
            self.assertIs(restarted.shared_preferences[prefs.PARRY], False)
            self.assertIs(restarted.shared_preferences[prefs.DODGE], False)
            self.assertIs(restarted.shared_preferences[prefs.FINISH], True)

    def test_issue_904_migrated_config_repairs_once_and_keeps_later_turn_off(self):
        from ok.util.config import Config
        from src.tasks.HotelTask import HotelTask
        migrated_904 = {
            prefs.ATTACK: False, prefs.PARRY: False, prefs.DODGE: False,
            prefs.ULTIMATE: True, prefs.SKILL: False, prefs.FINISH: False,
            prefs.LOCK_ONCE: True, prefs.SINGLE: False, prefs.RESTORE: True,
        }
        self.write(settings().COMBAT_SECTION, migrated_904)
        first = make('DailyUnifiedTask')
        with patch.object(first, 'log_info') as log:
            first.load_config()
        for key in (prefs.PARRY, prefs.DODGE, prefs.FINISH):
            self.assertIs(first.shared_preferences[key], True, key)
        for key in (prefs.ATTACK, prefs.ULTIMATE, prefs.SKILL, prefs.LOCK_ONCE, prefs.SINGLE, prefs.RESTORE):
            self.assertIs(first.shared_preferences[key], migrated_904[key], key)
        log.assert_called_once()
        message = log.call_args.args[0]
        for word in ('右键格挡', 'Shift 闪避', '红圈 F 追击', '高级设置 → 战斗'):
            self.assertIn(word, message)
        disk = json.loads(self.path(settings().COMBAT_SECTION).read_text(encoding='utf-8'))
        self.assertIs(disk[prefs.DEFENSE_CHECKED], True)
        # 同一次启动内加载旅馆不再重复修正，且旅馆仍不使用处决。
        hotel = HotelTask(executor=first.executor, app=None)
        with patch.object(hotel, 'log_info') as hotel_log:
            hotel.load_config()
        hotel_log.assert_not_called()
        self.assertNotIn(prefs.FINISH, prefs.effective(hotel))
        self.assertIs(hotel_fight.RoomPlayer().options(hotel)[combat.FINISH], False)
        # 修正后玩家自己关掉三项，OK 保存时保留标记键，重启后不再重新打开。
        for key in (prefs.PARRY, prefs.DODGE, prefs.FINISH):
            first.shared_preferences[key] = False
        saved_after = json.loads(self.path(settings().COMBAT_SECTION).read_text(encoding='utf-8'))
        self.assertIs(saved_after[prefs.DEFENSE_CHECKED], True)
        for key in (prefs.PARRY, prefs.DODGE, prefs.FINISH):
            self.assertIs(saved_after[key], False, key)
        restarted = make('CombatTask')
        with patch.object(restarted, 'log_info') as restart_log:
            restarted.load_config()
        restart_log.assert_not_called()
        for key in (prefs.PARRY, prefs.DODGE, prefs.FINISH):
            self.assertIs(restarted.shared_preferences[key], False, key)
        # 若 #904 文件原本三项已全开，仅静默补写标记，不打印误导日志。
        with TemporaryDirectory() as folder, patch.object(Config, 'config_folder', folder), \
                patch.object(self, 'folder', folder):
            self.write(settings().COMBAT_SECTION, {**prefs.DEFAULTS})
            already_on = make('CombatTask')
            with patch.object(already_on, 'log_info') as silent_log:
                already_on.load_config()
            silent_log.assert_not_called()
            self.assertIs(json.loads(self.path(settings().COMBAT_SECTION).read_text(encoding='utf-8'))[prefs.DEFENSE_CHECKED], True)
            already_on.shared_preferences[prefs.PARRY] = False
            self.assertIs(self.load('CombatTask').shared_preferences[prefs.PARRY], False)

    def test_incomplete_combat_config_never_forces_defense_on(self):
        from ok.util.config import Config
        # 1. 残缺且无标记，格挡/处决明确为 False：保留原选择、补齐缺键并写标记，重启后不变。
        with TemporaryDirectory() as folder, patch.object(Config, 'config_folder', folder), \
                patch.object(self, 'folder', folder):
            self.write('CombatTask', {prefs.PARRY: True, prefs.DODGE: True})
            self.write(settings().COMBAT_SECTION, {prefs.PARRY: False, prefs.FINISH: False})
            task = make('CombatTask')
            with patch.object(task, 'log_info') as log:
                task.load_config()
            log.assert_not_called()
            self.assertIs(task.shared_preferences[prefs.PARRY], False)
            self.assertIs(task.shared_preferences[prefs.FINISH], False)
            self.assertIs(task.shared_preferences[prefs.DODGE], True)
            self.assertIs(task.shared_preferences[prefs.ATTACK], True)
            disk = json.loads(self.path(settings().COMBAT_SECTION).read_text(encoding='utf-8'))
            self.assertIs(disk[prefs.DEFENSE_CHECKED], True)
            restarted = self.load('CombatTask')
            self.assertIs(restarted.shared_preferences[prefs.PARRY], False)
            self.assertIs(restarted.shared_preferences[prefs.FINISH], False)
        # 2. 残缺且无标记，缺格挡，但所有旧任务都明确关过格挡：按 migrate() 保持 False。
        with TemporaryDirectory() as folder, patch.object(Config, 'config_folder', folder), \
                patch.object(self, 'folder', folder):
            for name in prefs.TASKS:
                self.write(name, {prefs.PARRY: False})
            self.write(settings().COMBAT_SECTION, {prefs.SKILL: False})
            task = make('CombatTask')
            with patch.object(task, 'log_info') as log:
                task.load_config()
            log.assert_not_called()
            self.assertIs(task.shared_preferences[prefs.PARRY], False)
            self.assertIs(task.shared_preferences[prefs.SKILL], False)
            self.assertIs(task.shared_preferences[prefs.DODGE], True)
            self.assertIs(task.shared_preferences[prefs.FINISH], True)
            disk = json.loads(self.path(settings().COMBAT_SECTION).read_text(encoding='utf-8'))
            self.assertIs(disk[prefs.DEFENSE_CHECKED], True)
            self.assertIs(self.load('CombatTask').shared_preferences[prefs.PARRY], False)
        # 3. 已有标记但缺键：补齐缺键，绝不重新打开玩家关掉的项。
        with TemporaryDirectory() as folder, patch.object(Config, 'config_folder', folder), \
                patch.object(self, 'folder', folder):
            self.write(settings().COMBAT_SECTION, {
                prefs.PARRY: False, prefs.DODGE: False, prefs.FINISH: False, prefs.DEFENSE_CHECKED: True,
            })
            task = make('CombatTask')
            with patch.object(task, 'log_info') as log:
                task.load_config()
            log.assert_not_called()
            for key in prefs.DEFENSE_KEYS:
                self.assertIs(task.shared_preferences[key], False, key)
            self.assertIs(task.shared_preferences[prefs.ATTACK], True)
            self.assertIs(task.shared_preferences[prefs.RESTORE], False)
            restarted = self.load('CombatTask')
            for key in prefs.DEFENSE_KEYS:
                self.assertIs(restarted.shared_preferences[key], False, key)

    def test_corrupted_combat_config_keeps_original_file_and_write_error_does_not_log(self):
        path = self.path(settings().COMBAT_SECTION)
        for bad in ('{', '[1, 2]', '123'):
            with self.subTest(bad=bad):
                path.write_text(bad, encoding='utf-8')
                before = path.read_bytes()
                task = make('CombatTask')
                with patch.object(task, 'log_info') as log, \
                        self.assertRaisesRegex(ValueError, '自动战斗设置读取失败，已保留原文件'):
                    task.load_config()
                self.assertEqual(path.read_bytes(), before)
                log.assert_not_called()
        # 写入阶段异常：原文件不受损、不记录修正日志；恢复后可正常完成一次性修正。
        self.write(settings().COMBAT_SECTION, {**prefs.DEFAULTS, prefs.PARRY: False, prefs.DODGE: False, prefs.FINISH: False})
        before = path.read_bytes()
        task = make('CombatTask')
        with patch('os.replace', side_effect=PermissionError), patch.object(task, 'log_info') as log:
            with self.assertRaises(PermissionError):
                task.load_config()
        self.assertEqual(path.read_bytes(), before)
        log.assert_not_called()
        recovered = make('CombatTask')
        with patch.object(recovered, 'log_info') as log:
            recovered.load_config()
        log.assert_called_once()
        self.assertTrue(all(recovered.shared_preferences[k] for k in prefs.DEFENSE_KEYS))

    def test_blocked_weekly_plan_stays_unapproved_after_restart(self):
        from src.daily_flow import consumption_plan as cp
        from src.daily_flow.modules import weekly_review_runner as weekly
        count = next(iter(cp.WEEK_COUNT_KEYS.values()))
        for name, key in (('DailyUnifiedTask', weekly.ASSEMBLE_KEY), ('WeeklyReviewTask', weekly.LEGACY_ASSEMBLE_KEY)):
            with self.subTest(name=name):
                self.write(name, {key: True, '自动重案回顾': True, cp.WEEK_MODE_KEY: cp.MODE_ALL, count: 2})
                first = self.load(name)
                self.assertFalse(cp.weekly_plan(first.config).ok)
                self.assertTrue(any('重案回顾' in note for note in first.migration_notes))
                again = self.load(name)
                self.assertNotIn(key, again.config)
                self.assertEqual(again.config[count], 2)
                self.assertFalse(cp.weekly_plan(again.config).ok)
                self.assertFalse(any(m.module_id == 'weekly_review' for m in again.build_modules()))
                again.config[cp.WEEK_MODE_KEY] = cp.MODE_ALL
                self.assertTrue(cp.weekly_plan(self.load(name).config).ok)

    def test_daily_goal_defaults_only_fill_missing_settings(self):
        name = 'DailyUnifiedTask'
        saved = {AUTO: True, tr.TARGET: '日常筹备', '日常筹备': tr.EXERCISE, tr.ALLOW: True,
                 tr.RATE: tr.DOUBLE, tr.BUDGET: 120, tr.RESERVE: 30, tr.energy_refill.LIMIT: 2}
        for switches in ({}, {GOAL: False}, {ONLY: False}, {GOAL: True, ONLY: False},
                         {GOAL: False, ONLY: True}, {GOAL: False, ONLY: False}):
            with self.subTest(switches=switches):
                self.write(name, {**saved, **switches})
                # 自己选过副本的不替他换；旧瓶数只授权过日常历练，共用后须重新选
                expected = {**saved, GOAL: False, ONLY: True, tr.energy_refill.LIMIT: 0, **switches}
                task = self.load(name)
                self.assertEqual(self.daily_cap(task.config), (2, 120))
                disk = json.loads(self.path(name).read_text(encoding='utf-8'))
                for config in (task.config, disk, self.load(name).config):
                    self.assertEqual({key: config[key] for key in expected}, expected)

    def test_old_bottles_need_a_new_choice_once_shared(self):
        """旧独立历练 0 瓶、日常 2 瓶：升级后都不喝；重新选过以后重启不再清掉。"""
        limit = tr.energy_refill.LIMIT
        self.write('TrainingTask', {limit: 0, tr.BUDGET: 180})
        self.write('DailyUnifiedTask', {AUTO: True, limit: 2, tr.BUDGET: 120})
        self.assertNotIn(limit, self.load('TrainingTask').config)
        task = self.load('DailyUnifiedTask')
        self.assertEqual(task.config[limit], 0)
        task.config[limit] = 3
        self.assertEqual(self.load('DailyUnifiedTask').config[limit], 3)

    def test_daily_goal_is_on_after_an_update_when_no_dungeon_was_chosen(self):
        from src.daily_flow import consumption_plan as cp
        for saved, on in (({AUTO: True}, True), ({}, True), ({AUTO: False, '日常筹备': tr.EXERCISE}, True),
                          ({AUTO: True, tr.TARGET: '日常筹备', '日常筹备': training_options.CHOOSE}, True),
                          ({AUTO: True, cp.TRAIN_MODE_KEY: cp.MODE_ALL}, True),
                          ({AUTO: True, cp.TRAIN_MODE_KEY: cp.MODE_ALL,
                            cp.TRAIN_ALL_PLAN_KEY: cp.training_all_to_config([tr.EXERCISE])}, False),
                          ({AUTO: True, cp.TRAIN_MODE_KEY: cp.MODE_COUNT}, False)):
            with self.subTest(saved=saved):
                self.write('DailyUnifiedTask', {'邮件': True, **saved})
                task = self.load('DailyUnifiedTask')
                self.assertEqual((task.config[GOAL], task.config[ONLY]), (on, True))

    def test_daily_goal_without_spending_consent_cannot_start_training(self):
        self.write('DailyUnifiedTask', {AUTO: True, tr.energy_refill.LIMIT: 2, tr.BUDGET: 120})
        task = self.load('DailyUnifiedTask')
        self.assertEqual((task.config[GOAL], task.config[ONLY], task.config[tr.ALLOW]), (True, True, False))
        self.assertFalse(tr.authorized(task))
        self.assertEqual(self.daily_cap(task.config), (0, 0))
        self.assertNotIn('training', [module.module_id for module in task.build_modules()])

    def test_interrupted_migration_never_widens_on_restart(self):
        # 审查用例 B：迁移进行中进程中断，重启后不能按新格式把预算 180 当上限。
        import src.tasks.DailyUnifiedTask as module
        self.write('DailyUnifiedTask', self.OLD_SINGLE)
        task = make('DailyUnifiedTask')
        with patch.object(module, 'migrate_config', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            task.load_config()
        config = self.load('DailyUnifiedTask').config
        self.assertLessEqual(self.daily_cap(config)[1] if config[tr.ALLOW] else 0, 30)
        self.assertEqual((config.get(AUTO), config[tr.BUDGET], config[tr.ALLOW]), (True, 30, True))

    def test_migration_error_turns_spending_off(self):
        import src.tasks.DailyUnifiedTask as module
        self.write('DailyUnifiedTask', self.OLD_SINGLE)
        with patch.object(module, 'migrate_config', side_effect=RuntimeError('迁移出错')):
            config = self.load('DailyUnifiedTask').config
        self.assertIs(config[tr.ALLOW], False)
        on_disk = json.loads(self.path('DailyUnifiedTask').read_text(encoding='utf-8'))
        self.assertIs(on_disk[tr.ALLOW], False)
        config = self.load('DailyUnifiedTask').config  # 重启后再迁移也不会重新打开授权
        self.assertIs(config[tr.ALLOW], False)

    def test_old_off_config_with_saved_exercise_needs_new_authorisation(self):
        # 审查 S2：旧版「不刷」但下面还存着副本和授权，迁移后开关关闭且授权关闭。
        self.write('DailyUnifiedTask', dict(self.OLD_SINGLE, **{tr.TARGET: tr.OFF, tr.RUNS: 3}))
        config = self.load('DailyUnifiedTask').config
        self.assertEqual((config.get(AUTO), config[tr.ALLOW]), (False, False))
        # 审查用例 C：手工删掉开关键后重启，迁移不会打开历练或授权。
        on_disk = json.loads(self.path('DailyUnifiedTask').read_text(encoding='utf-8'))
        del on_disk[AUTO]
        on_disk[tr.ALLOW] = True
        self.write('DailyUnifiedTask', on_disk)
        config = self.load('DailyUnifiedTask').config
        self.assertIs(config.get(AUTO), False)
        self.assertIs(config[tr.ALLOW], False)
        self.assertEqual(training_options.selected(config, daily=True), training_options.OFF)

    def test_advanced_switch_never_reaches_disk(self):
        # 审查用例 A：展开后再改别的设置，文件里也没有「高级设置」。
        for name in ORDER:
            with self.subTest(task=name):
                task = self.load(name)
                self.assertNotIn(ADVANCED, json.loads(self.path(name).read_text(encoding='utf-8')))  # 新建时
                keys = list(task.config)
                self.assertEqual(keys, [k for k in task.default_config])  # 顺序与首屏一致
                dict.__setitem__(task.config, ADVANCED, True)
                task.config['总超时（秒）'] = task.config['总超时（秒）'] + 1
                on_disk = json.loads(self.path(name).read_text(encoding='utf-8'))
                self.assertNotIn(ADVANCED, on_disk)
                self.assertEqual(on_disk['总超时（秒）'], task.config['总超时（秒）'])
                task.config.reset_to_default()
                self.assertIs(task.config.get(ADVANCED), False)
                self.assertNotIn(ADVANCED, json.loads(self.path(name).read_text(encoding='utf-8')))
                self.assertIs(self.load(name).config.get(ADVANCED), False)

    def test_new_config_uses_defaults_and_starts_collapsed(self):
        for name in ORDER:
            with self.subTest(task=name):
                task = self.load(name)
                self.assertEqual(dict(task.config), task.default_config)
                self.assertTrue(self.path(name).exists())

    def test_new_map_permissions_are_empty_and_can_be_scoped_to_one_task(self):
        from src.daily_flow import minimap_lock
        for name in ORDER:
            with self.subTest(task=name):
                task = self.load(name)
                self.assertNotIn(MAP_LOCK, task.config)
                if name in MAP_TASKS:
                    self.assertFalse(minimap_lock.authorized(task))
                    self.assertEqual(task.map_permissions[MAP_LOCK], [])
        task = self.load('BountyTask')
        task.map_permissions[MAP_LOCK] = [MAP_TASKS['BountyTask']]
        self.assertTrue(minimap_lock.authorized(self.load('BountyTask')))
        self.assertFalse(minimap_lock.authorized(self.load('HerdTask')))

    def test_old_map_permissions_migrate_once_before_first_task_is_loaded(self):
        from src.daily_flow import minimap_lock
        self.write('GatherTask', {MAP_LOCK: True, '总超时（秒）': 450})
        self.write('BountyTask', {MAP_LOCK: False})
        self.write('StreetHuntTask', {MAP_LOCK: 1})
        first = self.load('HerdTask')
        self.assertEqual(first.map_permissions[MAP_LOCK], [MAP_TASKS['GatherTask']])
        self.assertFalse(minimap_lock.authorized(first))
        gathered = self.load('GatherTask')
        self.assertTrue(minimap_lock.authorized(gathered))
        self.assertEqual(gathered.config['总超时（秒）'], 450)
        self.assertNotIn(MAP_LOCK, json.loads(self.path('GatherTask').read_text(encoding='utf-8')))
        gathered.map_permissions[MAP_LOCK] = []
        self.write('GatherTask', {MAP_LOCK: True})
        self.assertFalse(minimap_lock.authorized(self.load('GatherTask')))

    def test_hotel_difficulty_default_and_saved_choices(self):
        self.assertEqual(self.load('HotelTask').config['旅馆难度'], '最低')
        for mode in ('最低', '最高', '最高-X', '难度 IV'):
            self.write('HotelTask', {'旅馆难度': mode, 'X（降低档数）': 3})
            task = self.load('HotelTask')
            self.assertIn(mode, task.config_type['旅馆难度']['options'])
            self.assertEqual((task.config['旅馆难度'], task.config['X（降低档数）']), (mode, 3))
            self.assertEqual(task.config['旅馆层级'], '辉煌岁月')  # 旧配置里没有这一项，照旧打原来的层级
        for level in ('窃语与秘辛', '摩登时代', '辉煌岁月'):
            self.write('HotelTask', {'旅馆层级': level})
            self.assertEqual(self.load('HotelTask').config['旅馆层级'], level)

    def test_hotel_strategy_migration_preserves_support_and_paid_refresh_choices(self):
        for old, mode in [('输出优先', '伤害'), ('固定中间', '平衡'), ('生存优先', '保守')]:
            with self.subTest(old=old):
                self.write('HotelTask', {'旅馆选牌策略': old, '催化剂流派': '技能', '自动刷新三选一': False,
                                         '自动放支援技': False, '支援技顺序': '4 号优先'})
                expected = {'旅馆选牌策略': mode, '伤害类型偏向': '技能', '自动刷新三选一': False,
                            '自动放支援技': False, '支援技顺序': '4 号优先'}
                for config in (self.load('HotelTask').config, self.load('HotelTask').config):
                    self.assertEqual({k: config[k] for k in expected}, expected)

    def test_hotel_weekly_runs_keep_the_saved_chest_count(self):
        def finish(task, native, lease, journal, receipt):
            self.assertFalse(receipt.until_empty)
            receipt.left = True
            receipt.won.add((12, 12))
            receipt.skipped.update(receipt.won)
            return '已点击退房结算页退出，未操作奖励或重新挑战。'

        for saved, rounds in ((3, 3), (0, 1)):
            with self.subTest(saved=saved):
                self.write('HotelTask', {'自动领取宝箱奖励': True, '刷取次数': saved})
                task = self.load('HotelTask')
                task.config['自动领取宝箱奖励'] = False
                with patch('src.tasks.HotelTask.run_hotel', side_effect=finish) as play, \
                        patch.object(task, 'sleep'), patch.object(task, 'info_set') as info:
                    task.run_flow(None, None, None)
                self.assertEqual(play.call_count, rounds)
                info.assert_called_with('旅馆轮次', f'{rounds}/{rounds}')
                self.assertEqual(task.config['刷取次数'], saved)
                stored = json.loads(self.path('HotelTask').read_text(encoding='utf-8'))
                self.assertIs(stored['自动领取宝箱奖励'], False)
                self.assertEqual(stored['刷取次数'], saved)

    def test_hotel_free_rewards_default_on_and_keep_saved_off(self):
        key = '领取旅馆免费奖励'
        self.write('HotelTask', {'刷取次数': 2})
        task = self.load('HotelTask')
        self.assertIs(task.config[key], True)
        self.assertIn(key, task.advanced_keys)
        task.config[key] = False
        self.assertIs(self.load('HotelTask').config[key], False)

    def test_hotel_single_fallback_default_on_keeps_saved_off_and_never_turns_claiming_on(self):
        key = '精力不足双倍时改领单倍'
        for claim, multiple in ((True, '双倍领取'), (False, '双倍领取'), (False, '单倍领取')):
            self.write('HotelTask', {'自动领取宝箱奖励': claim, '领奖倍率': multiple})      # 升级前存的设置没有这一项
            task = self.load('HotelTask')
            self.assertIs(task.config[key], True)
            self.assertIn(key, task.advanced_keys)
            self.assertEqual((task.config['自动领取宝箱奖励'], task.config['领奖倍率'], task.will_claim),
                             (claim, multiple, claim))
        task.config[key] = False
        self.assertIs(self.load('HotelTask').config[key], False)

    def test_hotel_refresh_default_on_keeps_saved_off_and_legacy_free_migrates_off(self):
        key = '自动刷新三选一'
        self.write('HotelTask', {'刷取次数': 1})
        task = self.load('HotelTask')
        self.assertIs(task.config[key], True)
        self.assertIn(key, task.advanced_keys)
        self.write('HotelTask', {key: False})
        self.assertIs(self.load('HotelTask').config[key], False)
        self.write('HotelTask', {'自动使用免费刷新': True})
        migrated = self.load('HotelTask')
        self.assertIs(migrated.config[key], False)
        self.assertNotIn('自动使用免费刷新', migrated.config)

    def test_hotel_refresh_migration_error_never_authorizes_paid_refresh(self):
        name, paid = 'HotelTask', '自动刷新三选一'
        # 老版仅免费授权 + 非法（不可哈希）策略，迁移会在旧免费键处理前抛出 TypeError。
        for old_free in (True, False):
            with self.subTest(old_free=old_free):
                self.write(name, {'自动使用免费刷新': old_free, '旅馆选牌策略': []})
                task = self.load(name)
                self.assertIs(task.config[paid], False)
                disk = json.loads(self.path(name).read_text(encoding='utf-8'))
                self.assertIs(disk[paid], False)
                self.assertIs(self.load(name).config[paid], False)
        # 正常新配置仍保留维护者明确默认开启。
        self.write(name, {})
        self.assertIs(self.load(name).config[paid], True)

    def test_vine_old_defaults_migrate_once(self):
        policy, shop, sale = '红藤出牌策略', '使用秘密线索升级牌型', 'E_s 自动出售知情者换卡'
        old = {policy: '上游经典', shop: False, sale: False}
        for saved in ({shop: False}, old, {}, {policy: '上游经典', sale: False}, {shop: False, policy: '上游经典'}):
            with self.subTest(saved=saved):
                # 「自动更换商品」是后来单独加的开关，玩家关过就保持关着。
                self.write('VineTask', {**saved, '领取次数': 2, '总超时（秒）': 900, '自动更换商品': False})
                with patch('src.tasks.ActivityTask.VineTask.log_info') as log:
                    self.load('VineTask')
                    disk = json.loads(self.path('VineTask').read_text(encoding='utf-8'))
                    self.assertEqual([disk[k] for k in old], ['上游新策略 E_s', True, True])
                    self.assertEqual((disk['领取次数'], disk['总超时（秒）'], disk['自动更换商品']), (2, 900, False))
                    self.assertNotIn(ADVANCED, disk)
                    task = self.load('VineTask')
                    for key, value in old.items():
                        task.config[key] = value
                    again = self.load('VineTask')
                    self.assertEqual({k: again.config[k] for k in old}, old)
                    log.assert_called_once_with('红藤秘弈换成了新默认：E_s 出牌、用本局线索升级、自动换卡。可在设置里改回')

    def test_vine_keeps_choices_and_new_settings(self):
        policy, shop, sale = '红藤出牌策略', '使用秘密线索升级牌型', 'E_s 自动出售知情者换卡'
        old = {policy: '上游经典', shop: False, sale: False}
        with patch('src.tasks.ActivityTask.VineTask.log_info') as log:
            for saved in (None, {policy: '原版', shop: False}, {**old, policy: '上游新策略 E_s'},
                          {**old, shop: True}, {**old, sale: True}):
                with self.subTest(saved=saved):
                    if saved:
                        self.write('VineTask', saved)
                    task = self.load('VineTask')
                    self.assertIs(task.config['_红藤出牌和商店已检查'], True)
                    if saved:
                        self.assertEqual({k: task.config[k] for k in saved}, saved)
                    for key, value in old.items():
                        task.config[key] = value
                    again = self.load('VineTask')
                    self.assertEqual({k: again.config[k] for k in old}, old)
            log.assert_not_called()

    def test_vine_read_and_write_errors_do_not_report_migration(self):
        self.write('VineTask', {'使用秘密线索升级牌型': False})
        path = self.path('VineTask')
        before = path.read_bytes()
        for target in ('ok.util.file.read_json_file', 'os.replace'):
            with self.subTest(target=target), patch(target, side_effect=PermissionError), \
                    patch('src.tasks.ActivityTask.VineTask.log_info') as log:
                with self.assertRaises(PermissionError):
                    self.load('VineTask')
                self.assertEqual(path.read_bytes(), before)
                log.assert_not_called()
        self.assertIs(self.load('VineTask').config['使用秘密线索升级牌型'], True)
        path.write_text('{', encoding='utf-8')
        with patch('src.tasks.ActivityTask.VineTask.log_info') as log:
            self.assertIs(self.load('VineTask').config['使用秘密线索升级牌型'], True)
            log.assert_not_called()

    def test_vine_shop_hint_in_single_and_daily_runs(self):
        from src.daily_flow import extras
        task = self.load('VineTask')
        daily = SimpleNamespace(executor=SimpleNamespace(onetime_tasks=[task]))
        with patch('ok.og', SimpleNamespace(global_config=SimpleNamespace(get_config=lambda name: {}))), \
                patch.object(type(task).__bases__[0], 'run') as run, patch.object(task, 'log_info') as log:
            task.run()
            log.assert_not_called()
            task.config['使用秘密线索升级牌型'] = False
            for start in (task.run, lambda: extras.run_one(daily, '红藤秘弈')):
                log.reset_mock()
                run.reset_mock()
                start()
                log.assert_called_once_with('没开用线索升级牌型，后面的关容易打不过')
                run.assert_called_once()

    def test_vine_speed_default_and_saved_off(self):
        self.write('VineTask', {'领取次数': 0})
        task = self.load('VineTask')
        self.assertIs(task.config['两倍速出牌'], True)
        task.config['两倍速出牌'] = False
        self.assertIs(self.load('VineTask').config['两倍速出牌'], False)

    def test_vine_refresh_default_and_saved_off(self):
        key = '自动更换商品'
        # 旧默认已经检查过一次，之后关掉就是玩家自己的选择。
        self.write('VineTask', {'使用秘密线索升级牌型': False, '_红藤出牌和商店已检查': True})
        task = self.load('VineTask')
        self.assertIs(task.config[key], True)
        self.assertIs(task.config['使用秘密线索升级牌型'], False)
        self.assertEqual(task.advanced_keys.index(key), task.advanced_keys.index('使用秘密线索升级牌型') + 1)
        task.config[key] = False
        self.assertIs(self.load('VineTask').config[key], False)

    def test_vine_total_limit_default_and_saved_values(self):
        """#178：只有红藤新配置用 7200 秒；OK 保留文件里类型相符的旧值，900 秒不会被改写。"""
        key = '总超时（秒）'
        self.assertEqual(self.load('VineTask').config[key], 7200)
        self.assertEqual(self.load('CoffeeTask').config[key], 1800)
        self.assertEqual(json.loads(self.path('VineTask').read_text(encoding='utf-8'))[key], 7200)
        old = {k: v for k, v in make('VineTask').default_config.items() if k != ADVANCED}
        for saved, expected in ((900, 900), (1200, 1200), (60, 60), (None, 7200)):
            with self.subTest(saved=saved):
                self.write('VineTask', {**{k: v for k, v in old.items() if k != key},
                                        **({} if saved is None else {key: saved})})
                for _ in range(2):  # 再次启动仍不变
                    self.assertEqual(self.load('VineTask').config[key], expected)
                    self.assertEqual(json.loads(self.path('VineTask').read_text(encoding='utf-8'))[key], expected)
        self.write('VineTask', {**old, key: 900})
        task = self.load('VineTask')
        self.assertIn('7200', task.config_description[key])
        self.assertIn('旧版默认是 900 秒', task.config_tooltip[key])
        self.assertIn(f"可调大到 {task.config_type[key]['max']} 秒", task.config_tooltip[key])
        task.config.reset_to_default()  # 用户主动重置才换成新默认
        self.assertEqual(self.load('VineTask').config[key], 7200)

    def test_real_ok_executor_keeps_the_game_open_after_an_early_stop(self):
        """#178：用 OK 真实的 TaskExecutor.execute 跑一次任务，看它是否按「完成后退出」关闭游戏。"""
        from unittest.mock import MagicMock
        import ok.task.TaskExecutor as module
        # 从实例取父类再替换：别的测试会重新导入任务模块，按模块名替换可能换到旧的那份。
        executor_class = getattr(module, 'TaskExecutor', module)
        module = importlib.import_module(executor_class.__module__)
        for cut_short, closed in ((True, 0), (False, 1)):
            with self.subTest(cut_short=cut_short):
                task = self.load('VineTask')
                task.exit_after_task, task.disable = True, lambda: None
                fake = MagicMock(paused=False, _exclusive_owner=None, _last_frame_time=float('inf'))
                fake.exit_event.is_set.side_effect = [False, True]
                fake._pop_job.return_value = None
                fake.next_task.return_value = (task, False, False)
                with patch('ok.og', SimpleNamespace(global_config=SimpleNamespace(get_config=lambda name: {}))), \
                        patch.object(type(task).__bases__[0], 'run', lambda self: setattr(self, 'vine_cut_short', cut_short)), \
                        patch.object(module, 'communicate', MagicMock()), patch.object(module, 'alert_info', MagicMock()), \
                        patch.object(module, 'prevent_sleeping', MagicMock()), \
                        patch.object(module, 'time', SimpleNamespace(time=lambda: 0., sleep=lambda seconds: None)):
                    executor_class.execute(fake)
                self.assertEqual(fake.device_manager.stop_hwnd.call_count, closed)

    def test_vine_run_hints_at_a_saved_old_limit_without_changing_it(self):
        for saved, hinted in ((900, True), (1200, False), (7200, False)):
            with self.subTest(saved):
                self.write('VineTask', {'总超时（秒）': saved})
                task = self.load('VineTask')
                shown = {}
                task.info_set = shown.__setitem__
                with patch('ok.og', SimpleNamespace(global_config=SimpleNamespace(get_config=lambda name: {}))), \
                        patch.object(type(task).__bases__[0], 'run', lambda self: None):
                    task.run()
                self.assertEqual('高级设置 → 总超时（秒）' in shown.get('总超时提示', ''), hinted)
                self.assertEqual(task.config['总超时（秒）'], saved)
                self.assertEqual(json.loads(self.path('VineTask').read_text(encoding='utf-8'))['总超时（秒）'], saved)

    def test_card_defaults_and_old_switches_survive_two_loads(self):
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.modules import energy_refill as refill

        config = self.load('DailyUnifiedTask').config
        self.assertEqual((config[rb.ENABLED], config[rb.ENERGY_LIMIT], config[refill.LIMIT]), (True, 240, 0))
        for enabled in (True, False):
            old = {rb.ENABLED: enabled, rb.ENERGY_LIMIT: 450, rb.ENERGY_RESERVE: 30, rb.TRIP_LIMIT: 0,
                   rb.TRIP_RESERVE: 15, tr.RESERVE: 60, refill.LIMIT: 1}
            self.write('DailyUnifiedTask', old)
            for _ in range(2):
                config = self.load('DailyUnifiedTask').config
                self.assertEqual({key: config[key] for key in old}, {**old, refill.LIMIT: 0})
                self.assertIs(config[rb.TRIP_ENABLED], enabled)

    def test_standalone_budget_becomes_affordable_rounds_once(self):
        from src.daily_flow.modules import training_queue as queue, energy_refill as refill
        for rate, amount, count, allowed in ((tr.SINGLE, 95, 3, True), (tr.DOUBLE, 95, 1, True),
                                              (tr.DOUBLE, 59, 4, False), (tr.SINGLE, 0, 4, False)):
            old = {tr.RATE: rate, tr.BUDGET: amount, tr.RUNS: 4, tr.RESERVE: 30, tr.ALLOW: True, refill.LIMIT: 7}
            self.write('TrainingTask', old)
            for _ in range(2):
                config = self.load('TrainingTask').config
                self.assertEqual((config[tr.RUNS], config[tr.ALLOW], config[tr.RESERVE]), (count, allowed, 30))
                self.assertNotIn(refill.LIMIT, config)
                self.assertNotIn(tr.BUDGET, config)
        first, second = [key for key, info in queue.OPTIONS.items() if info[2] == 3][:2]
        self.write('TrainingTask', {tr.RATE: tr.SINGLE, tr.BUDGET: 130, tr.ALLOW: True,
                                    queue.ENABLE: True, queue.QUEUE: [first, second]})
        config = self.load('TrainingTask').config
        self.assertEqual(queue.estimate(config).counts, (3, 1))
        self.assertEqual(queue.estimate(config).policy.budget, 130)

    def test_old_queue_keeps_fallback_targets_within_its_old_budget(self):
        """30 精力、两项各一场：前项去不了时后项还在，但整队仍只付一场；改过队列才按新计划算。"""
        from src.daily_flow.modules import training_queue as queue
        first, second = [key for key, info in queue.OPTIONS.items() if info[2] == 1][:2]
        self.write('TrainingTask', {tr.RATE: tr.SINGLE, tr.BUDGET: 30, tr.ALLOW: True,
                                    queue.ENABLE: True, queue.QUEUE: [first, second]})
        for _ in range(2):      # 重启后仍在
            config = self.load('TrainingTask').config
            plan = queue.estimate(config)
            self.assertEqual(config[queue.QUEUE], [first, second])
            self.assertEqual((plan.counts, plan.policy.budget, len(plan.items)), ((1, 0), 30, 2))
        config[tr.RATE] = tr.DOUBLE
        self.assertIsNotNone(queue.estimate(config).reason)     # 换成双倍也不能超过旧预算
        config[tr.RATE] = tr.SINGLE
        config[queue.QUEUE] = [second, first]
        self.assertEqual(queue.estimate(config).policy.budget, 60)

    def test_old_daily_config_migrates_once_and_keeps_switches_off(self):
        saved = {tr.TARGET: '日常筹备', '日常筹备': tr.EXERCISE, tr.ALLOW: True, tr.RATE: tr.SINGLE,
                 tr.RUNS: 3, tr.BUDGET: 180, tr.RESERVE: 30, combat.OPTIONAL['parry']: False,
                 '侦探行令': False, '邮件': False, combat.ATTACK: True, '保存执行报告': True}
        self.write('DailyUnifiedTask', saved)
        task = self.load('DailyUnifiedTask')
        config = task.config
        self.assertIs(config.get(AUTO), True)
        self.assertEqual((config[tr.BUDGET], config[tr.ALLOW], config[tr.RESERVE]), (90, True, 30))
        self.assertTrue(prefs.effective(task)[prefs.PARRY])
        self.assertTrue(prefs.effective(task)[prefs.FINISH])
        for key in ('侦探行令', '邮件'):
            self.assertIs(config[key], False, key)  # 用户已关的开关保持关闭
        self.assertIs(prefs.effective(task)[prefs.DODGE], True)  # 缺失字段补新默认
        self.assertTrue(getattr(task, 'migration_notes', None))
        on_disk = json.loads(self.path('DailyUnifiedTask').read_text(encoding='utf-8'))
        self.assertNotIn(tr.RUNS, on_disk)
        self.assertEqual(on_disk[tr.BUDGET], 90)
        # 重启：已迁移的文件不再变化。
        before = self.path('DailyUnifiedTask').read_bytes()
        again = self.load('DailyUnifiedTask')
        self.assertEqual(dict(again.config), dict(config))
        self.assertFalse(getattr(again, 'migration_notes', None))
        self.assertEqual(self.path('DailyUnifiedTask').read_bytes(), before)
        plan = tr.estimate(dict(again.config), daily=True)
        self.assertEqual((plan.max_runs, plan.max_energy), (3, 90))
        # 保存：改预算后重启仍是新值。
        again.config[tr.BUDGET] = 150
        self.assertEqual(self.load('DailyUnifiedTask').config[tr.BUDGET], 150)
        # 重置：回到卡片默认值。
        again.config.reset_to_default()
        reset = self.load('DailyUnifiedTask').config
        self.assertEqual(dict(reset), again.default_config)
        self.assertIs(reset.get(AUTO), False)

    def test_old_daily_off_choice_and_invalid_budget(self):
        self.write('DailyUnifiedTask', {tr.TARGET: tr.OFF, tr.ALLOW: True, tr.RUNS: 3, tr.BUDGET: 0})
        config = self.load('DailyUnifiedTask').config
        self.assertIs(config.get(AUTO), False)
        self.assertEqual(config[tr.TARGET], training_options.DEFAULT_GROUP)
        self.assertIs(config[tr.ALLOW], False)  # 旧版多场预算 0 不入场，迁移后需重新授权
        self.assertEqual(tr.estimate(dict(config, **{AUTO: True}), daily=True).max_energy, 0)

    def test_old_dodge_key_value_moves_to_new_key(self):
        from ok.util.config import Config
        for name in ('CombatTask', 'TrainingTask'):
            for saved in (False, True):
                with self.subTest(task=name, saved=saved), TemporaryDirectory() as folder, \
                        patch.object(Config, 'config_folder', folder), patch.object(self, 'folder', folder):
                    # 所有适用任务都使用旧键关闭时沿用关闭，单任务关闭不再波及全局。
                    for other in prefs.TASKS:
                        key = prefs.HOTEL_DODGE if other == 'HotelTask' else OLD_DODGE
                        self.write(other, {key: saved, prefs.PARRY: False, prefs.ATTACK: False})
                    config = prefs.effective(self.load(name))
                    self.assertIs(config[prefs.DODGE], saved)
                    self.assertIs(config[prefs.PARRY], False)
                    self.assertIs(config[prefs.ATTACK], False)
                    disk = json.loads(self.path(name).read_text(encoding='utf-8'))
                    self.assertNotIn(OLD_DODGE, disk)
                    self.assertTrue(disk.keys().isdisjoint(prefs.DEFAULTS))

    def test_saved_expanded_state_is_collapsed_in_memory_on_restart(self):
        self.write('CoffeeTask', {ADVANCED: True, '领取次数': 2})
        task = self.load('CoffeeTask')
        self.assertIs(task.config.get(ADVANCED), False)
        self.assertEqual(task.config['领取次数'], 2)


@unittest.skipUnless(HAS_QT, '离屏界面测试需要 PySide6 与 ok-script')
class OffscreenFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        from src.look import style
        style.fill()
        cls.addClassCleanup(style.restore)
        cls.installed = bool(task_settings and task_settings.install())

    def setUp(self):
        from ok.util.config import Config
        self.folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(Config, 'config_folder', self.folder))

    def form(self, name, saved=None):
        from ok.ui.qt.tasks.config_form import ConfigForm
        if saved is not None:
            Path(self.folder, f'{name}.json').write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')
        task = make(name)
        task.load_config()
        form = ConfigForm(task, task.config, task.default_config, task.config_description, task.config_type)
        self.addCleanup(form.deleteLater)
        form.resize(900, 1400)
        form.show()
        self.app.processEvents()
        return task, form

    def visible(self, form):
        self.app.processEvents()
        return [key for key, widget in form.config_widget_by_key.items() if not widget.isHidden()]

    def test_installed_once(self):
        self.assertTrue(self.installed)
        self.assertTrue(settings().install())

    def test_daily_timer_does_not_write_task_config(self):
        from PySide6.QtCore import QTime, QTimer
        from PySide6.QtWidgets import QTimeEdit
        from ok.ui.qt.kit import Button, Dialog, Label, Switch
        from src import daily_timer as timer

        task, form = self.form('DailyUnifiedTask')
        before = dict(task.config)
        buttons = [b for b in form.findChildren(Button) if b.text() == '定时开始']
        self.assertEqual(len(buttons), 1)
        calls = []

        def send(dialog, action, at, done):
            calls.append((action, at))
            if action in ('read', 'remove'):
                done(timer.State('未开启'))
            else:
                done(timer.State('从 Windows 读回', at))

        self.enterContext(patch.object(timer, 'run_request', send))
        self.enterContext(patch.object(timer, 'last_message', return_value=''))
        plans = self.enterContext(patch('src.daily_flow.daily_plans.Plans')).return_value
        plans.names, plans.timer = ('日常', '周末'), '日常'
        buttons[0].click()
        dialog = form.findChild(Dialog)
        from PySide6.QtWidgets import QComboBox
        choice = dialog.findChild(QComboBox)
        self.assertEqual(choice.currentText(), '日常')
        choice.textActivated.emit('周末')
        plans.set_timer.assert_called_once_with('周末')
        switch, clock = dialog.findChild(Switch), dialog.findChild(QTimeEdit)
        self.assertFalse(switch.isChecked())
        clock.setTime(QTime(7, 20))
        self.assertEqual(calls, [('read', '05:30')])
        switch.click()
        self.assertTrue(any(label.text() == '从 Windows 读回' for label in dialog.findChildren(Label)))
        clock.setTime(QTime(8, 30))
        delay = next(t for t in dialog.findChildren(QTimer) if t.isActive() and t.isSingleShot())
        delay.timeout.emit()
        switch.click()
        self.assertEqual(calls[1:], [('create', '07:20'), ('change', '08:30'), ('remove', '08:30')])
        self.assertEqual(dict(task.config), before)
        dialog.accept()
        _, other = self.form('TrainingTask')
        self.assertFalse(any(b.text() == '定时开始' for b in other.findChildren(Button)))

    def test_daily_timer_repair_and_refresh_require_a_click(self):
        from ok.ui.qt.kit import Button, Switch
        from src import daily_timer as timer
        from src.daily_timer_ui import show_settings
        _, form = self.form('DailyUnifiedTask')
        plans = self.enterContext(patch('src.daily_flow.daily_plans.Plans')).return_value
        plans.names, plans.timer = ('日常',), '日常'
        replies = iter((timer.State(timer.TIMEOUT, error=True), timer.State('目录已移动', '06:00', repair=True),
                        timer.State('已登记', '06:00')))
        with patch.object(timer, 'run_request', side_effect=lambda d, a, t, done: done(next(replies))) as send, \
                patch.object(timer, 'last_message', return_value=''):
            dialog = show_settings(form)
            self.assertFalse(dialog.findChild(Switch).isEnabled())
            fix = next(b for b in dialog.findChildren(Button) if b.text() == '刷新')
            fix.click()
            self.assertEqual(fix.text(), '重新设置')
            fix.click()
            self.assertTrue(fix.isHidden())
            self.assertEqual([call.args[1] for call in send.call_args_list], ['read', 'read', 'repair'])
            dialog.accept()

    def test_collapsed_by_default_and_toggle_does_not_touch_saved_config(self):
        expected = first_screen()
        for name in ORDER:
            with self.subTest(task=name):
                task, form = self.form(name)
                shown = self.visible(form)
                nested = {k for spec in task.config_type.values() if isinstance(spec, dict)
                          for ks in (spec.get('sub_configs') or {}).values() for k in ks}
                self.assertEqual([k for k in shown if k not in expected[name] and k not in nested], [ADVANCED])
                self.assertFalse(set(getattr(task, 'advanced_keys', ())) & set(shown))
                row = form.config_widget_by_key[ADVANCED]
                self.assertTrue(row.title_label.text().endswith('▸'))
                self.assertIn('不改变', row.toolTip())
                path = Path(self.folder, f'{name}.json')
                before, values = path.read_bytes(), dict(task.config)
                row.switch_button.setChecked(True)
                opened = self.visible(form)
                self.assertEqual(path.read_bytes(), before)  # 展开不写文件
                for key in getattr(task, 'advanced_keys', ()):
                    self.assertIn(key, opened)
                self.assertTrue(row.title_label.text().endswith('▾'))
                row.switch_button.setChecked(False)
                self.assertEqual(self.visible(form), shown)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual({k: v for k, v in task.config.items() if k != ADVANCED},
                                 {k: v for k, v in values.items() if k != ADVANCED})
                # 重置后仍是收起状态。
                row.switch_button.setChecked(True)
                task.config.reset_to_default()
                form.update_config()
                self.assertEqual(self.visible(form), shown)
                self.assertTrue(row.title_label.text().endswith('▸'))

    def test_hotel_modes_keep_saved_values_and_write_booleans(self):
        key = '自动领取宝箱奖励'
        for claim, count in ((False, 3), (True, 0)):
            saved = {key: claim, '刷取次数': count, '领奖倍率': '双倍领取'}
            task, form = self.form('HotelTask', saved)
            field = form.config_widget_by_key[key]
            self.assertEqual(field.title_label.text(), '旅馆模式')
            self.assertEqual(field.combo_box.currentIndex(), int(claim))
            self.assertIs(task.will_claim, claim)
            self.assertEqual('领奖倍率' in self.visible(form), claim)
            self.assertIn('刷取次数', self.visible(form))
            runs = form.config_widget_by_key['刷取次数'].spin_box
            self.assertEqual(runs.value(), count)
            field.combo_box.setCurrentIndex(int(not claim))
            self.assertEqual('领奖倍率' in self.visible(form), not claim)
            self.assertIn('刷取次数', self.visible(form))
            self.assertEqual(runs.value(), count)
            self.assertIs(task.config[key], not claim)
            stored = json.loads(Path(self.folder, 'HotelTask.json').read_text(encoding='utf-8'))
            self.assertIs(stored[key], not claim)
            self.assertEqual(stored['刷取次数'], count)
            field.combo_box.setCurrentIndex(int(claim))
            stored = json.loads(Path(self.folder, 'HotelTask.json').read_text(encoding='utf-8'))
            self.assertIs(stored[key], claim)
            self.assertEqual({k: stored[k] for k in saved}, saved)
            runs.setValue(2)
            self.assertEqual(task.config['刷取次数'], 2)

    def test_hotel_lead_on_first_screen(self):
        task, form = self.form('HotelTask', {'旅馆自动选人': False})
        keys = self.visible(form)
        self.assertEqual(keys[keys.index('旅馆自动选人') + 1], '主 C')
        self.assertEqual(task.config['主 C'], '跟随队伍')
        options = ['跟随队伍', '灰姑娘', '侦探', '阿芙', '雷可司', '边沁']
        self.assertEqual(task.config_type['主 C']['options'], options)
        combo = form.config_widget_by_key['主 C'].combo_box
        for i, name in enumerate(options):
            combo.setCurrentIndex(i)
            self.assertEqual(task.config['主 C'], name)
        self.assertEqual(self.form('HotelTask')[0].config['主 C'], '边沁')

    def test_hotel_offset_only_for_highest_minus(self):
        task, form = self.form('HotelTask')
        combo = form.config_widget_by_key['旅馆难度'].combo_box
        options = ['最低', '难度 I', '难度 II', '难度 III', '难度 IV', '难度 V', '最高', '最高-X']
        self.assertEqual(task.config_type['旅馆难度']['options'], options)
        for index in reversed(range(len(options))):
            combo.setCurrentIndex(index)
            self.assertEqual('X（降低档数）' in self.visible(form), options[index] == '最高-X')
            self.assertEqual(task.config['旅馆难度'], options[index])

    def test_gather_local_route_choices_follow_the_opened_file(self):
        from src.daily_flow.modules import harvest_lines
        from src.daily_flow.modules.exploration import pack
        from src.tasks import GatherTask as ui

        root = Path(self.folder)
        source = root / 'synthetic-map-lines.json'
        row = {'entry':'fake-port','material':'合成材料','stops':[['fake-id', [[0, 0], [1, 0]]]]}
        data = {'map_version':pack.SUPPORTED_VERSION, 'lines':{'甲':row}, 'combos':{'组合':['甲']}}
        source.write_text(json.dumps(data), encoding='utf-8')
        self.enterContext(patch.object(harvest_lines, 'SOURCE', source))
        self.enterContext(patch.object(harvest_lines, 'CONFIG_ROOT', root))

        task, form = self.form('GatherTask')
        mode = form.config_widget_by_key[ui.MODE].combo_box
        mode.setCurrentIndex(ui.OPTIONS.index(ui.PRESET))
        self.assertEqual(task.config[ui.MODE], ui.PRESET)
        self.assertIn(ui.LINES, self.visible(form))
        editor = form.config_widget_by_key[ui.LINES]
        self.assertEqual(editor.options, ['组合', '甲'])
        editor.check_boxes[0].setChecked(True)
        editor.check_boxes[1].setChecked(True)
        self.assertEqual(harvest_lines.selection(harvest_lines.catalog(), task.config[ui.LINES]), ['甲'])

        same, kept = self.form('GatherTask')
        self.assertEqual(same.config[ui.LINES], ['组合', '甲'])
        self.assertTrue(all(b.isChecked() for b in kept.config_widget_by_key[ui.LINES].check_boxes))
        row['entry'] = 'different-port'
        source.write_text(json.dumps(data), encoding='utf-8')
        changed, cleared = self.form('GatherTask')
        self.assertEqual(changed.config[ui.MODE], ui.PRESET)
        self.assertEqual(changed.config[ui.LINES], [])
        self.assertFalse(any(b.isChecked() for b in cleared.config_widget_by_key[ui.LINES].check_boxes))
        saved = json.loads((root / 'GatherTask.json').read_text(encoding='utf-8'))
        self.assertEqual(saved[ui.LINES], [])
        self.assertEqual(saved[ui.LINE_DIGEST], harvest_lines.catalog().digest)

    def test_minimap_scope_lives_in_one_global_selector(self):
        for name in ('StreetHuntTask', 'BountyTask', 'GatherTask', 'HerdTask'):
            with self.subTest(task=name):
                task, form = self.form(name, {'操作方式': '巡逻点路线'} if name == 'GatherTask' else None)
                self.assertNotIn(MAP_LOCK, form.config_widget_by_key)
                option = task.executor.global_config.config_options[settings().MAP_SECTION]
                self.assertEqual(option.config_type[MAP_LOCK]['type'], 'multi_selection')
                self.assertEqual(option.config_type[MAP_LOCK]['options'], list(MAP_TASKS.values()))
                self.assertIn('锁定玩家视角', option.config_description[MAP_LOCK])
                self.assertIn('游戏会保留', option.config_description[MAP_LOCK])

    def test_tooltips_reach_rows(self):
        task, form = self.form('VineTask')
        row = form.config_widget_by_key['E_s 自动出售知情者换卡']
        self.assertIn('仅 E_s', row.toolTip())
        task, form = self.form('TrainingTask')
        self.assertIn('总超时按每项分别计算', form.config_widget_by_key['历练队列'].toolTip())

    def test_daily_switch_reveals_two_level_dropdowns(self):
        task, form = self.form('DailyUnifiedTask')
        hidden = {GOAL, ONLY, tr.TARGET, tr.ALLOW, *training_options.GROUPS}
        self.assertFalse(hidden & set(self.visible(form)))
        form.config_widget_by_key[AUTO].switch_button.setChecked(True)
        shown = self.visible(form)
        self.assertEqual(shown[:7], [AUTO, GOAL, ONLY, tr.TARGET, training_options.DEFAULT_GROUP, tr.ALLOW, ADVANCED])
        self.assertEqual([g for g in training_options.GROUPS if g in shown], [training_options.DEFAULT_GROUP])
        target = form.config_widget_by_key[tr.TARGET].combo_box
        target.setCurrentIndex(list(training_options.GROUPS).index('潜质探索'))
        shown = self.visible(form)
        self.assertEqual([g for g in training_options.GROUPS if g in shown], ['潜质探索'])
        child = form.config_widget_by_key['潜质探索'].combo_box
        child.setCurrentIndex(1 + training_options.GROUPS['潜质探索'].index('燃烧实验'))
        self.assertEqual(task.config['潜质探索'], '燃烧实验')
        self.assertEqual(training_options.selected(task.config, daily=True), '燃烧实验')
        saved = json.loads(Path(self.folder, 'DailyUnifiedTask.json').read_text(encoding='utf-8'))
        self.assertEqual((saved[AUTO], saved[tr.TARGET], saved['潜质探索']), (True, '潜质探索', '燃烧实验'))
        form.config_widget_by_key[AUTO].switch_button.setChecked(False)
        self.assertFalse(hidden & set(self.visible(form)))
        self.assertEqual(training_options.selected(task.config, daily=True), training_options.OFF)

    def test_standalone_training_shows_two_level_dropdowns_without_scrolling_past_combat(self):
        task, form = self.form('TrainingTask')
        shown = self.visible(form)
        self.assertEqual(shown[:7], [tr.TARGET, training_options.DEFAULT_GROUP, GOAL, ONLY, tr.ALLOW, tr.RATE, ADVANCED])
        self.assertEqual((task.config[GOAL], task.config[ONLY]), (True, False))
        self.assertNotIn(combat.ATTACK, shown)

    def test_combat_checked_marker_is_hidden_in_native_config_form(self):
        from ok.ui.qt.tasks.config_form import ConfigForm
        task = make('CombatTask')
        task.load_config()
        option = task.executor.global_config.config_options[settings().COMBAT_SECTION]
        form = ConfigForm(None, task.shared_preferences, option.default_config,
                          option.config_description, option.config_type)
        self.addCleanup(form.deleteLater)
        self.assertNotIn(prefs.DEFENSE_CHECKED, form.config_widget_by_key)
        self.assertEqual(set(form.config_widget_by_key), set(prefs.DEFAULTS))


if __name__ == '__main__':
    unittest.main()
