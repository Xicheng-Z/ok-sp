import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.key_runtime import check_key_runtime, hold_keys
from src.daily_flow.activities import (
    continuation, point_allowed, result_route, run_activity,
)
from src.daily_flow.actions import acquire_window_lease


class ActivityCases(unittest.TestCase):
    def test_repeat_is_bounded_and_conflicts_stop(self):
        end = dict(page='result', won=True, next=None, last=None, again=(964,984))
        self.assertIsNone(continuation(end, True, 5, False))
        self.assertIsNone(continuation(end, True, 0, True))
        self.assertIsNone(continuation(dict(end, won=False), True, 4, True))
        self.assertIsNone(continuation(dict(end, last=False), True, 4, True))
        self.assertEqual(continuation(end, True, 4, True), ('重新挑战',(964,984)))
        step = dict(end, next=(400,900))
        self.assertEqual(continuation(step, True, 3, False), ('下一关',(400,900)))
        self.assertIsNone(continuation(step, False, 3, False))
        self.assertIsNone(continuation(step, True, 3, True))

    def test_no_claim_or_shop_purchase(self):
        self.assertTrue(point_allowed('vine','shop',(1185,963)))
        for page in ('shop','hand','unknown','result'):
            for point in ((1315,988),(740,947)):
                self.assertFalse(point_allowed('vine',page,point))
        self.assertFalse(point_allowed('coffee','beans',(1295,989)))
        self.assertFalse(point_allowed('riding', 'setup', (1500, 960)))  # 旧按钮中心也不能点
        self.assertTrue(point_allowed('vine', 'hand', (1353, 965)))  # 第九张
        self.assertTrue(point_allowed('vine', 'hand', (569, 938)))
        self.assertFalse(point_allowed('vine', 'hand', (1353, 692)))

    def test_releases_all_keys_if_one_release_fails(self):
        events = []

        def release(key):
            events.append('-'+key)
            if key == 'a':
                raise RuntimeError('release failed')

        fake = SimpleNamespace(press=lambda key: events.append('+'+key), release=release)
        with self.assertRaisesRegex(RuntimeError, 'release failed'):
            hold_keys(lambda k: (fake, k), ('w', 'a'), 0, lambda: None)
        self.assertEqual(events, ['+w', '+a', '-a', '-w'])

    def test_pause_inside_key_hold_never_blocks(self):
        for who in ('task', 'executor'):
            executor = SimpleNamespace(paused=False, check_enabled=Mock())
            task = SimpleNamespace(paused=False, executor=executor)
            fake = Mock()
            fake.press.side_effect = lambda _: setattr(task if who == 'task' else executor, 'paused', True)
            with self.assertRaisesRegex(RuntimeError, '暂停'):
                hold_keys(lambda k: (fake,k), ('space',), .95, lambda: check_key_runtime(task))
            executor.check_enabled.assert_called_once_with(check_pause=False)
            fake.release.assert_called_once_with('space')

    def test_last_detection_independent_of_advance_and_next_must_match(self):
        end = dict(page='result', won=True, next=None, last=None, again=(964,984))
        def hit(name, x, y, r, b, threshold):
            if name == 'vine_next_stage':
                self.assertEqual((x,y,r,b), (460,912,1460,1040))
                return None
            return (850, 194)
        self.assertEqual(result_route(end, 'vine', hit, False, 2, False), ('重新挑战',(964,984)))
        self.assertIsNone(result_route(dict(end, last=False), 'vine', hit, True, 2, True))
        self.assertIsNone(result_route(dict(end, next=(410,90)), 'vine', hit, True, 2, False))

    def simulate(self, views, mode='coffee', *, options=None, clock=None, settings=None, sync_cursor=False):
        window = SimpleNamespace(hwnd=5)
        native = SimpleNamespace(hwnd_window=window, target=5, size=(1920,1080), check=Mock(),
                                 click_client=Mock(), activity_keys=Mock())
        executor = SimpleNamespace(method=SimpleNamespace(hwnd_window=window),
                                   feature_set=Mock(), _last_frame_time=0)
        def next_frame():
            executor._last_frame_time += 1
            return SimpleNamespace(shape=(1080,1920,3))
        config = {'总超时（秒）': 120, '末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': False}
        config.update(settings or {})
        task = SimpleNamespace(executor=executor, next_frame=next_frame, config=config,
                               info_set=Mock(), sleep=Mock(), vine_retry=options or {})
        if clock is not None:
            task.sleep.side_effect = lambda seconds: setattr(clock, 'now', clock.now+seconds)
        player = SimpleNamespace(chapter=(1,8) if mode == 'vine' else None, receipts=0)
        script = iter(views) if not callable(views) else None
        awaiting, shown = [], [None]

        native.sync_cursor = sync_cursor

        def submitted(key, point, *args, **kwargs):
            # 记录出牌或弃牌提交（按钮 y=692）时的计数，不记录画面。
            if key == 'activity_hand' and point[1] == 692 and shown[0]:
                counter = 'plays' if shown[0].get('action') == 'play' else 'discards'
                awaiting[:] = [(counter, shown[0].get(counter))]
        native.click_client.side_effect = submitted

        def step(*args):
            state = views(*args) if script is None else next(script)
            if state.get('page') == 'hand':
                if awaiting and type(awaiting[0][1]) is int and state.get(awaiting[0][0]) == awaiting[0][1] - 1:
                    # 与真实 vine.Player 一致：提交后对应次数减一的手牌页才表示回执已确认，每手只加一次（#146）。
                    awaiting.clear()
                    player.receipts += 1
                shown[0] = state
            return state
        player.step = step
        with acquire_window_lease() as lease:
            result = run_activity(task, native, lease, SimpleNamespace(assert_clear=Mock()),
                                  mode, lambda: player, ())
        return native,result

    def test_background_start_retries_once_only_on_unchanged_list(self):
        start = dict(page='list', label='理论与实践 · 开始制作', click=(1667, 932))
        for gap, count in [(start, 2), (dict(page='transition'), 1)]:
            with self.subTest(gap=gap), patch('src.daily_flow.activities.monotonic',
                                               side_effect=(n/10 for n in range(500))):
                native, _ = self.simulate([start, start, gap] + [start]*120, sync_cursor=True)
            self.assertEqual(native.click_client.call_count, count)
            self.assertEqual(native.click_client.call_args_list[0].kwargs, {})
            if count == 2:
                self.assertEqual(native.click_client.call_args.args[:2], ('activity_list', start['click']))

    def test_reconnect_revokes_background_coffee_retry(self):
        start = dict(page='list', label='理论与实践 · 开始制作', click=(1667, 932))
        with patch('src.daily_flow.activities.monotonic', side_effect=(n/10 for n in range(500))), \
                patch('src.daily_flow.activities.is_reconnecting', return_value=True), \
                patch('src.daily_flow.activities.reconnect.wait') as wait:
            native, _ = self.simulate([start, start, dict(page='transition')] + [start]*120, sync_cursor=True)
        wait.assert_called_once()
        native.click_client.assert_called_once()

    def test_no_second_click_without_receipt(self):
        click = {'page':'beans','label':'小杯','click':(1506,503)}
        end = {'page':'result','won':True,'again':(960,987)}
        native,status = self.simulate([click,click,click,click,{'page':'transition'},click,click,end])
        self.assertIn('结算',status)
        self.assertEqual(native.click_client.call_count,1)
        native.activity_keys.assert_not_called()
        native,_ = self.simulate([end])
        native.click_client.assert_not_called()

    def test_vine_challenge_waits_then_rechecks_before_single_click(self):
        challenge = dict(page='challenge', click=(1681,940), label='挑战红蔷薇')
        done = dict(page='stuck', label='结束')
        native, _ = self.simulate([challenge, dict(page='transition'), done], 'vine')
        native.click_client.assert_not_called()
        native, _ = self.simulate([challenge]*5+[done], 'vine')
        native.click_client.assert_called_once()
        self.assertEqual(native.click_client.call_args.args[:2], ('activity_challenge', (1681,940)))

    def test_tutorial_dismissed_once_and_win_stops_before_reward(self):
        tutorial = dict(page='tutorial', click=(960,1010), label='红藤秘弈-内幕交换 · 确定')
        settle = dict(page='win_settle', click=(700,970), label='竞秘成功 · 结算')
        summary = dict(page='win_summary', click=(960,1004), label='竞秘成功 · 点击空白继续')
        reward = dict(page='result', won=True, again=None)
        native,status = self.simulate([tutorial]*4+[settle]*3+[summary]*3+[reward], 'vine')
        self.assertIn('结算',status)
        self.assertEqual([c.args[1] for c in native.click_client.call_args_list],
                         [(960,1010), (700,970), (960,1004)])
        native,_ = self.simulate([tutorial, reward], 'vine')
        native.click_client.assert_not_called()

    def test_vine_free_progress_skips_exits_then_starts_only_unlocked_stage(self):
        skip = dict(page='skip_reward', label='跳过行程奖励', click=(799,989))
        leave = dict(page='exit_win', label='退出结算，前往下一关', click=(799,989))
        self.assertFalse(point_allowed('vine', 'skip_reward', (1213,989)))
        self.assertFalse(point_allowed('vine', 'exit_win', (1213,989)))
        challenge = dict(page='challenge', label='挑战红蔷薇', click=(1681,940))
        stage = dict(page='stage', label='开始竞秘', click=(1668,988))
        choices = {'领取次数':0, '通关后进入下一关':True}
        views = [skip]*4+[leave]*3+[challenge]*2
        with patch('src.daily_flow.modules.vine_progress.next_stage_ready', side_effect=[False, True, True]):
            native,_ = self.simulate(views+[stage]*3+[dict(page='stuck',label='结束')],
                                     'vine', settings=choices)
        self.assertEqual([c.args[0] for c in native.click_client.call_args_list],
                         ['activity_skip_reward','activity_exit_win','activity_challenge','activity_stage'])
        clock = SimpleNamespace(now=0.)
        with patch('src.daily_flow.activities.monotonic', side_effect=lambda: clock.now), \
                patch('src.daily_flow.modules.vine_progress.next_stage_ready', return_value=False):
            native,status = self.simulate(views+[stage]*40, 'vine', settings=choices, clock=clock)
        self.assertIn('未确认选中',status)
        self.assertEqual(native.click_client.call_count,3)
        for disabled in ({'领取次数':1}, {'通关后进入下一关':False}, {'当前关为末关':True}):
            native,_ = self.simulate([skip]*2,'vine',settings={**choices, **disabled})
            native.click_client.assert_not_called()

    def test_vine_selects_next_row_once_then_waits_for_verified_start(self):
        skip = dict(page='skip_reward', label='跳过行程奖励', click=(799,989))
        leave = dict(page='exit_win', label='退出结算，前往下一关', click=(799,989))
        challenge = dict(page='challenge', label='挑战红蔷薇', click=(1681,940))
        stage = dict(page='stage', label='开始竞秘', click=(1668,988))
        choices = {'领取次数':0, '通关后进入下一关':True}
        views = [skip]*4+[leave]*3+[challenge]*2+[stage]*4+[dict(page='stuck',label='结束')]
        with patch('src.daily_flow.modules.vine_progress.next_stage_ready', side_effect=[False,False,True,True]), \
                patch('src.daily_flow.modules.vine_progress.next_stage_selection', return_value=(180,290)):
            native,_ = self.simulate(views,'vine',settings=choices)
        self.assertEqual([call.args[:2] for call in native.click_client.call_args_list],[
            ('activity_skip_reward',(799,989)),('activity_exit_win',(799,989)),
            ('activity_challenge',(1681,940)),('vine_next_stage_row',(180,290)),
            ('activity_stage',(1668,988))])

    def test_vine_retry_only_same_unselected_card_and_never_submit(self):
        cards = ('9B','9G','7B','6R','5B','5G','4R','3B')
        pick = dict(page='hand', label='选择第3张', click=(801,965), cards=cards,
                    selected=(), plays=4, discards=3, action='play')
        done = dict(page='stuck',label='结束')
        for options,limit in [({},3), ({'红藤重试次数':0},3), ({'红藤重试次数':1},1)]:
            # 模拟稳定画面停留，每次读钟推进 0.1 秒。
            with patch('src.daily_flow.activities.monotonic',side_effect=(n/10 for n in range(500))):
                native,_ = self.simulate([pick]*24+[done],'vine',options=options)
            self.assertEqual([c.args[1] for c in native.click_client.call_args_list],
                             [(801,965)]+[(801,938)]*limit)
        for action,point in [('play',(1117,692)),('discard',(601,692))]:
            submit = dict(pick,label=action,action=action,selected=(2,),click=point)
            with patch('src.daily_flow.activities.monotonic',side_effect=(n/10 for n in range(500))):
                native,_ = self.simulate([submit]*18+[done], 'vine')
            native.click_client.assert_called_once()

    def test_machine_and_business_tab_cannot_activate_unrelated_keys(self):
        self.assertTrue(point_allowed('coffee','stage',(178,123)))
        self.assertFalse(point_allowed('coffee','stage',(368,124)))
        prompt = {'page':'enter','keys':('f',),'seconds':.06}
        fake, _ = self.simulate([prompt, prompt])
        self.assertEqual(fake.activity_keys.call_count, 1)
        self.assertEqual(fake.activity_keys.call_args.args[:2], (('f',), .06))
        fake, _ = self.simulate([dict(prompt, keys=('space',))])
        fake.activity_keys.assert_not_called()

    def test_vine_resume_and_round_confirmation_are_distinct(self):
        self.assertFalse(point_allowed('vine', 'stage', (1558, 989)))  # 未完成局的「结算」
        for label, x in [('继续游戏', 1777), ('开始竞秘', 1668)]:
            stage = dict(page='stage', label=label, click=(x, 988))
            start = dict(page='round', label='回合开始', click=(960,969))
            play = dict(page='hand', label='出牌·同族', action='play', plays=4, click=(1117,692))
            win = dict(page='round_win', label='回合胜利继续', click=(960,969))
            shop = dict(page='shop', label='下一回合', click=(1209,968))
            done = dict(page='stuck', label='停止')
            native,_ = self.simulate([stage]*3+[start]*2+[play]*2+[win]*4+[shop]*2+
                                     [start]*2+[play]*2+[done], 'vine')
            self.assertEqual([c.args[0] for c in native.click_client.call_args_list],
                             ['activity_'+k for k in ('stage','round','hand','round_win','shop','round','hand')])

    def test_reading_retries_never_click_a_partial_hand(self):
        partial = dict(page='unknown',reason='出牌或弃牌剩余次数未读全')
        for n in (1,3,5):
            native, result = self.simulate([partial]*(n+1),'vine', options={'红藤重新识别次数':n})
            self.assertIn(f'已重新识别 {n} 次', result)
            native.click_client.assert_not_called()
        pick = dict(page='hand', label='选择第2张', click=(691,965),selected=(),
                    cards=('aB','qR','qB','8Y','8B','6Y','5Y','2Y'),plays=1,discards=0)
        native,_ = self.simulate([partial,partial,pick,partial,pick,pick,dict(page='stuck',label='停止')],'vine')
        native.click_client.assert_called_once()

    def test_failure_stats_advance_once_without_retry_or_claim(self):
        summary = dict(page='loss_summary', label='竞秘失败 · 点击空白继续', click=(960,1004))
        end = dict(page='result', won=False)
        for prefix in ([], [dict(page='hand',click=(1117,692),label='出牌·散证',action='play',plays=1)]*2):
            native,_ = self.simulate(prefix+[summary]*5+[end], 'vine')
            keys = [c.args[0] for c in native.click_client.call_args_list]
            self.assertEqual(keys.count('activity_loss_summary'),1)
            self.assertNotIn('vine_claim', keys)
            self.assertNotIn('activity_result', keys)

    def test_failure_prompt_retry_only_while_same_statistics_visible(self):
        summary = dict(page='loss_summary', label='竞秘失败 · 点击空白继续', click=(960,1004))
        with patch('src.daily_flow.activities.monotonic',side_effect=(n/10 for n in range(500))):
            native,_ = self.simulate([summary]*14+[dict(page='result',won=False)],'vine',
                                     options={'红藤重试次数':1})
        self.assertEqual([c.args[:2] for c in native.click_client.call_args_list],
                         [('activity_loss_summary',(960,1004))]*2)

    def test_vine_reset_selection_is_not_an_action_receipt(self):
        for action, label, point, count in [('play', '出牌·散证', (1117,692), 'plays'),
                                            ('discard', '弃牌', (601,692), 'discards')]:
            before = dict(page='hand', action=action, cards=('aR','kG','qY','9B','8G','6Y','4R','2B'),
                          selected=(0,), label=label, click=point, plays=2, discards=2)
            reset = dict(before, selected=(), label='选择第1张', click=(581,965))
            end = dict(page='result', won=False)
            sequence = [before,before,reset,reset,before,before]
            native,_ = self.simulate(sequence+[end], 'vine')
            self.assertEqual(native.click_client.call_count, 1)
            next_hand = dict(reset, **{count: 1})
            native,_ = self.simulate(sequence+[next_hand,next_hand,end], 'vine')
            self.assertEqual([c.args[1] for c in native.click_client.call_args_list], [point, (581,965)])

    def test_vine_wave_animation_waits_without_spending_hand_rereads(self):
        # 真实反馈：出牌后人物挥手，手牌消失超过三次重识别的时间。
        cards = ('aR','kG','qY','9B','8G','6Y','4R','2B')
        partial = dict(page='unknown', reason='手牌未读全')
        done = dict(page='stuck', label='已继续')
        for action, point, counter in (
                ('play', (1117,692), 'plays'), ('discard', (601,692), 'discards')):
            with self.subTest(action=action):
                before = dict(page='hand', action=action, cards=cards, selected=(0,),
                              label=action, click=point, plays=4, discards=3)
                after = dict(before, selected=(), label='选择第1张', click=(581,965),
                             **{counter: before[counter]-1})
                clock = SimpleNamespace(now=0.)
                with patch('src.daily_flow.activities.monotonic', side_effect=lambda: clock.now):
                    native, result = self.simulate(
                        [before]*2+[partial]*60+[after]*2+[done], 'vine', clock=clock)
                self.assertEqual(result, '已继续')
                self.assertGreater(clock.now, 12)
                self.assertEqual([call.args[1] for call in native.click_client.call_args_list],
                                 [point, (581,965)])

    def test_vine_animation_can_end_at_round_win_instead_of_new_hand(self):
        before = dict(page='hand', action='play', label='出牌', click=(1117,692), plays=1)
        win = dict(page='round_win', label='回合胜利继续', click=(960,969))
        clock = SimpleNamespace(now=0.)
        with patch('src.daily_flow.activities.monotonic', side_effect=lambda: clock.now):
            native, result = self.simulate(
                [before]*2+[dict(page='unknown', reason='手牌未读全')]*45+
                [win]*2+[dict(page='stuck', label='已继续')], 'vine', clock=clock)
        self.assertEqual(result, '已继续')
        self.assertEqual([call.args[0] for call in native.click_client.call_args_list],
                         ['activity_hand', 'activity_round_win'])

    def test_vine_animation_timeout_stops_without_resubmitting(self):
        before = dict(page='hand', action='play', label='出牌', click=(1117,692), plays=3)
        for unread in (dict(page='unknown', reason='手牌未读全'), before):
            with self.subTest(page=unread['page']):
                clock = SimpleNamespace(now=0.)
                with patch('src.daily_flow.activities.monotonic', side_effect=lambda: clock.now):
                    native, result = self.simulate([before]*2+[unread]*250, 'vine', clock=clock)
                # 牌桌已出现时，手牌未读全仍等 30 秒，旧手牌未扣次数仍等 18 秒。
                if unread is before:
                    self.assertGreaterEqual(clock.now, 18)
                    self.assertLess(clock.now, 22)
                else:
                    self.assertGreaterEqual(clock.now, 30)
                    self.assertLess(clock.now, 30.5)
                self.assertIn('停止', result)
                native.click_client.assert_called_once()

    def test_vine_early_counter_change_does_not_resubmit_old_selection(self):
        cards = ('aR','kG','qY','9B','8G','6Y','4R','2B')
        for action, point, counter in (
                ('play', (1117,692), 'plays'), ('discard', (601,692), 'discards')):
            with self.subTest(action=action):
                before = dict(page='hand', action=action, cards=cards, selected=(0,),
                              label=action, click=point, plays=4, discards=3)
                old_selection = dict(before, **{counter: before[counter]-1})
                next_hand = dict(old_selection, selected=(), label='选择第1张', click=(581,965))
                clock = SimpleNamespace(now=0.)
                with patch('src.daily_flow.activities.monotonic', side_effect=lambda: clock.now):
                    native, result = self.simulate(
                        [before]*2+[old_selection]*40+[next_hand]*2+
                        [dict(page='stuck', label='已继续')], 'vine', clock=clock)
                self.assertEqual(result, '已继续')
                self.assertEqual([call.args[1] for call in native.click_client.call_args_list],
                                 [point, (581,965)])

    def test_vine_stale_hand_lost_near_18s_keeps_deadline_from_submit(self):
        before = dict(page='hand', action='play', label='出牌', click=(1117,692), plays=4)
        clock = SimpleNamespace(now=0.)
        # 接近 18 秒时，仍完整的旧手切换成控件全消失的动画页。
        views = [before]*2+[before]*205+[dict(page='unknown')]*400
        with patch('src.daily_flow.activities.monotonic', side_effect=lambda: clock.now):
            native, result = self.simulate(views, 'vine', clock=clock)
        self.assertIn('画面未恢复', result)
        # 旧手牌在临近 18 秒时才消失也不重置期限，仍按提交后 90 秒封顶。
        self.assertGreaterEqual(clock.now, 90)
        self.assertLess(clock.now, 90.3)
        native.click_client.assert_called_once()



class CoffeeNextKeyTest(unittest.TestCase):
    def test_unmarked_coffee_beans_space_is_rejected(self):
        cases = ActivityCases()
        state = {"page": "beans", "label": "下一步", "keys": ("space",), "seconds": .05}
        native, result = cases.simulate([state], "coffee")
        self.assertIn("按键与活动不匹配", result)
        native.activity_keys.assert_not_called()

    def test_marked_next_key_space_is_allowed_and_click_not_used(self):
        cases = ActivityCases()
        state = {"page": "beans", "label": "下一步", "keys": ("space",), "seconds": .05,
                 "next_key": True}
        native, result = cases.simulate([state, {"page": "stuck", "label": "结束"}], "coffee")
        self.assertEqual(native.activity_keys.call_count, 1)
        self.assertEqual(native.activity_keys.call_args.args[0], ("space",))
        self.assertEqual(native.activity_keys.call_args.args[1], .05)
        native.click_client.assert_not_called()


class ResultRecheckAndSafetyTests(unittest.TestCase):
    def _boxes(self, *items):
        return [SimpleNamespace(name=t, x=i * 20) for i, t in enumerate(items)]

    def test_result_button_nfkc_noise_tolerance_and_redlines(self):
        from src.daily_flow.activities import _result_button_ok, _next_nearby_ok
        for label, boxes in (
            ('重新挑战', self._boxes('重新挑战')),
            ('重新挑战', self._boxes('重新', '挑战')),
            ('重新挑战', self._boxes('重 新\u3000挑战')),
            ('重新挑战', self._boxes('◆重新挑战◇')),
            ('退出', self._boxes('·退出')),
            ('下一关', self._boxes('◇', '下一', '关', '◇')),
        ):
            with self.subTest(ok=(label, boxes)):
                self.assertTrue(_result_button_ok(boxes, label))
        for label, boxes in (
            ('重新挑战', None),
            ('重新挑战', []),
            ('重新挑战', self._boxes('领取奖励')),
            ('重新挑战', self._boxes('消耗重新挑战')),
            ('重新挑战', self._boxes('重新挑战5')),
            ('重新挑战', self._boxes('重新挑战', '退出')),
            ('重新挑战', self._boxes('付重新挑战')),
            ('重新挑战', self._boxes('未重新挑战')),
            ('重新挑战', self._boxes('¥重新挑战')),
            ('重新挑战', self._boxes('€重新挑战')),
            ('重新挑战', self._boxes('£重新挑战')),
            ('重新挑战', self._boxes('÷重新挑战')),
            ('重新挑战', self._boxes('−重新挑战')),
            ('重新挑战', self._boxes('🔒重新挑战')),
            ('退出', self._boxes('跳过并退出')),
            ('退出', self._boxes('并退出')),
            ('退出', self._boxes('未退出')),
            ('退出', self._boxes('已退出')),
            ('退出', self._boxes('领退出')),
            ('退出', self._boxes('退出', '退出')),
            ('退出', self._boxes('Q退出')),
            ('下一关', self._boxes('退下一关')),
            ('下一关', self._boxes('没下一关')),
            ('下一关', self._boxes('付下一关')),
            ('下一关', self._boxes('需下一关')),
        ):
            with self.subTest(bad=(label, boxes)):
                self.assertFalse(_result_button_ok(boxes, label))

        for boxes in (
            self._boxes('下一关'),
            self._boxes('下一', '关'),
            self._boxes('◆', '下一关', '·'),
        ):
            self.assertTrue(_next_nearby_ok(boxes, '下一关'))
        for boxes in (
            None,
            [],
            self._boxes('下一关', 'v'),
            self._boxes('下一关', '付'),
            self._boxes('下一关', '锁'),
            self._boxes('下一关', '¥×'),
            self._boxes('下一关', '€'),
            self._boxes('下一关', '£'),
            self._boxes('下一关', '÷'),
            self._boxes('下一关', '−'),
            self._boxes('下一关', '🔒'),
            self._boxes('未', '下一关'),
            self._boxes('下一关', '消耗5'),
            self._boxes('下一关', '领取奖励'),
            self._boxes('下一关', '×5'),
            self._boxes('下一关', '重新挑战'),
            self._boxes('下一关', '其他提示'),
            self._boxes('下一关', '下一关'),
        ):
            self.assertFalse(_next_nearby_ok(boxes, '下一关'))

    def test_coffee_invalid_repeats_and_none_ocr_do_not_crash(self):
        cases = ActivityCases()
        for bad in (None, 'abc', -1, 31, True):
            native, status = cases.simulate([], 'coffee', settings={'末关额外次数': bad})
            self.assertEqual(status, '末关额外次数须为 0 到 30 的整数')
            native.click_client.assert_not_called()

        # None OCR return on result button waits up to deadline then fails cleanly as '结算按钮未确认'
        import numpy as np
        now = [0.0]
        window = SimpleNamespace(hwnd=5)
        native = SimpleNamespace(hwnd_window=window, target=5, size=(1920, 1080), check=Mock(),
                                 click_client=Mock(), activity_keys=Mock())
        executor = SimpleNamespace(method=SimpleNamespace(hwnd_window=window),
                                   feature_set=Mock(), _last_frame_time=0)
        def next_frame():
            now[0] += .1
            executor._last_frame_time = now[0]
            return np.zeros((1080, 1920, 3), np.uint8)
        config = {'总超时（秒）': 120, '末关额外次数': 1, '当前关为末关': True, '通关后进入下一关': False}
        task = SimpleNamespace(executor=executor, next_frame=next_frame, config=config,
                               info_set=Mock(), sleep=lambda s: now.__setitem__(0, now[0] + s),
                               ocr=lambda **_: None)
        played = {'page': 'beans', 'label': '小杯', 'click': (1506, 503)}
        end = {'page': 'result', 'won': True, 'layout': 'three', 'again': (964, 984)}
        it = iter([played, played])
        player = SimpleNamespace(step=lambda *_: next(it, end))
        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), acquire_window_lease() as lease:
            result = run_activity(task, native, lease, SimpleNamespace(assert_clear=Mock()),
                                  'coffee', lambda: player, ())
        self.assertEqual(result, '结算按钮未确认')
        self.assertEqual(native.click_client.call_count, 1)

    def test_vine_shop_guard_aborts_if_page_changes_before_click(self):
        import numpy as np
        window = SimpleNamespace(hwnd=5)
        executor = SimpleNamespace(method=SimpleNamespace(hwnd_window=window),
                                   feature_set=Mock(), _last_frame_time=0)
        def next_frame():
            executor._last_frame_time += 1
            return np.zeros((1080, 1920, 3), np.uint8)
        clicked = []
        native = SimpleNamespace(hwnd_window=window, target=5, size=(1920, 1080), check=Mock(),
                                 point=None, activity_keys=Mock())
        def click_client(key, point, guard):
            native.point = point
            try:
                guard()
            finally:
                native.point = None
            clicked.append((key, point))
        native.click_client = click_client
        config = {'总超时（秒）': 120, '末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': False}
        task = SimpleNamespace(executor=executor, next_frame=next_frame, config=config,
                               info_set=Mock(), sleep=Mock())
        shop = {'page': 'shop', 'label': '下一回合', 'click': (1209, 968), 'chapter': (1, 8)}
        changed = {'page': 'result', 'won': True, 'chapter': (1, 8)}
        it = iter([shop, shop, changed])
        player = SimpleNamespace(chapter=(1, 8), receipts=0, step=lambda *_: next(it))
        with acquire_window_lease() as lease, self.assertRaisesRegex(RuntimeError, '红藤点击前复核未通过'):
            run_activity(task, native, lease, SimpleNamespace(assert_clear=Mock()),
                         'vine', lambda: player, ())
        self.assertEqual(clicked, [])

    def test_vine_stop_checks_scoped_journal_before_can_leave(self):
        from src.daily_flow.activities import VineStop
        task = SimpleNamespace(vine_cut_short=False, vine_free='共享额度用完', vine_claimed='1/2')
        root = SimpleNamespace(
            has_pending=lambda: False,
            for_module=lambda m: SimpleNamespace(has_pending=lambda: m == 'vine'),
            vine_shop=lambda: SimpleNamespace(has_pending=lambda: False),
        )
        with patch('src.daily_flow.activities._play', side_effect=VineStop('超时', expired=True)), \
                patch('src.daily_flow.activities._can_leave') as can_leave:
            result = run_activity(task, Mock(), Mock(), root, 'vine', Mock(), ())
        can_leave.assert_not_called()
        self.assertEqual(result, '超时')

    def _run_coffee_hover(self, states, *, sync_cursor=False, step_time=0.05):
        import numpy as np
        now = [100.0]
        window = SimpleNamespace(hwnd=5)
        executor = SimpleNamespace(method=SimpleNamespace(hwnd_window=window),
                                   feature_set=Mock(), _last_frame_time=0)
        clicked = []

        def next_frame():
            now[0] += step_time
            executor._last_frame_time = now[0]
            return np.zeros((1080, 1920, 3), np.uint8)

        native = SimpleNamespace(hwnd_window=window, target=5, size=(1920, 1080), check=Mock(),
                                 point=None, activity_keys=Mock(), sync_cursor=sync_cursor)

        def click_client(key, point, guard):
            native.point = point
            try:
                guard()
            finally:
                native.point = None
            clicked.append((key, point))

        native.click_client = click_client
        config = {'总超时（秒）': 120, '末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': False}
        task = SimpleNamespace(executor=executor, next_frame=next_frame, config=config,
                               info_set=Mock(), sleep=lambda s: now.__setitem__(0, now[0] + s),
                               ocr=Mock(return_value=[]))
        it = iter(states)
        stop = {'page': 'stuck', 'label': '完成'}
        player = SimpleNamespace(order=('fruit', 'small'), step=lambda *_: next(it, stop))
        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), acquire_window_lease() as lease:
            result = run_activity(task, native, lease, SimpleNamespace(assert_clear=Mock()),
                                  'coffee', lambda: player, ())
        return result, clicked, player

    def test_coffee_hover_recheck_recovers_after_one_bad_frame_without_duplicate_click(self):
        """悬停复核遇到单帧抖动不立即停机，重新稳定后只点击一次。"""
        select = {'page': 'select', 'click': (230, 888), 'label': '选择理论与实践'}
        glitch = {'page': 'unknown'}
        result, clicked, _ = self._run_coffee_hover([select, select, glitch, select, select, select])
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_select', (230, 888))])

    def test_coffee_hover_recheck_redetermines_target_when_order_or_selection_changes(self):
        """beans/extras 悬停复核发现订单或勾选确实变化时：不点旧目标，回主循环重新决策。"""
        old_target = {'page': 'beans', 'click': (1506, 277), 'label': '果香', 'cards': ('fruit', 'small')}
        new_target = {'page': 'beans', 'click': (1651, 503), 'label': '中杯', 'cards': ('wine', 'medium')}
        result, clicked, _ = self._run_coffee_hover(
            [old_target, old_target, new_target, new_target, new_target, new_target])
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_beans', (1651, 503))])

    def test_coffee_hover_recheck_stops_at_limit_with_zero_clicks(self):
        """悬停复核持续不符时在上限内停止，一次也不点。"""
        leave = {'page': 'idle_leave', 'click': (191, 985), 'label': '退出经营'}
        bad = {'page': 'transition'}
        stream = [leave, leave, bad] * 8
        result, clicked, _ = self._run_coffee_hover(stream)
        self.assertIn('发送前复核 5 次未通过', result)
        self.assertEqual(clicked, [])

    def test_coffee_still_listed_retry_recovers_after_one_glitch_without_duplicate(self):
        """后台 sync_cursor 补点开始制作时，悬停复核单帧波动不直接抛错，恢复后只补点一次。"""
        listing = {'page': 'list', 'click': (1667, 932), 'label': '理论与实践 · 开始制作', 'level': 6}
        glitch = {'page': 'transition'}
        # 首次点击成功（2 帧稳定），随后停在列表达 2 秒触发补点；
        # 补点悬停时一帧 glitch（第 7 帧），回到主循环重新确认后补点一次并进入完成。
        stream = [listing] * 6 + [glitch, listing, listing, listing]
        result, clicked, _ = self._run_coffee_hover(stream, sync_cursor=True, step_time=0.5)
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_list', (1667, 932)), ('activity_list', (1667, 932))])

    def _run_result_ocr_case(self, mode, states, ocr_fn, *, settings=None, hit_fn=None):
        import numpy as np
        now = [100.0]
        window = SimpleNamespace(hwnd=5)
        executor = SimpleNamespace(method=SimpleNamespace(hwnd_window=window),
                                   feature_set=Mock(), _last_frame_time=0)
        clicked = []
        moved = []

        def next_frame():
            now[0] += .1
            executor._last_frame_time = now[0]
            return np.zeros((1080, 1920, 3), np.uint8)

        native = SimpleNamespace(
            hwnd_window=window, target=5, size=(1920, 1080), check=Mock(),
            point=None, activity_keys=Mock(),
            center_cursor=lambda units, guard: (guard(), moved.append(units)),
            click_client=lambda key, point, guard: (guard(), clicked.append((key, point))),
        )
        config = {'总超时（秒）': 120, '末关额外次数': 1, '当前关为末关': True, '通关后进入下一关': False}
        config.update(settings or {})
        task = SimpleNamespace(
            executor=executor, next_frame=next_frame, config=config,
            info_set=Mock(), sleep=lambda s: now.__setitem__(0, now[0] + s), ocr=ocr_fn,
        )
        it = iter(states)
        stop = {'page': 'stuck', 'label': '完成'}
        # 故意不提供 retry_moved 属性，验证咖啡和通用路径不会访问 player.retry_moved
        player = SimpleNamespace(chapter=(1, 8), receipts=0, step=lambda *_: next(it, stop))
        hit_patch = patch('src.daily_flow.activities.unique_hit', side_effect=hit_fn) if hit_fn else patch(
            'src.daily_flow.activities.unique_hit', return_value=None)
        with patch('src.daily_flow.activities.monotonic', lambda: now[0]), hit_patch, acquire_window_lease() as lease:
            result = run_activity(task, native, lease, SimpleNamespace(assert_clear=Mock()),
                                  mode, lambda: player, ())
        return result, clicked, moved, now[0]

    def test_result_button_ocr_recovers_after_one_miss_without_retry_moved(self):
        """咖啡结算按钮 OCR 单帧漏读后移开光标一次并重读，恢复后只点一次且不依赖 retry_moved。"""
        played = {'page': 'beans', 'label': '小杯', 'click': (1506, 503)}
        end = {'page': 'result', 'won': True, 'layout': 'three', 'again': (964, 984)}
        ocr_seq = iter([None, [SimpleNamespace(name='重新挑战', x=0)]])
        result, clicked, moved, _ = self._run_result_ocr_case(
            'coffee', [played, played, end, end, end, end], lambda **_: next(ocr_seq, []))
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_beans', (1506, 503)), ('activity_result', (964, 984))])
        self.assertEqual(moved, [0])

    def test_result_button_ocr_stops_at_deadline_even_with_transition_flicker(self):
        """结算按钮 OCR 一直漏读，即便中间夹杂过场帧也不延期，8 秒到期才停且不点击结算按钮。"""
        played = {'page': 'beans', 'label': '小杯', 'click': (1506, 503)}
        end = {'page': 'result', 'won': True, 'layout': 'three', 'again': (964, 984)}
        states = [played, played] + [end, end, {'page': 'transition'}] * 60
        result, clicked, moved, finished_at = self._run_result_ocr_case('coffee', states, lambda **_: None)
        self.assertEqual(result, '结算按钮未确认')
        self.assertEqual(clicked, [('activity_beans', (1506, 503))])
        self.assertEqual(moved, [0])
        self.assertGreaterEqual(finished_at, 108.0)

    def test_vine_next_nearby_ocr_recovers_or_stops_at_deadline(self):
        """红藤下一关附近 OCR 单帧多读杂字可重读恢复且只点一次；持续异常满 8 秒才停且零点击。"""
        played = {'page': 'round', 'label': '回合开始', 'click': (960, 969)}
        end = {'page': 'result', 'won': True, 'next': (960, 988)}
        settings = {'末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': True}
        def hit_next(frame, fs, spec, th):
            return (960, 988) if spec.name == 'sp_auto_vine_next_stage' else None

        calls = [0]
        def recover_ocr(**kwargs):
            calls[0] += 1
            if kwargs.get('threshold') == .86:
                return [SimpleNamespace(name='下一关', x=0)]
            return [SimpleNamespace(name='下一关', x=0), SimpleNamespace(name='杂字', x=10)] if calls[0] <= 2 else [
                SimpleNamespace(name='下一关', x=0)]

        result, clicked, _, _ = self._run_result_ocr_case(
            'vine', [played, played, end, end, end, end], recover_ocr, settings=settings, hit_fn=hit_next)
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_round', (960, 969)), ('activity_result', (960, 988))])

        def always_bad_nearby(**kwargs):
            if kwargs.get('threshold') == .86:
                return [SimpleNamespace(name='下一关', x=0)]
            return [SimpleNamespace(name='下一关', x=0), SimpleNamespace(name='杂字', x=10)]

        result, clicked, _, finished_at = self._run_result_ocr_case(
            'vine', [played, played] + [end] * 120, always_bad_nearby, settings=settings, hit_fn=hit_next)
        self.assertEqual(result, '下一关附近有其他提示，未点击')
        self.assertEqual(clicked, [('activity_round', (960, 969))])
        self.assertGreaterEqual(finished_at, 108.0)

    def test_coffee_paid_layout_waits_briefly_then_rechallenges_or_stops_at_deadline(self):
        """咖啡领奖到账后单帧未切到 paid 布局时限时重读，恢复后只续局一次，持续不符满 6 秒才停。"""
        import numpy as np
        from src.daily_flow.modules import coffee_reward

        def run_case(after_states):
            now = [100.0]
            window = SimpleNamespace(hwnd=5)
            executor = SimpleNamespace(method=SimpleNamespace(hwnd_window=window),
                                       feature_set=Mock(), _last_frame_time=0)
            clicked = []
            claims = []

            def next_frame():
                now[0] += .1
                executor._last_frame_time = now[0]
                return np.zeros((1080, 1920, 3), np.uint8)

            native = SimpleNamespace(
                hwnd_window=window, target=5, size=(1920, 1080), check=Mock(),
                point=None, activity_keys=Mock(),
                click_client=lambda key, point, guard: (guard(), clicked.append((key, point))),
            )
            config = {'总超时（秒）': 120, '领取次数': 2, '末关额外次数': 0,
                      '当前关为末关': False, '通关后进入下一关': False}
            task = SimpleNamespace(
                executor=executor, next_frame=next_frame, config=config,
                info_set=Mock(), sleep=lambda s: now.__setitem__(0, now[0] + s),
                ocr=lambda **_: [SimpleNamespace(name='重新挑战', x=0)],
            )
            played = {'page': 'beans', 'label': '小杯', 'click': (1506, 503)}
            ready = {'page': 'result', 'won': True, 'layout': 'three', 'again': (960, 990)}
            stop = {'page': 'stuck', 'label': '已续局'}
            it = iter([played, played, ready, ready, *after_states])
            player = SimpleNamespace(step=lambda *_: next(it, stop))

            def fake_claim(*args, **kwargs):
                claims.append(1)
                return 20

            with patch('src.daily_flow.activities.monotonic', lambda: now[0]), \
                 patch('src.daily_flow.activities.unique_hit', return_value=None), \
                 patch.object(coffee_reward, 'claim_once', side_effect=fake_claim), \
                 acquire_window_lease() as lease:
                result = run_activity(task, native, lease, SimpleNamespace(assert_clear=Mock()),
                                      'coffee', lambda: player, ())
            return result, clicked, claims, now[0]

        not_paid = {'page': 'result', 'won': True}
        paid = {'page': 'result', 'won': True, 'layout': 'paid', 'again': (1214, 990)}
        result, clicked, claims, _ = run_case([not_paid, paid, paid])
        self.assertEqual(result, '已续局')
        self.assertEqual(claims, [1])
        self.assertEqual(clicked, [('activity_beans', (1506, 503)), ('activity_result', (1214, 990))])

        result, clicked, claims, finished_at = run_case([not_paid, {'page': 'transition'}] * 50)
        self.assertEqual(result, '未确认咖啡到账后的结算页，停止续局')
        self.assertEqual(claims, [1])
        self.assertEqual(clicked, [('activity_beans', (1506, 503))])
        self.assertGreaterEqual(finished_at, 106.0)

    def test_vine_loss_retry_waits_only_when_retries_remain(self):
        """红藤失败页有剩余重挑战次数时等待按钮淡入；次数用完时立刻结束不等。"""
        played = {'page': 'round', 'label': '回合开始', 'click': (960, 969)}
        no_btn = {'page': 'result', 'won': False}
        with_btn = {'page': 'result', 'won': False, 'again': (960, 990)}
        def ocr_again(**_):
            return [SimpleNamespace(name='重新挑战', x=0)]

        # 剩余次数 > 0：首帧缺按钮后恢复，只点一次
        settings_retry = {'末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': False, '失败重挑战次数': 1}
        result, clicked, _, _ = self._run_result_ocr_case(
            'vine', [played, played, no_btn, with_btn, with_btn], ocr_again, settings=settings_retry)
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_round', (960, 969)), ('activity_result', (960, 990))])

        # 剩余次数 > 0 且一直缺按钮：等满 6 秒才停
        result, clicked, _, finished_at = self._run_result_ocr_case(
            'vine', [played, played] + [no_btn] * 60, ocr_again, settings=settings_retry)
        self.assertIn('已达上限或未确认免费重挑战', result)
        self.assertEqual(clicked, [('activity_round', (960, 969))])
        self.assertGreaterEqual(finished_at, 106.0)

        # 未开启失败重挑战（次数为 0）：立即正常结束，不空等 6 秒
        settings_off = {'末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': False, '失败重挑战次数': 0}
        result, clicked, _, finished_at = self._run_result_ocr_case(
            'vine', [played, played] + [no_btn] * 60, ocr_again, settings=settings_off)
        self.assertIn('已达上限或未确认免费重挑战', result)
        self.assertEqual(clicked, [('activity_round', (960, 969))])
        self.assertLess(finished_at, 102.0)

    def test_free_result_route_waits_only_when_authorized_to_continue(self):
        """免费连关/末关重打仅在已授权继续且按钮/布局暂缺时限时重读；未授权或次数用完立即结束。"""
        played_c = {'page': 'beans', 'label': '小杯', 'click': (1506, 503)}
        no_three = {'page': 'result', 'won': True}
        three = {'page': 'result', 'won': True, 'layout': 'three', 'again': (964, 984)}
        def ocr_again(**_):
            return [SimpleNamespace(name='重新挑战', x=0)]

        # 咖啡末关重打已授权：首帧未出 three 布局，次帧恢复只点一次
        result, clicked, _, _ = self._run_result_ocr_case(
            'coffee', [played_c, played_c, no_three, three, three], ocr_again,
            settings={'末关额外次数': 1, '当前关为末关': True, '通关后进入下一关': False})
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_beans', (1506, 503)), ('activity_result', (964, 984))])

        # 咖啡末关次数用完（repeats=0）：立即结束，不空等 6 秒
        result, clicked, _, finished_at = self._run_result_ocr_case(
            'coffee', [played_c, played_c] + [no_three] * 60, ocr_again,
            settings={'末关额外次数': 0, '当前关为末关': True, '通关后进入下一关': False})
        self.assertEqual(result, '到达结算页，未领取。本轮核验消耗 0 点空闲行程')
        self.assertEqual(clicked, [('activity_beans', (1506, 503))])
        self.assertLess(finished_at, 102.0)

        # 红藤免费连关已授权：首帧缺下一关按钮，次帧出现后只点一次；一直缺则满 6 秒结束
        played_v = {'page': 'round', 'label': '回合开始', 'click': (960, 969)}
        end_v = {'page': 'result', 'won': True}
        seen = [0]

        def delayed_next(frame, fs, spec, th):
            if spec.name == 'sp_auto_vine_next_stage':
                seen[0] += 1
                return (960, 988) if seen[0] >= 2 else None
            return None

        def ocr_next(**_):
            return [SimpleNamespace(name='下一关', x=0)]
        settings_adv = {'末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': True}
        result, clicked, _, _ = self._run_result_ocr_case(
            'vine', [played_v, played_v, end_v, end_v, end_v], ocr_next,
            settings=settings_adv, hit_fn=delayed_next)
        self.assertEqual(result, '完成')
        self.assertEqual(clicked, [('activity_round', (960, 969)), ('activity_result', (960, 988))])

        result, clicked, _, finished_at = self._run_result_ocr_case(
            'vine', [played_v, played_v] + [end_v] * 60, ocr_next, settings=settings_adv)
        self.assertEqual(result, '到达结算页，未领取。本轮核验消耗 0 点空闲行程')
        self.assertEqual(clicked, [('activity_round', (960, 969))])
        self.assertGreaterEqual(finished_at, 106.0)

        # 红藤未授权继续（advance=False, repeats=0）：立即结束，不空等
        result, clicked, _, finished_at = self._run_result_ocr_case(
            'vine', [played_v, played_v] + [end_v] * 60, ocr_next,
            settings={'末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': False})
        self.assertEqual(result, '到达结算页，未领取。本轮核验消耗 0 点空闲行程')
        self.assertEqual(clicked, [('activity_round', (960, 969))])
        self.assertLess(finished_at, 102.0)
