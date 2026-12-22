import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.modules import hotel
from src.daily_flow.modules.hotel_door import parse_progress
from src.daily_flow.modules.hotel_progress import HotelProgress


def scene(kind, progress=None, tier=None):
    return (kind, progress, tier)


class HotelFlowTests(unittest.TestCase):
    def simulate(self, scenes, *, count=5, lose_on_move=False, config=None, enable_step_turn=False, battle_result="返回观察", courtesy_slot=2, screenshot=None):
        frames = iter(frame for stage in scenes for frame in [stage] * count)
        now = [0]
        actions = []
        window = SimpleNamespace(hwnd=17)
        task = SimpleNamespace(
            config=config or {}, executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=lambda: next(frames, scene('unknown')),
            sleep=lambda n: now.__setitem__(0, now[0]+n),
            check_exit_policy=lambda: None, info_set=Mock(),
        )
        if screenshot is not None:
            task.screenshot = screenshot
        def check():
            if lose_on_move and now[0] > .8:
                raise RuntimeError('lost focus')

        def record(target, guard):
            guard()
            actions.append(target)

        def keys(keys, seconds, check, release_when=None):
            if keys == ('w',):
                self.assertTrue(callable(release_when))
                self.assertLessEqual(seconds, 6.)
                task.sleep(seconds)
            record(keys if len(keys)>1 else keys[0], check)

        native = SimpleNamespace(size=(1920,1080), hwnd_window=window, target=17, check=check,
                                 send_reward_esc=lambda check: record('esc',check),
                                  hotel_scroll=lambda check,n,verify:record(('scroll',n),check) or n,
                                 click_client=lambda label,point,check:record(label,check),
                                  activity_keys=keys,
                                 hotel_turn=lambda direction,check:record(direction,check) or 'turned')
        if enable_step_turn:
            native.hotel_turn_step = lambda step, check: record(('step', step), check) or 'turned'
        journal = SimpleNamespace(assert_clear=lambda: None)
        lease = SimpleNamespace(assert_valid=lambda: None)
        entries = {'home':('打开主菜单','esc'), 'menu':('打开待办事项',(559,481)),
                   'todo_tab':('切换希尔伯特旅馆页签',(952,239)),
                   'todo_card':('点击希尔伯特旅馆卡片',(574,526)),
                   'wagon':('进入希尔伯特旅馆','f'),
                   'lobby':('选择辉煌岁月层级',(1235,981)), 'tier':('选择难度I',(116,959)),
                   'hard':('登记入住难度III',(1518,988)), 'register':('登记入住难度I',(1518,988))}
        cards = {'c':('选择催化剂',(960,512)), 'cc':('确认催化剂',(1638,989)),
                  'l':('选择礼宾卡',hotel.hotel_cards.CARD_CENTERS[courtesy_slot-1]), 'lc':('确认礼宾卡',(1638,989))}
        cards.update(l2=cards['l'], lc2=cards['lc'], c2=cards['c'], cc2=cards['cc'])
        battle = Mock(side_effect=lambda *a, **kw: actions.append('combat') or battle_result)
        patches = [
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda frame,*a,**kw:frame)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat',None)),
            patch.object(hotel.hotel_entry, 'entry_action', side_effect=lambda f,*a: entries.get(f[0])),
            patch.object(hotel.hotel_entry, 'room_start', side_effect=lambda f,*a: f[0]=='start'),
            patch.object(hotel.hotel_cards, 'cards_action', side_effect=lambda f,*a,**kw: cards.get(f[0])),
            patch.object(hotel.hotel_cards, 'group_names', side_effect=lambda f,t,k:
                         (('火欧珀','猛火油','日出红') if f[0].endswith('2') else ('千层山','猫眼晶','斜长晶'))
                         if k == '催化剂' else (('弹奏竖琴','开幕鸣铳','鸢盾与骑枪') if f[0].endswith('2')
                                             else ('火海流淌','火中锻剑','盾上家徽'))),
            patch.object(hotel.hotel_door, 'room_evidence', side_effect=lambda f,*a:f[1:]),
            patch.object(hotel.hotel_door, 'room_prompt', side_effect=lambda f,*a,**kw: f[0] in ('door','turn','hook','lost','seen')),
            patch.object(hotel.hotel_door, 'door_action', side_effect=self.direction),
            patch.object(hotel.hotel_door.DoorTrack, 'follow', side_effect=self.direction),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f,*a:
                         hotel.hotel_special.SHOP_PAGE if f[0]=='shop' else
                         '非免费，停止' if f[0]=='paid' else
                         hotel.hotel_special.SOUVENIR_STOP if f[0].startswith('souvenir') else None),
            patch.object(hotel.hotel_special, 'free_souvenir', side_effect=lambda f,*a,**kw:
                         {'souvenir':('选择纪念品',(516,580)), 'souvenir_ok':('确认纪念品',(1638,989))}.get(f[0])),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f,*a:
                         {'page':'combat' if f[0]=='battle' else 'unknown'})),
            patch.object(hotel.combat, 'run_combat', battle),
        ]
        for item in patches:
            item.start()
        try:
            message = hotel.run_hotel(task,native,lease,journal)
        finally:
            for item in reversed(patches):
                item.stop()
        if battle.called:
            self.assertTrue(all(not c.kwargs['allow_manual_skills'] for c in battle.call_args_list))
            self.assertTrue(all(c.kwargs['hotel'] for c in battle.call_args_list))
        return message, actions

    @staticmethod
    def direction(frame, *args, **kwargs):
        return {'door':('靠近战斗门','w'), 'turn':('对准战斗门','left_small')}.get(frame[0])

    def test_track_follows_turn_but_never_starts_walk_on_disappearing_prompt(self):
        turn = scene('turn',(1,10),'I')
        door = scene('door',(1,10),'I')
        _, actions = self.simulate([turn]*4+[door]*2+[scene('paid')]*2, count=1)
        self.assertEqual(actions,['left_small','w'])
        _, actions = self.simulate([turn]*4+[door]+[scene('paid')]*2, count=1)
        self.assertEqual(actions,['left_small'])

    def test_stop_hands_raw_frame_to_task_screenshot(self):
        """ok-script 保存时会经 screenshot_processor 遮挡；这里预先遮挡会遮两次。"""
        paid = scene('paid')
        shot = Mock()
        msg, _ = self.simulate([paid], screenshot=shot)
        self.assertIn('停止', msg)
        shot.assert_called_once()
        self.assertEqual(shot.call_args.kwargs['name'], '旅馆待接手')
        # 交出的是本流程读到的帧对象本身（测试帧为元组，预先遮挡会改成数组或报错）。
        self.assertIn(shot.call_args.kwargs['frame'], (paid, scene('unknown')))
        self.assertIs(type(shot.call_args.kwargs['frame']), tuple)

    def test_walking_budget_resets_only_in_new_room(self):
        msg, actions = self.simulate([scene('door',(1,10),'I')]*3)
        self.assertIn('停止移动',msg)
        self.assertEqual(actions,['w','w','w'])
        _, actions = self.simulate([scene('door',(1,10),'I'),scene('door',(2,10),'I')],count=7)
        self.assertEqual(actions,['w']*4)

    def test_resume_requires_two_new_matches_and_rejects_changed_prompt_or_direction(self):
        action = ('靠近战斗门','w')
        now = [0.]
        task = SimpleNamespace(sleep=lambda n: now.__setitem__(0,now[0]+n))
        def resume(frames, reason='取帧超时'):
            track = SimpleNamespace(portal=None,reason='房号、难度或选门提示变化',
                                    follow=Mock(side_effect=frames))
            with patch.object(hotel,'monotonic',side_effect=lambda:now[0]):
                return hotel._reacquire(task, lambda:(object(),None), track, action, reason)
        self.assertTrue(resume([action,action]))
        self.assertFalse(resume([action,None]))
        self.assertFalse(resume([action,('对准战斗门','left_small')]))
        self.assertFalse(resume([], '门标不唯一'))

    def test_highest_carries_verified_tier_across_rooms_and_blocks_conflict(self):
        mode = {'旅馆难度':'最高'}
        msg, actions = self.simulate([scene('hard')]*4 + [scene('start',(1,9),'III'),scene('battle'),
                    scene('door',(1,9),'III'),scene('battle'),scene('start',(2,9),'II')],config=mode)
        self.assertEqual(actions.count('hotel_登记入住难度III'),1)
        self.assertEqual(actions.count('combat'),2)
        self.assertIn('目标难度 III',msg)
        msg, actions = self.simulate([scene('start',(1,9),'III')],config=mode)
        self.assertIn('最高已解锁',msg)
        self.assertEqual(actions,[])

    def test_retry_only_reversible_operations(self):
        msg, actions = self.simulate([scene('tier')]*22+[scene('register')]*8+[scene('lobby')]*3)
        self.assertEqual(actions,['hotel_选择难度I']*4+['hotel_登记入住难度I'])
        self.assertIn('未重复提交',msg)

    def test_courtesy_slot_shortcut_then_confirm(self):
        for slot in (1,2,3):
            with self.subTest(slot=slot):
                _, actions = self.simulate([scene('start',(2,8),'I'),scene('l'),scene('lc'),scene('paid')],
                                           courtesy_slot=slot)
                self.assertEqual(actions, ['f',str(slot),'f'])

    def test_card_confirmation_requires_own_selection_and_same_kind(self):
        _, act = self.simulate([scene('start',(1,8),'I')] +
                               [scene(k) for k in ('lc', 'cc', 'c', 'lc', 'cc', 'paid')])
        self.assertEqual(act, ['f','hotel_选择催化剂','f'])

    def test_different_free_buff_pages_work_in_either_order(self):
        for sequence, first, second in (
                (('c','cc','l','lc'), '催化剂','礼宾卡'),
                (('l','lc','c','cc'), '礼宾卡','催化剂')):
            with self.subTest(sequence=sequence):
                _, act = self.simulate([scene('start',(2,8),'I')] +
                                       [scene(k) for k in (*sequence, *sequence, 'paid')])
                self.assertEqual(act, ['f', ('2' if first == '礼宾卡' else 'hotel_选择催化剂'), 'f', ('2' if second == '礼宾卡' else 'hotel_选择催化剂'), 'f'])

    def test_missed_confirmation_can_move_on_only_to_new_unselected_kind(self):
        for sequence, first, second in (
                (('c','lc','l','lc'), '催化剂','礼宾卡'),
                (('l','cc','c','cc'), '礼宾卡','催化剂')):
            with self.subTest(sequence=sequence):
                _, act = self.simulate([scene('start',(2,8),'I')] +
                                       [scene(k) for k in (*sequence, 'paid')])
                self.assertEqual(act, ['f',('2' if first == '礼宾卡' else 'hotel_选择催化剂'),('2' if second == '礼宾卡' else 'hotel_选择催化剂'),'f'])

    def test_catalyst_second_group_not_swallowed_or_replayed(self):
        _, act = self.simulate([scene('start',(5,9),'I')] + [scene(k) for k in (
            'c','cc','cc','unknown','c','cc','c2','cc2','c','cc','c2','cc2','paid')])
        self.assertEqual(act, ['f'] + ['hotel_选择催化剂','f']*2)

    def test_buff_groups_reject_reorder_single_title_change_or_unreadable(self):
        r = HotelProgress()
        r.buff_groups['礼宾卡'] = [('甲','乙','丙')]
        self.assertFalse(r.new_buff_group('礼宾卡',('丙','甲','乙')))
        self.assertFalse(r.new_buff_group('礼宾卡',('甲','乙','丁')))
        self.assertFalse(r.new_buff_group('礼宾卡', None))
        self.assertFalse(r.new_buff_group('催化剂',('丙','丁','戊')))
        self.assertTrue(r.new_buff_group('礼宾卡',('丙','丁','戊')))
        r.buff_groups['礼宾卡'].append(None)
        self.assertFalse(r.new_buff_group('礼宾卡',('丁','戊','己')))

    def test_two_distinct_courtesy_sets_in_one_room(self):
        _, act = self.simulate([scene('start',(5,9),'I')] + [
            scene(k) for k in ('l','lc','lc','unknown','l','lc','l2','lc2','l2','lc2','paid')])
        self.assertEqual(act, ['f']+['2','f']*2)

    def test_todo_entry_coordinates_allow_jitter_but_not_another_target(self):
        for label in ('打开待办事项', '切换希尔伯特旅馆页签', '点击希尔伯特旅馆卡片'):
            def item(x, y, name=label):
                return None, None, (name, (x, y)), None
            self.assertTrue(hotel._same_step(item(574, 526), item(578, 522)))
            self.assertFalse(hotel._same_step(item(574, 526), item(574, 620)))

    def test_todo_entry_full_path_slow_loading_blackscreen_and_no_duplicate_inputs(self):
        """完整待办事项路线：慢加载/黑屏/传送落地延迟出F/过场动画期间绝不重复点击卡片、连按F或重开菜单。"""
        scenes = (
            [scene('home')] * 6
            + [scene('menu')] * 4
            + [scene('todo_tab')] * 4
            + [scene('todo_card')] * 4
            + [scene('unknown')] * 320
            + [scene('home')] * 12
            + [scene('wagon')] * 4
            + [scene('unknown')] * 320
            + [scene('home')] * 5
            + [scene('lobby')] * 4
            + [scene('tier')] * 4
            + [scene('register')] * 4
            + [scene('paid')] * 4
        )
        msg, actions = self.simulate(scenes, count=1)
        self.assertIn('非免费', msg)
        self.assertEqual(actions, [
            'esc',
            'hotel_打开待办事项',
            'hotel_切换希尔伯特旅馆页签',
            'hotel_点击希尔伯特旅馆卡片',
            'f',
            'hotel_选择辉煌岁月层级',
            'hotel_选择难度I',
            'hotel_登记入住难度I',
        ])
        self.assertFalse(any(isinstance(a, tuple) and a[0] == 'scroll' for a in actions))

    def test_todo_entry_mid_route_takeover_from_any_stage(self):
        """支持从待办事项新路线任意中间页面启动接手，直达旅馆大厅并接回主线登记流程。"""
        tail = ['hotel_选择辉煌岁月层级', 'hotel_选择难度I', 'hotel_登记入住难度I']
        cases = [
            ('menu', ['hotel_打开待办事项', 'hotel_切换希尔伯特旅馆页签', 'hotel_点击希尔伯特旅馆卡片', 'f', *tail]),
            ('todo_tab', ['hotel_切换希尔伯特旅馆页签', 'hotel_点击希尔伯特旅馆卡片', 'f', *tail]),
            ('todo_card', ['hotel_点击希尔伯特旅馆卡片', 'f', *tail]),
            ('wagon', ['f', *tail]),
            ('lobby', tail),
        ]
        order = ['menu', 'todo_tab', 'todo_card', 'unknown', 'wagon', 'unknown', 'lobby', 'tier', 'register', 'paid']
        for start_stage, expected_actions in cases:
            with self.subTest(start_stage=start_stage):
                idx = order.index(start_stage)
                seq = [scene(s) for s in order[idx:]]
                msg, actions = self.simulate(seq, count=6)
                self.assertIn('非免费', msg)
                self.assertEqual(actions, expected_actions)

    def test_todo_entry_bounded_retries_and_no_repeat_after_leaving_page(self):
        """普通导航卡在原页最多重试3次（共4次）；离开卡片/马车进入过渡后绝不再重复点击或按F。"""
        _, actions_tab = self.simulate([scene('todo_tab')] * 260, count=1)
        self.assertEqual(actions_tab, ['hotel_切换希尔伯特旅馆页签'] * 4)

        # 点击卡片后直接黑屏超时 -> 仅点 1 次，文案准确提示“未重复点击”。
        msg_card_once, actions_card_once = self.simulate([scene('todo_card')] * 4, count=1)
        self.assertEqual(actions_card_once, ['hotel_点击希尔伯特旅馆卡片'])
        self.assertIn('未重复点击', msg_card_once)

        # 点击卡片已进入黑屏过渡，即使黑屏后偶发再闪回待办卡片也不重复点击
        _, actions_card = self.simulate(
            [scene('todo_card')] * 4 + [scene('unknown')] * 60 + [scene('todo_card')] * 60 + [scene('register')] * 4 + [scene('paid')] * 3,
            count=1,
        )
        self.assertEqual(actions_card.count('hotel_点击希尔伯特旅馆卡片'), 1)

        # 马车按 F 已进入黑屏过场，即使偶发再闪回马车提示也不重复按 F；单次按 F 超时提示“未重复按键”。
        msg_wagon_once, actions_wagon_once = self.simulate([scene('wagon')] * 4, count=1)
        self.assertEqual(actions_wagon_once, ['f'])
        self.assertIn('未重复按键', msg_wagon_once)

        # 马车持续未响应发生重试后超时 -> 最多 1+3=4 次，文案如实体现重试且不得显示“未重复按键”。
        msg_wagon_retry, actions_wagon_retry = self.simulate([scene('wagon')] * 650, count=1)
        self.assertEqual(actions_wagon_retry, ['f'] * 4)
        self.assertIn('重试 3/3', msg_wagon_retry)
        self.assertNotIn('未重复按键', msg_wagon_retry)

    def test_todo_entry_alternating_card_and_tab_cannot_bypass_retry_limit_or_refresh_timeout(self):
        """离线复现 ['todo_card', 'todo_tab'] * 8 交替识别：不回切页签、不绕过重试上限、不无限续期超时、文案不误报未重复点击。"""
        msg, actions = self.simulate([scene(k) for k in ['todo_card', 'todo_tab'] * 8], count=5)
        self.assertEqual(actions.count('hotel_切换希尔伯特旅馆页签'), 0)
        self.assertLessEqual(actions.count('hotel_点击希尔伯特旅馆卡片'), 2)
        self.assertGreaterEqual(actions.count('hotel_点击希尔伯特旅馆卡片'), 1)
        if actions.count('hotel_点击希尔伯特旅馆卡片') > 1:
            self.assertNotIn('未重复点击', msg)
            self.assertIn('重试', msg)

        # 超长持续交替也不得突破 1+3=4 次上限，且 75 秒内正常超时停机。
        msg_long, actions_long = self.simulate([scene(k) for k in ['todo_card', 'todo_tab'] * 80], count=5)
        self.assertEqual(actions_long.count('hotel_切换希尔伯特旅馆页签'), 0)
        self.assertEqual(actions_long.count('hotel_点击希尔伯特旅馆卡片'), 4)
        self.assertIn('重试 3/3', msg_long)
        self.assertNotIn('未重复点击', msg_long)

        # 前置阶段交替（menu <-> todo_tab）同样不允许倒退或绕过重试上限。
        _, actions_pre = self.simulate([scene(k) for k in ['todo_tab', 'menu'] * 30], count=5)
        self.assertEqual(actions_pre.count('hotel_打开待办事项'), 0)
        self.assertEqual(actions_pre.count('hotel_切换希尔伯特旅馆页签'), 4)

    def test_three_rooms_and_persistent_pages_use_one_run(self):
        initial = [scene(k) for k in ('home','menu','todo_tab','todo_card','wagon','lobby','tier','register')]
        for total in (10,12,15):
            with self.subTest(total=total):
                seen = initial+[scene('start',(1,total),'I'),scene('battle'),scene('battle'),
                                *[scene(k) for k in ('c','cc','cc','l','lc','lc')],
                                scene('door',(1,total),'I'),
                                # Incoming HUD was hidden in the supplied capture.
                                scene('battle'),scene('battle'),scene('c'),scene('cc'),
                                scene('door',(2,total),'I'),scene('battle'),scene('door',(3,total),'I'),
                                scene('paid')]
                message, actions = self.simulate(seen)
                self.assertEqual(actions.count('combat'),3)
                for kind, count in [('催化剂', 2), ('礼宾卡', 1)]:
                    selected = [i for i, name in enumerate(actions) if name == ('2' if kind == '礼宾卡' else 'hotel_选择催化剂')]
                    self.assertEqual(len(selected), count)
                    self.assertTrue(all(actions[i+1] == 'f' for i in selected))
                self.assertEqual(actions.count('hotel_登记入住难度I'),1)
                self.assertIn('非免费',message)

    def test_middle_entry_and_last_room_are_not_success(self):
        for total in (10,12,15):
            with self.subTest(total=total):
                result, actions = self.simulate([scene('start',(total,total),'I'),scene('battle'),scene('battle')])
                self.assertEqual(actions,['f','combat'])
                self.assertIn('未核实成功结算',result)

    def test_hud_timeout_allows_one_verified_reentry_only(self):
        start = [scene('start',(3,10),'I')]*5 + [scene('battle')]*2
        recovered = [scene('unknown'), scene('battle'), scene('battle')]
        _, actions = self.simulate(start + recovered*3, count=1,
                                   battle_result=hotel.combat.HOTEL_HUD_TIMEOUT)
        self.assertEqual(actions, ['f','combat','combat'])
        _, actions = self.simulate(start + [scene('unknown'), scene('battle'), scene('paid')], count=1,
                                   battle_result=hotel.combat.HOTEL_HUD_TIMEOUT)
        self.assertEqual(actions, ['f','combat'])

    def test_shop_escape_once_then_wait_for_exit_prompt(self):
        room = (4,8)
        _, actions = self.simulate([scene('unknown',room,'I'), scene('shop'), scene('shop'),
                                    scene('start',room,'I'), scene('door',room,'I'), scene('paid')])
        self.assertEqual(actions, ['esc','w'])
        msg, actions = self.simulate([scene('unknown',room,'I'), scene('shop'), scene('shop')])
        self.assertEqual(actions, ['esc'])
        self.assertIn('未重复按 Esc', msg)

    def test_shop_rechecks_before_escape_and_requires_hotel_on_resume(self):
        with patch.object(hotel.hotel_special,'hotel_shop_identity',return_value=False):
            _, actions = self.simulate([scene('shop')])
            self.assertEqual(actions, [])
        with patch.object(hotel.hotel_special,'hotel_shop_identity',return_value=True):
            _, actions = self.simulate([scene('shop'),scene('door',(4,8),'I'),scene('paid')])
            self.assertEqual(actions,['esc','w'])
            _, actions = self.simulate([scene('shop')]*2+[scene('paid')]*2,count=1)
            self.assertEqual(actions, [])

    def test_left_curtain_only_turns_once_after_card_never_walks(self):
        room = (1,8)
        left = scene('left_edge',room,'I')
        with patch.object(hotel.hotel_door, 'left_curtain',
                          side_effect=lambda f: (336,444) if f[0]=='left_edge' else None):
            _, actions = self.simulate([left, scene('c',room,'I'),scene('cc',room,'I'),
                                        left,left,scene('paid')], enable_step_turn=True)
        self.assertEqual(actions,['hotel_选择催化剂','f',('step',-320)])

    def test_after_courtesy_supply_marker_can_replace_unreadable_prompt(self):
        def direction(frame,*args,track=None,**kwargs):
            if frame[0] != 'supply':
                return None
            if track:
                track.kind, track.x, track.y = '补给门',930,270
                track.door_stage = '首次锁定门标'
            return '靠近补给门', 'w'
        with patch.object(self,'direction',side_effect=direction):
            _, actions = self.simulate([scene('unknown',(3,8),'I'),scene('supply',(3,8),'I'),
                                        scene('l'),scene('lc'),scene('supply',(3,8),'I'), scene('paid')])
        self.assertEqual(actions,['2','f','w'])

    def test_supply_room_bypasses_interaction_and_resumes_after_door(self):
        def direction(frame,*args,track=None,**kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = ('补给门' if frame[1][0]==3 else '战斗门'),950,230
                return '靠近补给门' if frame[1][0]==3 else '靠近战斗门', 'w'
        with patch.object(self,'direction',side_effect=direction):
            _, actions = self.simulate([scene('door',(3,8),'I'), scene('start',(4,8),'I'),
                                        scene('door',(4,8),'I'), scene('start',(5,8),'I')])
        self.assertEqual(actions,['w','w','f'])

    def test_checkout_after_boss_only_once_then_stop(self):
        special = hotel.hotel_special
        def decide(frame,task,**kw):
            return {'blue':('靠近退房离店','checkout_walk'),'check':('退房离店','f')}.get(frame[0])
        with patch.object(special,'checkout_action',side_effect=decide), \
             patch.object(special,'checkout_marker',return_value=(937,292,68)), \
             patch.object(special,'summary_exit',side_effect=lambda f,*a:special.SUMMARY_EXIT if f[0]=='end' else None):
            result,actions=self.simulate([scene('unknown',(8,8),'I'),scene('battle'),
                scene('blue',(8,8),'I'),scene('check',(8,8),'I'),scene('check',(8,8),'I'),
                scene('end'),scene('register')],enable_step_turn=True)
            self.assertEqual(actions,['combat','w','f','hotel_退出退房结算'])
            self.assertIn('退出',result)
            _,actions=self.simulate([scene('check',(7,8),'I'),scene('paid')],enable_step_turn=True)
            self.assertEqual(actions,[])

    def test_phone_to_souvenir_then_boss_door(self):
        special = hotel.hotel_special
        event = {'align':('对准事件电话','phone_right'), 'walk':('靠近随机事件','event_step'),
                 'side':('横移靠近电话','phone_d'), 'phone':('电话开启随机事件','f')}
        lines = ['接听','午餐介绍','显示套餐选项','食肉者狂欢','答复','备餐','用餐']
        def dialogue(frame,*args):
            if frame[0] in lines:
                return '电话对白·'+frame[0], (1430,521) if frame[0]=='食肉者狂欢' else (960,1004)
        def boss(frame,*args,track=None,**kw):
            if frame[0]=='door':
                if track:
                    track.kind,track.x,track.y = '首领门',900,230
                return '靠近首领门','w'
        with patch.object(special,'event_target',side_effect=lambda f,t:event.get(f[0])), \
             patch.object(special,'phone_marker',return_value=(200,30)), \
             patch.object(special,'phone_dialogue',side_effect=dialogue), \
             patch.object(self,'direction',side_effect=boss):
            _,actions = self.simulate([scene(k,(7,8),'I') for k in event]+
                [scene(k) for k in lines+['souvenir','souvenir_ok']]+
                [scene('door',(7,8),'I'),scene('paid',(8,8),'I')],enable_step_turn=True)
        self.assertEqual(actions,[('step',500),'w','d','f']+
                         ['hotel_电话对白·'+k for k in lines]+['1','f','w'])

    def test_dismiss_event_buff_once_only_after_our_confirmation(self):
        special = hotel.hotel_special
        with patch.object(special,'event_target',side_effect=lambda f,t:
                          ('电话开启随机事件','f') if f[0]=='phone' else None), \
             patch.object(special,'event_continue',side_effect=lambda f,t,**kw:
                          special.EVENT_CONTINUE if f[0]=='overlay' else None):
            scenes = [scene('souvenir'),scene('souvenir_ok')]+[scene('overlay')]*6+[scene('paid')]
            _,actions=self.simulate([scene('phone',(7,8),'I')]+scenes,enable_step_turn=True)
            self.assertEqual(actions,['f','1','f','hotel_关闭事件增益展示'])
            _,actions=self.simulate([scene('unknown',(7,8),'I')]+scenes,enable_step_turn=True)
            self.assertEqual(actions,['1','f'])

    def test_souvenir_without_our_selection_is_not_confirmed(self):
        _, actions = self.simulate([scene('start',(3,10),'I'), scene('battle'),
                                    scene('souvenir_ok'), scene('paid')])
        self.assertEqual(actions, ['f','combat'])

    def test_souvenir_animation_does_not_repeat_or_confirm_paid_dialog(self):
        msg, actions = self.simulate([scene('start',(3,10),'I'), scene('battle'),
                                      scene('souvenir'), scene('souvenir_ok'), scene('souvenir_flying'),
                                      scene('paid')])
        self.assertEqual(actions, ['f','combat','1','f'])
        self.assertIn('非免费',msg)

    def test_one_easy_read_then_missing_difficulty_does_not_authorize_entry(self):
        _,actions = self.simulate([scene('start',(2,10),'I')]+[scene('start',(2,10))]*5
                                  +[scene('battle')]*5, count=1)
        self.assertEqual(actions, [])

    def test_room_mismatch_or_wrong_tier_no_input(self):
        result, actions = self.simulate([scene('start',(1,15),'III')])
        self.assertEqual(actions,[])
        self.assertIn('难度 I',result)
        for bad in ((4,12),(2,15),(1,15)):
            msg, act = self.simulate([scene('door',(2,12),'I'),scene('battle',bad,'I')])
            self.assertNotIn('combat',act)
            self.assertIn('房号',msg)

    def test_unverified_hook_sends_no_turn_or_interaction(self):
        msg, actions = self.simulate([scene('hook',(1,12),'I')]*50)
        self.assertEqual(actions, ['right']*hotel.MAX_SCANS)
        self.assertNotIn('f', actions)
        self.assertNotIn('w', actions)
        self.assertIn('停止', msg)

    def test_no_visible_door_scans_then_locks_and_advances(self):
        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'seen':
                return None
            if frame[0] == 'door':
                if track is not None and not track.kind:
                    track.kind, track.x, track.y, track.scale = '战斗门', 1100, 300, 1
                    track.template_reads = 0
                return '靠近战斗门', 'w'
        with patch.object(self, 'direction', side_effect=direction):
            msg, actions = self.simulate([scene('seen',(1,8),'I')]*10 +
                                         [scene('door',(1,8),'I')]*4 +
                                         [scene('paid')]*2, count=1)
        self.assertIn('right', actions)
        self.assertEqual(actions[-1], 'w')
        self.assertEqual(actions, ['right','right','w'])
        self.assertIn('非免费', msg)

    def test_varying_room_count_uses_confirmed_progress_not_turn_count(self):
        for total in (8, 12, 15):
            r = HotelProgress()
            self.assertFalse(r.observe((total-2,total)))
            self.assertTrue(r.observe((total-2,total)))
            r.door_walked = True
            self.assertFalse(r.observe((total-1,total)))
            self.assertFalse(r.observe(None))
            self.assertFalse(r.observe((total-1,total)))
            self.assertTrue(r.observe((total-1,total)))
            self.assertEqual(r.room,(total-1,total))

    def test_lost_focus_releases_flow_without_dispatch(self):
        with self.assertRaisesRegex(RuntimeError,'lost focus'):
            self.simulate([scene('unknown')]*3+[scene('door',(1,12),'I')],lose_on_move=True)

    def test_progress_is_not_an_enemy_counter_and_requires_two_observations(self):
        self.assertEqual(parse_progress(('进度','10/15','辉煌岁月层级难度I')),(10,15))
        self.assertIsNone(parse_progress(('击败所有敌人','0/6')))
        self.assertIsNone(parse_progress(('进度','16/15','辉煌岁月层级难度I')))
        self.assertIsNone(parse_progress(('进度','2/15','3/15','辉煌岁月层级难度I')))
        r = HotelProgress()
        self.assertFalse(r.observe((1,12)))
        self.assertFalse(r.observe(None))
        self.assertFalse(r.observe((1,12)))
        self.assertTrue(r.observe((1,12)))
        r.door_walked = True
        r.begin_provisional()
        r.sent.add('combat')
        self.assertFalse(r.observe((2,12)))
        self.assertTrue(r.observe((2,12)))
        self.assertIn('combat',r.sent)
        self.assertIsNone(HotelProgress().room)  # New task starts a fresh session.


    def test_midpoint_rechecks_door_corrects_once_and_stops_on_changed_page(self):
        def direction(frame, *args, track=None, **kwargs):
            nonlocal current
            if frame[0] not in ('door','turn'):
                return None
            if track is not None:
                current = track
                track.kind = '战斗门'
            current.y = 200
            current.x = 845 if frame[0] == 'turn' else 876
            return current.direction()

        def walk(native, guard, track, action, seconds, **kwargs):
            durations.append(seconds)
            native.activity_keys(('w',), seconds, guard, release_when=lambda:False)
            return '达到本段时限'

        current = None
        door, turn, stop = scene('door',(2,8),'I'), scene('turn',(2,8),'I'), scene('paid')
        with patch.object(self,'direction',side_effect=direction), patch.object(hotel,'_walk',side_effect=walk):
            durations = []
            _, actions = self.simulate([door]*4+[turn]*3+[door]*2+[stop]*2,count=1,enable_step_turn=True)
            self.assertEqual(durations, [2.,6.])
            self.assertEqual([actions[0],actions[-1]], ['w','w'])
            self.assertEqual(len(actions),3)
            self.assertEqual(actions[1][0], 'step')
            self.assertLess(actions[1][1],0)
            durations.clear()
            _, actions = self.simulate([door]*4+[stop]*2,count=1,enable_step_turn=True)
            self.assertEqual(durations, [2.])
            self.assertEqual(actions,['w'])

    def test_near_door_strafe_then_recheck_and_walk(self):
        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 691, 56
                    track.close_approach = True
                return '靠近战斗门','w'

        def portal(track, frame):
            track.x, track.y = (x if not track.side_steps or stuck else 720), 718
            track.portal = (track.x, track.y, 220)
            return track._portal_direction()

        for x, key, stuck in ((625,'a',False),(815,'d',False),(625,'a',True)):
            with self.subTest(x=x, stuck=stuck), patch.object(self, 'direction', side_effect=direction), \
                    patch.object(hotel.hotel_door.DoorTrack,'follow_portal',portal):
                msg, actions = self.simulate([scene('door',(2,8),'I')]*4 +
                                             [scene('lost',(2,8),'I')]*(16 if stuck else 6) +
                                             [scene('paid')]*2, count=1, enable_step_turn=True)
                self.assertEqual(actions, ['w',('w',key),('w',key),('w',key)] if stuck else ['w',('w',key),'w'])
                if stuck:
                    self.assertIn('横移后仍未对准', msg)

    def test_walk_through_portal_never_steers(self):
        action = ('靠近战斗门','w')
        track = SimpleNamespace(portal=(663,718,219), x=663, y=718, reason='偏离门洞中线',
                                follow=Mock(side_effect=[action,None]))
        def keys(keys, seconds, guard, release_when):
            self.assertEqual(keys, ('w',))
            self.assertFalse(release_when())
            self.assertTrue(release_when())
        native = SimpleNamespace(activity_keys=keys, hotel_steer=Mock(), capture=Mock(),size=(1920,1080))
        with patch.object(hotel, 'FrameGate'):
            self.assertEqual(hotel._walk(native, lambda:None, track, action, 2.), '偏离门洞中线')
        native.hotel_steer.assert_not_called()

    def test_logged_close_loss_never_restarts_a_full_scan(self):
        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 691, 56
                    track.close_approach = True
                return '靠近战斗门','w'
        with (patch.object(self, 'direction', side_effect=direction),
              patch.object(hotel.hotel_door.DoorTrack,'follow_portal',return_value=None)):
            msg, actions = self.simulate([scene('door',(2,8),'I')]*4 +
                                         [scene('lost',(2,8),'I')]*16, count=1, enable_step_turn=True)
        self.assertEqual(actions, ['w'])
        self.assertIn('近门连续丢失', msg)

    def test_lost_door_search_turns_twice_then_waits_for_actual_recovery(self):
        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'seen' and track:
                track.kind, track.x, track.y = '战斗门', 834, 133
            if frame[0] == 'door':
                return '靠近战斗门', 'w'
        with patch.object(self, 'direction', side_effect=direction):
            _, actions = self.simulate([scene('seen',(1,8),'I')] +
                                       [scene('lost',(1,8),'I')]*12 +
                                       [scene('door',(1,8),'I'),scene('paid')])
        self.assertEqual(actions, ['left_small','left_small','w'])

    def test_stale_transition_lock_resets_and_relocks_visible_door(self):
        seen_tracks = []
        relocked = False

        def direction(frame, *args, track=None, **kwargs):
            nonlocal relocked
            if frame[0] == 'seen':
                seen_tracks.append(track)
                track.kind, track.x, track.y, track.scale = '战斗门', 1100, 300, 1
                track.template_reads = 0
                track.block_search = True
                track.door_counts = (1, 0)
                track.door_stage = '只看到其他门，原锁定门不在局部'
                return None
            if frame[0] == 'door':
                if track is not None:
                    seen_tracks.append(track)
                if track is not None and not track.kind:
                    relocked = True
                    track.kind, track.x, track.y, track.scale = '战斗门', 1100, 300, 1
                    track.template_reads = 0
                return '靠近战斗门', 'w'
        with patch.object(self, 'direction', side_effect=direction):
            msg, actions = self.simulate(
                [scene('seen',(1,8),'I')]*5 + [scene('door',(1,8),'I')]*4 +
                [scene('paid')]*2, count=1)
        self.assertEqual(actions, ['w'])
        self.assertEqual(len({id(t) for t in seen_tracks}), 2)
        self.assertTrue(relocked)
        self.assertIn('非免费', msg)

    def test_walk_then_marker_mismatch_relocks_and_resumes_advance(self):
        for stage in ('门标失配', '门标图案未确认'):
            with self.subTest(stage=stage):
                seen_tracks = []
                relocked = False

                def direction(frame, *args, track=None, **kwargs):
                    nonlocal relocked
                    if frame[0] == 'seen':
                        seen_tracks.append(track)
                        track.block_search = True
                        track.door_counts = (1, 0)
                        track.door_stage = stage
                        return None
                    if frame[0] == 'door':
                        if track is not None:
                            seen_tracks.append(track)
                        if track is not None and not track.kind:
                            if len({id(t) for t in seen_tracks}) > 1:
                                relocked = True
                            track.kind, track.x, track.y, track.scale = '战斗门', 960, 256, 1
                            track.template_reads = 0
                        return '靠近战斗门', 'w'
                    return None

                with patch.object(self, 'direction', side_effect=direction):
                    msg, actions = self.simulate(
                        [scene('door',(1,8),'I')]*4 +
                        [scene('seen',(1,8),'I')]*4 +
                        [scene('door',(1,8),'I')]*3 +
                        [scene('paid')]*2, count=1)
                self.assertEqual(actions, ['w', 'w'])
                self.assertEqual(len({id(t) for t in seen_tracks}), 2)
                self.assertTrue(relocked)
                self.assertIn('非免费', msg)

    def test_turn_controller_calibrates_gain_and_damps_overshoot(self):
        ctrl = hotel._TurnController()
        # 未校准首转受限于安全探针上限 TURN_FIRST_MAX_STEP (350)
        self.assertEqual(ctrl.compute_step(-600), -hotel.TURN_FIRST_MAX_STEP)
        # 实机标定：左转 -200 鼠标单位使门标右移 +84px -> measured = 0.42，平滑到 ~0.38
        ctrl.observe(678, 762, -200)
        self.assertTrue(ctrl.calibrated)
        self.assertAlmostEqual(ctrl.px_per_unit, 0.38, places=2)
        # 校准后允许更大步长快速收敛，且过冲时自动降低阻尼幅度
        normal = abs(ctrl.compute_step(-280))
        damped = abs(ctrl.compute_step(-280, overshot=True))
        self.assertGreater(normal, hotel.TURN_FIRST_MAX_STEP)
        self.assertLess(damped, normal)
        # 同向漂移或极小位移不污染增益
        ctrl.observe(762, 700, -200)
        ctrl.observe(762, 768, -200)
        self.assertAlmostEqual(ctrl.px_per_unit, 0.38, places=2)
        # 扫视步长随灵敏度自适应
        self.assertEqual(ctrl.scan_step(), round(hotel.SCAN_SHIFT_PX / ctrl.px_per_unit))
        ctrl.observe(960, 760, 200)  # measured=1.0 -> smoothed ~0.69
        self.assertLess(ctrl.scan_step(), 800)

    def test_step_turn_scans_continuously_stops_on_door_and_aligns_to_walk(self):
        door_x = [None]
        active_track = [None]

        def direction(frame, *args, track=None, **kwargs):
            if track is not None:
                active_track[0] = track
            if frame[0] == 'seen':
                if track is not None:
                    track.door_counts = (0, 0)
                return None
            if frame[0] == 'door_right':
                t = track if track is not None else active_track[0]
                if t is not None:
                    if not t.kind:
                        t.kind, t.x, t.y, t.scale = '战斗门', 1260, 260, 1
                        t.template_reads = 0
                        door_x[0] = 1260
                    t.door_counts = (1, 0)
                    t.x = door_x[0]
                return t.direction()
            return None

        def step_side_effect(step, check):
            check()
            if door_x[0] is not None:
                door_x[0] -= round(step * 0.42)
            return 'turned'

        with patch.object(self, 'direction', side_effect=direction):
            frames = (
                [scene('seen', (1, 8), 'I')] * 5 +      # 2帧确认房号 + 2帧miss触发扫视 + 1帧扫视未见门
                [scene('door_right', (1, 8), 'I')] * 10 +  # 第2步扫视见门停扫 -> 比例对准 -> 无缝按 W
                [scene('paid')] * 2
            )
            now = [0]
            actions = []
            window = SimpleNamespace(hwnd=17)
            it = iter(frames)
            task = SimpleNamespace(
                config={}, executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
                next_frame=lambda: next(it, scene('paid')),
                sleep=lambda n: now.__setitem__(0, now[0]+n),
                check_exit_policy=lambda: None, info_set=Mock(),
            )
            def keys(k, seconds, check, release_when=None):
                check()
                task.sleep(seconds)
                actions.append(k[0])
            def step_turn(step, check):
                res = step_side_effect(step, check)
                actions.append(('step', step))
                return res
            native = SimpleNamespace(
                size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
                send_reward_esc=lambda check: None,
                hotel_scroll=lambda check, n, verify: n,
                click_client=lambda label, point, check: None,
                activity_keys=keys,
                hotel_turn=lambda d, check: actions.append(d) or 'turned',
                hotel_turn_step=step_turn,
            )
            patches = [
                patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
                patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
                patch.object(hotel, 'check_key_runtime'),
                patch.object(hotel.battle_mode, 'available', return_value=True),
                patch.object(hotel.battle_mode, 'ensure_simple'),
                patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
                patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
                patch.object(hotel.hotel_entry, 'room_start', return_value=False),
                patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
                patch.object(hotel.hotel_door, 'room_evidence', side_effect=lambda f, *a: f[1:]),
                patch.object(hotel.hotel_door, 'room_prompt', side_effect=lambda f, *a, **kw: f[0] in ('seen', 'door_right')),
                patch.object(hotel.hotel_door, 'door_action', side_effect=direction),
                patch.object(hotel.hotel_door.DoorTrack, 'follow', side_effect=direction),
                patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f[0] == 'paid' else None),
                patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
            ]
            for p in patches:
                p.start()
            try:
                msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))
            finally:
                for p in reversed(patches):
                    p.stop()
        # 先有2次大步幅连续扫视(1500)，见门即停，随后比例对准到右越肩补偿目标x(~886±55)并直接按 'w'
        step_vals = [a[1] for a in actions if isinstance(a, tuple) and a[0] == 'step']
        self.assertGreaterEqual(len(step_vals), 3)
        self.assertEqual(step_vals[:2], [hotel.SCAN_MAX_STEP, hotel.SCAN_MAX_STEP])
        self.assertTrue(all(0 < v <= hotel.TURN_MAX_STEP for v in step_vals[2:]))
        self.assertEqual(actions[-1], 'w')
        expected_aim = hotel.hotel_door.aim_x_for(260)
        self.assertLessEqual(abs(door_x[0] - expected_aim), hotel.TURN_CENTER_PX)
        self.assertIn('非免费', msg)

    def test_tier_flicker_does_not_drop_move_confirmation(self):
        # 房号已授权后，难度文字在 'I' 和 None 间闪烁不应导致同一移动动作被判不一致
        frames = [
            scene('door', (1, 8), 'I'),
            scene('door', (1, 8), 'I'),
            scene('door', (1, 8), None),
            scene('door', (1, 8), 'I'),
            scene('paid'),
            scene('paid'),
        ]
        msg, actions = self.simulate(frames, count=1)
        self.assertEqual(actions, ['w'])
        self.assertIn('非免费', msg)
