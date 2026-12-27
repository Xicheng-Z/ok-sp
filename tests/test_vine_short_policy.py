"""核对各策略的短手牌判断。用合成牌桌，只读操作意图，不点击。"""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.daily_flow.modules import vine, vine_plan
from tests.test_vine_short_hand import CARDS, MORE, read, table


# 用配置里保存的名称，漏注册时能发现策略退回了原版。
HIGH = "高分稳过"
POLICIES = (vine_plan.LOCAL_POLICY, vine_plan.CLASSIC_POLICY, vine_plan.ES_POLICY, HIGH)


class ShortHandPolicyTests(unittest.TestCase):
    def task(self, policy):
        return SimpleNamespace(config={vine_plan.POLICY_OPTION: policy})

    def test_empty_pile_last_pair_needs_independent_frames_then_waits(self):
        cards = CARDS[2:4]
        for policy in POLICIES:
            with self.subTest(policy=policy):
                player, task = vine.Player(), self.task(policy)
                frame = table(cards, raised=(0, 1), plays=1, discards=3)
                kw = dict(cards=cards, raised=(0, 1), plays=1, discards=3, task=task)
                # 即使目标分已确认，反复读同一帧也不能出牌。
                for _ in range(3):
                    self.assertNotIn("click", read(player, frame=frame, **kw))
                state = read(player, frame=frame.copy(), **kw)
                self.assertEqual(player.strategy.policy, policy)
                self.assertEqual((state["hand_size"], state["action"]), (2, "play"))
                self.assertEqual(state["choice"], (0, 1))
                self.assertEqual(state["click"], (1117, 692))
                self.assertTrue(state["ends_round"])
                player.after_click(state)
                for _ in range(2):
                    self.assertNotIn("click", read(player, frame=frame.copy(), **kw))
                self.assertEqual(player.receipts, 0)

    def test_zero_counter_before_last_card_arrives_is_not_a_receipt(self):
        for policy in POLICIES:
            with self.subTest(policy=policy):
                player, task = vine.Player(), self.task(policy)
                player.strategy.pile = 1
                player.after_click(dict(page="hand", cards=CARDS + ("8R", "6G", "4Y"),
                                        action="discard", choice=(5, 6, 7), plays=1, discards=1,
                                        scores=(1200, 8000), click=(601, 692)))
                # 牌堆已经显示零，留下的五张牌没变，但最后一张还没发到手。
                for _ in range(4):
                    self.assertNotIn("click", read(player, task=task))
                self.assertEqual(player.receipts, 0)
                dealt = CARDS + ("2R",)
                self.assertNotIn("click", read(player, dealt, task=task))
                state = read(player, dealt, task=task)
                self.assertEqual(player.strategy.policy, policy)
                self.assertEqual((state["cards"], state["action"]), (dealt, "play"))
                self.assertEqual(player.receipts, 1)

    def test_empty_pile_scores_like_the_selected_policy(self):
        """同盟的同族里有重复点数时，孪生之冠也加分。只有原版策略不算这一笔。"""
        cards = ("qG", "8B", "7Y", "7B", "7G", "8G")
        for policy, enhanced in ((vine_plan.LOCAL_POLICY, True), (vine_plan.CLASSIC_POLICY, False),
                                 (vine_plan.ES_POLICY, True), (HIGH, True)):
            for role in (None, 3, 6):
                with self.subTest(policy=policy, role=role):
                    strategy = vine_plan.Strategy()
                    strategy.policy, strategy.role, strategy.pile = policy, role, 0
                    strategy.knowers = [dict(id="alliance", name="同盟"), dict(id="named", name="孪生之冠")]
                    full = enhanced and not (policy == vine_plan.ES_POLICY and role)
                    levels = {"同族": (65, 8)}
                    action, chosen, name, score = strategy.decide(cards, 0, 1, 1000, levels)
                    self.assertEqual((action, name, score), ("play", "同族", 1240) if full else ("play", "三二互证", 882))
                    self.assertEqual(strategy.decision_trace["path"], "empty_pile")
                    self.assertEqual(strategy.decision_trace["scoring_mode"], "enhanced" if full else "standard")
                    with patch.object(vine_plan.advise, "evaluate", wraps=vine_plan.advise.evaluate) as counted:
                        strategy.receipt(dict(cards=cards, choice=chosen, action="play", plays=1, discards=0), levels)
                    self.assertIs(counted.call_args.args[1]["enhanced"], full)

    def test_two_last_plays_share_one_way_of_scoring(self):
        """最后一战让第二手翻倍。两手一起看也要算上孪生之冠，先出散证、再出同族才够。"""
        cards = ("8B", "2G", "3B", "aR", "2B", "tY", "6Y", "5G")
        for policy in (vine_plan.LOCAL_POLICY, vine_plan.ES_POLICY, HIGH):
            with self.subTest(policy=policy):
                strategy = vine_plan.Strategy()
                strategy.policy, strategy.pile = policy, 0
                strategy.knowers = [dict(id="alliance", name="同盟"), dict(id="named", name="孪生之冠"),
                                    dict(id="named", name="最后一战")]
                levels = {"同族": (65, 8)}
                action, chosen, name, first = strategy.decide(cards, 0, 2, 2179, levels)
                self.assertEqual((action, chosen, name), ("play", (3,), "散证"))
                left = cards[:3] + cards[4:]
                _, _, name, last = strategy.decide(left, 0, 1, 2179-first, levels)
                self.assertEqual(name, "同族")
                self.assertGreater(first+last, 2179)

    def test_taking_over_a_short_hand_keeps_the_limit_for_the_next_shop(self):
        player = vine.Player()
        cards = CARDS[2:4]
        kw = dict(cards=cards, raised=(0, 1), plays=1, discards=3, task=self.task(HIGH))
        frame = table(cards, raised=(0, 1), plays=1, discards=3)
        for _ in range(4):
            if "click" in read(player, frame=frame.copy(), **kw):
                break
        self.assertEqual(player.strategy.round_shape, (8, 1, 3))

    def test_nonempty_pile_still_dispatches_the_selected_policy(self):
        for policy, path in ((vine_plan.LOCAL_POLICY, "high_target_heuristic"),
                             (vine_plan.CLASSIC_POLICY, "upstream_classic"),
                             (vine_plan.ES_POLICY, "upstream_es"), (HIGH, "highscore")):
            with self.subTest(policy=policy):
                player, task = vine.Player(), self.task(policy)
                # 满手且还能补牌时，要走各自选定的策略。
                kw = dict(cards=MORE[:8], pile="20/52", plays=1, discards=0, task=task)
                state = read(player, **kw)
                if "click" not in state:
                    state = read(player, **kw)
                self.assertEqual(player.strategy.policy, policy)
                self.assertEqual(state["action"], "play")
                self.assertEqual(player.strategy.decision_trace["path"], path)
