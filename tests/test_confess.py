"""대나무숲 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_confess as cf  # noqa: E402

CFG = {"guild_id": "1", "staff_role_ids": ["9"],
       "confess": {"enabled": True, "channel_id": "100", "banned_words": ["바보"], "reveal_pct": 3}}


class ConfessTest(unittest.TestCase):
    def setUp(self):
        self.st = {}
        self.sent = []
        self.p = [mock.patch.object(bot, "load_state", lambda: self.st),
                  mock.patch.object(bot, "save_state", lambda s: None),
                  mock.patch.object(bot, "DRY", False),
                  mock.patch.object(bot, "log", lambda *a: None),
                  mock.patch.object(bot, "api", self.api)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def api(self, method, path, body=None, **kw):
        self.sent.append((method, path, body))
        return {"id": "m%d" % len(self.sent)}

    def test_reveal_rate(self):
        self.assertTrue(cf.reveal_roll(CFG, lambda: 0.0299))
        self.assertFalse(cf.reveal_roll(CFG, lambda: 0.03))

    def test_anonymous_post_hides_author(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.submit(CFG, "5", "안녕하세요 고백합니다")
        emb = self.sent[0][2]["embeds"][0]
        self.assertNotIn("<@5>", emb["description"])

    def test_revealed_post_shows_author(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: True):
            cf.submit(CFG, "5", "안녕하세요 고백합니다")
        self.assertIn("<@5>", self.sent[0][2]["embeds"][0]["description"])

    def test_rules(self):
        self.assertIn("표현", cf.submit(CFG, "5", "너 바보 아니야?"))
        self.assertIn("링크", cf.submit(CFG, "5", "https://x.com 보세요"))
        self.assertIn("짧아", cf.submit(CFG, "5", "ㅇ"))
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.submit(CFG, "5", "첫 번째 글입니다")
        self.assertIn("간격", cf.submit(CFG, "5", "두 번째 글입니다"))

    def test_review_flow_and_staff_only(self):
        cfg = {**CFG, "confess": {**CFG["confess"], "review_channel_id": "200"}}
        cf.submit(cfg, "5", "검수 받을 글입니다")
        self.assertEqual(self.sent[0][1], "/channels/200/messages")
        self.assertEqual(cf.review(cfg, 1, True, "7", ["1"])[0], "운영진만 누를 수 있어요.")
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.review(cfg, 1, True, "7", ["9"])
        self.assertEqual(self.sent[-1][1], "/channels/100/messages")
        self.assertIn("이미 처리", cf.review(cfg, 1, False, "7", ["9"])[0])

    def test_report_and_lookup(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.submit(CFG, "5", "신고당할 글입니다")
        self.assertIn("신고할 수 없", cf.report(CFG, 1, "5"))
        self.assertIn("신고했어요", cf.report(CFG, 1, "6"))
        self.assertIn("이미", cf.report(CFG, 1, "6"))
        self.assertIn("운영진만", cf.lookup(CFG, 1, "6", ["1"]))
        self.assertIn("<@5>", cf.lookup(CFG, 1, "7", ["9"]))

    def test_block_and_purge(self):
        cf.set_block(CFG, "5", False, "7", ["9"])
        self.assertIn("제한", cf.submit(CFG, "5", "차단된 사람의 글"))
        st, c = cf._st()
        c["entries"]["1"] = {"u": "5", "at": 0, "st": "posted", "text": "x", "rep": []}
        cf.purge(CFG, c)
        self.assertEqual(c["entries"], {})


if __name__ == "__main__":
    unittest.main()
