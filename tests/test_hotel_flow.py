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
        cards.update(l2=cards['l'], lc2=cards['lc'], c2=cards['c'], cc2=cards['cc'],
                     c3=cards['c'], cc3=cards['cc'], c4=cards['c'], cc4=cards['cc'])
        catalyst_groups = {
            'c': ('千层山','猫眼晶','斜长晶'), 'cc': ('千层山','猫眼晶','斜长晶'),
            'c2': ('火欧珀','猛火油','日出红'), 'cc2': ('火欧珀','猛火油','日出红'),
            'c3': ('沸腾矾','生水银','水蓝贝'), 'cc3': ('沸腾矾','生水银','水蓝贝'),
            'c4': ('发烟硫','云母铀','星光晶'), 'cc4': ('发烟硫','云母铀','星光晶'),
        }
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
                         catalyst_groups.get(f[0], ('千层山','猫眼晶','斜长晶'))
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
        # 构造模拟场景序列：大世界 -> 主菜单 -> 待办默认页签 -> 旅馆卡片 -> 慢黑屏传送(320帧≈38s) ->
        # 刚落地大世界HUD延迟出F(12帧) -> 马车旁F -> 慢黑屏与入场动画(320帧≈38s) -> 旅馆大厅 -> 登记入住。
        scenes = (
            [scene('home')] * 6            # 前2帧触发 ensure_simple，后3帧派发 Esc
            + [scene('menu')] * 4
            + [scene('todo_tab')] * 4
            + [scene('todo_card')] * 4
            + [scene('unknown')] * 320     # 慢传送加载（>30s，验证75s等待窗口生效）
            + [scene('home')] * 12         # 刚落地先出大世界HUD、F稍后出现，禁止重按Esc
            + [scene('wagon')] * 4
            + [scene('unknown')] * 320     # 慢黑屏 + 入场过场动画（>30s）
            + [scene('home')] * 5          # 异常闪烁大世界HUD也不得重开菜单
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
        # 彻底确认旧滚动绝不触发。
        self.assertFalse(any(isinstance(a, tuple) and a[0] == 'scroll' for a in actions))

    def test_todo_entry_mid_route_takeover_from_any_stage(self):
        """支持从待办事项新路线任意中间页面启动接手，直达旅馆大厅与登记页。"""
        cases = [
            ('menu', ['hotel_打开待办事项', 'hotel_切换希尔伯特旅馆页签', 'hotel_点击希尔伯特旅馆卡片', 'f', 'hotel_选择辉煌岁月层级']),
            ('todo_tab', ['hotel_切换希尔伯特旅馆页签', 'hotel_点击希尔伯特旅馆卡片', 'f', 'hotel_选择辉煌岁月层级']),
            ('todo_card', ['hotel_点击希尔伯特旅馆卡片', 'f', 'hotel_选择辉煌岁月层级']),
            ('wagon', ['f', 'hotel_选择辉煌岁月层级']),
            ('lobby', ['hotel_选择辉煌岁月层级']),
        ]
        order = ['menu', 'todo_tab', 'todo_card', 'unknown', 'wagon', 'unknown', 'lobby', 'paid']
        for start_stage, expected_actions in cases:
            with self.subTest(start_stage=start_stage):
                idx = order.index(start_stage)
                seq = [scene(s) for s in order[idx:]]
                msg, actions = self.simulate(seq, count=6)
                self.assertIn('非免费', msg)
                self.assertEqual(actions, expected_actions)

    def test_todo_entry_bounded_retries_and_no_repeat_after_leaving_page(self):
        """普通导航卡在原页最多重试3次（共4次）；离开卡片/马车进入过渡后绝不再重复点击或按F。"""
        # 1. 待办页签切换卡在原页 -> 首次 + 最多重试 3 次 = 4 次后停止再点
        _, actions_tab = self.simulate([scene('todo_tab')] * 260, count=1)
        self.assertEqual(actions_tab, ['hotel_切换希尔伯特旅馆页签'] * 4)

        # 2. 点击卡片已进入黑屏过渡，即使黑屏后偶发再闪回待办卡片也不重复点击
        _, actions_card = self.simulate(
            [scene('todo_card')] * 4 + [scene('unknown')] * 60 + [scene('todo_card')] * 60 + [scene('paid')] * 3,
            count=1,
        )
        self.assertEqual(actions_card, ['hotel_点击希尔伯特旅馆卡片'])

        # 3. 马车按 F 已进入黑屏过场，即使偶发再闪回马车提示也不重复按 F
        _, actions_wagon = self.simulate(
            [scene('wagon')] * 4 + [scene('unknown')] * 40 + [scene('wagon')] * 40 + [scene('paid')] * 3,
            count=1,
        )
        self.assertEqual(actions_wagon, ['f'])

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

    def test_opening_catalyst_without_room_number_and_first_room_preserves_dedup(self):
        """复现 17:23 登记后无房号卡在催化剂页，并核验进入首房时不清空防重记录。"""
        # 登记难度 I -> 立即出现开局催化剂（无房号）-> 重复帧/换序帧不二次确认 -> 首房出现同组不重选 -> 新组可继续。
        scenes = [
            scene('register'),
            scene('c'), scene('cc'), scene('cc'),
            scene('c'), scene('cc'),  # 同组残留，无房号时也不能重复确认
            scene('unknown', (1, 10), 'I'),  # 首房号出现
            scene('c'), scene('cc'),  # 同组再现，首房不能清掉刚确认的防重记录
            scene('c2'), scene('cc2'),  # 真正新的一组，允许选择并确认一次
            scene('paid'),
        ]
        msg, actions = self.simulate(scenes, config={'旅馆自动选人': False, '旅馆智能选卡': True})
        self.assertEqual(actions, ['hotel_登记入住难度I', 'hotel_选择催化剂', 'f', 'hotel_选择催化剂', 'f'])
        self.assertIn('非免费', msg)

    def test_direct_start_on_free_card_pages_without_room_or_registration(self):
        for kind_scene, confirm_scene, expected_pick in (
            ('c', 'cc', 'hotel_选择催化剂'),
            ('l', 'lc', '2'),
            ('souvenir', 'souvenir_ok', '1'),
        ):
            with self.subTest(kind=kind_scene):
                msg, actions = self.simulate([scene(kind_scene), scene(confirm_scene), scene(confirm_scene), scene('paid')])
                self.assertEqual(actions, [expected_pick, 'f'])
                self.assertIn('非免费', msg)

    def test_catalyst_during_door_transition_is_handled_without_duplicate_confirm(self):
        scenes = [
            scene('door', (1, 9), 'I'),
            scene('c'), scene('cc'), scene('cc'),
            scene('door', (2, 9), 'I'),
            scene('paid'),
        ]
        msg, actions = self.simulate(scenes)
        self.assertEqual(actions, ['w', 'hotel_选择催化剂', 'f', 'w'])
        self.assertIn('非免费', msg)

    def test_non_hotel_generic_combat_without_room_or_registration_never_dispatches(self):
        # 非旅馆通用限时战斗、无房号、固定难度（默认最低=I）：配置难度本身不是入住证据，绝不派发战斗输入，且不误选卡。
        with patch.object(hotel.hotel_cards, 'cards_action', return_value=('选择催化剂', (960, 512))):
            msg, actions = self.simulate([scene('battle')] * 4 + [scene('paid')] * 3, count=1)
        self.assertEqual(actions, [])
        self.assertIn('非免费', msg)

        # 冲突难度（配置最低=I，但画面显示 III）同样拒绝接管。
        msg, actions = self.simulate([scene('battle', None, 'III')] * 4 + [scene('paid')] * 3, count=1)
        self.assertEqual(actions, [])
        self.assertIn('非免费', msg)

    def test_direct_start_in_combat_and_combat_vetoes_card_selection(self):
        # 1. 已在本局完成登记后，首房开战房号暂时被遮挡 -> 正常接管战斗并继续。
        msg, actions = self.simulate([scene('register'), scene('battle'), scene('c'), scene('cc'), scene('paid')])
        self.assertEqual(actions, ['hotel_登记入住难度I', 'combat', 'hotel_选择催化剂', 'f'])
        self.assertIn('非免费', msg)

        # 2. 明确旅馆专属战斗（无房号但带匹配旅馆层级难度证据） -> 立刻接管战斗并在战后继续选卡。
        msg, actions = self.simulate([scene('battle', None, 'I'), scene('c'), scene('cc'), scene('paid')])
        self.assertEqual(actions, ['combat', 'hotel_选择催化剂', 'f'])
        self.assertIn('非免费', msg)

        # 3. 本局已确认过旅馆催化剂（明确局内身份）后无房号开战 -> 正常接管战斗。
        msg, actions = self.simulate([scene('c'), scene('cc'), scene('battle'), scene('paid')])
        self.assertEqual(actions, ['hotel_选择催化剂', 'f', 'combat'])
        self.assertIn('非免费', msg)

        # 4. 明确旅馆战斗同时出现选卡特征时，战斗冲突优先，不误选卡。
        with patch.object(hotel.hotel_cards, 'cards_action', return_value=('选择催化剂', (960, 512))):
            _, actions = self.simulate([scene('battle', None, 'I'), scene('paid')])
            self.assertEqual(actions, ['combat'])

        # 5. 实帧无房号且 tier 暂未读出，但左上明确可见「辉煌岁月层级」专属身份 -> 正常接管战斗。
        import numpy as np
        real_frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        paid_frame = np.full((1080, 1920, 3), 1, dtype=np.uint8)
        real_frames = iter([real_frame] * 5 + [paid_frame] * 3)
        real_actions = []
        window = SimpleNamespace(hwnd=17)
        task = SimpleNamespace(
            config={'旅馆难度': '最低'},
            ocr=Mock(return_value=[]),
            executor=SimpleNamespace(feature_set=None, method=SimpleNamespace(hwnd_window=window)),
            next_frame=lambda: next(real_frames, paid_frame),
            sleep=lambda s: None,
            check_exit_policy=lambda: None,
            info_set=lambda k, v: None,
        )
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None, click_client=lambda *a: None,
            activity_keys=lambda *a, **kw: None, hotel_turn=lambda *a: 'turned',
        )
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel, '_read', side_effect=lambda f, t, *b: ('辉煌岁月层级',) if (f is real_frame and b == (28, 235, 410, 280)) else ()),
            patch.object(hotel.hotel_door, 'room_evidence', return_value=(None, None)),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f is paid_frame else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'combat' if f is real_frame else 'unknown'})),
            patch.object(hotel.combat, 'run_combat', side_effect=lambda *a, **kw: real_actions.append('combat') or '返回观察'),
        ):
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))
        self.assertEqual(real_actions, ['combat'])
        self.assertIn('非免费', msg)

    def test_direct_start_on_already_selected_real_card_frame_confirms_once_only(self):
        import numpy as np
        frame = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        for x in (506, 962, 1416):
            frame[780:797, x - 5:x + 5] = 192
            frame[501:510, x - 105:x + 105] = 209
        for x in (796, 1126):
            frame[270:403, x:x + 4] = 233
        frame[958:1016, 1560:1870] = (186, 218, 238)
        frame[976:1000, 1679:1699] = 28
        paid_frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

        frames = iter([frame] * 8 + [paid_frame] * 3)
        now = [0.0]
        actions = []
        window = SimpleNamespace(hwnd=17)
        task = SimpleNamespace(
            config={'旅馆自动选人': False, '旅馆智能选卡': True, '旅馆选牌策略': '固定中间'},
            ocr=Mock(),
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=lambda: next(frames, paid_frame),
            sleep=lambda n: now.__setitem__(0, now[0] + n),
            check_exit_policy=lambda: None,
            info_set=Mock(),
        )
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: actions.append('esc'),
            hotel_scroll=lambda check, n, v: 0,
            click_client=lambda label, pt, check: (check(), actions.append(label)),
            activity_keys=lambda keys, sec, check, release_when=None: (check(), actions.append(keys[0])),
            hotel_turn=lambda d, check: 'turned',
        )
        special_labels = {
            hotel.hotel_special.ROOM_TITLE: ('催化剂选择',),
            hotel.hotel_special.CHOICE_LABEL: ('F确认',),
        }
        card_words = {
            (1345, 29, 1479, 87): ('查看催化剂',),
            (506 - 126, 426, 506 + 126, 490): ('沸腾矾',),
            (962 - 126, 426, 962 + 126, 490): ('生水银',),
            (1416 - 126, 426, 1416 + 126, 490): ('水蓝贝',),
        }
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.hotel_door, 'room_evidence', return_value=(None, None)),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f is paid_frame else None),
            patch.object(hotel.hotel_special, '_read', side_effect=lambda f, t, *b: special_labels.get(b, ()) if f is frame else ()),
            patch.object(hotel.hotel_cards, '_read', side_effect=lambda f, t, *b: card_words.get(b, ()) if f is frame else ()),
        ):
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))
        # 即使画面停留在已选卡页多帧，也只按一次 F，绝不重复确认。
        self.assertEqual(actions, ['f'])
        self.assertIn('非免费', msg)

    def test_direct_start_on_phone_dialogue_or_summary_exit_takes_over(self):
        special = hotel.hotel_special
        with patch.object(special, 'phone_dialogue',
                          side_effect=lambda f, *a: ('电话对白·接听', (960, 1004)) if f[0] == 'talk' else None):
            _, actions = self.simulate([scene('unknown', (5, 9), 'I'), scene('talk'), scene('paid')])
            self.assertEqual(actions, ['hotel_电话对白·接听'])
        with patch.object(special, 'summary_exit',
                          side_effect=lambda f, *a: special.SUMMARY_EXIT if f[0] == 'end' else None):
            msg, actions = self.simulate([scene('unknown', (9, 9), 'I'), scene('end')])
            self.assertEqual(actions, ['hotel_退出退房结算'])
            self.assertIn('退出', msg)

    def test_first_room_observe_preserves_pre_room_card_dedup(self):
        r = HotelProgress()
        r.sent.add('确认催化剂')
        r.buff_groups['催化剂'] = [('沸腾矾', '生水银', '水蓝贝')]
        self.assertFalse(r.observe((1, 12)))
        self.assertTrue(r.observe((1, 12)))
        self.assertIn('确认催化剂', r.sent)
        self.assertFalse(r.new_buff_group('催化剂', ('水蓝贝', '沸腾矾', '生水银')))
        self.assertTrue(r.new_buff_group('催化剂', ('火欧珀', '猛火油', '日出红')))
        r.door_walked = True
        self.assertFalse(r.observe((2, 12)))
        self.assertTrue(r.observe((2, 12)))
        self.assertEqual(r.sent, set())

    def test_locked_portal_reacquire_requires_two_matches_and_aborts_on_conflict(self):
        action = ('靠近战斗门', 'w')
        now = [0.]
        task = SimpleNamespace(sleep=lambda n: now.__setitem__(0, now[0] + n))

        def run_reacquire(responses, *, reason='近门不再可见', track_reason=''):
            track = SimpleNamespace(
                portal=(720, 680, 220),
                reason=track_reason,
                follow_portal=Mock(side_effect=responses),
                follow=Mock(),
            )
            with patch.object(hotel, 'monotonic', side_effect=lambda: now[0]):
                return hotel._reacquire(task, lambda: (object(), None), track, action, reason)

        # 短暂遮挡 2 帧后连续 2 帧找回原门洞：恢复成功
        self.assertTrue(run_reacquire([None, None, action, action, action, action]))
        # 仅找回 1 帧又丢：不恢复
        self.assertFalse(run_reacquire([action, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None]))
        # 找回后方向已偏离（需要横移）：退出 _reacquire 交由外层重新对齐
        self.assertFalse(run_reacquire([('横移对准门洞', 'a')]))
        # 房号/HUD 变化或竞争门：立刻中止恢复
        self.assertFalse(run_reacquire([None], track_reason='房号、难度或选门提示变化'))
        self.assertFalse(run_reacquire([None], track_reason='门槛不唯一'))

    def _simulate_with_reverse(self, scenes, *, count=1, direction_fn=None, follow_portal_fn=None,
                               reverse_hook=None, left_curtain_fn=None, right_curtain_fn=None):
        frames = iter(frame for stage in scenes for frame in [stage] * count)
        now = [0.]
        actions = []
        window = SimpleNamespace(hwnd=17)
        task = SimpleNamespace(
            config={},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=lambda: next(frames, scene('paid')),
            sleep=lambda n: now.__setitem__(0, now[0] + n),
            check_exit_policy=lambda: None,
            info_set=Mock(),
        )

        def keys(k, seconds, check, release_when=None):
            check()
            task.sleep(seconds)
            actions.append(k if len(k) > 1 else k[0])

        def rev(check):
            check()
            if reverse_hook:
                reverse_hook()
            actions.append('reverse')

        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: (check(), actions.append('esc')),
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: (check(), actions.append(label)),
            activity_keys=keys,
            hotel_turn=lambda d, check: (check(), actions.append(d)) and 'turned',
            hotel_turn_step=lambda step, check: (check(), actions.append(('step', step))) and 'turned',
            hotel_reverse_step=rev,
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
            patch.object(hotel.hotel_door, 'room_prompt', side_effect=lambda f, *a, **kw: f[0] in ('door', 'lost', 'recover', 'rival', 'edge')),
            patch.object(hotel.hotel_door, 'door_action', side_effect=direction_fn or self.direction),
            patch.object(hotel.hotel_door.DoorTrack, 'follow', side_effect=direction_fn or self.direction),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f[0] == 'paid' else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ]
        if follow_portal_fn is not None:
            patches.append(patch.object(hotel.hotel_door.DoorTrack, 'follow_portal', follow_portal_fn))
        if left_curtain_fn is not None:
            patches.append(patch.object(hotel.hotel_door, 'left_curtain', side_effect=left_curtain_fn))
        if right_curtain_fn is not None:
            patches.append(patch.object(hotel.hotel_door, 'right_curtain', side_effect=right_curtain_fn))
        for p in patches:
            p.start()
        try:
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))
        finally:
            for p in reversed(patches):
                p.stop()
        return msg, actions

    def test_persistent_occlusion_reverses_then_realigns_symmetrically_left_and_right(self):
        for recover_x, expect_key in ((620, 'a'), (820, 'd')):
            with self.subTest(recover_x=recover_x):
                rev_count = [0]

                def direction(frame, *args, track=None, **kwargs):
                    if frame[0] == 'door':
                        if track:
                            track.kind, track.x, track.y = '战斗门', 691, 56
                            track.close_approach = True
                        return '靠近战斗门', 'w'
                    return None

                def follow_portal(track, frame):
                    if frame[0] == 'lost' and rev_count[0] == 0:
                        track.reason = '近门不再可见'
                        return None
                    if frame[0] in ('lost', 'recover') and rev_count[0] >= 1:
                        cx = 720 if track.side_steps else recover_x
                        track.x, track.y = cx, 700
                        track.portal = (cx, 700, 220)
                        return track._portal_direction()
                    return None

                scenes = (
                    [scene('door', (2, 8), 'I')] * 4 +
                    [scene('lost', (2, 8), 'I')] * 8 +
                    [scene('recover', (2, 8), 'I')] * 4 +
                    [scene('paid')] * 2
                )
                msg, actions = self._simulate_with_reverse(
                    scenes,
                    direction_fn=direction,
                    follow_portal_fn=follow_portal,
                    reverse_hook=lambda: rev_count.__setitem__(0, rev_count[0] + 1),
                )
                # 遮挡期间不按 W；短退一次后根据新画面先横移对准再前进。
                self.assertEqual(actions[:4], ['w', 'reverse', ('w', expect_key), 'w'])
                self.assertIn('非免费', msg)

    def test_persistent_occlusion_caps_at_three_reverse_steps_and_never_reverses_without_lock(self):
        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 691, 56
                    track.close_approach = True
                return '靠近战斗门', 'w'
            return None

        scenes = [scene('door', (2, 8), 'I')] * 4 + [scene('lost', (2, 8), 'I')] * 40
        msg, actions = self._simulate_with_reverse(
            scenes,
            direction_fn=direction,
            follow_portal_fn=lambda track, frame: None,
        )
        self.assertEqual(actions, ['w', 'reverse', 'reverse', 'reverse'])
        self.assertIn('短退 3 次', msg)

        # 未锁定任何门时禁止用短退代替找门（只能正常扫视，不能出现 reverse）。
        _, actions_no_lock = self._simulate_with_reverse(
            [scene('lost', (2, 8), 'I')] * 8 + [scene('paid')] * 2,
            direction_fn=lambda *a, **kw: None,
            follow_portal_fn=lambda track, frame: None,
        )
        self.assertNotIn('reverse', actions_no_lock)

    def test_competing_door_or_room_change_blocks_reverse_step(self):
        # 1) 出现竞争门时绝不短退、绝不切门
        def direction_rival(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 691, 56
                    track.close_approach = True
                return '靠近战斗门', 'w'
            if frame[0] == 'rival' and track:
                track.door_counts = (1, 0)
                track.block_search = True
                track.door_stage = '只看到其他门，原锁定门不在局部'
            return None

        msg, actions = self._simulate_with_reverse(
            [scene('door', (2, 8), 'I')] * 4 + [scene('rival', (2, 8), 'I')] * 12,
            direction_fn=direction_rival,
            follow_portal_fn=lambda track, frame: None,
        )
        self.assertEqual(actions, ['w'])
        self.assertNotIn('reverse', actions)
        self.assertIn('近门连续丢失', msg)

        # 2) 房号变化/换房中绝不短退
        scenes_change = (
            [scene('door', (2, 8), 'I')] * 4 +
            [scene('lost', (2, 8), 'I')] * 2 +
            [scene('lost', (3, 8), 'I')] * 3 +
            [scene('paid')] * 2
        )
        _, actions_change = self._simulate_with_reverse(
            scenes_change,
            direction_fn=direction_rival,
            follow_portal_fn=lambda track, frame: None,
        )
        self.assertEqual(actions_change, ['w'])

    def test_right_curtain_mirror_turns_right_once_without_walking(self):
        room = (1, 8)
        msg, actions = self._simulate_with_reverse(
            [scene('edge', room, 'I')] * 8 + [scene('paid')] * 2,
            direction_fn=lambda *a, **kw: None,
            left_curtain_fn=lambda f: None,
            right_curtain_fn=lambda f: (1584, 444) if f[0] == 'edge' else None,
        )
        # 仅在首次未见门标时向右轻转一次复核，绝不盲按 W
        self.assertEqual(actions[0], ('step', hotel.TURN_FIRST_MAX_STEP))
        self.assertNotIn('w', actions)
        self.assertIn('非免费', msg)

    def test_manual_takeover_during_reverse_aborts_cleanly(self):
        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 691, 56
                    track.close_approach = True
                return '靠近战斗门', 'w'
            return None

        def raise_takeover():
            raise RuntimeError('检测到手动按键，停止活动输入')

        with self.assertRaisesRegex(RuntimeError, '手动按键'):
            self._simulate_with_reverse(
                [scene('door', (2, 8), 'I')] * 4 + [scene('lost', (2, 8), 'I')] * 10,
                direction_fn=direction,
                follow_portal_fn=lambda track, frame: None,
                reverse_hook=raise_takeover,
            )

    def test_stall_on_centered_portal_triggers_bounded_reverse_not_blind_walk(self):
        stalled_once = [False]

        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 720, 56
                    track.close_approach = True
                return '靠近战斗门', 'w'
            return None

        def follow_portal(track, frame):
            track.x, track.y = 720, 700
            track.portal = (720, 700, 220)
            return track._portal_direction()

        def fake_walk(native, guard, track, action, seconds, **kwargs):
            native.activity_keys(('w',), seconds, guard, release_when=lambda: False)
            if not stalled_once[0]:
                stalled_once[0] = True
                track.stalls += 1
                track.correct_stall = True
                return '门槛与两侧场景未移动，疑似卡墙'
            return '达到本段时限'

        with patch.object(hotel, '_walk', side_effect=fake_walk):
            msg, actions = self._simulate_with_reverse(
                [scene('door', (2, 8), 'I')] * 4 + [scene('lost', (2, 8), 'I')] * 10 + [scene('paid')] * 2,
                direction_fn=direction,
                follow_portal_fn=follow_portal,
            )
        # 首次卡墙且门洞居中时先短退避让，再重新确认前进。
        self.assertEqual(actions[:3], ['w', 'reverse', 'w'])
        self.assertIn('非免费', msg)

    def test_portal_oscillation_stops_instead_of_looping(self):
        side = [-1]

        def direction(frame, *args, track=None, **kwargs):
            if frame[0] == 'door':
                if track:
                    track.kind, track.x, track.y = '战斗门', 691, 56
                    track.close_approach = True
                return '靠近战斗门', 'w'
            return None

        def follow_portal(track, frame):
            cx = 460 if side[0] < 0 else 980
            track.x, track.y = cx, 700
            track.portal = (cx, 700, 220)
            return '对准近门光幕', ('left_small' if cx < 720 else 'right_small')

        orig_sim = self._simulate_with_reverse
        # 每次实际转向后门洞都越过中线跑到对侧，模拟极近门反复过冲振荡。
        actions_seen = []
        frames = iter([scene('door', (2, 8), 'I')] * 4 + [scene('lost', (2, 8), 'I')] * 40)
        now = [0.]
        window = SimpleNamespace(hwnd=17)
        task = SimpleNamespace(
            config={},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=lambda: next(frames, scene('paid')),
            sleep=lambda n: now.__setitem__(0, now[0] + n),
            check_exit_policy=lambda: None,
            info_set=Mock(),
        )
        def step_turn(step, check):
            check()
            actions_seen.append(('step', step))
            side[0] *= -1
            return 'turned'
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: None,
            activity_keys=lambda k, s, check, release_when=None: (check(), task.sleep(s), actions_seen.append(k[0])),
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=step_turn,
            hotel_reverse_step=lambda check: (check(), actions_seen.append('reverse')),
        )
        with (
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
            patch.object(hotel.hotel_door, 'room_prompt', side_effect=lambda f, *a, **kw: f[0] in ('door', 'lost')),
            patch.object(hotel.hotel_door, 'door_action', side_effect=direction),
            patch.object(hotel.hotel_door.DoorTrack, 'follow', side_effect=direction),
            patch.object(hotel.hotel_door.DoorTrack, 'follow_portal', follow_portal),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f[0] == 'paid' else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))
        self.assertIn('反复左右偏移', msg)
        self.assertLessEqual(len(actions_seen), 5)

    def test_opening_catalyst_then_hourglass_approach_never_triggers_door_search(self):
        """场景 1、3、7：开局选催化剂 -> 房号出现但尚未开战 -> 靠近沙漏按 F 开战，期间绝不寻门。"""
        door_calls = []
        battle_steps = [0]

        def obj_fn(frame, *a, **kw):
            if frame[0] in ('glass_turn', 'glass_walk', 'start'):
                return hotel.hotel_door.OBJECTIVE_START_BATTLE
            if frame[0] == 'obj_miss':
                return None  # 任务提示暂时漏读也不得退回寻门
            if frame[0] == 'door':
                return hotel.hotel_door.OBJECTIVE_CHOOSE_DOOR
            return None

        def bs_action(frame, *a, **kw):
            return {
                'glass_turn': ('对准战斗目标', 'battle_left'),
                'glass_walk': ('靠近战斗目标', 'battle_walk'),
                'start': ('开启旅馆战斗', 'f'),
            }.get(frame[0])

        def door_spy(frame, *a, track=None, **kw):
            door_calls.append(frame[0])
            if frame[0] == 'door':
                if track is not None:
                    track.kind, track.x, track.y = '战斗门', 900, 220
                return ('靠近战斗门', 'w')
            return None

        scenes = [
            scene('register'),
            scene('c'), scene('cc'),  # 开局无房号选 1 张催化剂
            scene('glass_turn', (1, 8), 'I'),  # 房号 1/8 出现但尚未战斗
            scene('obj_miss', (1, 8), 'I'),    # 任务提示暂时漏读
            scene('glass_walk', (1, 8), 'I'),  # 接近蓝色沙漏
            scene('start', (1, 8), 'I'),       # 出现 F「开启战斗」
            scene('battle'),                   # 核验进入战斗 HUD
            scene('door', (1, 8), 'I'),        # 战后进入选门阶段
            scene('paid'),
        ]
        with (
            patch.object(hotel.hotel_door, 'read_room_objective', side_effect=obj_fn),
            patch.object(hotel.hotel_entry, 'battle_start_action', side_effect=bs_action),
            patch.object(hotel.hotel_entry, 'battle_start_marker', side_effect=lambda f, *a: (-180, 50) if f[0] == 'glass_turn' else (0, 80)),
            patch.object(self, 'direction', side_effect=door_spy),
        ):
            msg, actions = self.simulate(scenes, enable_step_turn=True)
        # 绝不在开启战斗阶段或任务漏读阶段调用寻门
        self.assertTrue(set(door_calls).isdisjoint({'glass_turn', 'obj_miss', 'glass_walk', 'start', 'c', 'cc'}))
        self.assertIn('door', door_calls)
        self.assertIn('hotel_登记入住难度I', actions)
        self.assertIn('hotel_选择催化剂', actions)
        self.assertIn('combat', actions)
        # 沙漏接近流程完整执行：转向 -> 靠近 -> F 开启战斗 -> combat -> 战后穿门
        idx_f = actions.index('f', actions.index('hotel_选择催化剂') + 2)
        self.assertIn('w', actions[:idx_f])
        self.assertEqual(actions[idx_f + 1], 'combat')
        self.assertEqual(actions[-1], 'w')
        self.assertIn('非免费', msg)

    def test_opening_three_plus_consecutive_catalysts_and_interleaved_buffs(self):
        """场景 2 & 5：开局连续 3 次以上催化剂（含礼宾卡交替）与战后连续选卡后正常找门。"""
        scenes = [
            scene('register'),
            # 开局连续 3 次催化剂 + 1 次礼宾卡（无房号）
            scene('c'), scene('cc'),
            scene('c2'), scene('cc2'),
            scene('c3'), scene('cc3'),
            scene('l'), scene('lc'),
            # 进入第 1 房开启战斗并战斗
            scene('start', (1, 10), 'I'),
            scene('battle'),
            # 战后连续再选第 4 次催化剂 + 第 2 次礼宾卡，再寻门进第 2 房
            scene('c4'), scene('cc4'),
            scene('l2'), scene('lc2'),
            scene('door', (1, 10), 'I'),
            # 非第一房同样支持开启战斗
            scene('start', (2, 10), 'I'),
            scene('battle'),
            scene('paid'),
        ]
        msg, actions = self.simulate(scenes)
        self.assertEqual(actions.count('hotel_选择催化剂'), 4)
        self.assertEqual(actions.count('2'), 2)
        self.assertEqual(actions.count('combat'), 2)
        self.assertEqual(actions.count('w'), 1)
        self.assertIn('非免费', msg)

    def test_progress_can_start_next_group_with_page_reset_and_overlap_guard(self):
        """连续选卡重叠 2 张卡名时，经确认离页重置的全新未选页允许继续，但同组/换序永不重复确认。"""
        r = HotelProgress()
        r.sent.add('确认催化剂')
        r.record_confirmed_group('催化剂', ('水蓝贝', '蛇石灰', '沸腾矾'))
        # 无离页重置且仅 1 张不同 -> 仍拦截
        self.assertFalse(r.can_start_next_group('催化剂', ('水蓝贝', '蛇石灰', '猫眼晶'), page_reset=False))
        # 确认动画离页后出现全新未选页，且三张有效卡与上一组不同 -> 放行
        self.assertTrue(r.can_start_next_group('催化剂', ('水蓝贝', '蛇石灰', '猫眼晶'), page_reset=True))
        # 即使离页重置，完全相同的三张卡（含换序）仍绝不放行
        self.assertFalse(r.can_start_next_group('催化剂', ('沸腾矾', '水蓝贝', '蛇石灰'), page_reset=True))
        # 上一组有一张 OCR 未识别（canonical=None）但留存了原始卡名时，离页后新组（>=2 张不同）不永久锁死
        r2 = HotelProgress()
        r2.sent.add('确认催化剂')
        r2.record_confirmed_group('催化剂', None, ('水蓝贝', '残缺字', '沸腾矾'))
        self.assertTrue(r2.can_start_next_group('催化剂', ('火欧珀', '猛火油', '日出红'), page_reset=True))

    def test_mid_run_takeover_non_first_room_battle_start_stage(self):
        """场景 6：从非第一房（如 4/12）开启战斗阶段直接接手，只靠近沙漏并按 F，绝不触发寻门。"""
        door_calls = []

        def obj_fn(frame, *a, **kw):
            return hotel.hotel_door.OBJECTIVE_START_BATTLE if frame[0] in ('glass_walk', 'start') else None

        def bs_action(frame, *a, **kw):
            return {'glass_walk': ('靠近战斗目标', 'battle_walk'), 'start': ('开启旅馆战斗', 'f')}.get(frame[0])

        with (
            patch.object(hotel.hotel_door, 'read_room_objective', side_effect=obj_fn),
            patch.object(hotel.hotel_entry, 'battle_start_action', side_effect=bs_action),
            patch.object(hotel.hotel_entry, 'battle_start_marker', return_value=(0, 80)),
            patch.object(self, 'direction', side_effect=lambda f, *a, **kw: door_calls.append(f[0]) or None),
        ):
            msg, actions = self.simulate(
                [scene('glass_walk', (4, 12), 'I'), scene('start', (4, 12), 'I'), scene('battle'), scene('paid')],
                enable_step_turn=True,
            )
        self.assertEqual(door_calls, [])
        self.assertEqual(actions, ['w', 'f', 'combat'])
        self.assertIn('非免费', msg)

    def test_ineffective_near_door_moves_stop_repeating_relocate_and_log_four_stages(self):
        """连续近门转向无改善时停止沿原方向重复，触发宽域重定位、保存只遮UID诊断截图并记录四段式日志。"""
        import numpy as np

        frame_a = np.full((1080, 1920, 3), 40, dtype=np.uint8)
        frame_a[150:450, 400:1500] = (50, 75, 110)
        shots = []
        info_logs = []
        turns_sent = []
        now = [0.0]
        window = SimpleNamespace(hwnd=17)
        step_idx = [0]

        def next_frame():
            step_idx[0] += 1
            return frame_a.copy()

        task = SimpleNamespace(
            config={'最高已解锁档': 'I'},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=next_frame,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            info_set=lambda k, v: info_logs.append((k, v)),
            check_exit_policy=lambda: None,
            screenshot=lambda name, frame: shots.append((name, frame)),
        )

        def door_act(f, t, verified_prompt=False, track=None):
            if track is not None and not track.kind:
                track.kind = '补给门'
                track.x, track.y = 600, 120
                track.close_approach = True
                track.portal = (600, 120, 210)
                track.portal_source = 'upper_frame'
                track.portal_ref_type = 'upper_frame'
                track.frame_box = (420, 100, 780, 340)
                track.evidence_summary = '上半门楣+暗门洞'
                track.door_stage = '近门等待门洞复核'
            return None

        def follow_portal(track_self, f):
            # 模拟连续左转但门洞偏移丝毫未减小（偏差无改善）；宽域重定位后返回 None 触发停止
            if getattr(track_self, 'wide_recovery', False):
                track_self.reason = '近门不再可见'
                return None
            track_self.portal = (600, 120, 210)
            track_self.x, track_self.y = 600, 120
            track_self.portal_source = 'upper_frame'
            track_self.portal_ref_type = 'upper_frame'
            track_self.frame_box = (420, 100, 780, 340)
            track_self.evidence_summary = '上半门楣+暗门洞'
            return '对准近门光幕', 'left_small'

        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: None,
            activity_keys=lambda k, s, check, release_when=None: check(),
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=lambda delta, check: (check(), turns_sent.append(delta), 'turned')[-1],
            hotel_reverse_step=lambda check: check(),
        )
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_door, 'room_evidence', return_value=((3, 8), 'I')),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=True),
            patch.object(hotel.hotel_door, 'door_action', side_effect=door_act),
            patch.object(hotel.hotel_door.DoorTrack, 'follow_portal', follow_portal),
            patch.object(hotel.hotel_door.DoorTrack, 'hud_matches', return_value=True),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '停止' if step_idx[0] > 35 else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        keys = [k for k, _ in info_logs]
        self.assertIn('旅馆定位', keys)
        self.assertIn('旅馆复核通过', keys)
        self.assertIn('旅馆派发按键', keys)
        self.assertIn('旅馆移动反馈', keys)
        self.assertIn('旅馆重定位', keys)
        self.assertTrue(any('候选动作=left_small' in v and '任务目标=选择一扇门进入下一房间' in v for k, v in info_logs if k == '旅馆定位'))
        self.assertTrue(any('偏差无改善' in v and '背景变化=' in v for k, v in info_logs if k == '旅馆移动反馈'))
        self.assertTrue(any(name == '旅馆诊断_移动无改善' for name, _ in shots))
        # 连续无改善 2 次即中止重复转向（不会一直转 8 次）
        self.assertLessEqual(len(turns_sent), 3)

    def test_useless_short_reverses_stop_instead_of_mechanically_burning_all_three(self):
        """短退后静态背景几乎未变化且无新门洞证据时，最多 2 次即停止，不机械耗尽第 3 次。"""
        import numpy as np

        static_frame = np.full((1080, 1920, 3), 55, dtype=np.uint8)
        static_frame[150:450, 400:1500] = (52, 74, 106)
        reverses = []
        shots = []
        info_logs = []
        now = [0.0]
        window = SimpleNamespace(hwnd=17)
        idx = [0]

        def next_frame():
            idx[0] += 1
            return static_frame.copy()

        task = SimpleNamespace(
            config={'最高已解锁档': 'I'},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=next_frame,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            info_set=lambda k, v: info_logs.append((k, v)),
            check_exit_policy=lambda: None,
            screenshot=lambda name, frame: shots.append((name, frame)),
        )

        def door_act(f, t, verified_prompt=False, track=None):
            if track is not None and not track.kind:
                track.kind = '补给门'
                track.x, track.y = 826, 125
                track.close_approach = True
                track.portal = (826, 125, 210)
            return None

        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: None,
            activity_keys=lambda k, s, check, release_when=None: check(),
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=lambda delta, check: 'turned',
            hotel_reverse_step=lambda check: (check(), reverses.append('reverse')),
        )
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_door, 'room_evidence', return_value=((3, 8), 'I')),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=True),
            patch.object(hotel.hotel_door, 'door_action', side_effect=door_act),
            patch.object(hotel.hotel_door.DoorTrack, 'follow_portal', return_value=None),
            patch.object(hotel.hotel_door.DoorTrack, 'hud_matches', return_value=True),
            patch.object(hotel.hotel_special, 'stop_reason', return_value=None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        self.assertEqual(len(reverses), 2)
        self.assertIn('连续短退未产生有效位移', msg)
        self.assertTrue(any('实际按键=S(短退)' in v for k, v in info_logs if k == '旅馆派发按键'))
        self.assertTrue(any('短退后背景几乎未变化' in v for k, v in info_logs if k == '旅馆移动反馈'))
        self.assertTrue(any(name == '旅馆诊断_短退复核' for name, _ in shots))

    def test_reshape_direct_takeover_and_lingering_frame_never_double_presses_f(self):
        """从催化剂重塑页直接接手（无房号/无前置战斗/无前置选卡），确认后画面未切换绝不重复按 F，且不点击右卡刷新。"""
        info_logs = []
        actions_log = []
        now = [0.0]
        window = SimpleNamespace(hwnd=17)
        # 连续 18 帧完全相同的重塑画面，最后切换为 paid 停止
        frames = [('reshape1', None, None)] * 18 + [('paid', None, None)] * 3
        idx = [0]

        def next_frame():
            cur = frames[min(idx[0], len(frames) - 1)]
            idx[0] += 1
            return cur

        task = SimpleNamespace(
            config={'最高已解锁档': 'I'},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=next_frame,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            info_set=lambda k, v: info_logs.append((k, v)),
            check_exit_policy=lambda: None,
        )
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: (check(), actions_log.append(('click', label, pt))),
            activity_keys=lambda k, s, check, release_when=None: (check(), actions_log.append(('key', k[0]))),
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=lambda delta, check: 'turned',
            hotel_reverse_step=lambda check: check(),
        )

        def inspect_reshape(f, t):
            if f[0] == 'reshape1':
                return hotel.hotel_cards.RESHAPE_CONFIRM_ACTION, ('发烟硫', '熔融硫'), None
            return None, None, None

        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_cards, 'catalyst_reshape_inspect', side_effect=inspect_reshape),
            patch.object(hotel.hotel_door, 'room_evidence', side_effect=lambda f, *a: f[1:]),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=False),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f[0] == 'paid' else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        self.assertIn('非免费', msg)
        # 只按了一次 F，绝未点击任何卡片/右卡刷新箭头
        self.assertEqual(actions_log, [('key', 'f')])
        self.assertTrue(any('旧催化剂重塑画面残留未切换' in v for k, v in info_logs if k == '旅馆定位'))

    def test_consecutive_cards_and_consecutive_reshapes_then_next_page_recheck(self):
        """连续选卡 -> 连续两次不同重塑（中间夹残留旧重塑帧）-> 继续选礼宾卡 -> 开启战斗 -> 战斗 -> 选门，不假定重塑后必寻门。"""
        reshape_map = {
            'r1': (hotel.hotel_cards.RESHAPE_CONFIRM_ACTION, ('发烟硫', '熔融硫'), None),
            'r2': (hotel.hotel_cards.RESHAPE_CONFIRM_ACTION, ('云母铀', '炽晶铀'), None),
        }
        door_calls = []

        def inspect_reshape(f, t):
            return reshape_map.get(f[0], (None, None, None))

        def obj_fn(f, *a, **kw):
            if f[0] == 'start':
                return hotel.hotel_door.OBJECTIVE_START_BATTLE
            if f[0] == 'door':
                return hotel.hotel_door.OBJECTIVE_CHOOSE_DOOR
            return None

        with (
            patch.object(hotel.hotel_cards, 'catalyst_reshape_inspect', side_effect=inspect_reshape),
            patch.object(hotel.hotel_door, 'read_room_objective', side_effect=obj_fn),
            patch.object(self, 'direction', side_effect=lambda f, *a, **kw: (door_calls.append(f[0]), ('靠近战斗门', 'w') if f[0] == 'door' else None)[1]),
        ):
            scenes = [
                scene('c'), scene('cc'),
                scene('r1'), scene('r1'),  # 第一次重塑 + 残留旧帧不应重复按 F
                scene('r2'),               # 第二次不同重塑目标应正常按 F 一次
                scene('c2'), scene('cc2'), # 重塑后继续出现第二轮催化剂
                scene('l'), scene('lc'),   # 继续出现礼宾卡
                scene('start', (2, 8), 'I'),
                scene('battle'),
                scene('door', (2, 8), 'I'),
                scene('paid'),
            ]
            msg, actions = self.simulate(scenes)

        self.assertIn('非免费', msg)
        # 确认催化剂1(f) + 重塑1(f) + 重塑2(f) + 确认催化剂2(f) + 确认礼宾卡(f) + 开战(f) = 6 次 f
        self.assertEqual(actions.count('f'), 6)
        self.assertEqual(actions.count('hotel_选择催化剂'), 2)
        self.assertEqual(actions.count('2'), 1)
        self.assertEqual(actions.count('combat'), 1)
        self.assertEqual(actions.count('w'), 1)
        # 选卡、重塑、开启战斗和战斗期间绝不调用寻门（仅选门及持 W 结束复核时调用）
        self.assertTrue(set(door_calls).isdisjoint({'c', 'cc', 'r1', 'r2', 'c2', 'cc2', 'l', 'lc', 'start', 'battle'}))

    def test_reshape_title_only_logs_specific_reject_reason_not_generic_waiting_room(self):
        """重塑页仅见标题但按钮遮挡或有费用提示时，旅馆复核记录具体拒绝原因，不再笼统显示等待房间进度。"""
        info_logs = []
        now = [0.0]
        window = SimpleNamespace(hwnd=17)
        frames = [('bad_reshape', None, None)] * 8 + [('paid', None, None)] * 3
        idx = [0]

        def next_frame():
            cur = frames[min(idx[0], len(frames) - 1)]
            idx[0] += 1
            return cur

        task = SimpleNamespace(
            config={'最高已解锁档': 'I'},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=next_frame,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            info_set=lambda k, v: info_logs.append((k, v)),
            check_exit_policy=lambda: None,
        )
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: None,
            activity_keys=lambda k, s, check, release_when=None: None,
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=lambda delta, check: 'turned',
            hotel_reverse_step=lambda check: None,
        )
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_cards, 'catalyst_reshape_inspect',
                         side_effect=lambda f, t: (None, None, '确认区出现费用文字(100)') if f[0] == 'bad_reshape' else (None, None, None)),
            patch.object(hotel.hotel_door, 'room_evidence', side_effect=lambda f, *a: f[1:]),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=False),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '非免费，停止' if f[0] == 'paid' else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        review_logs = [v for k, v in info_logs if k == '旅馆复核']
        self.assertTrue(any('催化剂重塑页未通过核验：确认区出现费用文字(100)' in v for v in review_logs))
        self.assertFalse(any('等待房间进度' in v for v in review_logs))

    def test_alternating_ocr_miss_and_template_mismatch_breaks_deadlock_via_relock(self):
        """复现 22:40 奇偶帧「门标失配 <-> 原锁定门未被识别」交替死循环：统一累计失联次数并主动重锁恢复，绝不卡死到 75 秒超时。"""
        seen_tracks = []
        relocked = False

        def direction(frame, *args, track=None, **kwargs):
            nonlocal relocked
            tag = frame[0]
            if track is not None:
                seen_tracks.append(track)
            if tag == 'door':
                if track is not None and not track.kind:
                    if len({id(t) for t in seen_tracks}) > 1:
                        relocked = True
                    track.kind, track.x, track.y, track.scale = '补给门', 1472, 286, 1
                    track.door_counts = (0, 1)
                    track.door_stage = '首次锁定门标'
                return '对准补给门', 'right'
            if tag == 'seen':
                if track is not None:
                    track.block_search = True
                    track.door_counts = (0, 1)
                    track.door_stage = '门标失配'
                    track.template_score = 0.21
                    track.last_candidate = (1460, 289)
                return None
            if tag == 'lost':
                if track is not None:
                    track.block_search = False
                    track.door_counts = (0, 0)
                    track.door_stage = '原锁定门未被识别'
                return None
            return None

        scenes = (
            [scene('door', (3, 8), 'I')] * 5
            + [scene('seen', (3, 8), 'I'), scene('lost', (3, 8), 'I')] * 4
            + [scene('door', (3, 8), 'I')] * 4
            + [scene('paid')] * 4
        )
        with patch.object(self, 'direction', side_effect=direction):
            msg, actions = self.simulate(scenes, count=1, config={'最高已解锁档': 'I'}, enable_step_turn=True)

        self.assertTrue(relocked)
        self.assertIn('非免费', msg)
        self.assertEqual(len(actions), 2)
        self.assertGreaterEqual(len({id(t) for t in seen_tracks}), 2)

    def test_stagnation_without_actual_progress_triggers_relock_and_avoids_routine_portal_screenshot_spam(self):
        """长期无实际进展主动重锁并保存诊断截图；普通未检测到门框不重复触发门洞突变拦截截图。"""
        import numpy as np

        frame_real = np.full((1080, 1920, 3), 40, dtype=np.uint8)
        shots = []
        info_logs = []
        now = [0.0]
        window = SimpleNamespace(hwnd=17)
        step = [0]

        def next_frame():
            step[0] += 1
            now[0] += 1.6  # 每帧推进 1.6 秒，快速跨越 10 秒无进展阈值
            return frame_real.copy()

        task = SimpleNamespace(
            config={'最高已解锁档': 'I'},
            executor=SimpleNamespace(feature_set=object(), method=SimpleNamespace(hwnd_window=window)),
            next_frame=next_frame,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            info_set=lambda k, v: info_logs.append((k, v)),
            check_exit_policy=lambda: None,
            screenshot=lambda name, frame: shots.append((name, frame)),
        )

        def door_act(f, t, verified_prompt=False, track=None):
            if track is not None and not track.kind:
                track.kind, track.x, track.y = '补给门', 1472, 286
                track.door_counts = (0, 0)
                track.door_stage = '原锁定门未被识别'
            elif track is not None:
                track.door_counts = (0, 0)
                track.door_stage = '原锁定门未被识别'
                # 模拟仅偶尔产生候选转向但从未实际派发，不代表恢复
            return None

        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: None,
            activity_keys=lambda k, s, check, release_when=None: None,
            hotel_turn=lambda d, check: 'blocked',
            hotel_turn_step=lambda delta, check: 'blocked',
            hotel_reverse_step=lambda check: None,
        )
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'monotonic', side_effect=lambda: now[0]),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_cards, 'catalyst_reshape_inspect', return_value=(None, None, None)),
            patch.object(hotel.hotel_door, 'room_evidence', return_value=((3, 8), 'I')),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=True),
            patch.object(hotel.hotel_door, 'door_action', side_effect=door_act),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda f, *a: '停止' if step[0] >= 12 else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        self.assertTrue(any('长期无进展' in v for k, v in info_logs if k == '旅馆定位'))
        self.assertTrue(any(name == '旅馆诊断_长期无进展' for name, _ in shots))
        self.assertFalse(any(name == '旅馆诊断_门洞突变拦截' for name, _ in shots))

    def test_turn_controller_deadband_stops_micro_oscillation(self):
        """beta.9: 剩余偏差落入最小步长死区或过冲后足够接近中心时返回 0，防止 ±30 反复横摆。"""
        ctrl = hotel._TurnController(px_per_unit=0.45)
        for small in (-14, -6, -1, 0, 1, 3, 6, 14):
            self.assertEqual(ctrl.compute_step(small), 0)
        self.assertEqual(ctrl.compute_step(22, overshot=True), 0)
        self.assertEqual(ctrl.compute_step(-22, overshot=True), 0)
        self.assertGreater(ctrl.compute_step(65), 0)
        self.assertLess(ctrl.compute_step(-65), 0)

        # 当传入当前对齐容差 align_tol 时，死区不得大于 align_tol，杜绝高灵敏度或半程校正/过冲零步长循环。
        fast_ctrl = hotel._TurnController(px_per_unit=1.5)
        # 原始死区 round(30 * 1.5 * 0.75) = 34 > TURN_CENTER_PX(28) > midpoint(22)
        self.assertEqual(fast_ctrl.compute_step(28, max_deadband=28), 0)
        self.assertGreater(fast_ctrl.compute_step(30, max_deadband=28), 0)
        self.assertLess(fast_ctrl.compute_step(-30, max_deadband=28), 0)
        self.assertEqual(fast_ctrl.compute_step(22, overshot=True, max_deadband=22), 0)
        self.assertGreater(fast_ctrl.compute_step(24, overshot=True, max_deadband=22), 0)
        self.assertLess(fast_ctrl.compute_step(-24, overshot=True, max_deadband=22), 0)

    def test_high_sensitivity_turn_never_stalls_in_zero_step_loop(self):
        """高灵敏度（原始死区 34px > 半程对齐容差 22px）且偏差 26px 时必须正常转向收敛并前进，不陷入零步长死循环。"""
        import numpy as np
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        window = SimpleNamespace(hwnd=17)
        turn_steps = []
        walks = []
        room_now = [(2, 8)]
        # 半程校正容差 align_tol=22，初始门标偏移 +26px（落在 22 < 26 <= 原始死区34 的原零步长死循环区间）
        aim = hotel.hotel_door.aim_x_for(220)
        door_x = [aim + 26]

        def step_turn(delta, guard):
            turn_steps.append(delta)
            door_x[0] -= round(delta * 1.0)
            return 'turned'

        def do_walk(keys, dur, guard, release_when=None):
            walks.append(keys)
            room_now[0] = (3, 8)

        def door_act(f, t, verified_prompt=True, track=None):
            track.kind = '战斗门'
            track.x, track.y = door_x[0], 220
            track.midpoint_check = True
            track.door_counts = (1, 0)
            track.other_counts = (0, 0)
            track.block_search = False
            track.door_stage = '首次锁定门标'
            return track.direction()

        def follow_door(self, f, turning=False, walking=False):
            self.x, self.y = door_x[0], 220
            return self.direction(walking=walking)

        task = SimpleNamespace(
            config={'总超时（秒）': 60, '旅馆难度': '最低'},
            executor=SimpleNamespace(method=SimpleNamespace(hwnd_window=window), feature_set=None),
            next_frame=lambda: frame,
            sleep=lambda s: None,
            info_set=lambda k, v: None,
            check_exit_policy=lambda: None,
            screenshot=lambda *a, **kw: None,
        )
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            capture=SimpleNamespace(get_frame_for_probe=lambda timeout: frame),
            send_reward_esc=lambda check: None,
            click_client=lambda label, pt, check: None,
            activity_keys=do_walk,
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=step_turn,
            hotel_reverse_step=lambda check: None,
        )
        fast_ctrl = hotel._TurnController(px_per_unit=1.5)
        fast_ctrl.calibrated = True
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel, '_TurnController', return_value=fast_ctrl),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_cards, 'catalyst_reshape_inspect', return_value=(None, None, None)),
            patch.object(hotel.hotel_door, 'room_evidence', side_effect=lambda *a: (room_now[0], 'I')),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=True),
            patch.object(hotel.hotel_door, 'door_action', side_effect=door_act),
            patch.object(hotel.hotel_door.DoorTrack, 'follow', follow_door),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda *a: '换房结束' if room_now[0] == (3, 8) else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            msg = hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        self.assertIn('换房结束', msg)
        self.assertTrue(len(turn_steps) >= 1 and turn_steps[0] > 0, f'应发出正向非零转向而非零步长循环: {turn_steps}')
        self.assertIn(('w',), walks)

    def test_todo_entry_transition_rejection_and_ready_card_click(self):
        """待办事项页签切换过渡期给出明确拒绝原因且不盲点，卡片渲染就绪后动态点击主画作区域。"""
        import numpy as np
        from src.daily_flow.modules import hotel_entry

        frame = np.full((1080, 1920, 3), 25, dtype=np.uint8)
        tab_boxes = [
            SimpleNamespace(name='城中漫游', x=302, y=220, width=148, height=34),
            SimpleNamespace(name=hotel_entry.HOTEL, x=904, y=224, width=138, height=28),
            SimpleNamespace(name='假想实验', x=1212, y=224, width=96, height=28),
        ]
        card_boxes = []

        def fake_ocr(*, frame, x, y, to_x, to_y, threshold):
            return tab_boxes if round(y * 1080) <= 200 else card_boxes

        task = SimpleNamespace(ocr=fake_ocr)
        words = {
            (90, 22, 260, 68): '待办事项',
            (90, 52, 290, 102): hotel_entry.HOTEL,
            (100, 29, 297, 98): '待办事项' + hotel_entry.HOTEL,
        }
        with patch.object(hotel_entry, '_text', side_effect=lambda f, t, b: words.get(b, '')):
            # 1. 页签刚切换、亮底尚未稳定 -> 拒绝并等待
            self.assertIsNone(hotel_entry.entry_action(frame, task, lambda *a, **k: None))
            self.assertEqual(
                hotel_entry.todo_entry_reject_reason(frame, task),
                '希尔伯特旅馆页签切换过渡中，等待亮底稳定',
            )
            # 2. 页签亮底已稳定、卡片尚未加载 -> 拒绝并等待
            frame[218:258, 888:1058] = 225
            self.assertIsNone(hotel_entry.entry_action(frame, task, lambda *a, **k: None))
            self.assertEqual(
                hotel_entry.todo_entry_reject_reason(frame, task),
                '希尔伯特旅馆活动卡片加载中，等待渲染完成',
            )
            # 3. 卡片完整渲染 -> 动态定位画作中央点击点，严格避开积分兑换
            rng = np.random.default_rng(11)
            frame[380:660, 420:740] = rng.integers(30, 200, size=(280, 320, 3), dtype=np.uint8)
            card_boxes[:] = [
                SimpleNamespace(name='每周积分230/3000', x=316, y=337, width=190, height=37),
                SimpleNamespace(name=hotel_entry.HOTEL, x=498, y=677, width=150, height=28),
                SimpleNamespace(name='积分兑换', x=388, y=754, width=66, height=22),
            ]
            act = hotel_entry.entry_action(frame, task, lambda *a, **k: None)
            self.assertIsNotNone(act)
            self.assertEqual(act[0], '点击希尔伯特旅馆卡片')
            self.assertLessEqual(act[1][1], 754 - 80)

    def test_near_portal_alignment_stops_turning_once_within_tolerance(self):
        """beta.9: 近门转向后进入可通行容差立即停止微调并前进，不出现反复 ±30 振荡停机。"""
        import numpy as np
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        window = SimpleNamespace(hwnd=17)
        info_logs = []
        turn_steps = []
        walks = []
        room_now = [(3, 8)]
        portal_x = [935]  # aim=859, 初始偏移 +76px (> tol 46) 需要右转一次

        def step_turn(delta, guard):
            turn_steps.append(delta)
            # 右转使画面门洞左移，落入 859±46 容差内
            portal_x[0] = max(845, portal_x[0] - round(delta * 0.45))
            return 'turned'

        def do_walk(keys, dur, guard, release_when=None):
            walks.append(keys)
            room_now[0] = (4, 8)

        def follow_portal(self, f):
            p = (portal_x[0], 294, 155)
            self.portal = p
            self.x, self.y = p[0], p[1]
            self.close_approach = True
            return self._portal_direction_for(p, ref_type='lintel')

        def door_act(f, t, verified_prompt=True, track=None):
            track.kind = '补给门'
            track.x, track.y = portal_x[0], 294
            track.portal = (portal_x[0], 294, 155)
            track.close_approach = True
            track.door_counts = (0, 0)
            track.other_counts = (0, 0)
            track.block_search = False
            track.door_stage = '近门等待门洞复核'
            return None

        task = SimpleNamespace(
            config={'总超时（秒）': 60, '旅馆难度': '最低'},
            executor=SimpleNamespace(method=SimpleNamespace(hwnd_window=window), feature_set=None),
            next_frame=lambda: frame,
            sleep=lambda s: None,
            info_set=lambda k, v: info_logs.append((k, str(v))),
            check_exit_policy=lambda: None,
            screenshot=lambda *a, **kw: None,
        )
        native = SimpleNamespace(
            size=(1920, 1080), hwnd_window=window, target=17, check=lambda: None,
            capture=SimpleNamespace(get_frame_for_probe=lambda timeout: frame),
            send_reward_esc=lambda check: None,
            hotel_scroll=lambda check, n, v: n,
            click_client=lambda label, pt, check: None,
            activity_keys=do_walk,
            hotel_turn=lambda d, check: 'turned',
            hotel_turn_step=step_turn,
            hotel_reverse_step=lambda check: None,
        )
        with (
            patch.object(hotel, 'FrameGate', return_value=SimpleNamespace(accept=lambda f, *a, **kw: f)),
            patch.object(hotel, 'check_key_runtime'),
            patch.object(hotel.battle_mode, 'available', return_value=True),
            patch.object(hotel.battle_mode, 'ensure_simple'),
            patch.object(hotel.battle_mode, 'classify', return_value=('in_combat', None)),
            patch.object(hotel.hotel_entry, 'entry_action', return_value=None),
            patch.object(hotel.hotel_entry, 'room_start', return_value=False),
            patch.object(hotel.hotel_cards, 'cards_action', return_value=None),
            patch.object(hotel.hotel_cards, 'catalyst_reshape_inspect', return_value=(None, None, None)),
            patch.object(hotel.hotel_door, 'room_evidence', side_effect=lambda *a: (room_now[0], 'I')),
            patch.object(hotel.hotel_door, 'room_prompt', return_value=True),
            patch.object(hotel.hotel_door, 'door_action', side_effect=door_act),
            patch.object(hotel.hotel_door.DoorTrack, 'follow_portal', follow_portal),
            patch.object(hotel.hotel_special, 'stop_reason', side_effect=lambda *a: '停止' if room_now[0] == (4, 8) else None),
            patch.object(hotel.combat, 'Player', return_value=SimpleNamespace(step=lambda f, *a: {'page': 'unknown'})),
        ):
            hotel.run_hotel(task, native, SimpleNamespace(assert_valid=lambda: None), SimpleNamespace(assert_clear=lambda: None))

        self.assertGreaterEqual(len(turn_steps), 1)
        self.assertLessEqual(len(turn_steps), 2)
        self.assertTrue(all(s > 0 for s in turn_steps))
        self.assertIn(('w',), walks)
        self.assertFalse(any('反复左右偏移' in v for k, v in info_logs))
