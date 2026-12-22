"""旅馆选门导航的核心分支；不发送实际输入。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow.modules import hotel_door


class DoorBox(SimpleNamespace):
    def center(self):
        return round(self.x+self.width/2), round(self.y+self.height/2)


class RegionOCR(Mock):
    """用原有裁区样例模拟 OK 的整帧返回坐标，Mock 只记录裁区。"""

    def __call__(self, *, frame, x, y, to_x, to_y, **kw):
        h, w = frame.shape[:2]
        left, top = round(x*w), round(y*h)
        crop = frame[top:round(to_y*h), left:round(to_x*w)]
        words = super().__call__(frame=crop, **kw)
        return [DoorBox(**{**vars(word), 'x': word.x+left, 'y': word.y+top})
                for word in words]


class HotelDoorTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080,1920,3), dtype=np.uint8)
        self.words = { (20,280,510,335):('选择一扇门进入下一房间',),
                       (30,108,395,281):('1/12','进度','250','辉煌岁月层级难度III') }
        self.task = SimpleNamespace(ocr=RegionOCR(return_value=[]))
        self.enterContext(patch.object(hotel_door, '_read', side_effect=lambda f,t,*b:self.words.get(b,())))

    def marker(self, center, text='战斗'):
        self.frame[200:220,center-20:center] = 220
        self.frame[200:220,center:center+20] = (50,50,180)
        return SimpleNamespace(name=text,x=center-340,y=110,width=40,height=26)

    def test_prompt_without_visible_target_is_not_navigation(self):
        self.assertTrue(hotel_door.room_prompt(self.frame,self.task))
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))

    def test_missing_numerator_needs_consistent_independent_crops(self):
        self.words[30,108,395,281] = ('进度','/8','980','辉煌岁月层级难度1')
        self.words[38,108,329,278] = ('6/8','进度','980','辉煌岁月层级难度1')
        self.assertIsNone(hotel_door.read_progress(self.frame,self.task))
        self.words[40,110,162,217] = ('6/8','进度')
        self.assertEqual(hotel_door.read_progress(self.frame,self.task),(6,8))
        for box,words in (((40,110,162,217),('7/8','进度')),
                          ((30,108,395,281),('进度','/9','辉煌岁月层级难度1')),
                          ((30,108,395,281),('进度','7/8','6/8','辉煌岁月层级难度1')),
                          ((30,108,395,281),('击败敌人','/8','辉煌岁月层级难度1'))):
            with patch.dict(self.words,{box:words}):
                self.assertIsNone(hotel_door.read_progress(self.frame,self.task))

    def test_cropped_line_recovers_missing_or_truncated_tier(self):
        for wide in ('辉煌岁月层级难度', '辉煌岁月层级难度I'):
            self.words[(30,108,395,281)] = ('进度', '2/15', '400', wide)
            self.words[(28,235,410,280)] = ('辉煌岁月层级', '难度III')
            self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((2,15),'III'))

    def test_close_door_crop_recovers_hard_tier_but_never_grants_easy_alone(self):
        self.words[(30,108,395,281)] = ('4/12', '进度', '470', '辉煌岁月层级难度')
        self.words[(28,235,410,280)] = ('辉煌岁月层级难度',)
        self.words[(30,240,290,275)] = ('辉煌岁月层级难度III',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((4,12),'III'))
        self.words[(30,240,290,275)] = ('辉煌岁月层级难度I',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((4,12),None))

    def test_trailing_text_cannot_hide_a_hard_tier(self):
        self.words[(30,108,395,281)] = ('进度', '3/10', '辉煌岁月层级难度III', '其他')
        self.words[(28,235,410,280)] = self.words[(50,238,370,276)] = ('辉煌岁月层级难度I',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((3,10),'III'))
        self.words[(30,108,395,281)] = ('进度', '3/10', '辉煌岁月层级难度川')
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((3,10),None))
        self.words[(30,108,395,281)] = ('进度', '3/10', '辉煌岁月层级难度I')
        self.words[(30,240,290,275)] = ('辉煌岁月层级难度III',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((3,10),'III'))

    def test_difficulty_one_needs_two_matching_reads_and_valid_progress(self):
        self.words[(30,108,395,281)] = ('进度1/10', '辉煌岁月层级难度I')
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((1,10),None))
        self.words[(28,235,410,280)] = ('辉煌岁月层级难度I',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((1,10),'I'))
        self.words[(30,108,395,281)] = ('1/10', '进度', '辉煌岁月层级难度')
        self.words[(50,238,370,276)] = ('辉煌岁月层级难度III',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((1,10),None))
        self.words[(50,238,370,276)] = ('辉煌岁月层级难度I',)
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((1,10),'I'))
        self.words[(30,108,395,281)] = ('进度', '辉煌岁月层级难度I')
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), (None,None))

    def test_centered_battle_door_advances(self):
        self.task.ocr.return_value = [self.marker(958)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task), ('靠近战斗门','w'))

    def tracking_hud(self):
        self.frame[150:180,60:90:4] = 220
        self.frame[245:270,60:260:5] = 205
        self.frame[295:320,80:300:6] = 215

    def test_logged_first_room_alignment_starts_and_holds_forward(self):
        self.tracking_hud()
        self.task.ocr.return_value = [self.marker(847)]
        initial = hotel_door.DoorTrack(compensate=True)
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=initial)[1], 'left_small')
        self.frame[200:220] = 0
        self.task.ocr.return_value = [self.marker(911)]
        track = hotel_door.DoorTrack(compensate=True)
        forward = ('靠近战斗门', 'w')
        self.assertEqual(hotel_door.door_action(self.frame, self.task, track=track), forward)
        self.assertEqual(track.follow(self.frame), forward)
        self.assertEqual(track.follow(self.frame, walking=True), forward)
        track.x, track.y = 847, 204
        self.assertEqual(track.direction(), forward)
        track.midpoint_check = True
        self.assertEqual(track.direction()[1], 'left_small')
        track.x = 879
        self.assertEqual(track.direction(), forward)
        for x, expected in [(770, 'left_small'), (925, 'right_small')]:
            track.x = x
            self.assertEqual(track.direction()[1], expected)
            self.assertEqual(track.direction(walking=True), forward)
        track.x = 1010
        self.assertNotEqual(track.direction(walking=True), forward)

    def test_tracker_requires_same_room_prompt_and_unique_centered_marker(self):
        self.task.ocr.return_value = [self.marker(958)]
        self.tracking_hud()
        track = hotel_door.DoorTrack()
        action = hotel_door.door_action(self.frame,self.task,track=track)
        self.assertEqual(track.follow(self.frame), action)
        for start, end in ((140,185),(240,270),(290,325)):
            changed = self.frame.copy()
            changed[start:end,:320] = 0
            self.assertIsNone(track.follow(changed))
        moved = self.frame.copy()
        moved[:,320:] = np.roll(moved[:,320:], 55, axis=1)
        self.assertIsNone(track.follow(np.maximum(moved, self.frame)))
        self.assertEqual(track.follow(moved), action)
        moved[:,320:] = np.roll(moved[:,320:], 60, axis=1)
        self.assertEqual(track.follow(moved), ('对准战斗门','right_small'))
        moved[:,320:] = 0
        self.assertIsNone(track.follow(moved))
        self.assertEqual(self.task.ocr.call_count,1)

    def test_existing_battle_door_keeps_w_on_small_drift_only(self):
        self.tracking_hud()
        self.task.ocr.return_value = [self.marker(1035)]
        going = ('靠近战斗门', 'w')
        track = hotel_door.DoorTrack()
        self.assertEqual(hotel_door.door_action(self.frame, self.task, track=track), going)
        shifted = self.frame.copy()
        shifted[:,320:] = np.roll(shifted[:,320:], 28, axis=1)
        self.assertEqual(track.follow(shifted,walking=True), going)
        self.assertEqual(track.follow(shifted), ('对准战斗门', 'right_small'))
        farther = self.frame.copy()
        farther[:,320:] = np.roll(farther[:,320:], 55, axis=1)
        self.assertNotEqual(track.follow(farther, walking=True), going)
        missing = shifted.copy()
        missing[:,320:] = 0
        self.assertIsNone(track.follow(missing, walking=True))
        changed = shifted.copy()
        changed[:,:320] = 0
        self.assertIsNone(track.follow(changed, walking=True))

    def test_close_centered_label_can_reacquire_without_recognizing_hook(self):
        # User's near-door frame: centered label is around normalized Y=112.
        self.frame[73:95, 977:997] = 220
        self.frame[73:95, 997:1017] = (50,50,180)
        word = SimpleNamespace(name='战斗',x=997-320-22,y=112-65,width=44,height=24)
        hook = SimpleNamespace(**{**vars(word), 'name':'钩索'})
        self.task.ocr.side_effect = [[], [], [word], [], [], [hook], [], [], [], [word], []]
        self.assertEqual(hotel_door.door_action(self.frame,self.task),('靠近战斗门','w'))
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))
        self.frame[73:95, 977:1017] = 0
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))

    def test_walk_scales_original_text_and_stops_on_hidden_or_duplicate_marker(self):
        import cv2
        self.tracking_hud()
        self.task.ocr.return_value = [self.marker(960)]
        cv2.putText(self.frame, 'AB', (943,268), cv2.FONT_HERSHEY_SIMPLEX, .65, (255,255,255), 2)
        track = hotel_door.DoorTrack()
        action = hotel_door.door_action(self.frame,self.task,track=track)
        for scale in (1., 1.08, 1.16, 1.24, 1.32, 1.4):
            fresh = self.frame.copy()
            fresh[:,320:] = 0
            text = cv2.resize(self.frame[250:274,937:983], None, fx=scale, fy=scale)
            start = 960-text.shape[1]//2
            fresh[250:250+text.shape[0],start:start+text.shape[1]] = text
            self.assertIsNone(track.follow(fresh,walking=True))
            fresh[200:220,940:980] = self.frame[200:220,940:980]
            self.assertEqual(track.follow(fresh,walking=True),action)
        fresh[:,1000:1070] = fresh[:,925:995]
        self.assertIsNone(track.follow(fresh,walking=True))
        self.assertEqual(track.reason, '门标不唯一')

    def test_close_portal_needs_hud_both_sides_and_short_deadline(self):
        self.tracking_hud()
        self.frame[181:202,850:1070] = (60,95,126)
        self.frame[220:320,820:850] = self.frame[220:320,1070:1100] = (20,35,100)
        track = hotel_door.DoorTrack()
        track.lock(self.frame,960,200,'战斗门')
        self.assertIsNone(track.follow(self.frame,walking=True))
        track.portal = hotel_door._portal(self.frame,960,180)
        self.assertIsNotNone(track.portal)
        track.portal_until = 5
        with patch.object(hotel_door,'monotonic',return_value=4.9):
            self.assertIsNone(track.follow(self.frame))
            self.assertEqual(track.follow(self.frame,walking=True),('靠近战斗门','w'))
            for region in ((220,320,820,850),(180,205,850,1070),(290,325,0,320)):
                t,b,l,r = region
                changed = self.frame.copy()
                changed[t:b,l:r] = 0
                self.assertIsNone(track.follow(changed,walking=True))
        with patch.object(hotel_door,'monotonic',return_value=5.1):
            self.assertIsNone(track.follow(self.frame,walking=True))

    def test_split_prompt_requires_exact_text_and_a_remaining_room(self):
        self.words[(20,280,510,335)] = ('选择一扇门', '进入下一房间')
        for total in (9, 12, 17):
            self.words[(30,108,395,281)] = ('进度', f'{total-1}/{total}', '辉煌岁月层级难度III')
            self.assertTrue(hotel_door.room_prompt(self.frame,self.task))
            self.assertFalse(hotel_door.room_prompt(self.frame,self.task,progress=(total,total)))
        self.words[(20,280,510,335)] += ('其他',)
        self.assertFalse(hotel_door.room_prompt(self.frame,self.task))

    def test_enemy_counter_does_not_replace_missing_room_number(self):
        self.assertIsNone(hotel_door.parse_progress(('进度','击败所有敌人','2/6','辉煌岁月层级难度III')))
        self.assertIsNone(hotel_door.parse_progress(('本周进度','2/6','辉煌岁月层级难度III')))

    def _route_ocr(self, hits, *, ordinary_left_crop_only=False):
        # 样例按裁区记录，RegionOCR 将坐标还原至整帧。
        crops = {(360,1560):(320,140), (380,1200):(350,120),
                 (165,1560):(320,65), (360,380):(240,140)}
        def read(frame, **kw):
            left,top = crops[frame.shape[:2]]
            w,h = frame.shape[1], frame.shape[0]
            return [SimpleNamespace(name=name,x=x-left-20,y=y-top,width=40,height=24)
                    for name,x,y in hits if left+20 <= x <= left+w-20 and top <= y < top+h-24
                    and not (ordinary_left_crop_only and name=='战斗' and left != 240)]
        self.task.ocr.side_effect = read

    def test_normal_beats_elite_and_all_special_doors_independent_of_order(self):
        self.tracking_hud()
        for x in (550,950):
            self.marker(x)
        hits = [('战斗',550,250),('精英战斗',950,250),('首领战斗',1150,250),
                ('随机事件',1360,250),('补给商店',1570,250)]
        for _,x,y in hits[2:]:
            self.draw_opening(x,y+60,85)
        self._route_ocr(hits)
        for _ in range(2):
            track = hotel_door.DoorTrack()
            self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track)[0],'对准战斗门')
            self.assertEqual((track.kind,track.x),('战斗门',550))
            self.assertEqual((track.door_counts,track.other_counts),((2,1),(1,1)))
            hits.reverse()

    def test_left_crop_checked_before_accepting_lone_central_nonbattle(self):
        self.tracking_hud()
        self.marker(362)
        self.draw_opening(960,310,85)
        self._route_ocr([('首领战斗',960,250),('战斗',362,250)], ordinary_left_crop_only=True)
        track = hotel_door.DoorTrack()
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),('对准战斗门','left'))
        self.assertEqual(track.other_counts,(1,0))

    def test_hook_covers_swords_only_same_axis_opening_can_confirm(self):
        for name,kind in [('战斗','战斗门'),('精英战斗','精英门')]:
            with self.subTest(kind=kind):
                self.frame[:] = 0
                self.tracking_hud()
                self._route_ocr([(name,960,250),('F钩索',960,175)])
                self.frame[209:230,950:970] = (225,100,175)
                self.draw_opening(1230,310,85)
                track = hotel_door.DoorTrack()
                read = lambda: hotel_door.door_action(self.frame,self.task,track=track)
                self.assertIsNone(read())
                self.assertTrue(track.block_search)
                self.draw_opening(960,310,85)
                self.assertFalse(hotel_door._battle_marker(self.frame,960,250))
                self.assertEqual(read(),('靠近'+kind,'w'))
                self.assertFalse(track.block_search)
                self.assertEqual(read(),('靠近'+kind,'w'))

    def test_unverified_other_label_does_not_prove_a_single_exit(self):
        self.tracking_hud()
        self.draw_opening(960,310,85)
        self._route_ocr([('首领战斗',960,250),('战斗',700,250)])  # No battle icon yet.
        track = hotel_door.DoorTrack()
        self.assertIsNone(hotel_door.door_action(self.frame,self.task,track=track))
        self.assertIsNone(track.kind)
        self.assertTrue(track.block_search)
        self.marker(700)
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),('对准战斗门','left_small'))

    def test_single_confirmed_door_is_approached_without_search_or_wild_guess(self):
        for name,kind in [('战斗','战斗门'),('补给商店','补给门'),('随机事件','事件门'),
                          ('首领战斗','首领门'),('菁英战斗','精英门')]:
            with self.subTest(name=name):
                self.frame[:] = 0
                self.tracking_hud()
                if kind in ('战斗门','精英门'):
                    self.marker(960)
                else:
                    self.draw_opening(960,310,85)
                self._route_ocr([(name,960,250)])
                track = hotel_door.DoorTrack()
                self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),('靠近'+kind,'w'))
                self.assertEqual(track.kind,kind)

    def test_normal_replaces_tentative_special_only_before_confirmation(self):
        self.tracking_hud()
        hits = [('首领战斗',960,250)]
        self.draw_opening(960,310,85)
        import cv2
        cv2.putText(self.frame,'S',(948,267),cv2.FONT_HERSHEY_SIMPLEX,.65,(255,255,255),2)
        self._route_ocr(hits)
        stable, tentative = hotel_door.DoorTrack(), hotel_door.DoorTrack()
        for track in (stable,stable,tentative):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),('靠近首领门','w'))
        self.marker(690)
        hits.append(('战斗',690,250))
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=tentative),('对准战斗门','left_small'))
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=stable),('靠近首领门','w'))

    def test_elite_battle_door_beside_shop_does_not_use_interaction(self):
        self.task.ocr.return_value = [self.marker(675,'补给商店'),self.marker(1058,'精英战斗')]
        self.assertEqual(hotel_door.door_action(self.frame,self.task), ('对准精英门','right_small'))
        self.task.ocr.return_value = [self.marker(850,'补给商店'), self.marker(960,'F钩索')]
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))

    def test_distant_battle_door_relocated_among_hard_door_and_reward(self):
        # 全宽读数漏掉远处的右门，第二次 OCR 坐标相对于局部裁区。
        wide = [self.marker(820,'战斗·困难'), self.marker(998,'住宿激励')]
        target = self.marker(1093)
        target.x -= 30
        target.y += 20
        self.task.ocr.side_effect = [wide, [target]]
        self.assertEqual(hotel_door.door_action(self.frame,self.task), ('对准战斗门','right_small'))

    def test_high_door_left_and_right_reacquire_with_exact_icon(self):
        self.tracking_hud()
        for x, side in ((720, 'left_small'), (1200, 'right_small')):
            with self.subTest(x=x):
                frame = self.frame.copy()
                frame[103:128,x-20:x] = 220
                frame[103:128,x:x+20] = (50,50,180)
                word = SimpleNamespace(name='战斗',x=x-340,y=133-65,width=40,height=23)
                self.task.ocr.side_effect = None
                self.task.ocr.return_value = [word]
                self.assertEqual(hotel_door.door_action(frame,self.task),('对准战斗门',side))
                frame[103:128,x-20:x+20] = 0
                self.assertIsNone(hotel_door.door_action(frame,self.task))

    def test_multiple_doors_keep_selected_target_until_room_reset(self):
        self.tracking_hud()
        off = self.marker(703)
        close = self.marker(986)
        track = hotel_door.DoorTrack()
        self.task.ocr.return_value = [off, close]
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),('靠近战斗门','w'))
        self.assertEqual(track.x,986)
        self.task.ocr.return_value = [close,off]
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),('靠近战斗门','w'))
        self.task.ocr.return_value = [off]
        self.assertIsNone(hotel_door.door_action(self.frame,self.task,track=track))
        self.assertTrue(track.block_search)
        self.assertEqual(track.door_stage, "只看到其他门，原锁定门不在局部")
        self.assertEqual(track.door_counts, (1, 0))
        self.assertEqual(track.x,986)
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=hotel_door.DoorTrack()),
                         ('对准战斗门','left_small'))

    def test_two_symmetric_battle_markers_choose_left_stably(self):
        self.task.ocr.return_value = [self.marker(840),self.marker(1080)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task),
                         ('对准战斗门','left_small'))
        self.task.ocr.return_value = [self.marker(1080),self.marker(840)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task),
                         ('对准战斗门','left_small'))
        self.task.ocr.return_value = [self.marker(840),self.marker(1000)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task),
                         ('靠近战斗门','w'))

    def test_supply_door_requires_separate_marker_and_yields_to_battle(self):
        shop = SimpleNamespace(name='补给商店', x=590, y=110, width=80, height=26)
        self.frame[209:224,942:960] = (200,120,80)
        self.frame[225:238,942:960] = 210
        self.task.ocr.return_value = [shop]
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))
        self.frame[211:220,991:1002] = (155,55,120)
        self.assertEqual(hotel_door.door_action(self.frame,self.task),('靠近补给门','w'))
        self.task.ocr.return_value = [shop, self.marker(740)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task),('对准战斗门','left_small'))

    def test_floating_hook_does_not_hide_next_room_prompt(self):
        prompt = '选择一扇门进入下一房间'
        self.words[65,284,340,332] = (prompt,)
        for words in ((prompt,'F钩索'), ('F','钩索',prompt), (prompt+'钩索',)):
            self.words[20,280,510,335] = words
            self.assertTrue(hotel_door.room_prompt(self.frame,self.task,progress=(5,8)))
            self.assertFalse(hotel_door.room_prompt(self.frame,self.task,progress=(8,8)))
        self.words[20,280,510,335] = ('F钩索',)
        self.assertFalse(hotel_door.room_prompt(self.frame,self.task,progress=(5,8)))
        self.words[20,280,510,335] = (prompt,'F钩索')
        self.words[65,284,340,332] = ('选择一扇门',)
        self.assertFalse(hotel_door.room_prompt(self.frame,self.task,progress=(5,8)))

    def test_supply_name_overlaps_prompt_requires_clean_second_read(self):
        prompt = '选择一扇门进入下一房间'
        self.words[(20,280,510,335)] = (prompt,'补给商店')
        self.assertFalse(hotel_door.room_prompt(self.frame,self.task,progress=(3,8)))
        self.words[(65,284,340,332)] = (prompt,)
        self.assertTrue(hotel_door.room_prompt(self.frame,self.task,progress=(3,8)))

    def test_same_visible_battle_marker_does_not_block_near_portal(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,919,160,'战斗门')
        track.portal = (914,274,217)
        track.close_approach = True
        def read(frame,task,left,top,right,groups,**kw):
            groups['战斗门'] = [(919,92)]
        with patch.object(hotel_door,'_read_doors',read), patch.object(
                hotel_door,'find_near_portal',return_value=(909,683,316)):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track),
                             ('横移对准门洞','d'))
            track.portal = (650,683,316)
            self.assertIsNone(hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track))
            self.assertTrue(track.block_search)

    def test_panel_lintel_requires_edge_and_floor(self):
        self.frame[72:86,452:633] = (60,142,195)
        self.frame[710:768,455:560] = (60,142,195)
        self.assertFalse(list(hotel_door._panel_openings(self.frame)))
        self.frame[86:317,442:449] = (60,142,195)
        self.assertEqual(list(hotel_door._panel_openings(self.frame)), [(542,710,210)])
        self.frame[610:] = 0
        self.assertFalse(list(hotel_door._panel_openings(self.frame)))

    def test_supply_after_hook_disappears_needs_scales_and_lit_threshold(self):
        self.frame[157:174,889:909] = (200,120,80)
        self.frame[175:189,889:909] = 210
        self.frame[550:569,854:960] = (60,142,195)
        self.assertTrue(hotel_door._supply_marker(self.frame,899,202))
        self.frame[370:540,854:960] = 160
        self.assertFalse(hotel_door._supply_marker(self.frame,899,202))

    def test_overlap_of_wide_and_narrow_shop_reads_is_a_single_target(self):
        self.tracking_hud()
        self.frame[209:224,942:960] = (200,120,80)
        self.frame[225:238,942:960] = 210
        self.frame[211:220,991:1002] = (155,55,120)
        def read(frame, **kw):
            if frame.shape[0] < 200:
                return []
            x,y = (590,110) if frame.shape[1] == 1560 else (562,131)
            return [SimpleNamespace(name='补给商店', x=x,y=y,width=80,height=26)]
        self.task.ocr.side_effect = read
        track = hotel_door.DoorTrack()
        for _ in range(2):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track), ('靠近补给门','w'))
            self.assertEqual(track.door_counts,(0,1))

    def test_isolated_tier_bar_needs_both_titles_and_rejects_extra_strokes(self):
        self.words[(30,108,395,281)] = ('进度','3/8','辉煌岁月层级难度')
        self.words[(28,235,410,280)] = self.words[(30,240,290,275)] = ('辉煌岁月层级难度',)
        self.frame[248:265,251:254] = 212
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((3,8),'I'))
        self.frame[248:265,260:263] = 212
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((3,8),None))

    def test_shared_curtain_partial_panel_and_carpet(self):
        gold = (60,142,195)
        self.frame[:] = 30
        self.frame[260:270,920:974] = gold
        self.frame[260:418,969:974] = gold
        self.frame[398:418,920:974] = gold
        for kind in ('事件门','首领门','补给门'):
            self.assertTrue(hotel_door._marker(self.frame,943,223,kind))
        self.frame[:] = 30
        self.frame[416:438,824:933] = gold
        self.assertTrue(hotel_door._marker(self.frame,867,126,'首领门'))
        self.frame[300:400,810:945] = 155
        self.assertFalse(hotel_door._marker(self.frame,867,126,'首领门'))

    def test_event_interaction_requires_matching_objective_key_and_option(self):
        from src.daily_flow.modules import hotel_special as hs
        from unittest.mock import patch
        good = ['与目标交互后进行随机事件','F','开启事件','F开启事件']
        for i,wrong in enumerate(['选择一扇门','E','商店','F购买','']):
            words = good.copy()
            if wrong:
                words[i] = wrong
            with patch.object(hs,'_read',side_effect=[(word,) for word in words]):
                action = hs.event_target(self.frame,self.task)
                self.assertEqual(action,None if wrong else ('电话开启随机事件','f'))

    def test_tier_bar_in_front_of_wall_and_anonymous_high_glow(self):
        self.frame[248:265,241:288] = 0
        self.frame[248:265,251:253] = (167,229,241)
        self.frame[258:265,266] = (180,184,204)
        self.assertTrue(hotel_door.single_tier_bar(self.frame))
        self.frame[248:265,266] = (167,229,241)
        self.assertFalse(hotel_door.single_tier_bar(self.frame))
        from unittest.mock import patch
        track = hotel_door.DoorTrack(compensate=True)
        with patch.object(hotel_door,'find_near_portal',return_value=(625,145,200)):
            self.assertIsNone(track.resume_threshold(self.frame,self.task))
            self.assertFalse(track.kind)

    def test_resume_from_room_two_with_clipped_battle_icon(self):
        self.tracking_hud()
        self.words[(30,108,395,281)] = ('2/8','进度','720','辉煌岁月层级难度1')
        self.words[(28,235,410,280)] = ('辉煌岁月层级难度',)
        self.words[(30,240,290,275)] = ('辉煌岁月层级难度1',)
        self.frame[245:270,235:290] = 0
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((2,8),None))
        self.frame[248:265,251:254] = 212
        self.assertEqual(hotel_door.room_evidence(self.frame,self.task), ((2,8),'I'))
        track = hotel_door.DoorTrack(compensate=True)
        self.frame[680:810,710:820] = (60,142,195)
        self.task.ocr.side_effect = lambda frame,**kw: (
            [SimpleNamespace(name='战斗',x=390,y=36,width=50,height=22)] if frame.shape[0]==155 else [])
        read = lambda: hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track)
        track.prompt_missing = True
        self.assertIsNone(read())
        track.prompt_missing = False
        self.assertEqual(read(), ('靠近光幕','w'))
        self.assertEqual(read(), ('靠近光幕','w'))
        self.assertEqual(track.follow_portal(self.frame), ('靠近光幕','w'))
        track.begin_crossing()
        self.assertEqual(track.follow(self.frame,walking=True), ('靠近光幕','w'))
        self.frame[610:] = 0
        self.assertIsNone(track.follow(self.frame,walking=True))
        self.frame[290:325,:310] = 0
        self.assertIsNone(track.follow(self.frame,walking=True))
        track.portal = (819,717,380)
        self.assertEqual(track._portal_direction()[1], 'w')

    def test_warm_wall_is_not_a_red_battle_icon(self):
        self.task.ocr.return_value = [self.marker(960)]
        self.frame[200:220,960:980] = (35,90,160)
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))

    def test_near_left_door_uses_small_correction_and_ignores_hook(self):
        self.task.ocr.return_value = [self.marker(729),self.marker(1170,'F钩索')]
        self.assertEqual(hotel_door.door_action(self.frame,self.task), ('对准战斗门','left_small'))

    def test_battle_door_wins_over_random_event(self):
        self.task.ocr.return_value = [self.marker(783),self.marker(960,'随机事件')]
        self.assertEqual(hotel_door.door_action(self.frame,self.task), ('对准战斗门','left_small'))

    def test_far_right_door_turns_but_never_sends_hook_key(self):
        self.task.ocr.return_value = [self.marker(1530)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task), ('对准战斗门','right'))

    def test_no_prompt_or_visual_marker_stops_navigation(self):
        self.task.ocr.return_value = [SimpleNamespace(name='战斗',x=618,y=110,width=40,height=26)]
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))
        self.task.ocr.return_value = [self.marker(958)]
        self.words[(20,280,510,335)] = ('击败全部敌人',)
        self.assertFalse(hotel_door.room_prompt(self.frame,self.task))
        self.assertIsNone(hotel_door.door_action(self.frame,self.task))


    def test_ocr_miss_only_recovers_prior_battle_door_for_small_turn(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack()
        self.task.ocr.return_value = [self.marker(834)]
        self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track)[1], 'left_small')
        self.task.ocr.return_value = []
        for _ in range(2):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track)[1], 'left_small')
            self.assertEqual(track.door_stage, '局部补读找回同门')
        self.assertIsNone(hotel_door.door_action(self.frame,self.task,track=track))
        self.task.ocr.return_value = [self.marker(834)]
        self.assertIsNotNone(hotel_door.door_action(self.frame,self.task,track=track))
        centered = self.frame.copy()
        centered[:,320:] = np.roll(centered[:,320:], 62, axis=1)
        self.task.ocr.return_value = []
        self.assertIsNone(hotel_door.door_action(centered,self.task,track=track))
        self.assertTrue(track.block_search)
        self.assertEqual(track.x,896)

    def test_ocr_miss_does_not_fallback_to_other_door_or_changed_hud(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack()
        door = self.marker(834)
        self.task.ocr.return_value = [door]
        hotel_door.door_action(self.frame,self.task,track=track)
        self.task.ocr.return_value = [self.marker(1140)]
        self.assertIsNone(hotel_door.door_action(self.frame,self.task,track=track))
        self.assertTrue(track.block_search)
        self.assertEqual(track.template_reads,0)
        self.task.ocr.return_value = []
        frame = self.frame.copy()
        frame[150:180,:320] = 0
        self.assertIsNone(hotel_door.door_action(frame,self.task,track=track))


    def test_real_near_door_anchor_can_be_below_previous_105_pixel_floor(self):
        # The real frame has OCR y=98 (game client coordinates), off center.
        x, y = 892, 98
        self.frame[49:92,x-20:x] = 220
        self.frame[49:92,x:x+20] = (50,50,180)
        word = SimpleNamespace(name='战斗',x=x-340,y=y-65,width=40,height=24)
        self.task.ocr.side_effect = [[], [], [word]]
        self.assertEqual(hotel_door.door_action(self.frame,self.task),('靠近战斗门','w'))

    def test_walk_tracks_larger_scale_jump_up_to_two_steps(self):
        import cv2
        self.tracking_hud()
        self.task.ocr.return_value = [self.marker(960)]
        cv2.putText(self.frame, 'AB', (943,268), cv2.FONT_HERSHEY_SIMPLEX, .65, (255,255,255), 2)
        track = hotel_door.DoorTrack()
        action = hotel_door.door_action(self.frame,self.task,track=track)
        self.assertEqual(action, ('靠近战斗门', 'w'))
        self.assertEqual(len(track.labels), 20)
        for scale in (1.16, 1.32, 1.48, 1.64, 1.80):
            fresh = self.frame.copy()
            fresh[:,320:] = 0
            text = cv2.resize(self.frame[250:274,937:983], None, fx=scale, fy=scale)
            start = 960-text.shape[1]//2
            fresh[250:250+text.shape[0],start:start+text.shape[1]] = text
            fresh[200:220,940:980] = self.frame[200:220,940:980]
            self.assertEqual(track.follow(fresh,walking=True),action)

    def test_aim_x_shifts_left_as_door_approaches_to_clear_left_panel(self):
        far = hotel_door.aim_x_for(280)
        mid = hotel_door.aim_x_for(180)
        near = hotel_door.aim_x_for(80)
        portal = hotel_door.aim_x_for(None, portal_width=308)
        self.assertEqual(far, 932)
        self.assertLess(mid, far)
        self.assertLess(near, mid)
        self.assertLessEqual(portal, 780)
        self.assertGreaterEqual(portal, 750)

    def draw_opening(self, cx, y, width):
        left = cx - width//2
        self.frame[y:y+9, left:left+width] = (55,135,185)
        self.frame[y+2*width:y+2*width+25, left:left+width] = (60,142,195)

    def test_double_panel_without_brown_edges_can_follow_original_exit(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,691,56,'战斗门')
        self.draw_opening(732, 120, 320)
        self.assertEqual(track.follow_portal(self.frame), ('靠近战斗门','w'))
        self.assertEqual(track.follow(self.frame, walking=True), ('靠近战斗门','w'))
        self.frame[290:325,:310] = 0
        self.assertIsNone(track.follow_portal(self.frame))

    def test_portal_strafe_is_separate_from_forward_motion(self):
        track = hotel_door.DoorTrack(compensate=True)
        track.kind = '战斗门'
        for x, key in ((615, 'a'), (825, 'd')):
            track.portal = (x,718,220)
            self.assertEqual(track._portal_direction(), ('横移对准门洞', key))
            self.assertIsNone(track._portal_direction(walking=True))
        track.portal = (720,718,220)
        self.assertEqual(track._portal_direction(), ('靠近战斗门','w'))
        track.portal = (785,718,220)
        self.assertEqual(track._portal_direction(walking=True), ('靠近战斗门','w'))

    def test_split_threshold_restarts_after_stop_and_hands_off_before_label_loss(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame, 766, 55, '战斗门')
        track.close_approach = True
        self.frame[650:753,742:812] = (60,142,195)
        self.frame[676:700,659:671] = (60,142,195)
        self.assertIsNone(track.follow_portal(self.frame))  # 无门沿
        self.frame[370:750,819:823] = 45
        action = ('靠近战斗门', 'w')
        self.assertEqual(track.follow_portal(self.frame), action)
        self.assertEqual(track.portal, (738,650,210))
        self.assertEqual(track.follow_portal(self.frame), action)
        self.assertEqual(track.follow(self.frame, walking=True), action)
        self.assertTrue(track.crossing)
        track.lock(self.frame, 766, 55, '战斗门')
        with patch.object(track, '_locate', return_value=(1,766,55,1)), patch.object(
                hotel_door, '_marker', return_value=True):
            self.assertEqual(track.follow(self.frame, walking=True), action)
            self.assertTrue(track.crossing)
        self.frame[676:700,659:671] = 0
        self.assertIsNone(track.follow_portal(self.frame))  # 无左侧亮缝

    def test_stall_requires_static_textured_sides_and_threshold(self):
        from src.daily_flow.modules.hotel import _PortalMotion
        motion = _PortalMotion()
        portal = (760,650,210)
        self.assertFalse(motion.stalled(self.frame, portal, 0))
        self.assertFalse(motion.stalled(self.frame, portal, 1.2))
        self.frame[370:600,::8] = 160
        self.assertFalse(motion.stalled(self.frame, portal, 2.4))
        self.assertFalse(motion.stalled(self.frame, (760,690,210), 3.6))
        self.assertFalse(motion.stalled(self.frame, (760,690,210), 4.1))
        self.assertTrue(motion.stalled(self.frame, (760,690,210), 4.8))
        track = hotel_door.DoorTrack(compensate=True)
        track.kind = '战斗门'
        track.portal = portal
        self.assertEqual(track._portal_direction()[1], 'w')
        track.correct_stall = True
        self.assertEqual(track._portal_direction()[1], 'd')
        track.portal = (720,650,210)
        self.assertEqual(track._portal_direction()[1], 'w')

    def test_aligned_floor_glow_crosses_after_marker_leaves_top(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,775,58,'战斗门')
        track.close_approach = True
        self.frame[667:800,722:827] = (60,142,195)
        with patch.object(track,'_locate',return_value=None), patch.object(hotel_door,'monotonic',return_value=10):
            self.assertEqual(track.follow(self.frame,walking=True), ('靠近战斗门','w'))
            self.assertEqual(track.portal, (774,667,210))
            self.assertTrue(track.crossing)
            track.begin_crossing()
            rival = self.frame.copy()
            rival[667:800,1122:1227] = (60,142,195)
            self.assertIsNone(track.follow(rival, walking=True))
            self.assertEqual(track.reason, '门槛不唯一')
        self.frame[610:980] = 0
        with patch.object(hotel_door,'monotonic',return_value=10.7):
            self.assertIsNone(track.follow(self.frame,walking=True))
            changed = self.frame.copy()
            changed[290:325,:310] = 0
            self.assertIsNone(track.follow(changed,walking=True))
        with patch.object(hotel_door,'monotonic',return_value=10.86):
            self.assertIsNone(track.follow(self.frame,walking=True))

    def test_floor_glow_requires_near_lock_dark_sides_and_single_target(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,775,58,'战斗门')
        self.frame[667:800,722:827] = (60,142,195)
        self.assertIsNone(track.follow_portal(self.frame))
        track.close_approach = True
        self.frame[667:800,832:882] = 150
        self.assertIsNone(track.follow_portal(self.frame))
        self.frame[667:800,832:882] = 0
        self.frame[667:800,1100:1205] = (60,142,195)
        self.assertIsNone(track.follow_portal(self.frame))
        self.frame[667:800,1100:1205] = 0
        self.assertEqual(track.follow_portal(self.frame), ('靠近战斗门','w'))
        self.assertFalse(track.crossing)
        self.assertEqual(track.follow(self.frame,walking=True), ('靠近战斗门','w'))
        self.assertTrue(track.crossing)

    def test_fragmented_light_needs_tall_edge_and_two_separate_patches(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,683,59,'战斗门')
        track.close_approach = True
        self.frame[336:610,505:515] = (38,90,132)
        self.frame[769:807,565:578] = (60,142,195)
        self.assertIsNone(track.follow_portal(self.frame))
        self.frame[816:852,626:639] = (60,142,195)
        self.assertEqual(track.follow_portal(self.frame), ('横移对准门洞','a'))
        self.assertIsNone(track.follow(self.frame,walking=True))
        self.task.ocr.return_value = []
        with patch.object(track, '_locate', side_effect=AssertionError('门槛坐标不能用作门标')):
            self.assertIsNone(hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track))
        self.frame[336:610,505:515] = 0
        self.assertIsNone(track.follow_portal(self.frame))

    def test_walking_marker_hands_off_to_threshold_without_extending_deadline(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,721,55,'战斗门')
        track.close_approach = True
        self.frame[394:486,572:582] = (38,90,132)
        self.frame[656:754,738:777] = (60,142,195)
        with patch.object(track,'_locate',return_value=None), patch.object(hotel_door,'monotonic',return_value=1):
            self.assertEqual(track.follow(self.frame,walking=True), ('靠近战斗门','w'))
            self.assertEqual(track.portal,(677,656,200))
        with patch.object(hotel_door,'monotonic',return_value=3.3):
            self.assertIsNone(track.follow(self.frame,walking=True))
        track.portal = None
        track.x, track.y = 721,55
        self.frame[394:486,1040:1050] = (38,90,132)
        self.frame[656:754,1206:1245] = (60,142,195)
        with patch.object(track,'_locate',return_value=None):
            self.assertIsNone(track.follow(self.frame,walking=True))
        self.frame[290:325,:310] = 0
        self.assertIsNone(track.follow(self.frame,walking=True))

    def test_lit_floor_below_threshold_is_not_a_door_panel(self):
        self.frame[394:486,572:582] = (38,90,132)
        self.frame[656:754,738:777] = (60,142,195)
        self.frame[625:810,512:562] = 150
        self.assertEqual(list(hotel_door._threshold_openings(self.frame)), [(677,656,200)])
        self.frame[445:625,512:562] = 150
        self.assertEqual(list(hotel_door._threshold_openings(self.frame)), [])

    def test_split_door_occluded_top_and_floor_at_room_two(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,719,63,'战斗门')
        self.frame[379:517,550:558] = (38,90,132)
        self.frame[706:814,646:676] = (60,142,195)
        self.frame[718:839,714:773] = (60,142,195)
        self.assertIsNone(track.follow_portal(self.frame))  # 未靠近时不能只凭地面金光起步
        track.close_approach = True
        track.portal = (675,182,183)
        track.x, track.y = track.portal[:2]
        for _ in range(3):
            self.assertEqual(track.follow_portal(self.frame), ('靠近战斗门','w'))
        self.assertEqual(track.portal, (663,718,219))
        self.assertEqual(track.follow(self.frame, walking=True), ('靠近战斗门','w'))
        self.frame[379:517,550:558] = 0
        self.assertIsNone(track.follow(self.frame, walking=True))
        self.assertIsNone(track.follow_portal(self.frame))
        self.frame[379:517,550:558] = (38,90,132)
        self.frame[445:805,778:828] = 140
        self.assertIsNone(track.follow_portal(self.frame))
        self.frame[445:805,778:828] = 0
        self.frame[610:980] = 0
        self.assertIsNone(track.follow_portal(self.frame))

    def test_wrong_or_ambiguous_portal_never_takes_over(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame,691,56,'补给门')
        self.draw_opening(1130,120,270)
        self.assertIsNone(track.follow_portal(self.frame))
        self.draw_opening(710,120,270)
        self.assertIsNone(track.follow_portal(self.frame))
        self.assertEqual(track.x,691)

    def test_left_battle_label_survives_pre_turn_recheck(self):
        self.tracking_hud()
        word = self.marker(336)
        word.x = 336-240-20
        self.task.ocr.side_effect = lambda frame,**kw: [word] if frame.shape[:2] == (360,380) else []
        track = hotel_door.DoorTrack(compensate=True)
        for _ in range(2):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track),
                             ('对准战斗门','left'))
        self.assertEqual(track.follow(self.frame), ('对准战斗门','left'))

    def test_left_curtain_needs_independent_marks_and_unique_base(self):
        self.frame[444:455,299:373] = (60,142,195)
        self.assertIsNone(hotel_door.left_curtain(self.frame))
        for y in (349,380,420):
            self.frame[y:y+12,330:336] = (60,142,195)
        self.assertEqual(hotel_door.left_curtain(self.frame), (336,444))
        self.frame[:,499:573] = self.frame[:,299:373]
        self.assertIsNone(hotel_door.left_curtain(self.frame))

    def test_left_supply_curtain_needs_label_and_stable_room(self):
        import cv2
        self.tracking_hud()
        self.frame[290:325,:310] = 0
        self.frame[450:457,370:425] = (60,142,195)
        cv2.putText(self.frame,'S', (385,290), cv2.FONT_HERSHEY_SIMPLEX,.65,(255,255,255),2)
        self.task.ocr.side_effect = lambda frame, **kw: (
            [SimpleNamespace(name='补给商店',x=30,y=130,width=80,height=24)]
            if frame.shape[:2] == (360,1560) else [])
        track = hotel_door.DoorTrack(compensate=True)
        track.prompt_missing = True
        self.assertIsNone(hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track))
        for y in (360,392,426):
            self.frame[y:y+17,385:390] = (60,142,195)
        for _ in range(2):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,verified_prompt=True,track=track),
                             ('对准补给门','left'))
        self.frame[145:185,:180] = 0
        self.assertIsNone(track.follow(self.frame))

    def test_other_exit_requires_matching_text_and_visible_door(self):
        import cv2
        for label, kind in [('随机事件','事件门'),('首领战斗','首领门'),('补给商店','补给门')]:
            with self.subTest(label=label):
                self.frame[:] = 0
                self.tracking_hud()
                self.task.ocr.side_effect = lambda frame, **kw: (
                    [SimpleNamespace(name=label,x=600,y=110,width=80,height=24)]
                    if frame.shape[1] == 1560 and frame.shape[0] == 360 else [])
                cv2.putText(self.frame,'S', (950,268), cv2.FONT_HERSHEY_SIMPLEX,.65,(255,255,255),2)
                track = hotel_door.DoorTrack()
                self.assertIsNone(hotel_door.door_action(self.frame,self.task,track=track))
                self.draw_opening(960,294,98)
                if kind == '补给门':
                    merchant = hotel_door.DoorTrack()
                    merchant.in_shop_room = True
                    self.assertIsNone(hotel_door.door_action(self.frame,self.task,track=merchant))
                    self.assertEqual(merchant.door_counts, (0,0))
                for _ in range(2):
                    self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track),
                                     ('靠近'+kind, 'w'))
                self.frame[460:] = 0
                self.assertIsNone(track.follow(self.frame,walking=True))

    def test_two_distinct_supply_doors_lock_nearest_even_if_order_changes(self):
        self.tracking_hud()
        self.draw_opening(956, 310, 90)
        self.draw_opening(1340, 310, 90)
        words = [self.marker(x,'补给商店') for x in (1340,956)]
        self.task.ocr.side_effect = lambda frame,**kw: words if frame.shape[0]==360 else []
        track = hotel_door.DoorTrack()
        for _ in range(2):
            self.assertEqual(hotel_door.door_action(self.frame,self.task,track=track), ('靠近补给门','w'))
            self.assertEqual(track.x,956)
            words.reverse()

    def test_follow_portal_detects_glowing_near_door_and_steers_right_past_panel(self):
        self.tracking_hud()
        # 构造贴脸右侧金色光幕（中心 1130，宽 300）：顶部亮沿 + 双侧木框 + 底部金色光雾
        self.frame[72:96, 980:1280] = (60, 110, 155)
        self.frame[120:260, 950:980] = self.frame[120:260, 1280:1310] = (20, 45, 115)
        self.frame[480:820, 1000:1260] = (80, 145, 190)
        portal = hotel_door.find_near_portal(self.frame)
        self.assertIsNotNone(portal)
        self.assertAlmostEqual(portal[0], 1130, delta=15)
        track = hotel_door.DoorTrack()
        # 光幕偏右 (1130 vs target ~765) -> 应要求向右转对准光幕
        self.assertEqual(track.follow_portal(self.frame), ('对准近门光幕', 'right_small'))
        # 把整扇光幕左移到人物正前方 (~765) -> 应直接下发前进 'w'
        centered = self.frame.copy()
        centered[:, 320:] = np.roll(centered[:, 320:], -365, axis=1)
        self.assertEqual(track.follow_portal(centered), ('靠近战斗门', 'w'))
        self.assertIsNone(track.follow_portal(np.maximum(centered, self.frame)))

    def test_oblique_single_leaf_door_mirror_symmetry_excludes_leaf(self):
        # 构造带真实暗门扇与金色竖框边的单开门（左右完全镜像）：
        # 左门扇占 x=210..275，真实通行门槛在 x=280..370，金色右竖框在 x=370..378。
        def make_left_corner():
            f = np.full((1080, 1920, 3), 95, dtype=np.uint8)
            f[340:780, 210:276] = 28      # 突出暗门扇
            f[420:670, 280:370] = 48      # 门洞内部暗腔
            f[680:780, 280:370] = (55, 145, 205)  # 门槛金色光雾
            f[788:835, 280:370] = 65      # 门槛下阴影
            f[360:680, 370:378] = (45, 118, 170)  # 右侧金色门框竖边
            return f

        left_frame = make_left_corner()
        right_frame = np.ascontiguousarray(left_frame[:, ::-1, :])

        left_openings = list(hotel_door._oblique_openings(left_frame, hint=(325, 680, 200)))
        right_openings = list(hotel_door._oblique_openings(right_frame, hint=(1920 - 325, 680, 200)))
        self.assertEqual(len(left_openings), 1)
        self.assertEqual(len(right_openings), 1)
        lx, ly, _ = left_openings[0]
        rx, ry, _ = right_openings[0]
        # 中心必须落在真实通行通道 [280, 370] 内（避开门扇 [210, 276]），且左右严格镜像。
        self.assertTrue(295 <= lx <= 360, f'left cx={lx} should exclude leaf')
        self.assertAlmostEqual(lx + rx, 1920, delta=4)
        self.assertEqual(ly, ry)

        # 单独一条孤立金线（无门槛光雾/暗洞）不能误判为门洞。
        bare_line = np.full((1080, 1920, 3), 95, dtype=np.uint8)
        bare_line[360:680, 370:378] = (45, 118, 170)
        self.assertEqual(list(hotel_door._oblique_openings(bare_line)), [])

    def test_oblique_double_leaf_door_and_competing_rejection(self):
        def draw_double(f, cx, open_w=110):
            l, r = cx - open_w // 2, cx + open_w // 2
            f[360:780, l - 60:l - 4] = 24
            f[360:780, r + 4:r + 60] = 24
            f[420:670, l:r] = 48
            f[680:780, l:r] = (55, 145, 205)
            f[788:835, l:r] = 65

        for cx in (360, 1560):
            with self.subTest(cx=cx):
                f = np.full((1080, 1920, 3), 95, dtype=np.uint8)
                draw_double(f, cx)
                portal = hotel_door.find_near_portal(f, threshold=True, hint=(cx, 680, 200))
                self.assertIsNotNone(portal)
                self.assertAlmostEqual(portal[0], cx, delta=12)

        # 同一视野内出现两扇相距 >90px 的斜角双开门时，必须拒判为不唯一。
        f_two = np.full((1080, 1920, 3), 95, dtype=np.uint8)
        draw_double(f_two, 520)
        draw_double(f_two, 860)
        self.assertIsNone(hotel_door.find_near_portal(f_two, threshold=True))

    def test_symmetric_side_curtain_clues_left_right_and_ambiguous(self):
        left = np.zeros((1080, 1920, 3), dtype=np.uint8)
        left[444:455, 299:373] = (60, 142, 195)
        for y in (349, 380, 420):
            left[y:y + 12, 330:336] = (60, 142, 195)
        right = np.ascontiguousarray(left[:, ::-1, :])

        self.assertEqual(hotel_door.side_curtain(left), ('left', (336, 444)))
        side, pt = hotel_door.side_curtain(right)
        self.assertEqual(side, 'right')
        self.assertAlmostEqual(pt[0], 1920 - 336, delta=2)
        self.assertEqual(pt[1], 444)
        # 左右两侧同时出现光幕线索时不猜方向。
        both = np.maximum(left, right)
        self.assertIsNone(hotel_door.side_curtain(both))

    def test_predicted_hint_and_oblique_resume_threshold(self):
        track = hotel_door.DoorTrack(compensate=True)
        track.kind = '战斗门'
        track.close_approach = True
        track.portal = (420, 680, 210)
        track.last_turn_px = -120  # 左转使目标右移 +120px
        self.assertEqual(track.predicted_hint(), (540, 680, 210))
        track.last_turn_px = 120   # 右转使目标左移 -120px
        self.assertEqual(track.predicted_hint(), (300, 680, 210))

        # 近门斜角接手（门槛 y>=610，左右偏心位置均可接手并给出对准动作而非盲按 W）
        for cx, expect_dir in ((420, 'left_small'), (1480, 'right_small')):
            with self.subTest(cx=cx):
                t = hotel_door.DoorTrack(compensate=True)
                self.tracking_hud()
                with patch.object(hotel_door, 'find_near_portal', return_value=(cx, 680, 210)):
                    act = t.resume_threshold(self.frame, self.task)
                    self.assertEqual(act, ('对准近门光幕', expect_dir))

    def test_battle_icon_above_blue_hourglass_is_rejected_as_battle_door(self):
        # 场景 4：同样显示双剑图标与「战斗」字样，下方是蓝色沙漏时绝不能识别成战斗门；
        # 移走蓝色沙漏（对应真实战斗门）后才允许识别成战斗门。
        self.tracking_hud()
        self.task.ocr.return_value = [self.marker(958)]
        # 在「战斗」图标正下方绘制蓝色发光沙漏
        self.frame[350:610, 915:1005] = (230, 200, 145)
        self.assertTrue(hotel_door._hourglass_below(self.frame, 958, 250))
        self.assertIsNone(hotel_door.door_action(self.frame, self.task, verified_prompt=True))
        # 移除蓝沙漏后恢复为真实战斗门识别
        self.frame[350:610, 915:1005] = 0
        self.assertFalse(hotel_door._hourglass_below(self.frame, 958, 250))
        self.assertEqual(hotel_door.door_action(self.frame, self.task, verified_prompt=True), ('靠近战斗门', 'w'))

    def test_post_reverse_relocks_same_single_door_lower_in_corridor_but_rejects_rivals(self):
        self.tracking_hud()
        track = hotel_door.DoorTrack(compensate=True)
        # 原锁定门在近门顶部 (902, 73)
        track.lock(self.frame, 902, 73, '战斗门')
        track.close_approach = True
        track.post_reverse = True
        # 短退后同一扇战斗门回到较下方 (920, 250)，且全图唯一 -> 允许重新锁定原门
        self.task.ocr.return_value = [self.marker(920)]
        act = hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track)
        self.assertEqual(act, ('靠近战斗门', 'w'))
        self.assertEqual(track.door_stage, '短退后重新锁定原门')
        self.assertFalse(track.post_reverse)

        # 若同时出现第二扇竞争门，即使在 post_reverse 也绝不重锁切门
        track.lock(self.frame, 902, 73, '战斗门')
        track.close_approach = True
        track.post_reverse = True
        self.task.ocr.return_value = [self.marker(920), self.marker(1320)]
        self.assertIsNone(hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track))
        self.assertTrue(track.block_search)

    @staticmethod
    def _draw_brick_wall(frame, x0, x1, y0=0, y1=880):
        """绘制带横竖砖缝纹理与暖色壁灯光晕的砖墙，用于防误识别回归测试。"""
        frame[y0:y1, x0:x1] = (46, 72, 108)
        for y in range(y0, y1, 36):
            frame[y:min(y1, y + 4), x0:x1] = (22, 34, 52)
            offset = 0 if ((y - y0) // 36) % 2 == 0 else 44
            for x in range(x0 + offset, x1, 88):
                frame[y:min(y1, y + 36), x:min(x1, x + 4)] = (22, 34, 52)
        # 顶中部暖色壁灯及下方照亮墙面
        lamp_x = (x0 + x1) // 2
        if x0 + 120 < lamp_x < x1 - 120:
            frame[55:115, lamp_x - 28:lamp_x + 28] = (175, 225, 250)
            frame[115:360, lamp_x - 160:lamp_x + 160] = np.clip(
                frame[115:360, lamp_x - 160:lamp_x + 160].astype(np.int16) + np.array([14, 30, 46]),
                0, 255,
            ).astype(np.uint8)

    @staticmethod
    def _draw_fiery_avatar_hair(frame, x0=460, x1=910, y0=560, y1=1075):
        """绘制类似灰姑娘烈焰橙红色发光长发/衣摆（高 R-G 且纵向延展至底边）。"""
        frame[y0:y1, x0:x1] = (78, 156, 247)
        frame[y0 + 30:y1, x0 + 40:x1 - 40] = (55, 138, 250)

    def test_fiery_avatar_hair_and_warm_brick_wall_never_trigger_portal_or_right_drift(self):
        """暖色壁灯砖墙 + 角色烈焰橙红特效绝不能触发光幕/门槛/斜角/壁灯门洞检测。"""
        self._draw_brick_wall(self.frame, 200, 1750)
        self._draw_fiery_avatar_hair(self.frame, 460, 910, 560, 1075)
        self.tracking_hud()

        self.assertIsNone(hotel_door._lit_portal(self.frame, 826))
        self.assertEqual(list(hotel_door._floor_portals(self.frame)), [])
        self.assertEqual(list(hotel_door._threshold_openings(self.frame)), [])
        self.assertEqual(list(hotel_door._oblique_openings(self.frame, hint=(826, 125, 210))), [])
        self.assertEqual(list(hotel_door._upper_frame_openings(self.frame)), [])
        self.assertIsNone(hotel_door.find_near_portal(self.frame, threshold=True, allow_upper_frame=True))

    def test_upper_frame_recovers_occluded_left_and_right_offset_doors_symmetrically(self):
        """下半门槛被角色特效遮挡时，左右偏门（含单开门/双开门结构）均可由上半门框恢复转向且禁止撞墙。"""
        base = np.zeros((1080, 1920, 3), dtype=np.uint8)
        # 右侧暖色砖墙（x=700..1860），左侧打开的木门扇（x=0..295，带门扇立挺/木框亮沿）
        self._draw_brick_wall(base, 700, 1860, 0, 920)
        base[:920, :295] = (28, 46, 76)
        for x in range(40, 280, 45):
            base[:920, x:x + 8] = (12, 20, 36)
            base[:920, x + 8:x + 14] = (58, 86, 126)
        base[:920, 276:298] = (52, 82, 122)
        # 左侧真实门洞：木门楣 y=40..92 + 深暗平滑内部空间 x=298..648 + 右侧木门框 x=648..700
        base[40:92, 290:700] = (46, 76, 118)
        base[92:560, 298:648] = (24, 27, 31)
        base[92:680, 648:700] = (46, 74, 114)
        # 下半门槛完全被烈焰长发遮挡
        self._draw_fiery_avatar_hair(base, 260, 880, 560, 1075)
        mirror = np.ascontiguousarray(base[:, ::-1, :])

        for side_name, img, drifted_x, expect_dir in (
            ('left_door', base, 826, 'left_small'),
            ('right_door_mirror', mirror, 1920 - 826, 'right_small'),
        ):
            with self.subTest(side=side_name):
                self.frame = img.copy()
                self.tracking_hud()
                uppers = list(hotel_door._upper_frame_openings(self.frame))
                self.assertEqual(len(uppers), 1)
                cx = uppers[0][0]
                if side_name == 'left_door':
                    self.assertLess(cx, 600)
                else:
                    self.assertGreater(cx, 1320)

                # 即使原门锁定已漂移到砖墙侧，仍能通过上半门框宽域重定位并朝门洞方向轻转，禁止朝墙按 D/A/W。
                t = hotel_door.DoorTrack(compensate=True)
                t.kind = '补给门'
                t.x, t.y = drifted_x, 125
                t.close_approach = True
                t.portal = (drifted_x, 125, 210)
                t.portal_confidence = 1
                t.portal_source = 'lit_portal'
                act = t.follow_portal(self.frame)
                self.assertEqual(act, ('对准近门光幕', expect_dir))
                self.assertEqual(t.portal_source, 'upper_frame')
                self.assertIsNotNone(t.frame_box)
                self.assertIn('宽域重定位', t.target_change)

                # 全新接手（无原门锁）同样通过 resume_threshold 朝真实门洞转向
                t2 = hotel_door.DoorTrack(compensate=True)
                self.assertEqual(t2.resume_threshold(self.frame, self.task), ('对准近门光幕', expect_dir))

    def test_high_confidence_lintel_not_overwritten_by_low_confidence_threshold_or_single_frame_flip(self):
        """区分门楣与门槛参照系：高可信门框不被低可信门槛覆盖；跨参照单帧变向必须先复核。"""
        self.tracking_hud()
        # 1. 同帧既有高可信门框 (816,240,232) 又有低可信地面门槛 (850,637,210)：保留门框并同时记录门槛位置
        with (
            patch.object(hotel_door, '_portal', side_effect=lambda f, cx, top: (816, 240, 232) if (cx, top) == (840, 240) else None),
            patch.object(hotel_door, '_gold_openings', return_value=iter(())),
            patch.object(hotel_door, '_floor_portals', return_value=iter([(850, 637, 210)])),
            patch.object(hotel_door, '_threshold_openings', return_value=iter(())),
        ):
            # 在门框底部放有效黄光雾使 _portal 通道通过
            self.frame[520:850, 720:910] = (60, 145, 200)
            portal = hotel_door.find_near_portal(self.frame, threshold=True)
            detail = hotel_door.last_portal_detail()
        self.assertEqual(portal, (816, 240, 232))
        self.assertEqual(detail['ref_type'], 'lintel')
        self.assertEqual(detail['source'], 'frame_portal')
        self.assertEqual(detail['threshold_pos'], (850, 637, 210))
        self.assertIsNotNone(detail['frame_box'])

        # 2. DoorTrack 已锁定高可信门框 (816,240,232)->w；下一帧突发低可信门槛 (850,637,210)->d 时，单帧拒收且不改坐标
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame, 816, 120, '补给门')
        track.close_approach = True
        track.portal = (816, 240, 232)
        track.portal_ref_type = 'lintel'
        track.portal_confidence = 4
        track.portal_source = 'frame_portal'
        track.x, track.y = 816, 240

        def fake_low_conf(*a, **kw):
            hotel_door._set_portal_meta(
                portal=(850, 637, 210), source='floor_portal', ref_type='threshold',
                confidence=2, threshold_pos=(850, 637, 210), evidence='地面光雾',
            )
            return (850, 637, 210)

        with patch.object(hotel_door, 'find_near_portal', side_effect=fake_low_conf):
            self.assertIsNone(track.follow_portal(self.frame))
            self.assertEqual(track.portal, (816, 240, 232))
            self.assertEqual(track.x, 816)
            self.assertIn('拒绝单帧覆盖', track.reject_reason)
            # 连续第二帧一致确认后才允许切换
            self.assertEqual(track.follow_portal(self.frame), ('横移对准门洞', 'd'))
            self.assertEqual(track.portal, (850, 637, 210))

    def test_grapple_occluded_supply_and_other_doors_require_strong_visual_and_reject_merchant_or_hook(self):
        """钩索遮挡下的单字错识/缺字/分框须结合强视觉门洞核验，绝不误认房内商人或孤立钩索。"""
        self.tracking_hud()

        def make_word(txt, x, y=289, w=88, h=28, conf=0.91):
            return SimpleNamespace(name=txt, x=x - 320 - w // 2, y=y - 140, width=w, height=h, confidence=conf)

        # 1. 孤立钩索提示绝不触发任何门标或 F 交互
        self.task.ocr.side_effect = lambda frame, **kw: [make_word('F钩索', 1450, 216, 70)] if frame.shape[:2] == (360, 1560) else []
        self.assertIsNone(hotel_door.door_action(self.frame, self.task, verified_prompt=True))

        # 2. 单字错识（「补名商店」「补绍商店」）、缺字（「补商店」「补给店」）与分框（「补给」+「商店」）：
        #    无视觉门洞结构（类似房内商人）时全部拒绝；具备强视觉门洞结构时正确识别为补给门并记录 OCR 证据。
        variants = (
            [make_word('补名商店', 1460)],
            [make_word('补绍商店', 1460)],
            [make_word('补商店', 1460)],
            [make_word('补给店', 1460)],
            [make_word('补给', 1435, w=42), make_word('商店', 1485, w=42)],
        )
        for words in variants:
            with self.subTest(words=[w.name for w in words]):
                self.task.ocr.side_effect = lambda frame, ws=words, **kw: ws if frame.shape[:2] == (360, 1560) else []
                # 无视觉结构（如房内商人）-> 必须拒绝
                with (
                    patch.object(hotel_door, '_supply_marker', return_value=False),
                    patch.object(hotel_door, '_curtain_under_label', return_value=False),
                    patch.object(hotel_door, '_opening_under_label', return_value=False),
                    patch.object(hotel_door, '_lit_portal', return_value=None),
                ):
                    self.assertIsNone(hotel_door.door_action(self.frame, self.task, verified_prompt=True))
                # 仅有 _supply_marker 但无门洞光幕结构 -> 容错路径仍拒绝
                with (
                    patch.object(hotel_door, '_supply_marker', return_value=True),
                    patch.object(hotel_door, '_curtain_under_label', return_value=False),
                    patch.object(hotel_door, '_opening_under_label', return_value=False),
                    patch.object(hotel_door, '_lit_portal', return_value=None),
                ):
                    self.assertIsNone(hotel_door.door_action(self.frame, self.task, verified_prompt=True))
                # 同时具备补给门图标与门洞光幕结构 -> 通过核验
                track = hotel_door.DoorTrack(compensate=True)
                with (
                    patch.object(hotel_door, '_supply_marker', return_value=True),
                    patch.object(hotel_door, '_curtain_under_label', return_value=True),
                ):
                    act = hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track)
                self.assertEqual(act, ('对准补给门', 'right'))
                self.assertTrue(track.ocr_evidence)

    def test_universal_template_refresh_recovers_all_door_types_and_preserves_origin_without_switching_doors(self):
        """全部门型旧模板失配时，同房唯一可靠目标连续两帧复核后刷新模板并保留原始锁定坐标；有竞争门绝不刷新切门。"""
        self.tracking_hud()
        for kind, text in (('补给门', '补给商店'), ('战斗门', '战斗'), ('精英门', '精英战斗'), ('事件门', '随机事件')):
            with self.subTest(kind=kind):
                stale_frame = self.frame.copy()
                stale_frame[250:320, 1430:1515] = 20
                stale_frame[286:310, 1450:1495:4] = 240
                track = hotel_door.DoorTrack(compensate=True)
                track.lock(stale_frame, 1472, 286, kind)

                live_frame = self.frame.copy()
                live_frame[286:310, 1435:1485] = 190
                word = SimpleNamespace(name=text, x=1460 - 320 - 40, y=289 - 140, width=80, height=28, confidence=0.92)
                self.task.ocr.side_effect = lambda frame, w=word, **kw: [w] if frame.shape[:2] == (360, 1560) else []
                with (
                    patch.object(hotel_door, '_marker', return_value=True),
                    patch.object(hotel_door, '_supply_marker', return_value=True),
                ):
                    # 第 1 帧失配：只记录候选并复核，不直接移动
                    self.assertIsNone(hotel_door.door_action(live_frame, self.task, verified_prompt=True, track=track))
                    self.assertEqual(track.door_stage, '旧模板失配，复核同门重采样')
                    self.assertEqual(track.last_candidate, (1460, 289))
                    # 若此时出现第二扇竞争门 -> 绝不刷新或切门
                    rival = SimpleNamespace(name=text, x=620 - 320 - 40, y=289 - 140, width=80, height=28, confidence=0.92)
                    self.task.ocr.side_effect = lambda frame, w=word, r=rival, **kw: [w, r] if frame.shape[:2] == (360, 1560) else []
                    self.assertIsNone(hotel_door.door_action(live_frame, self.task, verified_prompt=True, track=track))
                    self.assertEqual(track.refresh_count, 0)
                    # 回到唯一门第 1+2 帧 -> 刷新模板并保留 origin_x=1472
                    self.task.ocr.side_effect = lambda frame, w=word, **kw: [w] if frame.shape[:2] == (360, 1560) else []
                    self.assertIsNone(hotel_door.door_action(live_frame, self.task, verified_prompt=True, track=track))
                    act = hotel_door.door_action(live_frame, self.task, verified_prompt=True, track=track)
                    self.assertEqual(act, ('对准' + kind, 'right'))
                    self.assertEqual(track.door_stage, '同门模板已刷新')
                    self.assertEqual((track.origin_x, track.origin_y), (1472, 286))
                    self.assertEqual((track.x, track.y), (1460, 289))
                    self.assertEqual(track.refresh_count, 1)

    def test_large_turn_shift_expands_local_search_window_to_follow_same_door(self):
        """大角度转向使门标水平位移 ~200px 时，按转向预期位移扩大局部搜索窗，立即续跟同一扇门。"""
        self.tracking_hud()
        # 在 (1670, 275) 绘制清晰门标文本并锁定，再模拟右转后同门移到 (1472, 286)
        self.frame[275:299, 1648:1692] = 20
        self.frame[280:294, 1656:1684:5] = 230
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame, 1670, 275, '补给门')
        track.note_turn_shift(-198)

        shifted = self.frame.copy()
        shifted[275:299, 1648:1692] = 0
        shifted[286:310, 1450:1494] = 20
        shifted[291:305, 1458:1486:5] = 230
        word = SimpleNamespace(name='补给商店', x=1472 - 320 - 40, y=286 - 140, width=80, height=28, confidence=0.90)
        self.task.ocr.side_effect = lambda frame, **kw: [word] if frame.shape[:2] == (360, 1560) else []
        with patch.object(hotel_door, '_marker', return_value=True), patch.object(hotel_door, '_supply_marker', return_value=True):
            act = hotel_door.door_action(shifted, self.task, verified_prompt=True, track=track)
        self.assertEqual(act, ('对准补给门', 'right'))
        self.assertEqual(track.door_stage, '同一门已续跟')
        self.assertEqual(track.last_turn_dx, 0)

    def test_same_axis_unique_original_label_not_competing_and_recovers_safely(self):
        """beta.9: 近门短退后唯一同型同轴原门标不计为竞争门；门洞暂失时可恢复对齐，但禁止无开口盲按 W。"""
        self.tracking_hud()
        # 1) 同型同轴唯一原门标 + 偏离中心 -> follow_portal 失败时恢复原门标并输出对齐转向
        track = hotel_door.DoorTrack(compensate=True)
        track.lock(self.frame, 856, 766, '战斗门')
        track.portal = (856, 766, 380)
        track.close_approach = True
        word_off = SimpleNamespace(name='战斗', x=730 - 320 - 30, y=68 - 65, width=60, height=28, confidence=1.0)
        self.task.ocr.side_effect = lambda frame, **kw: [word_off] if frame.shape[:2] == (165, 1560) else []
        with (
            patch.object(hotel_door, '_battle_marker', return_value=True),
            patch.object(hotel_door.DoorTrack, 'follow_portal', return_value=None),
        ):
            act = hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track)
        self.assertEqual(act, ('对准战斗门', 'left_small'))
        self.assertFalse(track.block_search)
        self.assertEqual(track.same_door_label, (730, 68))
        self.assertEqual(track.door_stage, '同轴原门标恢复对齐')

        # 2) 同型同轴唯一原门标 + 已居中，但下方无实际可通行开口 -> 禁止盲按 W
        track2 = hotel_door.DoorTrack(compensate=True)
        track2.lock(self.frame, 816, 766, '战斗门')
        track2.portal = (856, 766, 380)
        track2.close_approach = True
        word_mid = SimpleNamespace(name='战斗', x=816 - 320 - 30, y=68 - 65, width=60, height=28, confidence=1.0)
        self.task.ocr.side_effect = lambda frame, **kw: [word_mid] if frame.shape[:2] == (165, 1560) else []
        with (
            patch.object(hotel_door, '_battle_marker', return_value=True),
            patch.object(hotel_door.DoorTrack, 'follow_portal', return_value=None),
            patch.object(hotel_door, '_structural_opening_below', return_value=None),
        ):
            act2 = hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track2)
        self.assertIsNone(act2)
        self.assertFalse(track2.block_search)
        self.assertEqual(track2.same_door_label, (816, 68))
        self.assertIn('禁止盲按W', track2.reject_reason)

        # 3) 同型同轴唯一原门标 + 已居中 + 下方核实到实际可通行开口 -> 放行前进 W
        track3 = hotel_door.DoorTrack(compensate=True)
        track3.lock(self.frame, 816, 766, '战斗门')
        track3.portal = (856, 766, 380)
        track3.close_approach = True
        with (
            patch.object(hotel_door, '_battle_marker', return_value=True),
            patch.object(hotel_door.DoorTrack, 'follow_portal', return_value=None),
            patch.object(hotel_door, '_structural_opening_below', return_value=(850, 160, 260)),
        ):
            act3 = hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track3)
        self.assertEqual(act3, ('靠近战斗门', 'w'))
        self.assertFalse(track3.block_search)
        self.assertEqual(track3.door_stage, '同轴原门标核实开口前进')

        # 4) 场上同时存在第二扇竞争门 -> 保持 block_search=True 与停手保护
        track4 = hotel_door.DoorTrack(compensate=True)
        track4.lock(self.frame, 856, 766, '战斗门')
        track4.portal = (856, 766, 380)
        track4.close_approach = True
        rival = SimpleNamespace(name='战斗', x=1380 - 320 - 30, y=120 - 65, width=60, height=28, confidence=1.0)
        self.task.ocr.side_effect = lambda frame, **kw: [word_mid, rival] if frame.shape[:2] == (165, 1560) else []
        with patch.object(hotel_door, '_battle_marker', return_value=True):
            act4 = hotel_door.door_action(self.frame, self.task, verified_prompt=True, track=track4)
        self.assertIsNone(act4)
        self.assertTrue(track4.block_search)
        self.assertIsNone(track4.same_door_label)

    def test_geometric_white_arch_double_door_symmetry_and_false_wall_rejection(self):
        """beta.9: 材质无关通用门框识别兼容白色石膏拱门+暗双开门+柔和走廊光雾，并排除壁纸墙板与砖墙火焰。"""
        def make_white_arch_scene():
            f = np.full((1080, 1920, 3), (52, 56, 60), dtype=np.uint8)
            # 右侧添加壁纸暗墙板凹槽（通顶无水平门楣下降沿、无门下光雾）——绝不能误认
            f[0:560, 1340:1580] = (44, 48, 52)
            # 白色石膏拱门框（中性灰白，无棕色木框色差）
            f[70:120, 680:1030] = (175, 178, 182)
            f[120:760, 650:710] = (165, 168, 172)
            f[120:760, 1000:1060] = (165, 168, 172)
            # 敞开暗色双开门内洞腔（低纹理深暗）
            f[120:540, 710:1000] = (28, 32, 36)
            # 门内亮走廊与柔和金色门槛光雾（低 R-G，非高饱和角色火焰）
            f[540:780, 725:985] = (92, 138, 166)
            # 模拟角色烈焰特效遮挡左侧部分区域（高 R-G）
            self._draw_fiery_avatar_hair(f, x0=540, x1=790, y0=560, y1=1060)
            return f

        left_arch = make_white_arch_scene()
        right_arch = np.ascontiguousarray(left_arch[:, ::-1, :])

        p_left = hotel_door.find_near_portal(left_arch, threshold=True, allow_upper_frame=True)
        self.assertIsNotNone(p_left)
        self.assertAlmostEqual(p_left[0], 855, delta=35)
        self.assertIn(hotel_door.last_portal_detail()['source'], ('geometric_frame', 'upper_frame'))

        p_right = hotel_door.find_near_portal(right_arch, threshold=True, allow_upper_frame=True)
        self.assertIsNotNone(p_right)
        self.assertAlmostEqual(p_right[0], 1920 - p_left[0], delta=12)

        # 纯砖墙 + 烈焰特效（无任何真实门洞）绝不误认
        wall = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self._draw_brick_wall(wall, 120, 1800)
        self._draw_fiery_avatar_hair(wall, x0=650, x1=1050, y0=560, y1=1075)
        self.assertIsNone(hotel_door.find_near_portal(wall, threshold=True, allow_upper_frame=True))

    def test_portal_aim_and_direction_unified_for_mid_distance_supply_door(self):
        """beta.9: 修复 3/8 (853,294,155) 方向判定(792)与转向执行(859)目标不一致导致的反向振荡。"""
        portal = (853, 294, 155)
        aim = hotel_door.portal_aim_x(portal, compensate=True)
        tol = hotel_door.portal_tolerance(portal, compensate=True, kind='补给门')
        self.assertEqual(aim, 859)
        self.assertGreaterEqual(tol, 40)
        self.assertLessEqual(abs(portal[0] - aim), tol)
        track = hotel_door.DoorTrack(compensate=True)
        track.kind = '补给门'
        track.portal = portal
        track.close_approach = True
        self.assertEqual(track._portal_direction_for(portal, ref_type='lintel', mutate=False), ('靠近补给门', 'w'))
