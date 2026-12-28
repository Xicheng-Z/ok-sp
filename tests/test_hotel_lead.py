"""旅馆按主控选牌，核对各张分数表和其他队伍的原有选择。"""
import random
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.daily_flow.char_recog import TeamState
from src.daily_flow.modules import hotel_cards, hotel_catalog as catalog, hotel_lead, hotel_policy as policy
from src.daily_flow.modules import hotel_shop, hotel_strategy as strategy
from tests import test_hotel_cards as samples, test_hotel_shop as shop

DETECTIVE = 'detective-muninn'
TEAM = TeamState(DETECTIVE, (DETECTIVE, 'cinderella'), 'hotel_slots', 1.)


def pick(kind, names, team, mode='输出优先'):
    slots = policy.candidates(kind, names, mode, lead=team.active if team else None)
    return strategy.choose_card_index(kind, names, team, fallback_index=slots[0], eligible_indices=slots)


class HotelLeadTests(unittest.TestCase):
    def test_score_names_are_in_catalog(self):
        names = catalog.CATALYSTS_BY_NAME.keys() | catalog.PRIVILEGE_BY_NAME.keys() | catalog.CURIOS_BY_NAME.keys()
        for lead, table in hotel_lead.SCORES.items():
            self.assertEqual(table.keys() - names, set(), lead)

    def test_every_table_is_complete(self):
        """每张表都要列全会改伤害的牌，漏掉的会被当成 0 分。"""
        first = hotel_lead.SCORES[DETECTIVE].keys()
        own = {card.name: card.exclusive_char for card in catalog.PRIVILEGE_CARDS if card.exclusive_char}
        for lead, table in hotel_lead.SCORES.items():
            with self.subTest(lead=lead):
                missing = {name for name in first if own.get(name, lead) == lead} - table.keys()
                self.assertLessEqual(missing, {'千层山', '射气泉', '浸水蓝'}, '只有这几种会落到 0 分')
                self.assertEqual({name for name in table if own.get(name, lead) != lead}, set(), '不能给别人的专属牌打分')
                self.assertTrue({name for name, char in own.items() if char == lead} <= table.keys(), '自己的专属牌要有分')

    def test_each_lead_picks_what_its_combo_triggers(self):
        """同一组催化剂，各人自动连招里打得最多的不一样，选的也不一样。"""
        names = '寒水方', '斜长晶', '沸腾矾'
        for lead, best in ((DETECTIVE, '寒水方'), ('alf', '斜长晶'), ('rex', '沸腾矾'), ('bentham', '沸腾矾')):
            with self.subTest(lead=lead):
                self.assertEqual(pick('催化剂', names, TeamState(lead, (lead,), 'hotel_slots', 1.)).matched_name, best)

    def test_other_characters_and_survival_only_score_zero(self):
        profile = strategy.build_profile(TEAM)
        for card in catalog.PRIVILEGE_CARDS:
            if card.exclusive_char and card.exclusive_char != DETECTIVE:
                self.assertEqual(strategy.score_privilege_card(card, profile), 0, card.name)
        for name in '焰中影 火欧珀 蛇杖石 暖阳石 蛇石灰 日出红 车渠贝 水蓝贝'.split():
            self.assertEqual(strategy.score_catalyst(catalog.CATALYSTS_BY_NAME[name], profile), 0, name)

    def test_output_compares_all_three_catalysts(self):
        names = ('寒水方', '沸腾矾', '火彩晶')
        slots = policy.candidates('催化剂', names, '输出优先', lead=DETECTIVE)
        self.assertCountEqual(slots, (0, 1, 2))
        choice = pick('催化剂', names, TEAM)
        self.assertEqual(choice.scores, (53, 14, 19))
        self.assertEqual(choice.matched_name, '寒水方')
        self.assertEqual(pick('催化剂', names, TEAM, '生存优先').matched_name, '寒水方')

    def test_wolf_season_beats_every_common_card(self):
        for card in catalog.PRIVILEGE_CARDS:
            if not card.exclusive_char:
                choice = pick('礼宾卡', (card.name, '猎鹿时节', '猎狼时节'), TEAM)
                self.assertEqual(choice.matched_name, '猎狼时节', card.name)

    def test_harmless_cards_beat_finisher_manuscript(self):
        for card in catalog.PRIVILEGE_CARDS:
            if hotel_lead.score(DETECTIVE, card.name) >= 0:
                choice = pick('礼宾卡', (card.name, '手抄本·终结', '手抄本·击打'), TEAM)
                self.assertEqual(choice.matched_name, card.name)

    def test_curios_use_detective_scores(self):
        choice = strategy.choose_card_index('纪念品', ('强运纸牌', '藏匿的尖刺', '损坏的时间'), TEAM)
        self.assertEqual(choice.scores, (38, 40, -40))
        self.assertEqual(choice.matched_name, '藏匿的尖刺')

    @unittest.skipIf(samples.np is None, '需要 NumPy')
    def test_card_settings_with_detective(self):
        frame = samples.HotelCardsTests().screen('催化剂')
        names = ('寒水方', '火欧珀', '千层山')
        self.enterContext(patch.object(hotel_cards, '_read', lambda *_: ('查看催化剂',)))
        self.enterContext(patch.object(hotel_cards, 'choice_button', lambda *_: '选择'))
        self.enterContext(patch.object(hotel_cards, 'card_names', lambda *_: names))
        for mode, track, wish, index in (
            ('输出优先', '通用', '', 0),
            ('生存优先', '破韧', '', 1),
            ('输出优先', '破韧', '', 2),
            ('生存优先', '破韧', '寒水方，千层山', 0),
            ('固定中间', '破韧', '寒水方', 1),
        ):
            with self.subTest(mode=mode, track=track, wish=wish):
                config = {policy.MODE: mode, policy.TRACK: track, policy.WISHLIST: wish}
                task = SimpleNamespace(config=config, _hotel_team=TEAM, ocr=lambda: None)
                self.assertEqual(hotel_cards.cards_action(frame, task), ('选择催化剂', hotel_cards.CARD_CENTERS[index]))

    @unittest.skipIf(samples.np is None, '需要 NumPy')
    def test_smart_cards_off_ignores_the_lead(self):
        frame = samples.HotelCardsTests().screen('催化剂')
        self.enterContext(patch.object(hotel_cards, '_read', lambda *_: ('查看催化剂',)))
        self.enterContext(patch.object(hotel_cards, 'choice_button', lambda *_: '选择'))
        self.enterContext(patch.object(hotel_cards, 'card_names', lambda *_: ('寒水方', '沸腾矾', '火彩晶')))
        for smart, index in ((True, 0), (False, 2)):
            with self.subTest(smart=smart):
                config = {policy.MODE: '输出优先', hotel_cards.CFG_SMART_CARDS: smart}
                task = SimpleNamespace(config=config, _hotel_team=TEAM, ocr=lambda: None)
                self.assertEqual(hotel_cards.cards_action(frame, task), ('选择催化剂', hotel_cards.CARD_CENTERS[index]))

    def test_cinderella_and_unknown_team_keep_their_choices(self):
        rng = random.Random(42)
        pools = [('催化剂', tuple(catalog.CATALYSTS_BY_NAME)), ('礼宾卡', tuple(catalog.PRIVILEGE_BY_NAME))]
        triples = [(kind, rng.sample(names, 3)) for kind, names in pools for _ in range(150)]

        def choices(team, mode):
            return [pick(kind, names, team, mode).index for kind, names in triples]

        for team in (TeamState('cinderella', ('cinderella', DETECTIVE), 'hotel_slots', 1.), None):
            for mode in ('生存优先', '输出优先'):
                with self.subTest(team=team, mode=mode):
                    with patch.object(hotel_lead, 'known', lambda _: False), \
                            patch.object(hotel_lead, 'score', lambda *_: None):
                        before = choices(team, mode)
                    self.assertEqual(choices(team, mode), before)

    def test_shop_skips_nonpositive_scores_unless_requested(self):
        fixture = shop.ShopTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        goods = (('催化剂', '火彩晶', 120), ('催化剂', '寒水方', 120), ('催化剂', '火欧珀', 120),
                 ('催化剂', '发烟硫', 120), ('礼宾卡', '手抄本·终结', 120), ('礼宾卡', '火海流淌', 120),
                 ('纪念品', '损坏的时间', 120))
        for wish, expected in (('', ['寒水方', '火彩晶']),
                               ('火欧珀，手抄本·终结', ['火欧珀', '手抄本·终结', '寒水方', '火彩晶'])):
            with self.subTest(wish=wish):
                counter = shop.Counter(1000, goods)
                task = SimpleNamespace(_hotel_team=TEAM, config={policy.MODE: '输出优先', policy.WISHLIST: wish})
                bought, _ = hotel_shop.visit(task, lambda: counter, counter.click, lambda _: None,
                                             sleep=counter.tick, clock=lambda: counter.now)
                self.assertEqual(bought, expected)
                self.assertEqual(counter.coins, 1000 - 120 * len(expected))
