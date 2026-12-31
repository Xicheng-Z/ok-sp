import unittest
from unittest.mock import patch, Mock

from src.daily_flow.battle_mode import classify, switch_mode, wait_page


class BattleModeTest(unittest.TestCase):
    def test_tab_one_row_higher_on_horseback(self):
        seen = {'hud_h', 'hud_esc'}
        def hit(name, x, y, r, b, threshold):
            if name in seen or name == 'hud_tab' and y <= 984 and b >= 1008:
                return (1842, 996)
        self.assertEqual(classify(hit), ('world', None))
        seen.remove('hud_h')
        self.assertIsNone(classify(hit))

    def test_world_esc_key_only_replaces_missed_esc_or_alt(self):
        seen = {'hud_h', 'hud_tab'}
        hit = lambda name, *args: (1, 1) if name in seen else None
        self.assertIsNone(classify(hit))
        self.assertIsNone(classify(hit, esc_key=lambda: False))
        self.assertEqual(classify(hit, esc_key=lambda: True), ('world', None))
        for missing in ('hud_h', 'hud_tab'):
            seen.remove(missing)
            self.assertIsNone(classify(hit, esc_key=lambda: True), missing)
            seen.add(missing)
        seen.add('hud_esc')
        self.assertEqual(classify(hit, esc_key=self.fail), ('world', None))

    def test_scrolled_mode_row_confirms_simple_and_keeps_click_policy_bounds(self):
        def make_hit(positions):
            def hit(name, x, y, r, b, threshold=.82):
                point = positions.get(name.removeprefix('settings_'))
                return point if point and x <= point[0] < r and y <= point[1] < b else None
            return hit

        base = {'title': (130, 45), 'close': (1846, 60), 'battle_title': (140, 80)}
        # 滚动到 y=300 或 y=850 且目标状态已满足：确认后点固定位置的 close 按钮；需要点击行内控件时越界拒绝。
        for row_y in (300, 850):
            with self.subTest(row_y=row_y):
                simple_row = make_hit({**base, 'mode_row': (120, row_y), 'simple': (1630, row_y)})
                classic_row = make_hit({**base, 'mode_row': (120, row_y), 'classic_current': (1630, row_y)})
                self.assertEqual(classify(simple_row), ('simple', (1846, 60)))
                self.assertIsNone(classify(classic_row))
                self.assertEqual(classify(classic_row, restore=True), ('close_classic', (1846, 60)))
                self.assertIsNone(classify(simple_row, restore=True))
        # 即使未滚动，越界点击坐标也一律拒绝（切换简化与改回经典路径一致）。
        out_of_bounds = {**base, 'mode_row': (120, 547), 'classic_current': (1630, 547),
                         'classic_selected': (1630, 630), 'simple_option': (1630, 750),
                         'checked_upper': (1828, 630), 'empty_lower': (1828, 708)}
        self.assertIsNone(classify(lambda n, *_: out_of_bounds.get(n.removeprefix('settings_'))))
        restore_oob = {**base, 'mode_row': (120, 547), 'simple': (1630, 547),
                       'classic_selected': (1630, 670), 'simple_option': (1630, 708),
                       'checked': (1828, 708), 'empty': (1828, 630)}
        self.assertIsNone(classify(lambda n, *_: restore_oob.get(n.removeprefix('settings_')), restore=True))
        # 小幅偏移仍在 click_policy 允许区内：正常识别切换简化与改回经典。
        shifted = {**base, 'mode_row': (120, 520), 'classic_current': (1630, 520)}
        self.assertEqual(classify(make_hit(shifted)), ('classic', (1630, 520)))
        dropdown = {**shifted, 'classic_selected': (1630, 607), 'simple_option': (1630, 681),
                    'checked_upper': (1828, 607), 'empty_lower': (1828, 681)}
        self.assertEqual(classify(make_hit(dropdown)), ('pick_simple', (1630, 681)))
        restore_shifted = {**base, 'mode_row': (120, 520), 'simple': (1630, 520)}
        self.assertEqual(classify(make_hit(restore_shifted), restore=True), ('open_simple', (1630, 520)))
        restore_drop = {**restore_shifted, 'classic_selected': (1630, 607), 'simple_option': (1630, 681),
                        'checked': (1828, 681), 'empty': (1828, 607)}
        self.assertEqual(classify(make_hit(restore_drop), restore=True), ('pick_classic', (1630, 607)))

    def test_wait_page_tolerates_small_jitter_and_rejects_sliding_frames(self):
        # 1~2 像素模板抖动在 wait_page 与 go() 之间均视为已停稳。
        screens = iter([('classic', (1630, 547)), ('classic', (1631, 548)), ('classic', (1630, 547)),
                        ('pick_simple', (1630, 708)), ('pick_simple', (1631, 707)), ('pick_simple', (1630, 708)),
                        ('simple', (1846, 60)), ('simple', (1846, 60)), ('simple', (1846, 60)),
                        ('menu', (1558, 316)), ('menu', (1558, 316))])
        sent = []
        switch_mode(lambda: next(screens), lambda k, p: sent.append((k, p)), lambda _: None)
        self.assertEqual([k for k, _ in sent], ['classic', 'pick_simple', 'simple'])
        # 每帧滑移 5 像素（面板滑入中）与 None/坐标混杂不能当作已停稳。
        now = [0.]
        sliding = iter([('pick_simple', (1630, 703)), ('pick_simple', (1630, 708)),
                        ('pick_simple', None), ('pick_simple', (1630, 708))])
        with patch('src.daily_flow.battle_mode.monotonic', side_effect=lambda: now[0]), self.assertRaises(RuntimeError):
            wait_page(lambda: next(sliding, None), lambda t: now.__setitem__(0, now[0]+t), 'pick_simple')
        # #714 整数状态的页签/淡入元组也能稳定比对，不因非坐标第二项报错。
        tabs = iter([('e', 597), ('e', 597), ('e', 687), ('e', 687)])
        self.assertEqual(wait_page(lambda: next(tabs), lambda _: None, 'e', after=('e', 597)), ('e', 687))

    def test_dropdown_requires_current_and_both_confirmations(self):
        seen = {'title','battle_title','mode_row','classic_current','classic_selected',
                'simple_option','checked_upper','empty_lower','close'}
        def hit(name,*args):
            return (1630,708) if name.removeprefix('settings_') in seen else None
        self.assertEqual(classify(hit), ('pick_simple',(1630,708)))
        for key in ('checked_upper','empty_lower','classic_current','simple_option','classic_selected',
                    'mode_row', 'title', 'close'):
            seen.remove(key)
            self.assertIsNone(classify(hit), key)
            seen.add(key)
        seen.add('simple')
        self.assertIsNone(classify(hit))
        self.assertIsNone(classify(hit, hover=True))

    def test_hovered_option_only_ignores_its_own_ring(self):
        # 光标停到「简化模式」上，整行变亮，右边的空圈认不出。实机因此没有点下去。
        seen = {'title', 'battle_title', 'mode_row', 'classic_current', 'classic_selected', 'simple_option',
                'checked_upper', 'close'}
        def hit(name, *args):
            return (1630, 708) if name.removeprefix('settings_') in seen else None
        self.assertIsNone(classify(hit))
        self.assertEqual(classify(hit, hover=True), ('pick_simple', (1630, 708)))
        for key in sorted(seen):
            seen.remove(key)
            self.assertNotEqual((classify(hit, hover=True) or [''])[0], 'pick_simple', key)
            seen.add(key)

    def test_in_combat_rechecks_label_by_strokes(self):
        # 背景偏亮时右侧「简化模式」的模板分不够，由去掉背景只比笔画的判断补核；其余标志仍须都在。
        seen = {'combat_e_key', 'combat_shift'}
        def hit(name, *args):
            return (1, 1) if name in seen else None
        self.assertIsNone(classify(hit))
        self.assertIsNone(classify(hit, simple=lambda: False))
        self.assertEqual(classify(hit, simple=lambda: True), ('in_combat', None))
        for key in ('combat_e_key', 'combat_shift'):
            seen.remove(key)
            self.assertIsNone(classify(hit, simple=lambda: True), key)
            seen.add(key)

    def test_extra_e_key_only_replaces_a_missed_key(self):
        seen = {'settings_simple_hud', 'combat_shift'}
        hit = lambda name, *args: name in seen
        self.assertIsNone(classify(hit))
        self.assertEqual(classify(hit, e_key=lambda: True), ('in_combat', None))
        for missing in tuple(seen):
            seen.remove(missing)
            self.assertIsNone(classify(hit, e_key=lambda: True), missing)
            seen.add(missing)
        seen.add('combat_e_key')
        self.assertEqual(classify(hit, e_key=self.fail), ('in_combat', None))

    def simulate(self,path,**options):
        actions = []
        screens = iter((p,None) for p in path)
        current = next(screens)
        def send(key, _):
            nonlocal current
            actions.append(key)
            current = next(screens)
        switch_mode(lambda: current, send, lambda t:None, **options)
        return actions

    def test_switch_once_preserve_menu_and_battle(self):
        self.assertEqual(self.simulate(['world','menu','settings','classic','pick_simple','simple','menu']),
                         ['world','menu','settings','classic','pick_simple','simple'])
        self.assertEqual(self.simulate(['menu','settings','simple','menu','world'],return_world=True),
                         ['menu','settings','simple','menu'])
        self.assertEqual(self.simulate(['in_combat'], allow_combat=True), [])
        self.assertEqual(self.simulate(['fold','simple','world']), ['fold','simple'])

    def test_moved_target_or_unknown_never_retries(self):
        send = Mock()
        screens = iter([('classic',(1630,547)),('classic',(1630,547)),('simple',(1846,60))])
        with self.assertRaises(RuntimeError):
            switch_mode(lambda:next(screens),send,lambda t:None)
        send.assert_not_called()
        screens = iter([('pick_simple',(1630,708))]*3)
        now=[0.]
        with patch('src.daily_flow.battle_mode.monotonic',side_effect=lambda:now[0]), self.assertRaises(RuntimeError):
            switch_mode(lambda:next(screens,None),send,lambda t:now.__setitem__(0,now[0]+t))
        send.assert_called_once_with('pick_simple',(1630,708))

    def test_restore_requires_selected_simple_and_unique_classic(self):
        seen = {'title', 'battle_title', 'mode_row', 'simple', 'classic_selected',
                'simple_option', 'checked', 'empty', 'close'}

        def hit(name, *args):
            return (1630, 630) if name.removeprefix('settings_') in seen else None

        self.assertEqual(classify(hit, restore=True), ('pick_classic', (1630, 630)))
        for key in sorted(seen):
            seen.remove(key)
            self.assertIsNone(classify(hit, restore=True))
            seen.add(key)

    def test_restore_only_after_confirmed_change(self):
        changed = Mock()
        self.simulate(['menu', 'simple', 'menu'], changed_to_simple=changed)
        changed.assert_not_called()
        self.simulate(['classic', 'pick_simple', 'simple', 'menu'], changed_to_simple=changed)
        changed.assert_called_once_with()
        path = ['world', 'menu', 'settings', 'open_simple', 'pick_classic', 'close_classic', 'menu', 'world']
        self.assertEqual(self.simulate(path, restore=True), path[:-1])
        for page in ('in_combat', 'open_simple', 'settings'):
            with self.assertRaises(RuntimeError):
                self.simulate([page], restore=True)

    def test_restore_waits_and_looks_again_before_leaving_the_menu(self):
        """从设置返回时，菜单比按键恢复早出现：等一等再看一眼，还是菜单才按 Esc。"""
        path = ['world', 'menu', 'settings', 'open_simple', 'pick_classic', 'close_classic', 'menu', 'world']
        for later in ('menu', 'in_combat'):
            with self.subTest(later=later):
                actions, waits, screens = [], [], iter((name, None) for name in path)
                current = next(screens)

                def send(key, _):
                    nonlocal current
                    actions.append(key)
                    current = next(screens)

                def sleep(seconds):
                    nonlocal current
                    if actions[-1:] == ['close_classic'] and seconds >= .5:
                        waits.append(seconds)
                        current = later, None

                if later == 'menu':
                    self.assertEqual(switch_mode(lambda: current, send, sleep, restore=True), '已确认经典模式')
                else:
                    with self.assertRaises(RuntimeError):
                        switch_mode(lambda: current, send, sleep, restore=True)
                self.assertEqual((actions, waits), (path[:-1] if later == 'menu' else path[:-2], [.55]))

    def test_no_attempt_after_takeover_or_window_change(self):
        from src.daily_flow import battle_mode as mode
        from src.daily_flow.window_retry import INTERRUPTIONS
        for identity, stop, motion in ((8, None, False), (7, 'F10', False), (7, None, True)):
            task = Mock(_restore_mode=7, config={mode.RESTORE: True}, paused=False)
            task.executor.exit_event = None
            task.executor.paused = False
            with (patch.object(INTERRUPTIONS, 'hard_stop', stop),
                  patch('src.daily_flow.player_input.PlayerInput') as listener,
                  patch.object(mode, 'ensure_simple') as switch):
                listener.return_value.__enter__.return_value.any_input = motion
                mode.put_back(task, Mock(identity=identity, is_child_session=False), Mock(), Mock())
                mode.put_back(task)
                switch.assert_not_called()
                task.info_set.assert_called_once_with('操作模式', mode.REMINDER)
