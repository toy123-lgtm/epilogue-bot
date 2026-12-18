"""대나무숲 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_confess as cf  # noqa: E402

CFG = {"guild_id": "1", "staff_role_ids": ["9"],
       "confess": {"enabled": True, "channel_id": "100", "banned_words": ["바보"], "reveal_pct": 3,
                   "lookup_user_ids": ["7"]}}


class ConfessTest(unittest.TestCase):
    def setUp(self):
        self.st = {}
        self.sent = []
        self.p = [mock.patch.object(cf, "_load", lambda: self.st),
                  mock.patch.object(cf, "_save", lambda s: None),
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
        self.assertIn("지정된 1명", cf.lookup(CFG, 1, "6", ["1"]))
        self.assertIn("지정된 1명", cf.lookup(CFG, 1, "8", ["9"]))  # 운영진 역할이어도 조회 불가
        self.assertIn("<@5>", cf.lookup(CFG, 1, "7", []))
        self.assertIn("지정된 1명", cf.lookup({**CFG, "confess": {**CFG["confess"], "lookup_user_ids": []}}, 1, "7", ["9"]))

    def test_block_and_purge(self):
        cf.set_block(CFG, "5", False, "7", ["9"])
        self.assertIn("제한", cf.submit(CFG, "5", "차단된 사람의 글"))
        st, c = cf._st()
        c["entries"]["1"] = {"u": "5", "at": 0, "st": "posted", "text": "x", "rep": []}
        cf.purge(CFG, c)
        self.assertEqual(c["entries"], {})


if __name__ == "__main__":
    unittest.main()


class ReplyLockTest(ConfessTest):
    def test_reply_goes_into_thread(self):
        def api(method, path, body=None, **kw):
            self.sent.append((method, path, body))
            return {"id": "t9" if path.endswith("/threads") else "m%d" % len(self.sent)}
        with mock.patch.object(cf, "reveal_roll", lambda c: False), mock.patch.object(bot, "api", api):
            cf.submit(CFG, "5", "원글입니다 안녕하세요")
            self.st["confess"]["last"].clear()
            self.assertEqual(cf.submit(CFG, "6", "답글입니다 반가워요", parent=1), cf.QUIET)
            self.st["confess"]["last"].clear()
            cf.submit(CFG, "7", "두 번째 답글입니다", parent=1)
        th = [x for x in self.sent if x[1].endswith("/threads")]
        self.assertEqual(len(th), 1)  # 스레드는 한 번만 만듦
        self.assertEqual(th[0][1], "/channels/100/messages/m1/threads")
        posts = [x for x in self.sent if x[1] == "/channels/t9/messages"]
        self.assertEqual(len(posts), 2)
        body = posts[0][2]
        self.assertNotIn("message_reference", body)
        self.assertIn("답글 #2", body["embeds"][0]["title"])
        self.assertNotIn("<@6>", body["embeds"][0]["description"])
        self.assertEqual(body["components"], [])  # 스레드 안 답글에는 버튼 없음
        self.assertEqual(self.st["confess"]["entries"]["2"]["ch"], "t9")

    def test_hide_only_owner_keeps_record_and_thread(self):
        def api(method, path, body=None, **kw):
            self.sent.append((method, path, body))
            return {"id": "t9" if path.endswith("/threads") else "m%d" % len(self.sent)}
        with mock.patch.object(cf, "reveal_roll", lambda c: False), mock.patch.object(bot, "api", api):
            cf.submit(CFG, "5", "원글입니다 안녕하세요")
            self.st["confess"]["last"].clear()
            cf.submit(CFG, "6", "답글입니다 반가워요", parent=1)
            self.sent.clear()
            self.assertIn("지정된 1명", cf.hide(CFG, 1, "8", ["9"]))  # 운영진 역할이어도 불가
            self.assertEqual([x for x in self.sent if x[0] == "PATCH"], [])
            self.assertIn("숨김 처리했어요", cf.hide(CFG, 1, "7", []))
            self.assertIn("이미 숨김", cf.hide(CFG, 1, "7", []))
        patch = [x for x in self.sent if x[0] == "PATCH"]
        self.assertEqual(len(patch), 1)
        self.assertEqual(patch[0][1], "/channels/100/messages/m1")
        self.assertIn("숨김 처리된 글입니다", patch[0][2]["embeds"][0]["description"])
        self.assertEqual(patch[0][2]["components"], [])
        self.assertEqual([x for x in self.sent if x[0] == "DELETE"], [])  # 메시지·스레드는 지우지 않음
        ent = self.st["confess"]["entries"]
        self.assertEqual((ent["1"]["st"], ent["2"]["st"]), ("hidden", "posted"))  # 답글은 그대로
        self.assertEqual((ent["1"]["u"], ent["1"]["text"]), ("5", "원글입니다 안녕하세요"))  # 기록 유지
        self.assertIn("<@5>", cf.lookup(CFG, 1, "7", []))
        self.assertIn("내려갔거나", cf.submit(CFG, "9", "숨긴 글에 답글 시도입니다", parent=1))

    def test_missing_channel_gives_friendly_error_and_rolls_back(self):
        def api(method, path, body=None, **kw):  # 없는 채널(404)은 api()가 None을 돌려줌
            self.sent.append((method, path, body))
            return None
        with mock.patch.object(cf, "reveal_roll", lambda c: False), mock.patch.object(bot, "api", api):
            msg = cf.submit(CFG, "5", "없는 채널에 쓰는 글입니다")
        self.assertIn("올리지 못했어요", msg)
        c = self.st["confess"]
        self.assertEqual((c["next"], c["entries"], c["last"]), (1, {}, {}))

    def test_reply_falls_back_when_thread_fails(self):
        def api(method, path, body=None, **kw):
            self.sent.append((method, path, body))
            if path.endswith("/threads"):
                raise RuntimeError("403")
            return {"id": "m%d" % len(self.sent)}
        with mock.patch.object(cf, "reveal_roll", lambda c: False), mock.patch.object(bot, "api", api):
            cf.submit(CFG, "5", "원글입니다 안녕하세요")
            self.st["confess"]["last"].clear()
            cf.submit(CFG, "6", "답글입니다 반가워요", parent=1)
        body = [x for x in self.sent if x[0] == "POST"][-1][2]
        self.assertEqual(body["message_reference"]["message_id"], "m1")

    def test_reply_revealed(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.submit(CFG, "5", "원글입니다 안녕하세요")
        self.st["confess"]["last"].clear()
        with mock.patch.object(cf, "reveal_roll", lambda c: True):
            cf.submit(CFG, "6", "답글입니다 반가워요", parent=1)
        self.assertIn("<@6>", [x for x in self.sent if x[0] == "POST"][-1][2]["embeds"][0]["description"])

    def test_reply_to_missing(self):
        self.assertIn("내려갔", cf.submit(CFG, "6", "답글입니다 반가워요", parent=99))

    def test_lock(self):
        def api(method, path, body=None, **kw):
            self.sent.append((method, path, body))
            if path == "/users/@me":
                return {"id": "42"}
            if method == "GET":
                return {"permission_overwrites": []}
            return {"id": "x"}
        with mock.patch.object(bot, "api", api):
            self.assertIn("잠갔어요", cf.lock_channel(CFG, "7", ["9"]))
            self.assertIn("운영진만", cf.lock_channel(CFG, "7", ["1"]))
        puts = [x for x in self.sent if x[0] == "PUT"]
        self.assertEqual(puts[0][1], "/channels/100/permissions/1")
        self.assertTrue(int(puts[0][2]["deny"]) & cf.SEND)
        self.assertTrue(int(puts[1][2]["allow"]) & cf.SEND)

    def test_lock_failure_gives_steps(self):
        def api(*a, **k):
            raise RuntimeError("403")
        with mock.patch.object(bot, "api", api):
            self.assertIn("직접 설정", cf.lock_channel(CFG, "7", ["9"]))


class StateFileTest(unittest.TestCase):
    def test_separate_atomic_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bot, "STATE_PATH", os.path.join(d, "state.json")), \
                mock.patch.object(bot, "DRY", False):
            self.assertEqual(cf.state_path(), os.path.join(d, "confess_state.json"))
            self.assertEqual(cf._load()["confess"]["next"], 1)
            cf._save({"confess": {"next": 3}})
            self.assertEqual(cf._load()["confess"]["next"], 3)
            self.assertFalse(os.path.exists(cf.state_path() + ".tmp"))
            self.assertFalse(os.path.exists(os.path.join(d, "state.json")))  # 주기 작업 기록은 건드리지 않음

    def test_cooldown_is_30_seconds(self):
        c = {"entries": {}, "blocked": {}, "last": {"5": 100_000}}
        self.assertIn("30초", cf.validate(CFG, c, "5", "충분히 긴 글입니다", now=110_000))
        self.assertIsNone(cf.validate(CFG, c, "5", "충분히 긴 글입니다", now=130_001))


class LatestAndMigrateTest(ConfessTest):
    def test_write_button_only_on_latest_post(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.submit(CFG, "5", "첫 번째 글입니다 안녕")
            self.st["confess"]["last"].clear()
            cf.submit(CFG, "6", "두 번째 글입니다 안녕")
        ids = lambda x: [b["custom_id"] for row in x[2]["components"] for b in row["components"]]
        posts = [x for x in self.sent if x[0] == "POST"]
        self.assertEqual(ids(posts[0]), ["cf:write", "cf:reply:1"])
        self.assertEqual(ids(posts[1]), ["cf:write", "cf:reply:2"])
        patch = [x for x in self.sent if x[0] == "PATCH"]
        self.assertEqual(len(patch), 1)
        self.assertTrue(patch[0][1].endswith("/m1"))
        self.assertEqual(ids(patch[0]), ["cf:reply:1"])  # 지난 글은 답글만

    def test_report_from_menu_and_refresh(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            cf.submit(CFG, "5", "신고당할 글입니다 안녕")
        self.assertIn("대나무숲 글이 아니에요", cf.report_msg(CFG, "zzz", "6"))
        self.assertIn("신고했어요", cf.report_msg(CFG, "m1", "6"))
        self.sent.clear()
        self.assertEqual(cf.refresh_buttons(CFG), 1)
        self.assertEqual(self.sent[0][0], "PATCH")
        self.assertEqual(len(self.sent[0][2]["components"][0]["components"]), 2)  # 하나뿐인 글 = 최신 글
        self.assertEqual(cf.refresh_buttons(CFG), 0)  # 한 번만

    def test_panel_is_short(self):
        self.assertLessEqual(len(cf.panel_text(CFG).splitlines()), 2)
        self.assertIn("3%", cf.panel_text(CFG))

    def test_migrate_keeps_numbering(self):
        st = {"confess": {"next": 3, "entries": {"2": {"u": "1"}}}}
        old = {"confess": {"next": 5, "entries": {"1": {"u": "9"}, "2": {"u": "8"}}, "blocked": {"7": 1}}}
        with mock.patch.object(bot, "load_state", lambda: old):
            cf._migrate(st)
        c = st["confess"]
        self.assertEqual(c["next"], 5)
        self.assertEqual(c["entries"]["2"]["u"], "1")  # 새 기록 우선
        self.assertEqual(c["entries"]["1"]["u"], "9")
        self.assertIn("7", c["blocked"])
        self.assertTrue(st["mig"])


class RefreshLatestTest(ConfessTest):
    def test_refresh_puts_write_on_newest_only(self):
        self.st["confess"] = {"next": 4, "blocked": {}, "last": {}, "entries": {
            "1": {"u": "5", "at": 1, "st": "posted", "text": "a", "rep": [], "msg": "a1"},
            "2": {"u": "5", "at": 1, "st": "posted", "text": "b", "rep": [], "msg": "b2"},
            "3": {"u": "6", "at": 1, "st": "posted", "text": "r", "rep": [], "msg": "r3", "p": 2, "ch": "t"}}}
        self.assertEqual(cf.refresh_buttons(CFG), 3)
        by = {x[1].rsplit("/", 1)[1]: [b["custom_id"] for r in x[2]["components"] for b in r["components"]] for x in self.sent}
        self.assertEqual(by["a1"], ["cf:reply:1"])
        self.assertEqual(by["b2"], ["cf:write", "cf:reply:2"])
        self.assertEqual(by["r3"], [])
        self.assertEqual(self.st["confess"]["latest"]["n"], 2)


class QuietTest(ConfessTest):
    def test_success_is_silent_but_errors_and_review_speak(self):
        with mock.patch.object(cf, "reveal_roll", lambda c: False):
            self.assertEqual(cf.submit(CFG, "5", "조용히 올라갈 글입니다"), cf.QUIET)
            self.assertIn("간격", cf.submit(CFG, "5", "너무 빨리 쓴 두 번째 글"))
        cfg = {**CFG, "confess": {**CFG["confess"], "review_channel_id": "200"}}
        self.assertIn("접수했어요", cf.submit(cfg, "8", "검수 받는 글입니다"))
