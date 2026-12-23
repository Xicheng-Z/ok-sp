"""每日送礼：合成画面和假页面，不连接游戏。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import numpy as np
    from src.daily_flow.modules import gift
except ModuleNotFoundError as error:
    if error.name not in ('numpy', 'cv2'):
        raise
    np = None
from src.daily_flow.contracts import ModuleStatus


def card(liked=True, usable=True):
    return gift.Card((111, 892), liked, usable)


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class GiftPageTests(unittest.TestCase):
    def draw(self, *kinds):
        frame = np.full((1080, 1920, 3), 30, np.uint8)
        for i, kind in enumerate(kinds):
            x = gift.CARD_X + gift.CARD_STEP*i
            frame[927:932, x+12:x+66] = (40, 60, 64) if '灰' in kind else (70, 150, 190)
            if '爱' in kind:
                frame[866:884, x+14:x+38] = (110, 110, 245)
        return frame

    def test_cards_stop_at_the_first_empty_slot(self):
        found = gift.cards(self.draw('爱', '', '灰'))
        self.assertEqual([(c.liked, c.usable) for c in found], [(True, True), (False, True), (False, False)])
        self.assertEqual([c.point[0] for c in found], [111, 206, 301])
        self.assertEqual(gift.cards(self.draw()), ())

    def test_choose_only_takes_liked_gifts_unless_allowed(self):
        page = gift.GiftPage(3, 12, (card(False), card(True, False)))
        self.assertIsNone(gift.choose(page, False))
        self.assertIs(gift.choose(page, True), page.cards[0])
        self.assertIsNone(gift.choose(gift.GiftPage(3, 12, (card(True, False),)), True))

    def test_selected_row_needs_both_gold_lines(self):
        frame = np.full((1080, 1920, 3), 40, np.uint8)
        frame[570:573, 1030:1250] = (90, 160, 210)
        self.assertFalse(gift.row_selected(frame, 600))
        frame[625:628, 1030:1250] = (90, 160, 210)
        self.assertTrue(gift.row_selected(frame, 600))

    def test_prompt_must_name_the_same_person(self):
        def read(text):
            return lambda frame, task, area, **_: ([(text, (0, 0))] if area == gift.PROMPT_AREA else [('确认', (1130, 644))])
        for text, expected in (('是否返回事务所，向甲赠送礼物？', (1130, 644)), ('是否返回事务所，向乙赠送礼物？', None),
                               ('是否购买礼物？', None)):
            with patch.object(gift, 'read', read(text)):
                self.assertEqual(gift.prompt(None, None, '甲'), expected)

    def test_gift_page_needs_title_and_both_counts(self):
        texts = {gift.TITLE_AREA: '赠送礼物', gift.LEFT_AREA: '2/3(+0)', gift.TODAY_AREA: '今日可赠送：11'}
        read = lambda frame, task, area, **_: [(texts[area], (0, 0))] if texts[area] else []
        with patch.object(gift, 'read', read):
            page = gift.gift_page(self.draw('爱'), None)
            self.assertEqual((page.left, page.today, len(page.cards)), (2, 11, 1))
            for area, bad in ((gift.TITLE_AREA, '侧写'), (gift.LEFT_AREA, '2'), (gift.LEFT_AREA, '4/3'),
                              (gift.TODAY_AREA, '')):
                with patch.dict(texts, {area: bad}):
                    self.assertIsNone(gift.gift_page(self.draw('爱'), None))


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class GiftRunTests(unittest.TestCase):
    def play(self, pages, people=1, each=3, any_gift=False):
        """pages: {名字: GiftPage}，按好感顺序。送一件后次数各减一、第一张能送的格子用掉。"""
        run = gift.GiftRun(Mock(), Mock(), Mock(), Mock())
        names, visited = list(pages), []
        run.person = lambda index, seen: names[index] if index < len(names) else None
        run.visit = lambda name: visited.append(name) or pages[name]
        run.leave = Mock()

        def give(name, page, chosen):
            run.given[name] = run.given.get(name, 0) + 1
            rest = tuple(c for c in page.cards if c is not chosen)
            return gift.GiftPage(page.left-1, page.today-1, rest)
        run.give = give
        note = run.run(people, each, any_gift)
        self.assertEqual(run.leave.call_count, len(visited) + (len(visited) == len(names) and '没有更多人' in note))
        return run.given, visited, note

    def test_people_without_liked_gifts_do_not_use_up_the_quota(self):
        given, visited, note = self.play({'甲': gift.GiftPage(3, 12, (card(False),)),
                                          '乙': gift.GiftPage(3, 12, (card(), card())), '丙': gift.GiftPage(3, 12, (card(),))})
        self.assertEqual((given, visited), ({'乙': 2}, ['甲', '乙']))
        self.assertIn('甲没有喜欢的礼物', note)

    def test_gifts_given_by_hand_count(self):
        given, visited, _ = self.play({'甲': gift.GiftPage(2, 11, (card(), card(), card()))}, each=2)
        self.assertEqual(given, {'甲': 1})
        given, visited, note = self.play({'甲': gift.GiftPage(0, 9, (card(),)), '乙': gift.GiftPage(3, 9, (card(),))})
        self.assertEqual((given, visited), ({}, ['甲']))
        self.assertIn('今天已送过', note)

    def test_stops_when_the_bag_or_the_day_is_empty(self):
        rest = gift.GiftPage(3, 12, (card(),))
        self.assertEqual(self.play({'甲': gift.GiftPage(3, 12, ()), '乙': rest})[1], ['甲'])
        given, visited, _ = self.play({'甲': gift.GiftPage(3, 1, (card(), card())), '乙': rest}, people=2)
        self.assertEqual((given, visited), ({'甲': 1}, ['甲']))

    def test_ends_when_nobody_is_left(self):
        _, visited, note = self.play({'甲': gift.GiftPage(3, 12, (card(False),))}, people=4)
        self.assertEqual(visited, ['甲'])
        self.assertIn('没有更多人', note)


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class GiveTests(unittest.TestCase):
    def give(self, after):
        journal = Mock(begin=Mock(return_value='t'), assert_clear=Mock())
        run = gift.GiftRun(Mock(), Mock(), Mock(), SimpleNamespace(journal=journal, expired=lambda: False))
        page = gift.GiftPage(3, 12, (card(),))
        run.act = Mock(return_value=(1752, 988))
        answers = iter((page, after))

        def wait(check, seconds, missing=None):
            value = next(answers)
            if value is None:
                raise RuntimeError(missing)
            return value
        run.wait, run.click = wait, Mock()
        try:
            return run.give('甲', page, page.cards[0]), run, journal
        except RuntimeError as error:
            return error, run, journal

    def test_confirmed_only_when_both_counts_drop_by_one(self):
        after, run, journal = self.give(gift.GiftPage(2, 11, ()))
        self.assertEqual((after.today, run.given), (11, {'甲': 1}))
        run.click.assert_called_once_with('submit', (1752, 988))
        journal.confirm.assert_called_once()

    def test_unclear_result_is_kept_and_never_sent_again(self):
        for after in (None, gift.GiftPage(3, 11, ()), gift.GiftPage(1, 10, ())):
            error, run, journal = self.give(after)
            self.assertIsInstance(error, RuntimeError)
            self.assertEqual((run.click.call_count, run.given), (1, {}))
            journal.mark_uncertain.assert_called_once()
            journal.confirm.assert_not_called()


@unittest.skipIf(np is None, '需要 NumPy 和 OpenCV')
class GiftModuleTests(unittest.TestCase):
    def run_module(self, pending=False, effect=None, given=None, **config):
        window = SimpleNamespace(visible_monitors=[])
        native = SimpleNamespace(hwnd_window=window)
        window.visible_monitors.append(native)
        task = SimpleNamespace(config={gift.PEOPLE: 1, gift.EACH: 3, gift.ANY: False, **config}, executor=SimpleNamespace(
            interaction=SimpleNamespace(foreground_input=lambda: native)))
        gateway = SimpleNamespace(journal=Mock(has_pending=lambda: pending, assert_clear=Mock()))
        with patch.object(gift, 'GiftRun') as cls:
            cls.return_value.given = given or {}
            cls.return_value.run.side_effect = effect or ['说明']
            result = gift.GiftModule().run(task, Mock(assert_valid=Mock()), gateway)
        return result, window, cls

    def test_result_states(self):
        result, window, _ = self.run_module(given={'甲': 2})
        self.assertEqual((result.status, result.verified_actions, result.returned_home), (ModuleStatus.COMPLETED, 2, True))
        self.assertEqual(window.visible_monitors, [])
        self.assertEqual(self.run_module()[0].status, ModuleStatus.SKIPPED_NO_WORK)
        self.assertEqual(self.run_module(effect=RuntimeError('停'))[0].status, ModuleStatus.FAILED)
        self.assertEqual(self.run_module(effect=RuntimeError('停'), pending=True)[0].status, ModuleStatus.UNCERTAIN)

    def test_bad_settings_send_nothing(self):
        for config in ({gift.PEOPLE: 0}, {gift.PEOPLE: 5}, {gift.EACH: 4}, {gift.EACH: True}, {gift.ANY: 1}):
            result, _, cls = self.run_module(**config)
            self.assertEqual(result.status, ModuleStatus.NOT_AUTHORIZED)
            cls.assert_not_called()


if __name__ == '__main__':
    unittest.main()
