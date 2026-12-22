"""#145 四个入口（独立战斗、独立历练、一键日常历练、旅馆）跑同一组提示序列。合成测试，不连接客户端。

真实代码：各任务的默认设置、各入口调用 run_combat 的参数、run_combat、Player.step、Decision、AttackHold、
_controller、send_action 和 hold_keys。只替换取帧、模板命中、旅馆 OCR、时钟和最底层的系统接口。
按键派发不代表实机格挡或闪避成功。
"""
import ast
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from src.daily_flow.modules import combat
    from tests.test_combat_parry_timing import DT, Sim, frames
except ModuleNotFoundError as error:
    if error.name != 'numpy':
        raise
    combat = None

HAS_OK = combat is not None and importlib.util.find_spec('ok') is not None
ROOT = Path(__file__).resolve().parents[1]
# 入口 -> (提供设置的任务类, 实际调用 run_combat 的文件)
ENTRIES = {'独立战斗': ('CombatTask', 'src/tasks/CombatTask.py'),
           '独立历练': ('TrainingTask', 'src/daily_flow/modules/training_run.py'),
           '一键日常历练': ('DailyUnifiedTask', 'src/daily_flow/modules/training_run.py'),
           '旅馆': ('HotelTask', 'src/daily_flow/modules/hotel.py')}
DEFENCE = {'right': 'P', 'shift': 'D'}


def call_options(path):
    """读出入口唯一一处 run_combat 调用的常量参数；extra_objective 之类的对象不影响提示响应。"""
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, 'attr', getattr(n.func, 'id', None)) == 'run_combat']
    assert len(calls) == 1, f'{path} 有 {len(calls)} 处 run_combat 调用'
    return {k.arg: k.value.value for k in calls[0].keywords if isinstance(k.value, ast.Constant)}


def settings(entry, parry=True, dodge=True, attack=True):
    from tests.test_task_settings import make
    config = dict(make(ENTRIES[entry][0]).default_config)
    key = combat.HOTEL_DODGE if entry == '旅馆' else combat.OPTIONAL['dodge']
    assert key in config and combat.OPTIONAL['parry'] in config and combat.ATTACK in config
    config.update({combat.ATTACK: attack, combat.OPTIONAL['parry']: parry, key: dodge, '总超时（秒）': 90})
    return config


HUD = {'combat_clock': (930, 177), 'combat_objective': (160, 270), 'combat_e_key': (1768, 897),
       'combat_shift_key': (1823, 634)}  # 右侧 Shift 说明常驻
PARRY = {'combat_parry_icon': (960, 705), 'combat_parry_text': (960, 737)}
DODGE = {'combat_dodge_key': (960, 705), 'combat_dodge_text': (960, 735)}
SCENES = {
    'A': HUD,                                                       # 战斗，无提示
    'P': {**HUD, **PARRY}, 'D': {**HUD, **DODGE}, 'B': {**HUD, **PARRY, **DODGE},
    'K': {**HUD, 'combat_parry_icon': (960, 705)},                  # 普通右键图标，没有「化解」
    'S': {**HUD, 'combat_dodge_key': (960, 705)},                   # 中央常驻 Shift 键帽，没有「闪避」
    'N': {**PARRY, **DODGE},                                        # 非战斗页面上的同款图标
    'U': {}, 'C': {},                                               # 画面不明；战后选卡
    'W': {'combat_objective_done': (100, 270)},                     # 目标完成
}


def play(entry, sequence, *, config=None, ocr_cost=.02, missing=(), local=(), at=None, event=None):
    """返回 (sim, 结束信息或异常, 信息栏)。event 在 at 秒发生：focus/f10/pause/covered/window/error。"""
    sim = Sim()
    pending = iter(sequence)
    scene = ['A']
    shown = {}
    window = SimpleNamespace(hwnd=7)
    config = config or settings(entry)
    happened = lambda name: event == name and sim.now >= at
    present = lambda key: key.removeprefix('sp_auto_') not in missing and (
        not key.endswith('_prompt') or key.removeprefix('sp_auto_') in local)
    features = SimpleNamespace(feature_exists=present, check_size=lambda frame: True, feature_dict={
        'sp_auto_'+name: SimpleNamespace(x=900, y=680, width=100, height=80) for name in local})
    executor = SimpleNamespace(feature_set=features, method=SimpleNamespace(hwnd_window=window),
                               check_enabled=lambda check_pause=True: None, _last_frame_time=1., paused=False)

    def check():
        if happened('focus') or happened('f10'):
            raise RuntimeError('失焦' if event == 'focus' else '按下 F10')

    def clickable():
        check()
        assert not sim.down, f'{sim.down} 仍按住时又要按键'  # 与真实 clickable 相同：有键按下即拒绝

    device = SimpleNamespace(press=sim.press, release=sim.release)
    native = SimpleNamespace(hwnd_window=window, target=7, size=(1920, 1080), point=None, check=check,
                             clickable=clickable, _key_controller=lambda key: (device, key),
                             get_mouse_button=lambda key: key)

    def next_frame():
        try:
            moment, scene[0] = next(pending)
            sim.advance(moment)
        except StopIteration:
            scene[0] = 'C' if entry == '旅馆' else 'W'
        if happened('error'):
            raise RuntimeError('取帧异常')
        if happened('window'):
            window.hwnd = 8
        executor.paused = happened('pause')
        executor._last_frame_time += 1
        frame = np.zeros((1080, 1920, 3), np.uint8)
        if 'combat_dodge_text' in SCENES[scene[0]] or 'combat_parry_text' in SCENES[scene[0]]:
            frame[694:716, 940:980:3] = frame[727:745, 944:976:3] = 220  # 供 OCR 前的笔画预检
        return frame

    def ocr(**_):
        sim.advance(sim.now + ocr_cost)
        if 'combat_dodge_text' not in SCENES[scene[0]]:
            return ()
        return [SimpleNamespace(name='Shift', x=110, y=62, width=100, height=40),
                SimpleNamespace(name='闪避', x=120, y=124, width=80, height=40)]

    def frame_hit(frame, _):
        found = SCENES[scene[0]]

        def hit(name, x, y, r, b, threshold=.90, scale=1.0):
            point = found.get(name) if scale == 1.0 and present('sp_auto_'+name) else None
            return point if point and x <= point[0] < r and y <= point[1] < b else None
        hit.scaled = True
        return hit

    system = {'win32api': SimpleNamespace(GetAsyncKeyState=lambda _: 0),
              'win32gui': SimpleNamespace(GetCursorPos=lambda: (960, 540), ScreenToClient=lambda h, p: p,
                                          WindowFromPoint=lambda p: 99 if happened('covered') else 7),
              'pynput': SimpleNamespace(mouse=SimpleNamespace(Controller=lambda: device))}
    task = SimpleNamespace(executor=executor, config=config, sleep=lambda _: None, next_frame=next_frame,
                           ocr=ocr, info_set=shown.__setitem__)
    hold = combat.AttackHold(timer_factory=sim.timer)
    with patch.dict('sys.modules', system), patch('time.monotonic', side_effect=lambda: sim.now), \
            patch('src.daily_flow.key_runtime.monotonic', side_effect=lambda: sim.now), \
            patch('src.daily_flow.key_runtime.sleep', side_effect=lambda s: sim.advance(sim.now+s)), \
            patch.object(combat, 'AttackHold', return_value=hold), \
            patch.object(combat, 'frame_hit', new=frame_hit), \
            patch.object(combat, '_hotel_handoff', new=lambda *_: '看到战后选卡标题' if scene[0] == 'C' else None):
        try:
            result = combat.run_combat(task, native, SimpleNamespace(assert_valid=lambda: None),
                                       SimpleNamespace(assert_clear=lambda: None),
                                       **call_options(ENTRIES[entry][1]))
        except RuntimeError as error:
            result = error
    sim.advance(sim.now + 1)  # 剩余计时器到点也不得再按下
    return sim, result, shown


def answers(sim):
    """防御键按下：[(时间, 键)]。"""
    return [(t, key) for t, kind, key in sim.events if kind == 'down' and key in DEFENCE]


def lefts(sim, kind='down'):
    return [t for t, k, key in sim.events if (k, key) == (kind, 'left')]


def measure(sim, prompts):
    """prompts：[(键, 起, 止)]，止为首个无提示帧。返回漏响应、误响应、重复次数和各段首次响应时间。"""
    left = answers(sim)
    first, repeats = [], 0
    for key, start, end in prompts:
        hits = [a for a in left if a[1] == key and start <= a[0] < end]
        left = [a for a in left if a not in hits]
        first.append(round(hits[0][0]-start, 3) if hits else None)
        repeats += max(0, len(hits)-1)
    return dict(missed=first.count(None), false=len(left), repeats=repeats, first=first)


def spans(spec):
    """按场景写法求提示段；同类提示中断不超过三帧算闪烁，仍属同一段。"""
    out = []
    for t, kind in frames(spec):
        key = {'P': 'right', 'D': 'shift'}.get(kind)
        if key and out and out[-1][0] == key and t - out[-1][2] < 4*DT-1e-6:
            out[-1][2] = round(t+DT, 3)
        elif key:
            out.append([key, t, round(t+DT, 3)])
    return [tuple(s) for s in out]


# 名称: (帧序列, OCR 单次耗时)。识别到的提示在四个入口完全相同。
SEQUENCES = {
    '持续化解': ('6A 8P 10A', .02),
    '持续闪避': ('6A 8D 10A', .02),
    '闪避（文字识别较慢）': ('6A 8D 10A', .2),
    '逐帧闪烁': ('4A P A P A P A P 10A', .02),
    '化解中断三帧': ('4A 3P 3A 3P 10A', .02),
    '闪避中断三帧': ('4A 3D 3A 3D 10A', .02),
    '先化解紧接闪避': ('4A 3P 3D 10A', .02),
    '先闪避隔两帧化解': ('4A 3D 2A 3P 10A', .02),
    '两种提示同帧': ('4A 5B 10A', .02),
    '常驻 Shift、右键图标、非战斗页': ('4A 6S 6K 4A 6N 10A', .02),
}


def table():
    """改动前后对比用：把本文件放到另一版源码上运行，即得同一组序列的统计。"""
    rows = []
    for name, (spec, cost) in SEQUENCES.items():
        for entry in ENTRIES:
            sim, _, _ = play(entry, frames(spec), ocr_cost=cost)
            rows.append(dict(sequence=name, entry=entry, **measure(sim, spans(spec))))
    return rows


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class SameSequenceTests(unittest.TestCase):
    def each(self, spec, **options):
        """四个入口各跑一遍。返回 [(入口, sim, 信息栏)]，供用例逐个入口核对。"""
        out = []
        for entry in ENTRIES:
            sim, result, shown = play(entry, frames(spec), **options)
            self.assertNotIsInstance(result, Exception, (entry, result))
            self.assertEqual(sim.down, set(), entry)
            out.append((entry, sim, shown))
        return out

    def test_every_sequence_is_answered_once_and_alike(self):
        for name, (spec, cost) in SEQUENCES.items():
            seen = {}
            for entry, sim, _ in self.each(spec, ocr_cost=cost):
                with self.subTest(sequence=name, entry=entry):
                    result = measure(sim, spans(spec))
                    self.assertEqual({k: result[k] for k in ('missed', 'false', 'repeats')},
                                     dict(missed=0, false=0, repeats=0), sim.events)
                    # 第二次看到提示的那一帧就要派发。
                    second = 2*DT if name == '逐帧闪烁' else DT
                    self.assertTrue(all(t <= second+1e-6 for t in result['first']), result)
                    seen[entry] = sim.events
            with self.subTest(sequence=name, check='四个入口按键序列相同'):
                self.assertEqual(len({tuple(e) for e in seen.values()}), 1, seen)

    def test_switches_decide_which_keys_are_sent(self):
        spec = '4A 4P 6A 4D 8A'
        for bits in range(8):
            parry, dodge, attack = (bool(bits & n) for n in (1, 2, 4))
            for entry in ENTRIES:
                with self.subTest(entry=entry, parry=parry, dodge=dodge, attack=attack):
                    sim, _, _ = play(entry, frames(spec), config=settings(entry, parry, dodge, attack))
                    self.assertEqual({key for _, _, key in sim.events},
                                     {key for key, on in (('right', parry), ('shift', dodge), ('left', attack)) if on})
                    self.assertEqual(len(answers(sim)), parry + dodge)

    def test_conflict_releases_attack_and_clears_before_answering(self):
        for entry, sim, _ in self.each('4A 3B 4P 10A'):
            with self.subTest(entry=entry):
                # 同帧两种提示：先松左键，不响应；此后只剩一种且连续两帧才响应一次。
                self.assertEqual([key for _, key in answers(sim)], ['right'])
                self.assertGreaterEqual(answers(sim)[0][0], .32)
                self.assertAlmostEqual(lefts(sim, 'up')[0], .16)

    def test_same_prompt_after_a_real_pause_is_a_new_prompt(self):
        for entry, sim, _ in self.each('4A 3P 5A 3P 5A 3D 10A'):
            with self.subTest(entry=entry):
                self.assertEqual([key for _, key in answers(sim)], ['right', 'right', 'shift'])

    def test_rearm_boundary_between_flicker_and_new_prompt(self):
        # 录像最长漏检按 65 毫秒取帧会连漏两次（相隔 0.195 秒内），仍是同一提示；相隔 0.2 秒按新提示响应。
        for gap, expected in ((.13, 1), (.18, 1), (.19, 1), (.20, 2), (.30, 2)):
            for entry in ENTRIES:
                for kind in 'PD':
                    with self.subTest(entry=entry, gap=gap, kind=kind):
                        sequence = frames('4A 3'+kind)
                        last = sequence[-1][0]
                        sequence += [(round(last+gap*n/3, 4), 'A') for n in (1, 2)]
                        sequence += frames(f'3{kind} 10A', start=round(last+gap, 4))
                        sim, _, _ = play(entry, sequence)
                        self.assertEqual(len(answers(sim)), expected, sim.events)

    def test_prompt_after_page_loss_is_not_swallowed_by_an_ended_one(self):
        # 化解已确认消失（连续两帧且恢复普攻），随后短暂丢失画面，再来的化解是新提示。
        for entry, sim, _ in self.each('4A 3P 3A 3U 3P 10A'):
            with self.subTest(entry=entry):
                self.assertEqual([key for _, key in answers(sim)], ['right', 'right'])

    def test_page_loss_inside_one_prompt_does_not_answer_twice(self):
        for entry, sim, _ in self.each('4A 3P 4U 3P 10A'):
            with self.subTest(entry=entry):
                self.assertEqual([key for _, key in answers(sim)], ['right'])

    def test_one_misread_frame_of_the_other_kind_does_not_answer_again(self):
        for spec, key in (('4A 3P D 3P 10A', 'right'), ('4A 3D P 3D 10A', 'shift')):
            for entry, sim, _ in self.each(spec):
                with self.subTest(entry=entry, spec=spec):
                    self.assertEqual([k for _, k in answers(sim)], [key])

    def test_attack_released_before_answer_and_resumed_after_prompt(self):
        for spec, key in (('6A 6P 10A', 'right'), ('6A 6D 10A', 'shift')):
            for entry, sim, _ in self.each(spec):
                with self.subTest(entry=entry):
                    start, end = .24, .48
                    pressed = answers(sim)[0][0]
                    self.assertLessEqual(lefts(sim, 'up')[0], pressed)
                    self.assertEqual([t for t in lefts(sim) if start <= t < end], [])
                    resumed = [t for t in lefts(sim) if t >= end]
                    self.assertTrue(resumed)
                    self.assertLessEqual(resumed[0]-end, .121)

    def test_prompt_statistics_count_one_segment_for_a_flickering_prompt(self):
        for entry, _, shown in self.each('4A P A P A P A P 10A'):
            with self.subTest(entry=entry):
                self.assertEqual(shown['格挡统计'], '提示 1 段，右键派发 1 次，格挡结果未核验')

    def test_slow_frames_of_one_prompt_count_as_one_segment(self):
        # 帧距 0.2 秒时配不成对，不响应，但仍是同一段提示。
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                sim, _, shown = play(entry, frames('4A') + [(.2, 'P'), (.4, 'P'), (.6, 'P')] + frames('6A', start=.64))
                self.assertEqual(answers(sim), [])
                self.assertEqual(shown['格挡统计'], '提示 1 段，右键派发 0 次，格挡结果未核验')


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class HotelSupplementTests(unittest.TestCase):
    """旅馆专用文字识别只作补充。"""
    def test_ocr_still_answers_when_packaged_dodge_marks_are_missing(self):
        sim, _, _ = play('旅馆', frames('4A 5D 10A'), missing=combat.DODGE_PARTS)
        self.assertEqual([key for _, key in answers(sim)], ['shift'])

    def test_local_warning_template_does_not_disable_the_packaged_marks(self):
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                sim, _, _ = play(entry, frames('4A 5D 10A'), local=('combat_dodge_prompt',))
                self.assertEqual([key for _, key in answers(sim)], ['shift'])


@unittest.skipUnless(HAS_OK, '需要 NumPy 与 ok-script')
class ReleaseTests(unittest.TestCase):
    STOPS = {'focus': '失焦', 'f10': 'F10', 'pause': '暂停', 'covered': '遮挡', 'window': '发生变化', 'error': '取帧异常'}

    def test_stop_conditions_release_every_key_without_resuming(self):
        # 普攻按住时、右键按住时（0.20 秒派发，按住 0.045 秒）各中断一次。
        for spec, at in (('30A', .30), ('4A 8P 20A', .22), ('4A 8D 20A', .22)):
            for event, reason in self.STOPS.items():
                for entry in ENTRIES:
                    with self.subTest(entry=entry, spec=spec, event=event):
                        sim, result, _ = play(entry, frames(spec), at=at, event=event)
                        self.assertIsInstance(result, RuntimeError)
                        self.assertIn(reason, str(result))
                        self.assertEqual(sim.down, set())
                        # 遮挡在防御键按住期间不复查，下一次按普攻前才发现；其余情况此后不得再按下。
                        self.assertEqual([e for e in sim.events if e[1] == 'down' and e[0] > at], [])
                        if spec == '30A':
                            self.assertLessEqual(lefts(sim, 'up')[-1]-at, DT)

    def test_fight_end_and_card_screen_release_and_do_not_resume(self):
        for entry in ENTRIES:
            for end in ('C', 'W'):
                if entry == '旅馆' and end == 'W':
                    continue
                with self.subTest(entry=entry, end=end):
                    sim, _, _ = play(entry, frames(f'6A 3P 4A 20{end}'))
                    self.assertEqual(sim.down, set())
                    self.assertEqual([e for e in sim.events if e[1] == 'down' and e[0] >= .52], [])

    def test_frozen_capture_needs_two_new_frames_before_attacking_again(self):
        sequence = frames('6A') + frames('6A', start=2.2)
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                sim, _, _ = play(entry, sequence)
                resumed = [t for t in lefts(sim) if t > .3]
                self.assertEqual(resumed[:1], [round(2.2+DT, 3)])


if __name__ == '__main__':
    unittest.main()
