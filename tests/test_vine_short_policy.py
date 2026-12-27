"""核对各策略的短手牌判断。用合成牌桌，只读操作意图，不点击。"""
from types import SimpleNamespace
import unittest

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
