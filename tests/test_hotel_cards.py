"""旅馆战后选牌，合成布局和 OCR 替身，不含游戏素材。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.daily_flow.modules import hotel_cards, hotel_special

try:
    import numpy as np
except ModuleNotFoundError:
    np = None


@unittest.skipIf(np is None, '需要 NumPy')
class HotelCardsTests(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(ocr=Mock())
        self.words = self.enterContext(patch.object(hotel_cards, '_read'))
        self.labels = {}
        self.enterContext(patch.object(hotel_special, '_read',
                                       side_effect=lambda _f, _t, *r: self.labels.get(r, ())))

    def screen(self, kind, selected=False):
        frame = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        for x in (506, 962, 1416):
            frame[780:797, x-5:x+5] = 192
            height = 60 if kind == '礼宾卡' else 9
            frame[501:501+height, x-105:x+105] = 209
        if selected:
            for x in (796, 1126):
                frame[270:403, x:x+4] = 233
            frame[958:1016, 1560:1870] = (186, 218, 238)
            frame[976:1000, 1679:1699] = 28
        return frame

    def action(self, frame, kind='催化剂', button='确认', *, title=None):
        self.words.return_value = ('查看' + kind,)
        self.labels[hotel_special.ROOM_TITLE] = (title or kind + '选择',)
        self.labels[hotel_special.CHOICE_LABEL] = (button,)
        return hotel_cards.cards_action(frame, self.task)

    def test_split_titles_require_exact_combined_text_and_locked_slot(self):
        for kind in ('礼宾卡', '催化剂'):
            self.words.return_value = ('查看', kind)
            self.labels[hotel_special.ROOM_TITLE] = (kind, '选择')
            self.labels[hotel_special.CHOICE_LABEL] = ('F', '确认')
            frame = self.screen(kind, True)
            self.assertEqual(hotel_cards.cards_action(frame, self.task, selected_x=960),
                             ('确认' + kind, hotel_special.CHOICE_CONFIRM))
            self.assertIsNone(hotel_cards.cards_action(frame, self.task, selected_x=506))
            self.words.return_value = ('查看', kind, '60')
            self.assertIsNone(hotel_cards.cards_action(frame, self.task, selected_x=960))

    def test_each_card_page_requires_its_own_confirmation(self):
        for kind in ('催化剂', '礼宾卡'):
            with self.subTest(kind=kind):
                self.assertEqual(self.action(self.screen(kind), kind),
                                 ('选择' + kind, (960, 512)))
                self.assertEqual(self.action(self.screen(kind, True), kind, 'F确认'),
                                 ('确认' + kind, (1610, 1008)))

    def test_cursor_after_confirmation_leaves_next_gray_button_readable(self):
        frame = self.screen('催化剂', True)
        _, (x, y) = self.action(frame, '催化剂', 'F确认')
        frame[y-4:y+5, x-4:x+5] = 40
        self.assertIsNone(self.action(frame, '催化剂', 'F确认'))
        next_page = self.screen('礼宾卡')
        next_page[y-2:y+28, x-2:x+27] = 230
        self.assertEqual(self.action(next_page, '礼宾卡'), ('选择礼宾卡', (960, 512)))

    def test_courtesy_sparkle_and_backlit_keycap(self):
        frame = self.screen('礼宾卡')
        frame[270:351,350] = 245
        frame[270:318,666] = 245
        self.assertEqual(self.action(frame,'礼宾卡'),('选择礼宾卡',(960,512)))
        frame = self.screen('礼宾卡', True)
        frame[774:804,938:986] = 98
        frame[780:798,950:974] = 30
        frame[780:797,957:967] = 225
        self.assertEqual(self.action(frame,'礼宾卡','F确认'),('确认礼宾卡',hotel_special.CHOICE_CONFIRM))
        frame[780:798,950:974] = 98
        self.assertIsNone(self.action(frame,'礼宾卡','F确认'))

    def test_gold_courtesy_hover_is_not_another_selection(self):
        for selected in (False, True):
            frame = self.screen('礼宾卡', selected)
            # 金边像素很多，近白色花纹只覆盖部分行；不按卡名或稀有度选择。
            for x in (350, 665, 1250, 1580):
                frame[270:403, x:x+5] = (190, 228, 250)
                frame[295:335, x:x+5] = 235
            self.assertEqual(self.action(frame, '礼宾卡', 'F确认' if selected else '确认'),
                             ('确认礼宾卡', (1610, 1008)) if selected else ('选择礼宾卡', (960, 512)))
            frame[270:403, 350:355] = 235
            self.assertIsNone(self.action(frame, '礼宾卡', 'F确认' if selected else '确认'))

    def test_covered_label_wrong_page_or_cost_blocks_both_kinds(self):
        for kind in ('礼宾卡', '催化剂'):
            frame = self.screen(kind, True)
            for text in ('F', '确认', 'F确认60', 'F购买'):
                self.assertIsNone(self.action(frame, kind, text))
            self.assertIsNone(self.action(frame, kind, 'F确认', title='纪念品选择'))
            for area, label in ((hotel_special.MODAL_TITLE, '住宿激励'),
                                (hotel_special.MODAL_TITLE, '客房寻珍'),
                                (hotel_special.CHOICE_COST, '消耗60')):
                with patch.dict(self.labels, {area: (label,)}):
                    self.assertIsNone(self.action(frame, kind, 'F确认'))
                    self.assertIsNone(self.action(self.screen(kind), kind))
            frame[915:930, 1660:1675] = 222
            self.assertIsNone(self.action(frame, kind, 'F确认'))

    def test_missing_cards_and_single_card_animation_are_not_actionable(self):
        frame = self.screen('礼宾卡', True)
        frame[:, :695] = 0
        frame[:, 1220:1520] = 0
        self.assertIsNone(self.action(frame, '礼宾卡'))
        self.words.assert_not_called()
        frame = self.screen('催化剂')
        frame[501:576, 810:1110] = 0
        self.assertIsNone(self.action(frame))

    def test_mismatch_obscured_text_and_other_buttons_are_rejected(self):
        for selected in (True, False):
            frame = self.screen('催化剂', selected)
            self.assertIsNone(self.action(frame, '礼宾卡'))
            self.assertIsNone(self.action(frame, '纪念品'))
            for text in ('', 'F', '刷新', '购买', '确认50'):
                self.assertIsNone(self.action(frame, button=text))

    def test_gold_button_alone_or_conflicting_selection_cannot_confirm(self):
        for region in ((270, 403, 784, 812), (270, 403, 1111, 1139),
                       (972, 1005, 1608, 1668), (976, 1000, 1677, 1703),
                       (979, 995, 1766, 1774)):
            frame = self.screen('催化剂', True)
            y, b, x, r = region
            frame[y:b, x:r] = 0
            self.assertIsNone(self.action(frame, button='F确认'))
        frame = self.screen('礼宾卡', True)
        frame[270:403, 345:351] = 235
        self.assertIsNone(self.action(frame, '礼宾卡', 'F确认'))

    def test_blank_wrong_size_and_missing_reader(self):
        frame = self.screen('催化剂')
        for bad in (None, frame[:, :1680], frame[:, :, 0], np.zeros_like(frame)):
            self.assertIsNone(self.action(bad))
        self.assertIsNone(hotel_cards.cards_action(frame, None))
        self.words.assert_not_called()

    def test_policy_and_team_priority_require_all_three_names(self):
        from src.daily_flow.modules import hotel_policy as policy
        self.assertEqual([len(policy.KNOWN[k]) for k in ('礼宾卡', '催化剂')], [140, 78])
        for kind, names in [('礼宾卡', ('药用铃兰', '午后秘话', '甲胄洞穿')),
                            ('催化剂', ('火欧珀', '千层山', '猛火油'))]:
            for index, mode in zip((0, 2, 1), policy.OPTIONS):
                self.assertEqual(policy.choose(kind, names, mode), index)
            self.assertEqual(policy.choose(kind, names, '生存优先', priority=[names[2]]), 2)
            for bad in (None, names[:2], (names[0], names[0], names[2]), (*names[:2], '未识别')):
                self.assertEqual(policy.choose(kind, bad, '生存优先'), 1)

    def test_track_and_explicit_priority(self):
        from src.daily_flow.modules import hotel_policy as policy
        names = ('火欧珀', '发烟硫', '千层山')
        self.assertEqual(policy.choose('催化剂', names, '生存优先', track='破韧'), 0)
        self.assertEqual(policy.choose('催化剂', names, '输出优先', track='破韧'), 2)
        self.task.config = {policy.WISHLIST: '不存在，千层山、甲胄洞穿, 发烟硫'}
        priority = policy.priorities(self.task, '催化剂')
        self.assertEqual(priority, ['千层山','发烟硫'])
        self.assertEqual(policy.choose('催化剂', names, '生存优先', priority=priority), 2)
        self.assertEqual(policy.choose('催化剂', names, '固定中间', priority=priority), 1)

    def test_missing_middle_dot_does_not_override_explicit_priority(self):
        policy = hotel_cards.hotel_policy
        self.task.config = {policy.WISHLIST: '手抄本·直击'}
        names = ('手抄本直击', '午后秘话', '药用铃兰')
        with patch.object(hotel_cards, 'card_names', return_value=names):
            self.assertEqual(self.action(self.screen('礼宾卡'), '礼宾卡'), ('选择礼宾卡', (506, 512)))
            self.assertEqual(self.task._hotel_last_choice, ('礼宾卡', 506, '手抄本·直击'))
        # 旧显示名只映射到同一张牌；新旧同帧被读到时不可当成两个明确候选。
        self.task.config = {policy.WISHLIST: '烧录唱片'}
        self.assertEqual(policy.priorities(self.task, '礼宾卡'), ['刻录唱片'])
        self.assertEqual(policy.candidates('礼宾卡', ('午后秘话', '烧录唱片', '刻录唱片'),
                                           '输出优先', priority=['午后秘话']), (1,))

    def test_side_selection_locks_both_edges_and_rejects_conflicts(self):
        for kind, names, expected, edges in (
                ('礼宾卡', ('以身化盾', '午后秘话', '玻璃人偶'), 506, (350, 665)),
                ('催化剂', ('猛火油', '千层山', '火欧珀'), 1416, (1250, 1580))):
            self.words.side_effect = lambda f, t, x, *args: (
                ('查看' + kind,) if x == 1345 else (names[hotel_cards.CENTERS.index(x+126)],))
            self.assertEqual(self.action(self.screen(kind), kind), ('选择' + kind, (expected, 512)))
            frame = self.screen(kind, True)
            self.assertIsNone(self.action(frame, kind, 'F确认'))
            frame[270:403, 784:1139] = 30
            for x in edges:
                frame[270:403, x:x+4] = 233
            self.words.side_effect = None
            self.assertEqual(hotel_cards.cards_action(frame, self.task, selected_x=expected),
                             ('确认' + kind, hotel_special.CHOICE_CONFIRM))
            self.assertIsNone(hotel_cards.cards_action(frame, self.task, selected_x=960))
            frame[270:403, 796:800] = 233
            self.assertIsNone(hotel_cards.cards_action(frame, self.task, selected_x=expected))

    def test_catalyst_title_band_and_strategy_precedence(self):
        policy = hotel_cards.hotel_policy
        self.task._hotel_team = object()
        self.task.config = {hotel_cards.CFG_SMART_CARDS: True, policy.TRACK: '破韧'}
        frame = self.screen('催化剂')

        def read(f, t, x, y, r, b):
            if x == 1345:
                return ('查看催化剂',)
            self.assertTrue(403 < y < 446 and 475 < b <= 501)
            return (('火欧珀', '发烟硫', '泪坦桑')[hotel_cards.NAME_X.index(x+126)],)

        self.words.side_effect = read
        with patch.object(hotel_cards, 'choose_card_index') as scorer:
            self.assertEqual(self.action(frame)[1][0], 506)
            self.task.config[policy.MODE] = '输出优先'
            self.assertEqual(self.action(frame)[1][0], 1416)
            self.task.config[policy.WISHLIST] = '火欧珀'
            self.assertEqual(self.action(frame)[1][0], 506)
            self.task.config[policy.MODE] = '固定中间'
            self.assertEqual(self.action(frame)[1][0], 960)
            scorer.assert_not_called()

    def test_incomplete_duplicate_or_unknown_titles_never_enable_side_scoring(self):
        self.task.config = {hotel_cards.CFG_SMART_CARDS: True, hotel_cards.hotel_policy.WISHLIST: '以身化盾'}
        with patch.object(hotel_cards, 'choose_card_index') as scorer:
            for middle in ('', '以身化盾', '未识别'):
                with patch.object(hotel_cards, 'card_names', return_value=('以身化盾', middle, '药用铃兰')):
                    self.assertEqual(self.action(self.screen('礼宾卡'), '礼宾卡')[1][0], 960)
            scorer.assert_not_called()

    def test_smart_ranks_inside_policy_group(self):
        policy = hotel_cards.hotel_policy
        self.task.config = {hotel_cards.CFG_SMART_CARDS: True, policy.MODE: '输出优先'}
        self.task._hotel_team = SimpleNamespace(
            active='cinderella', members=('cinderella', 'tinsley', 'cynthia-ii', 'firtho'))
        names = ('云母铀', '南红石', '发烟硫')
        self.assertEqual(policy.candidates('催化剂', names, '输出优先'), (0, 2))
        # 南红石全局评分更高，但不在输出策略候选内。组内应该选右侧发烟硫。
        with patch.object(hotel_cards, 'card_names', return_value=names):
            self.assertEqual(self.action(self.screen('催化剂')), ('选择催化剂', (1416, 512)))
            self.assertEqual(self.task._hotel_last_choice, ('催化剂', 1416, '发烟硫'))
            self.task.config[policy.WISHLIST] = '云母铀'
            self.assertEqual(self.action(self.screen('催化剂')), ('选择催化剂', (506, 512)))
            self.assertEqual(self.task._hotel_last_choice, ('催化剂', 506, '云母铀'))

    def test_team_scoring_respects_config_and_eligible_slots(self):
        self.task._hotel_team = object()
        self.task.config = {hotel_cards.CFG_SMART_CARDS: False}
        frame = self.screen('礼宾卡')
        with patch.object(hotel_cards, 'card_names', return_value=('以身化盾', '甲胄洞穿', '药用铃兰')),                 patch.object(hotel_cards, 'choose_card_index') as scorer:
            self.assertEqual(self.action(frame, '礼宾卡')[1][0], 506)
            scorer.assert_not_called()
            self.task.config[hotel_cards.CFG_SMART_CARDS] = True
            scorer.return_value = SimpleNamespace(index=2, used_strategy=True, reason='test')
            self.assertEqual(self.action(frame, '礼宾卡')[1][0], 1416)
            scorer.return_value.index = 1
            self.assertEqual(self.action(frame, '礼宾卡')[1][0], 506)

    def test_selected_slot_and_takeover_reselects_wrong_card_or_confirms_target(self):
        policy = hotel_cards.hotel_policy
        self.task.config = {hotel_cards.CFG_SMART_CARDS: True, policy.MODE: '生存优先'}
        names = ('火欧珀', '发烟硫', '猛火油')  # 生存优先应选左卡 0（火欧珀）
        self.words.side_effect = lambda f, t, x, *args: (
            ('查看催化剂',) if x == 1345 else (names[hotel_cards.NAME_X.index(x + 126)],))
        self.labels[hotel_special.ROOM_TITLE] = ('催化剂选择',)
        self.labels[hotel_special.CHOICE_LABEL] = ('F确认',)

        # 中卡(idx=1)已高亮，但策略目标是左卡(idx=0)：接手模式应先切选左卡，禁止直接确认错误卡。
        wrong = self.screen('催化剂', True)
        self.assertEqual(hotel_cards.selected_slot(wrong, '催化剂'), 1)
        self.assertEqual(hotel_cards.cards_action(wrong, self.task, takeover=True),
                         ('选择催化剂', (506, 512)))

        # 左卡(idx=0)唯一高亮且免费：接手模式可确认一次。
        right = self.screen('催化剂', True)
        right[270:403, 784:1139] = 30
        for x in (350, 665):
            right[270:403, x:x + 4] = 233
        self.assertEqual(hotel_cards.selected_slot(right, '催化剂'), 0)
        self.assertEqual(hotel_cards.cards_action(right, self.task, takeover=True),
                         ('确认催化剂', hotel_special.CHOICE_CONFIRM))

        # 多列同时高亮或出现费用栏时，接手模式一律拒绝确认。
        conflict = right.copy()
        conflict[270:403, 796:800] = 233
        self.assertIsNone(hotel_cards.selected_slot(conflict, '催化剂'))
        self.assertIsNone(hotel_cards.cards_action(conflict, self.task, takeover=True))
        with patch.dict(self.labels, {hotel_special.CHOICE_COST: ('消耗60',)}):
            self.assertIsNone(hotel_cards.cards_action(right, self.task, takeover=True))

    def test_smart_false_kwarg_still_honors_policy_mode(self):
        policy = hotel_cards.hotel_policy
        self.task.config = {policy.MODE: '生存优先'}
        self.words.side_effect = lambda f, t, x, *args: (
            ('查看催化剂',) if x == 1345 else (('火欧珀', '发烟硫', '猛火油')[hotel_cards.NAME_X.index(x + 126)],))
        self.labels[hotel_special.ROOM_TITLE] = ('催化剂选择',)
        self.labels[hotel_special.CHOICE_LABEL] = ('确认',)
        self.assertEqual(hotel_cards.cards_action(self.screen('催化剂'), self.task, smart=False),
                         ('选择催化剂', (506, 512)))

    @staticmethod
    def _reshape_screen(*, left_bgr=(70, 95, 115), right_bgr=(118, 86, 128), gold_button=True, arrow=True):
        """构造通用双卡对比催化剂重塑合成图，不固定颜色或卡名。"""
        frame = np.full((1080, 1920, 3), 38, dtype=np.uint8)
        frame[230:765, 590:915] = left_bgr
        frame[230:765, 1005:1330] = right_bgr
        frame[260:740, 925:995] = 48
        if arrow:
            # 绘制经典右指尖括号 `>`（x=951..975, y=473..506）
            for dy in range(17):
                x = 952 + dy
                frame[473 + dy:476 + dy, x:x + 5] = 235
                frame[504 - dy:507 - dy, x:x + 5] = 235
        if gold_button:
            frame[960:1016, 1575:1855] = (170, 212, 228)
            frame[976:1000, 1677:1703] = 40
            frame[982:994, 1686:1694] = 225
        return frame

    def test_catalyst_reshape_cross_verification_color_and_name_agnostic(self):
        """催化剂重塑独立识别：不依赖三选一键帽，兼容任意卡名/等级/卡片颜色，且不触发三选一逻辑。"""
        regions = {
            hotel_special.ROOM_TITLE: ('催化剂重塑',),
            hotel_cards.RESHAPE_PROMPT_BOX: ('请选择1个催化剂进行重塑',),
            hotel_cards.RESHAPE_LEFT_NAME: ('任意源催化剂',),
            hotel_cards.RESHAPE_RIGHT_NAME: ('任意目标催化剂',),
            hotel_special.CHOICE_LABEL: ('F', '确认'),
        }
        self.words.side_effect = lambda f, t, *box: regions.get(box, ())
        self.labels.clear()
        self.labels.update(regions)

        for left_bgr, right_bgr in (
            ((110, 88, 68), (108, 82, 118)),   # 蓝->紫
            ((65, 112, 82), (72, 115, 140)),   # 绿->金
            ((80, 85, 125), (120, 120, 120)),  # 红->银
        ):
            with self.subTest(left_bgr=left_bgr, right_bgr=right_bgr):
                frame = self._reshape_screen(left_bgr=left_bgr, right_bgr=right_bgr)
                act, pair, err = hotel_cards.catalyst_reshape_inspect(frame, self.task)
                self.assertEqual(act, hotel_cards.RESHAPE_CONFIRM_ACTION)
                self.assertEqual(pair, ('任意源催化剂', '任意目标催化剂'))
                self.assertIsNone(err)
                # 独立于三选一：cards_action 必须返回 None
                self.assertIsNone(hotel_cards.cards_action(frame, self.task, takeover=True))

    def test_catalyst_reshape_rejects_cost_modal_occluded_button_missing_arrow_and_missing_target(self):
        """费用提示、弹窗、确认按钮遮挡、缺少箭头、缺少提示或缺少目标名时均拒绝并给出具体原因。"""
        base_regions = {
            hotel_special.ROOM_TITLE: ('催化剂重塑',),
            hotel_cards.RESHAPE_PROMPT_BOX: ('请选择1个催化剂进行重塑',),
            hotel_cards.RESHAPE_LEFT_NAME: ('源催化',),
            hotel_cards.RESHAPE_RIGHT_NAME: ('新催化',),
            hotel_special.CHOICE_LABEL: ('F', '确认'),
        }
        frame = self._reshape_screen()

        def check(mod_frame=None, extra_regions=None, drop_keys=()):
            regs = dict(base_regions)
            for k in drop_keys:
                regs.pop(k, None)
            if extra_regions:
                regs.update(extra_regions)
            self.words.side_effect = lambda f, t, *box: regs.get(box, ())
            self.labels.clear()
            self.labels.update(regs)
            return hotel_cards.catalyst_reshape_inspect(frame if mod_frame is None else mod_frame, self.task)

        # 1. 费用栏出现费用文字
        act, _, err = check(extra_regions={hotel_special.CHOICE_COST: ('消耗100',)})
        self.assertIsNone(act)
        self.assertIn('费用文字', err)

        # 2. 费用栏出现非空亮图标像素
        cost_px = frame.copy()
        cost_px[905:935, 1650:1760] = 200
        act, _, err = check(mod_frame=cost_px)
        self.assertIsNone(act)
        self.assertIn('费用图标', err)

        # 3. 弹窗标题或居中遮挡弹窗
        act, _, err = check(extra_regions={hotel_special.MODAL_TITLE: ('提示',)})
        self.assertIsNone(act)
        self.assertIn('弹窗', err)
        popup = frame.copy()
        popup[300:700, 620:1300] = 190
        act, _, err = check(mod_frame=popup)
        self.assertIsNone(act)
        self.assertIn('布局未确认', err)

        # 4. 右下 F 按钮非金色或被遮挡
        occl = frame.copy()
        occl[972:1005, 1765:1845] = 40
        act, _, err = check(mod_frame=occl)
        self.assertIsNone(act)
        self.assertIn('非金色或被遮挡', err)

        # 5. 缺少中间箭头
        act, _, err = check(mod_frame=self._reshape_screen(arrow=False))
        self.assertIsNone(act)
        self.assertIn('箭头', err)

        # 6. 缺少顶部重塑提示或右卡目标名
        act, _, err = check(drop_keys=(hotel_cards.RESHAPE_PROMPT_BOX,))
        self.assertIsNone(act)
        self.assertIn('顶部重塑提示', err)
        act, _, err = check(drop_keys=(hotel_cards.RESHAPE_RIGHT_NAME,))
        self.assertIsNone(act)
        self.assertIn('目标名称', err)

    def test_card_page_reject_reason_reports_concrete_missing_elements(self):
        """仅见选卡标题但要素不足时，返回具体缺失原因而非笼统等待。"""
        frame = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        self.labels.clear()
        self.labels[hotel_special.CHOICE_LABEL] = ('确认',)
        self.words.side_effect = lambda f, t, *box: self.labels.get(box, ())
        reason = hotel_cards.card_page_reject_reason(frame, self.task, '催化剂选择')
        self.assertIn('键帽', reason)
        self.labels[hotel_special.MODAL_TITLE] = ('弹窗',)
        self.assertIn('弹窗', hotel_cards.card_page_reject_reason(frame, self.task, '催化剂选择'))
