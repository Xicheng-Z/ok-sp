"""骑术赛道选择：按 ID 选取、传送前与开赛前核对、缺证据时停止。不向游戏发送输入。"""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.daily_flow.modules import riding_tracks
from src.daily_flow.modules.riding_tracks import DEFAULT, EVIDENCE, OPTION, OPTIONS, REWARD, TRACKS

try:
    import numpy as np
    from src.daily_flow.modules.riding import Player, _menu
    from src.daily_flow.modules.riding_nav import step as nav_step
except ModuleNotFoundError as error:
    if error.name not in ('cv2', 'numpy'):
        raise
    np = None

ALL = lambda key: True  # noqa: E731
HUD = ('laps', 'time', 'hoof', 'shift')


def complete(track, race_ready=False):
    """测试用：假定已补齐该赛道的导航位置（与 07 同位置）。"""
    base = EVIDENCE[7]
    ev = EVIDENCE[track.id]
    return replace(ev, nav_row_box=base.nav_row_box, floating_box=base.floating_box, race_ready=race_ready)


# 各赛道区分同名非奖励条目的额外证据（不含 ride_ 前缀），按页给出。
PAGE1 = {6: (), 7: (), 8: (), 10: ('stage_laps2',)}
PAGE2 = {6: ('reward_preview',), 7: (), 8: (), 10: ()}


def task(name=None, **config):
    if name is not None:
        config[OPTION] = name
    return SimpleNamespace(config=config)


class TrackTableTests(unittest.TestCase):
    def test_four_reward_tracks_by_id(self):
        self.assertEqual([(t.code, t.gameplay_id, t.laps) for t in REWARD],
                         [('06', 11231901, 2), ('07', 11411901, 2), ('08', 11251901, 2), ('10', 11141901, 2)])
        self.assertEqual(list(OPTIONS.values()), [6, 7, 8, 10])
        self.assertIs(DEFAULT, TRACKS[7])
        self.assertEqual(DEFAULT.name, '白日大道教堂北区')

    def test_same_name_non_reward_entries_never_selected(self):
        for fake, real in ((9, 6), (2, 10)):
            self.assertEqual(TRACKS[fake].name, TRACKS[real].name)
            self.assertFalse(TRACKS[fake].reward)
            track, reason = riding_tracks.selected({OPTION: TRACKS[fake].name})
            self.assertIs(track, TRACKS[real])
            self.assertIsNone(reason)
            self.assertNotIn(fake, OPTIONS.values())
            self.assertNotIn(fake, EVIDENCE)
        # 06 与 09 共用 GameplayID，身份只能按赛道 ID。
        self.assertEqual(TRACKS[9].gameplay_id, TRACKS[6].gameplay_id)
        self.assertNotEqual(TRACKS[2].laps, 2)

    def test_default_and_invalid_setting(self):
        for config in (None, {}, {OPTION: ''}, {OPTION: None}):
            self.assertEqual(riding_tracks.selected(config), (DEFAULT, None))
        self.assertIs(riding_tracks.of(None), DEFAULT)
        for bad in ('白日大道教堂南区', '莫戈街桥前区赛道', 9, 7):
            track, reason = riding_tracks.selected({OPTION: bad})
            self.assertIsNone(track)
            self.assertIn('不是可选的奖励赛道', reason)
            self.assertIsNone(riding_tracks.of(task(bad)))

    def test_readiness_default_unchanged(self):
        self.assertEqual(riding_tracks.readiness({}, ALL), (DEFAULT, None))
        # 07 可从赛前页启动：缺导航模板时仍由原导航流程处理，不提前停止。
        no_nav = lambda key: not key.startswith('ride_nav_')  # noqa: E731
        self.assertEqual(riding_tracks.readiness({}, no_nav), (DEFAULT, None))
        track, reason = riding_tracks.readiness({}, lambda key: key != 'ride_map')
        self.assertIn('ride_map', reason)

    def test_readiness_names_missing_templates_for_each_track(self):
        for track in REWARD:
            if track is DEFAULT:
                continue
            # 赛前三页证据已齐：可从接待员附近或赛前页启动；导航位置缺失由列表页停止。
            self.assertEqual(riding_tracks.readiness({OPTION: track.name}, ALL), (track, None))
            self.assertIn('活动地点列表位置', riding_tracks.missing(track, ALL))
            self.assertEqual(riding_tracks.nav_gaps(track), ['活动地点列表位置', '接待员赛道名位置'])
            found, reason = riding_tracks.readiness({OPTION: track.name}, lambda key: False)
            self.assertIs(found, track)
            self.assertIn(f'缺少赛道 {track.code}', reason)
            for key in (f'ride_stage_{track.code}', f'ride_map_{track.code}', f'ride_chosen_{track.code}'):
                self.assertIn(key, reason)
            with patch.dict(EVIDENCE, {track.id: complete(track)}):
                self.assertEqual(riding_tracks.nav_gaps(track), [])
        for tid, key in ((6, 'ride_reward_preview'), (10, 'ride_stage_laps2')):
            reason = riding_tracks.readiness({OPTION: TRACKS[tid].name}, lambda k, key=key: k != key)[1]
            self.assertIn(key, reason)
        # 06 的详情标题沿用已授权的 ride_nav_first。
        self.assertNotIn('ride_nav_title_06', riding_tracks.missing(TRACKS[6], lambda k: k == 'ride_nav_first'))

    def test_recorded_evidence_boxes(self):
        # 赛前三页位置取自 #28 演示，与 07 同一控件；非奖励同名条目各有区分证据。
        for track in REWARD:
            ev = EVIDENCE[track.id]
            self.assertEqual(ev.stage_box, riding_tracks.STAGE_BOX)
            self.assertEqual(riding_tracks.missing(track, ALL, nav=False), [])
        self.assertEqual(EVIDENCE[6].detail, (('ride_reward_preview', riding_tracks.REWARD_PREVIEW_BOX),))
        self.assertEqual(EVIDENCE[10].extra, (('ride_stage_laps2', riding_tracks.LAPS2_BOX),))
        self.assertEqual([t.code for t in REWARD if EVIDENCE[t.id].race_ready], ['07', '08'])
        self.assertEqual({t.code: EVIDENCE[t.id].locked for t in REWARD},
                         {'06': '', '07': '', '08': 'ride_locked_08', '10': 'ride_locked_10'})


@unittest.skipIf(np is None, '需要 OK 便携包视觉库')
class SetupPageTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080, 1920, 3), np.uint8)
        self.frame[927:976, 1575:1647] = 220

    def menu(self, track, *seen):
        def find(name, *args):
            return (1500, 950) if name in seen else None
        return _menu(self.frame, find, track)

    def test_default_pages_unchanged(self):
        pages = (('stage', 'select', 'first', 'confirm'), ('map', 'second', 'confirm'),
                 ('chosen', 'final', 'ready'))
        labels = ['确认白日大道教堂北区', '确认赛道详情', '使用当前骑手和坐骑']
        for seen, label in zip(pages, labels):
            self.assertEqual(self.menu(DEFAULT, *seen), {'page': 'setup', 'click': (1500, 950), 'label': label})
            self.assertEqual(self.menu(DEFAULT, *seen), _menu(self.frame, lambda n, *a: (1500, 950) if n in seen
                                                              else None))
        self.assertEqual(self.menu(DEFAULT, 'stage', 'first', 'confirm'), {'page': 'unknown'})

    def test_each_track_selects_only_itself(self):
        patched = {t.id: complete(t) for t in REWARD if t is not DEFAULT}
        with patch.dict(EVIDENCE, patched):
            for track in REWARD:
                code = '' if track is DEFAULT else '_' + track.code
                view = self.menu(track, 'stage'+code, 'select', 'first', 'confirm', *PAGE1[track.id])
                self.assertEqual(view['label'], '确认' + track.name)
                self.assertEqual(self.menu(track, 'map'+code, 'second', 'confirm', *PAGE2[track.id])['page'],
                                 'setup')
                for other in REWARD:
                    if other is track:
                        continue
                    ocode = '' if other is DEFAULT else '_' + other.code
                    for page in ('stage', 'map', 'chosen'):
                        wrong = self.menu(track, page+ocode, 'select', 'first', 'second', 'final',
                                          'confirm', 'ready')
                        self.assertEqual(wrong['page'], 'stuck', (track.code, other.code, page))
                        self.assertNotIn('click', wrong)
                        self.assertIn(other.title, wrong['label'])

    def test_wrong_track_on_real_evidence(self):
        # 选 06 时出现 07 或 08 的赛前页，开赛前停止。
        for page in ('map', 'chosen', 'map_08', 'chosen_08', 'stage_10'):
            view = self.menu(TRACKS[6], page, 'select', 'second', 'final', 'confirm', 'ready')
            self.assertEqual(view['page'], 'stuck')
            self.assertNotIn('click', view)
            self.assertIn('与所选四冠街金融区赛道不符', view['label'])

    def test_same_name_evidence_required(self):
        # 10 与 1 圈的 02 同名：第 1 页缺数字 2 时不确认，并标记本帧未见证据。
        base = ('stage_10', 'select', 'first', 'confirm')
        self.assertEqual(self.menu(TRACKS[10], *base), {'page': 'unknown', 'same_name': False})
        view = self.menu(TRACKS[10], *base, 'stage_laps2')
        self.assertEqual((view['page'], view['same_name']), ('setup', True))
        # 06 与无奖励的 09 同名同圈：第 1 页看不到区别（标记为未见），第 2 页缺「奖励预览」时不确认。
        self.assertIs(self.menu(TRACKS[6], 'stage_06', 'select', 'first', 'confirm')['same_name'], False)
        self.assertEqual(self.menu(TRACKS[6], 'map_06', 'second', 'confirm'), {'page': 'unknown', 'same_name': False})
        self.assertIs(self.menu(TRACKS[6], 'map_06', 'second', 'confirm', 'reward_preview')['same_name'], True)
        # 10 的第 2 页、07、08 都不带标记，行为不变。
        self.assertNotIn('same_name', self.menu(TRACKS[10], 'map_10', 'second', 'confirm'))
        self.assertNotIn('same_name', self.menu(TRACKS[8], 'map_08', 'second', 'confirm'))

    def test_page_three_needs_same_name_evidence_from_this_run(self):
        for tid in (6, 10):
            track = TRACKS[tid]
            with patch.dict(EVIDENCE, {tid: complete(track, race_ready=True)}):
                seen = (f'chosen_{track.code}', 'final', 'ready')
                view = _menu(self.frame, lambda n, *a: (1500, 950) if n in seen else None, track)
                self.assertEqual(view['page'], 'stuck')
                self.assertIn('请从赛前第 1 页启动', view['label'])
                self.assertNotIn('click', view)
                view = _menu(self.frame, lambda n, *a: (1500, 950) if n in seen else None, track, verified=True)
                self.assertEqual(view['label'], '使用当前骑手和坐骑')
        # 06、10 的赛中识别尚未通过回放：即使核对过也不开赛。
        for tid in (6, 10):
            seen = (f'chosen_{TRACKS[tid].code}', 'final', 'ready')
            view = _menu(self.frame, lambda n, *a: (1500, 950) if n in seen else None, TRACKS[tid], verified=True)
            self.assertIn('赛中识别尚未按该赛道验证', view['label'])

    def test_missing_evidence_never_clicks(self):
        for track in REWARD:
            if track is DEFAULT:
                continue
            for need in (('select', 'first', 'confirm', 'stage_laps2'), ('second', 'confirm', 'reward_preview'),
                         ('final', 'ready')):
                # 按钮和区分证据都在，但所选赛道自己的赛道名未命中：不点击。
                self.assertEqual(self.menu(track, *need), {'page': 'unknown'})
        with patch.dict(EVIDENCE, {10: replace(EVIDENCE[10], extra=(('ride_stage_laps2', None),))}):
            self.assertEqual(self.menu(TRACKS[10], 'stage_10', 'select', 'first', 'confirm', 'stage_laps2'),
                             {'page': 'unknown', 'same_name': False})

    def test_locked_track_stops_with_reason(self):
        for track in (TRACKS[8], TRACKS[10]):
            code = '_' + track.code
            view = self.menu(track, 'locked'+code, 'stage'+code, 'select', 'first', 'confirm', *PAGE1[track.id])
            self.assertEqual(view['page'], 'stuck')
            self.assertIn('未解锁', view['label'])
            self.assertNotIn('click', view)
            self.assertEqual(self.menu(track, 'stage'+code, 'select', 'first', 'confirm',
                                       *PAGE1[track.id])['page'], 'setup')
        # 其他赛道的未解锁提示（如选 08 时列表中 10 未解锁）不影响所选赛道。
        self.assertEqual(self.menu(TRACKS[8], 'locked_10', 'stage_08', 'select', 'first', 'confirm')['page'],
                         'setup')

    def test_unverified_race_stops_before_start(self):
        for tid in (6, 10):
            view = self.menu(TRACKS[tid], f'chosen_{TRACKS[tid].code}', 'final', 'ready')
            self.assertEqual(view['page'], 'stuck')
            self.assertNotIn('click', view)
        self.assertEqual(self.menu(TRACKS[8], 'chosen_08', 'final', 'ready')['page'], 'setup')
        with patch.dict(EVIDENCE, {8: complete(TRACKS[8])}):
            self.assertEqual(self.menu(TRACKS[8], 'chosen_08', 'final', 'ready')['page'], 'stuck')

    def test_invalid_setting_stops(self):
        self.assertEqual(self.menu(None, 'stage', 'select', 'first', 'confirm')['page'], 'stuck')


@unittest.skipIf(np is None, '需要 OK 便携包视觉库')
class PlayerTrackTests(unittest.TestCase):
    def step(self, player, config_task, *seen):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[927:976, 1575:1647] = 220

        def hit(name, x, y, r, b, threshold=.90):
            return ((x+r)//2, (y+b)//2) if name[5:] in seen else None
        return player.step(frame, config_task, hit)

    def test_race_only_for_verified_track(self):
        self.assertIn('keys', self.step(Player(), task('白日大道教堂北区'), *HUD))
        self.assertIn('keys', self.step(Player(), task(), *HUD))
        self.assertIn('keys', self.step(Player(), task('四冠街公司分部'), *HUD))
        for name in ('四冠街金融区', '莫戈街桥前区', '不存在'):
            view = self.step(Player(), task(name), *HUD)
            self.assertEqual(view['page'], 'stuck')
            self.assertNotIn('keys', view)

    def test_player_remembers_same_name_evidence(self):
        for tid, pages in ((10, (('stage_10', 'select', 'first', 'confirm', 'stage_laps2'),)),
                           (6, (('map_06', 'second', 'confirm', 'reward_preview'),))):
            track = TRACKS[tid]
            final = ('title', f'chosen_{track.code}', 'final', 'ready')
            with patch.dict(EVIDENCE, {tid: complete(track, race_ready=True)}):
                player = Player()
                self.assertEqual(self.step(player, task(track.name), *final)['page'], 'stuck')
                for seen in pages:
                    for _ in range(2):  # 与活动循环点击前的两帧确认一致
                        view = self.step(player, task(track.name), 'title', *seen)
                        self.assertEqual(view['page'], 'setup')
                        self.assertNotIn('verified', view)
                        self.assertNotIn('same_name', view)
                self.assertEqual(self.step(player, task(track.name), *final)['label'], '使用当前骑手和坐骑')
                # 换了设置的赛道不能沿用。
                self.assertEqual(self.step(Player(), task(track.name), *final)['page'], 'stuck')

    P1_10 = ('title', 'stage_10', 'select', 'first', 'confirm')
    P2_10 = ('title', 'map_10', 'second', 'confirm')
    P3_10 = ('title', 'chosen_10', 'final', 'ready')

    def ten(self, *frames):
        """按顺序喂入 10 的赛前帧，返回最后一帧的结果（10 假定已开放开赛）。"""
        with patch.dict(EVIDENCE, {10: complete(TRACKS[10], race_ready=True)}):
            player = Player()
            for seen in frames:
                view = self.step(player, task('莫戈街桥前区'), *seen)
            return view

    def test_single_frame_flash_of_evidence_does_not_latch(self):
        # 审查复现：「2」只闪过一帧（未经两帧确认、未点击）不能算核对过。
        view = self.ten(self.P1_10 + ('stage_laps2',), self.P2_10, self.P3_10)
        self.assertEqual(view['page'], 'stuck')
        self.assertNotIn('click', view)

    def test_evidence_then_same_name_row_without_it_clears_latch(self):
        # 先见到「2」，随后同名行没有「2」（如 1 圈的 02 或手动改选）：之前的核对作废。
        with_two = self.P1_10 + ('stage_laps2',)
        view = self.ten(with_two, with_two, self.P1_10, self.P2_10, self.P3_10)
        self.assertEqual(view['page'], 'stuck')
        self.assertNotIn('click', view)
        # 负对照：两帧确认后直接进入第 2、3 页可以开赛。
        self.assertEqual(self.ten(with_two, with_two, self.P2_10, self.P3_10)['label'], '使用当前骑手和坐骑')

    def test_reselect_returns_to_page_one_clears_06_latch(self):
        p2 = ('title', 'map_06', 'second', 'confirm', 'reward_preview')
        p1 = ('title', 'stage_06', 'select', 'first', 'confirm')
        p3 = ('title', 'chosen_06', 'final', 'ready')
        with patch.dict(EVIDENCE, {6: complete(TRACKS[6], race_ready=True)}):
            player = Player()
            for seen in (p2, p2, p1, p3):
                view = self.step(player, task('四冠街金融区'), *seen)
            self.assertEqual(view['page'], 'stuck')
            # 第 2 页详情未出现「奖励预览」的帧也作废。
            player = Player()
            for seen in (p2, p2, p2[:-1], p3):
                view = self.step(player, task('四冠街金融区'), *seen)
            self.assertEqual(view['page'], 'stuck')

    def test_player_uses_setting(self):
        seen = ('title', 'map', 'second', 'confirm')
        self.assertEqual(self.step(Player(), task(), *seen)['page'], 'setup')
        view = self.step(Player(), task('四冠街公司分部'), *seen)
        self.assertEqual(view['page'], 'stuck')
        self.assertIn('白日大道教堂北区赛道', view['label'])


@unittest.skipIf(np is None, '需要 OK 便携包视觉库')
class NavigationTrackTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080, 1920, 3), np.uint8)
        self.frame[315:346, 123:355] = 215
        self.frame[305:315, 67:341] = 195
        self.frame[970:1008, 1560:1675] = 215
        self.hits = {'ride_nav_places': (151, 157), 'ride_nav_travel': (1617, 989)}

    def nav(self, config_task):
        return nav_step(self.frame, config_task, lambda name, *a, **k: self.hits.get(name))

    def test_default_route_unchanged(self):
        self.hits.update({'ride_nav_target': (239, 330), 'ride_nav_first': (1539, 62)})
        self.assertEqual(self.nav(task()), ('course', (239, 330)))
        self.hits['ride_nav_chosen'] = (1572, 62)
        self.assertIsNone(self.nav(task()))
        del self.hits['ride_nav_first']
        self.hits['ride_nav_district'] = (1480, 134)
        self.assertEqual(self.nav(task()), ('travel', (1617, 989)))
        self.assertEqual(self.nav(None), ('travel', (1617, 989)))

    def test_other_track_needs_its_own_row_title_and_district(self):
        target = TRACKS[8]
        # 默认 07 的证据齐全，但选的是 08：不能传送到 07。
        self.hits.update({'ride_nav_target': (239, 330), 'ride_nav_chosen': (1572, 62),
                          'ride_nav_district': (1480, 134)})
        with self.assertRaisesRegex(RuntimeError, '未传送'):
            self.nav(task(target.name))
        with patch.dict(EVIDENCE, {8: complete(target)}):
            self.assertIsNone(self.nav(task(target.name)))
            self.hits['ride_nav_target_08'] = (239, 330)
            self.assertEqual(self.nav(task(target.name)), ('course', (239, 330)))
            self.hits['ride_nav_title_08'] = (1560, 62)
            self.assertIsNone(self.nav(task(target.name)))  # 两个标题冲突
            del self.hits['ride_nav_chosen']
            self.assertIsNone(self.nav(task(target.name)))  # 缺 08 的地区
            self.hits['ride_nav_district_08'] = (1480, 134)
            self.assertEqual(self.nav(task(target.name)), ('travel', (1617, 989)))

    def test_unknown_list_position_stops_before_any_click(self):
        for track in REWARD:
            if track is DEFAULT:
                continue
            self.hits[f'ride_nav_target_{track.code}'] = (239, 330)
            with self.assertRaisesRegex(RuntimeError, '活动地点列表位置.*未传送'):
                self.nav(task(track.name))
        # 07 的列表位置已知，不因此停止。
        self.hits.update({'ride_nav_target': (239, 330), 'ride_nav_first': (1539, 62)})
        self.assertEqual(self.nav(task()), ('course', (239, 330)))

    def test_06_detail_title_uses_existing_template(self):
        self.hits.update({'ride_nav_first': (1539, 62), 'ride_nav_target_06': (239, 330),
                          'ride_nav_district_06': (1480, 134)})
        with patch.dict(EVIDENCE, {6: complete(TRACKS[6])}):
            self.assertEqual(self.nav(task('四冠街金融区')), ('travel', (1617, 989)))
            self.hits['ride_nav_chosen'] = (1572, 62)
            self.assertIsNone(self.nav(task('四冠街金融区')))

    def test_locked_stops_before_teleport(self):
        self.hits.update({'ride_nav_target_10': (239, 330), 'ride_locked_10': (900, 500)})
        with patch.dict(EVIDENCE, {10: complete(TRACKS[10])}):
            with self.assertRaisesRegex(RuntimeError, '未解锁'):
                self.nav(task('莫戈街桥前区'))
            del self.hits['ride_locked_10']
            self.hits['ride_nav_chosen'] = (1572, 62)
            self.assertEqual(self.nav(task('莫戈街桥前区')), ('course', (239, 330)))

    def test_wrong_setup_page_hands_off_reason(self):
        self.hits = {'ride_title': (200, 70), 'ride_map': (1600, 60)}
        self.assertIsNone(self.nav(task()))
        self.hits.update({'ride_second': (1695, 952), 'ride_confirm': (1512, 950)})
        self.assertEqual(self.nav(task()), ('ready', None))
        self.hits = {'ride_title': (200, 70), 'ride_map': (1600, 60)}
        self.assertEqual(self.nav(task('四冠街公司分部')), ('ready', None))
        self.assertIsNone(self.nav(task('不存在')))

    def test_approach_ocr_reads_selected_track(self):
        self.hits = {'hud_h': (330, 55)}
        with patch.dict(EVIDENCE, {8: complete(TRACKS[8])}):
            reader = task('四冠街公司分部')
            reader.ocr = lambda **kw: [SimpleNamespace(name=s) for s in lines]
            lines = ['白日大道教堂北区赛道', '皇家骑术竞技赛']
            self.assertIsNone(self.nav(reader))
            lines[0] = '四冠街公司分部赛道'
            self.assertEqual(self.nav(reader), ('near', 'w'))
        self.assertIsNone(self.nav(reader))  # 未补位置时不前进



class FreshFeatureSet:
    """模拟 OK 3.0.26 的 FeatureSet：未经 check_size(frame) 时一律找不到模板。"""

    def __init__(self, names, loads=True):
        self.all = names is None
        self.names, self.loads, self.sized = set(names or ()), loads, False

    def check_size(self, frame):
        self.sized = True
        return self.loads

    def feature_exists(self, name):
        return self.sized and (self.all or name in self.names)


class RewardAndStartTests(unittest.TestCase):
    """审查：领奖回执未核验的赛道不能领奖；缺导航证据时不从大世界起步。"""

    def test_unverified_receipt_refuses_claims(self):
        for track in REWARD:
            for count in (0, 1, 3):
                found, reason = riding_tracks.readiness({OPTION: track.name, '领取次数': count}, ALL)
                self.assertIs(found, track)
                if track is DEFAULT or count == 0:
                    self.assertIsNone(reason, (track.code, count))
                else:
                    self.assertIn('领取次数', reason)
                    self.assertIn('未操作', reason)

    def start(self, name, *seen):
        hit = lambda key, *box, **kw: (1, 1) if key in seen else None  # noqa: E731
        return riding_tracks.preflight({OPTION: name}, FreshFeatureSet(ALL_NAMES), object(), hit=hit)

    def test_world_map_start_stops_without_input(self):
        for track in REWARD:
            if track is DEFAULT:
                continue
            found, reason = self.start(track.name)  # 大世界或主菜单：没有骑术页面
            self.assertIsNone(found)
            self.assertIn('未操作', reason)
            for page in (('ride_title',), ('ride_nav_key', 'ride_nav_talk'), ('ride_nav_key', 'ride_nav_join'),
                         ('ride_laps', 'ride_time')):
                self.assertEqual(self.start(track.name, *page), (track, None), (track.code, page))
        # 07 仍可从大世界导航，不做此检查。
        self.assertEqual(self.start(DEFAULT.name), (DEFAULT, None))


ALL_NAMES = None


@unittest.skipIf(np is None, '需要 OK 便携包视觉库')
class FrozenRunSettingTests(unittest.TestCase):
    """Codex P1：赛道与「仅测试首圈」按开始前检查的值冻结，中途改设置即停止本轮。"""

    def run_task(self, name='白日大道教堂北区', single=False):
        config_task = task(name, **{'仅测试首圈': single, '领取次数': 0})
        track, reason = riding_tracks.readiness(config_task.config, ALL)
        self.assertIsNone(reason)
        riding_tracks.freeze(config_task, track)
        return config_task

    def frame_hit(self, *seen):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[927:976, 1575:1647] = 220
        return frame, lambda name, x, y, r, b, threshold=.90: ((x+r)//2, (y+b)//2) if name[5:] in seen else None

    def test_track_change_stops_at_every_stage(self):
        stages = {
            'pre-race': ('title', 'stage', 'select', 'first', 'confirm'),
            'race': HUD,
            'settlement': ('success', 'best', 'items', 'exit', 'again'),
            'finish': ('finish',),
        }
        for stage, seen in stages.items():
            with self.subTest(stage=stage):
                run, player = self.run_task(), Player()
                frame, hit = self.frame_hit(*seen)
                self.assertNotEqual(player.step(frame, run, hit)['page'], 'stuck')
                run.config[OPTION] = '四冠街公司分部'
                with self.assertRaisesRegex(RuntimeError, '赛道设置已变更'):
                    player.step(frame, run, hit)
        # 导航：活动地点列表与接待员。
        run = self.run_task()
        frame, _ = self.frame_hit()
        run.config[OPTION] = '莫戈街桥前区'
        with self.assertRaisesRegex(RuntimeError, '赛道设置已变更'):
            nav_step(frame, run, lambda name, *a, **k: (151, 157) if name == 'ride_nav_places' else None)
        # 改回原赛道或设置无效同样停止（无效设置不能当作 07）。
        run.config[OPTION] = '不存在'
        with self.assertRaisesRegex(RuntimeError, '赛道设置已变更'):
            riding_tracks.of(run)
        run.config[OPTION] = '白日大道教堂北区'
        self.assertIs(riding_tracks.of(run), DEFAULT)

    def test_lap_only_setting_is_frozen(self):
        for before in (False, True):
            run, player = self.run_task(single=before), Player()
            frame, hit = self.frame_hit(*HUD, 'lap00', 'lap_total')
            player.step(frame, run, hit)
            run.config['仅测试首圈'] = not before
            with self.assertRaisesRegex(RuntimeError, '仅测试首圈'):
                player.step(frame, run, hit)

    def test_unfrozen_task_keeps_live_setting(self):
        # 单元测试和导航替身没有冻结时按当前设置，行为不变。
        self.assertIs(riding_tracks.of(task('四冠街公司分部')), TRACKS[8])
        self.assertIsNone(riding_tracks.of(task('不存在')))


class PreflightTests(unittest.TestCase):
    """PR #34 自动审查：新会话第一次运行骑术时，模板集尚未初始化。"""

    def default_names(self):
        track = riding_tracks.DEFAULT
        return {'sp_auto_' + key for key in riding_tracks.missing(track, lambda key: False, nav=False)}

    def test_fresh_feature_set_is_initialised_before_checking_templates(self):
        features = FreshFeatureSet(self.default_names())
        track, reason = riding_tracks.preflight({}, features, object())
        self.assertIsNone(reason)
        self.assertIs(track, riding_tracks.DEFAULT)
        self.assertTrue(features.sized)

    def test_no_frame_or_unloaded_templates_stop_without_input(self):
        for features, frame in ((FreshFeatureSet(self.default_names()), None),
                                (FreshFeatureSet(self.default_names(), loads=False), object()),
                                (None, object())):
            with self.subTest(frame=frame, features=features):
                track, reason = riding_tracks.preflight({}, features, frame)
                self.assertIsNone(track)
                self.assertIn('未操作', reason)

    def test_other_tracks_still_report_missing_templates(self):
        features = FreshFeatureSet(self.default_names())
        option = next(name for name, tid in riding_tracks.OPTIONS.items() if tid != riding_tracks.DEFAULT.id)
        track, reason = riding_tracks.preflight({riding_tracks.OPTION: option}, features, object())
        self.assertIn('缺少赛道', reason)


if __name__ == '__main__':
    unittest.main()
