"""레이드 입장 기록·일정표·알림 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

KST = timezone(timedelta(hours=9))
H = 3600 * 1000


def ms(y, mo, d, h, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=KST).timestamp() * 1000)


class ParseTest(unittest.TestCase):
    NOW = ms(2026, 12, 8, 22, 0)  # 화 22:00

    def test_forms(self):
        p = lambda s: cool.parse_at(s, self.NOW)  # noqa: E731
        self.assertEqual(p(""), self.NOW)
        self.assertEqual(p("21:30"), ms(2026, 12, 8, 21, 30))
        self.assertEqual(p("23:00"), ms(2026, 12, 7, 23, 0))  # 아직 안 됨 → 어제
        self.assertEqual(p("어제 21:30"), ms(2026, 12, 7, 21, 30))
        self.assertEqual(p("오후 9시"), ms(2026, 12, 8, 21, 0))
        self.assertEqual(p("12/6 20:10"), ms(2026, 12, 6, 20, 10))
        self.assertEqual(p("30분전"), self.NOW - 30 * 60000)
        self.assertEqual(p("2시간 전"), self.NOW - 2 * H)
        self.assertIsNone(p("아무거나"))
        self.assertIsNone(p("11/20 20:00"))
        self.assertIsNone(p("25:00"))


class RaidTest(unittest.TestCase):
    def setUp(self):
        fd, self.state = tempfile.mkstemp()
        os.close(fd)
        os.remove(self.state)
        self.calls = []
        self.n = 0

        def api(method, path, body=None, reason=None, **kw):
            self.calls.append((method, path, body))
            self.n += 1
            return {"id": f"m{self.n}"}
        for name, val in (("api", api), ("STATE_PATH", self.state), ("DRY", False)):
            p = mock.patch.object(bot, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(cool, "ADD_WAIT", 0)
        p.start()
        self.addCleanup(p.stop)
        # 길드 전체(all) 레이드 동작 시험용으로 혼테일을 보이게 둠 (실제 기본값은 숨김)
        self.cfg = {"guild_id": "1", "staff_role_ids": ["staff"],
                    "cooldown": {"raids": [dict(r, hidden=False) for r in cool.DEFAULT_RAIDS],
                                 "private_threads": False}}  # 공개 카드 방식 시험 (스레드 방식은 PartyThreadTest)
        self.t0 = ms(2026, 12, 8, 21, 30)

    def tearDown(self):
        if os.path.exists(self.state):
            os.remove(self.state)

    def posts(self):
        return [b for m, p, b in self.calls if m == "POST" and p.endswith("/messages")]

    def parties(self):
        return bot.load_state()["raid"]["parties"]

    def test_card_no_ping_and_optin_alert_only(self):
        ok, note = cool.record(self.cfg, "toad", "5", ["6", "7", "5"], "CH", now=self.t0)
        self.assertTrue(ok)
        card = self.posts()[0]
        self.assertEqual(card["allowed_mentions"], {"parse": []})
        self.assertIn("12/15(화) 21:30부터", card["content"])
        self.assertEqual(self.parties()["p1"]["members"], ["5", "6", "7"])
        # 아무도 🔔 안 누르면 알림 메시지 없음
        self.calls.clear()
        self.assertEqual(cool.due(self.cfg, self.t0 + 168 * H + 1), 0)
        self.assertEqual(self.posts(), [])

    def test_alert_mentions_subscribers_once(self):
        cool.record(self.cfg, "toad", "5", ["6", "7"], "CH", now=self.t0)
        self.assertIn("파티원만", cool.subscribe(self.cfg, "p1", "99"))
        cool.subscribe(self.cfg, "p1", "6")
        self.calls.clear()
        self.assertEqual(cool.due(self.cfg, self.t0 + 168 * H - 60000), 0)
        self.assertEqual(cool.due(self.cfg, self.t0 + 168 * H + 1), 1)
        (msg,) = self.posts()
        self.assertEqual(msg["allowed_mentions"], {"users": ["6"]})
        self.assertIn("<@6>", msg["content"])
        self.assertNotIn("<@7>", msg["content"].split("\n")[1])
        self.assertEqual(msg["message_reference"]["message_id"], "m1")
        self.assertEqual(cool.due(self.cfg, self.t0 + 170 * H), 0)  # 한 번만

    def test_zakum_daily_different_parties(self):
        cool.record(self.cfg, "zakum", "5", ["6"], "CH", now=self.t0)
        cool.record(self.cfg, "zakum", "7", ["5"], "CH", now=self.t0 + 26 * H)
        ps = self.parties()
        self.assertEqual(cool.next_at(self.cfg, ps["p1"]), self.t0 + 24 * H)
        self.assertEqual(cool.next_at(self.cfg, ps["p2"]), self.t0 + 50 * H)
        # 5번은 두 파티 다 있지만 /쿨타임은 최근 입장 기준
        self.assertIn("12/10(목) 23:30부터", cool.listing(self.cfg, "5", self.t0 + 27 * H))

    def test_horntail_guild_wide(self):
        cool.record(self.cfg, "horntail", "5", ["6"], "CH", now=self.t0)
        p = self.parties()["p1"]
        self.assertEqual(p["members"], "all")
        self.assertIn("길드 전체", self.posts()[0]["content"])
        self.assertIn("🔔", cool.subscribe(self.cfg, "p1", "anyone"))  # 누구나 구독 가능
        self.assertIn("혼테일", cool.listing(self.cfg, "anyone", self.t0))

    def test_again_keeps_members_and_subs(self):
        cool.record(self.cfg, "cwk", "5", ["6", "7"], "CH", now=self.t0)
        cool.subscribe(self.cfg, "p1", "6")
        ok, _ = cool.again(self.cfg, "p1", "7", "CH", now=self.t0 + 169 * H)
        p2 = self.parties()["p2"]
        self.assertEqual(sorted(p2["members"]), ["5", "6", "7"])
        self.assertEqual(p2["subs"], ["6"])

    def test_edit_permissions_and_time(self):
        cool.record(self.cfg, "toad", "5", ["6"], "CH", now=self.t0)
        self.assertIn("만 고칠 수", cool.set_time(self.cfg, "p1", "99", [], "21:00"))
        self.assertIn("고쳤어요", cool.set_time(self.cfg, "p1", "99", ["staff"], "어제 21:00",
                                            now=self.t0))
        self.assertEqual(self.parties()["p1"]["at"], ms(2026, 12, 7, 21, 0))
        self.assertIn("기록에 없어요", cool.delete(self.cfg, "p1", "99", []))
        self.assertIn("내 기록만", cool.delete(self.cfg, "p1", "6", []))
        self.assertEqual(self.parties()["p1"]["members"], ["5"])
        self.assertIn("카드도 지웠어요", cool.delete(self.cfg, "p1", "5", []))
        self.assertEqual(self.parties(), {})

    def test_delete_only_my_record(self):
        # 토벤(5)이 토이(6)를 태그해 기록 → 토이가 빼도 토벤 쿨타임은 남음
        cool.record(self.cfg, "toad", "5", ["6"], "CH", now=self.t0)
        cool.subscribe(self.cfg, "p1", "6")
        cool.subscribe(self.cfg, "p1", "5")
        self.calls.clear()
        self.assertIn("내 기록만", cool.delete(self.cfg, "p1", "6", ["staff"]))
        p = self.parties()["p1"]
        self.assertEqual(p["members"], ["5"])
        self.assertEqual(p["subs"], ["5"])
        self.assertFalse([1 for m, path, b in self.calls if m == "DELETE"])  # 카드는 남고 고쳐짐
        edit = [b for m, path, b in self.calls if m == "PATCH" and path.endswith("/m1")]
        self.assertIn("파티: <@5> (빠짐: <@6>)", edit[-1]["content"])
        self.assertIn("두꺼비", cool.listing(self.cfg, "5", self.t0))
        self.assertIn("기록된 입장이 없어요", cool.listing(self.cfg, "6", self.t0))
        self.assertIn("파티원만", cool.subscribe(self.cfg, "p1", "6"))
        # 파티원이 아닌 운영진은 잘못된 기록을 통째로 지울 수 있음
        self.assertIn("파티 전체", cool.delete(self.cfg, "p1", "99", ["staff"]))
        self.assertEqual(self.parties(), {})

    def test_no_duplicate_record(self):
        self.cfg["guild_id"] = "G"
        cool.record(self.cfg, "toad", "5", ["6"], "CH", now=self.t0)
        # 같은 파티원이 또 누름 → 막고 기존 카드 안내
        ok, note = cool.record(self.cfg, "toad", "6", ["5"], "CH", now=self.t0 + H)
        self.assertFalse(ok)
        self.assertIn("이미 기록돼 있어요", note)
        self.assertIn("discord.com/channels/G/CH/m1", note)
        # 겹치는 사람 하나라도 있으면 막음, 다른 레이드나 다른 사람은 됨
        self.assertFalse(cool.record(self.cfg, "toad", "7", ["6"], "CH", now=self.t0 + H)[0])
        self.assertTrue(cool.record(self.cfg, "toad", "7", ["8"], "CH", now=self.t0 + H)[0])
        self.assertTrue(cool.record(self.cfg, "cwk", "5", ["6"], "CH", now=self.t0 + H)[0])
        # 쿨타임이 지나면 다시 기록 가능, 과거 시각으로 겹치게 넣는 것도 막음
        self.assertTrue(cool.record(self.cfg, "toad", "5", ["6"], "CH", now=self.t0 + 168 * H)[0])
        self.assertFalse(cool.record(self.cfg, "toad", "5", [], "CH", at_text="어제 21:30",
                                     now=self.t0 + 168 * H + H)[0])
        self.assertEqual(len([p for p in self.parties().values() if p["raid"] == "toad"]), 3)

    def test_no_duplicate_horntail(self):
        cool.record(self.cfg, "horntail", "5", [], "CH", now=self.t0)
        self.assertFalse(cool.record(self.cfg, "horntail", "6", [], "CH", now=self.t0 + H)[0])

    def test_horntail_delete_only_me(self):
        cool.record(self.cfg, "horntail", "5", [], "CH", now=self.t0)
        self.assertIn("내 기록만", cool.delete(self.cfg, "p1", "6", []))
        p = self.parties()["p1"]
        self.assertEqual(p["out"], ["6"])
        self.assertIn("기록된 입장이 없어요", cool.listing(self.cfg, "6", self.t0))
        self.assertIn("혼테일", cool.listing(self.cfg, "5", self.t0))
        self.assertIn("빠짐: <@6>", cool.card(self.cfg, "p1", p)["content"])
        self.assertIn("기록에 없어요", cool.delete(self.cfg, "p1", "6", []))

    def test_weekly_board_auto_updates(self):
        bot.save_state({"raid": {"seq": 0, "parties": {}, "board": {"ch": "B", "msg": "BM", "day": None}}})
        cool.record(self.cfg, "zakum", "5", ["6"], "CH", now=self.t0)
        cool.record(self.cfg, "toad", "7", [], "CH", now=self.t0)
        edits = [b for m, p, b in self.calls if m == "PATCH" and p == "/channels/B/messages/BM"]
        self.assertTrue(edits)
        # 채널 일정표엔 남의 일정이 없음 (안내+버튼만)
        self.assertNotIn("<@", edits[-1]["content"])
        self.assertEqual([b["custom_id"] for b in edits[-1]["components"][0]["components"]], ["raid:week:", "raid:cal:"])
        text = cool.my_week(self.cfg, "6", self.t0)
        self.assertIn("**수 12/9**", text)
        self.assertIn("🔥 자쿰 21:30~ · <@5> 외 1명", text)
        self.assertNotIn("두꺼비", text)  # 7일 뒤(12/15)는 이번 주 표 밖
        # 파티에 없는 사람은 그 파티 일정이 안 보임
        self.assertIn("내 파티가 없어요", cool.my_week(self.cfg, "99", self.t0))

    def test_board_gets_button_once_after_upgrade(self):
        # 예전 버전(버튼 없음)으로 그려 둔 일정표 → 켜질 때 1번 수정해서 버튼을 붙이고, 그 뒤엔 같은 내용이면 생략
        old = "2" + cool.weekly(self.cfg, {}, self.t0)["content"].rsplit("\n", 1)[0]
        bot.save_state({"raid": {"seq": 0, "parties": {}, "board": {"ch": "B", "msg": "BM", "day": None, "last": old}}})
        cool.refresh_board(self.cfg, now=self.t0)
        cool.refresh_board(self.cfg, now=self.t0 + 60000)
        edits = [b for m, p, b in self.calls if m == "PATCH" and p == "/channels/B/messages/BM"]
        self.assertEqual(len(edits), 1)
        self.assertIn("components", edits[0])

    def test_cleanup_and_month_events(self):
        cool.record(self.cfg, "toad", "5", [], "CH", now=self.t0)
        cool.record(self.cfg, "zakum", "5", [], "CH", now=self.t0)
        ev = cool.month_events(self.cfg, self.parties(), 2026, 12)
        toad = [e for e in ev if e[2] == "toad"]
        self.assertEqual([e[0] for e in toad], [15, 22, 29])
        self.assertEqual([e[3] for e in toad], [False, True, True])
        self.assertEqual([e[0] for e in ev if e[2] == "zakum"], [9])  # 매일 레이드는 예상 안 함
        self.assertEqual(cool.month_events(self.cfg, self.parties(), 2026, 12, "99"), [])  # 남의 파티는 달력에 없음
        self.assertEqual(len(cool.month_events(self.cfg, self.parties(), 2026, 12, "5")), len(ev))
        cool.due(self.cfg, self.t0 + 168 * H + 3 * 24 * H)
        self.assertEqual(self.parties(), {})

    def test_month_image_renders(self):
        font = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
        if not os.path.exists(font):
            self.skipTest("글꼴 없음")
        cool.record(self.cfg, "toad", "5", [], "CH", now=self.t0)
        png = cool.month_image(self.cfg, now=self.t0, font_path=font)
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_stats_counts_without_ids(self):
        cool.record(self.cfg, "zakum", "5", ["6", "7"], "CH", now=self.t0)
        cool.record(self.cfg, "horntail", "8", [], "CH", now=self.t0)
        with mock.patch.object(cool, "now_ms", return_value=self.t0):  # subscribe·listing은 실제 현재 시각으로 집계하므로 t0 주로 고정
            cool.subscribe(self.cfg, "p1", "6")
            cool.listing(self.cfg, "9", self.t0)
        cool.due(self.cfg, self.t0 + 24 * H + 1)
        raw = bot.load_state()["raid"]["stats"]
        self.assertNotIn('"5"', str(raw))
        wk = raw[cool.week_key(self.t0)]
        self.assertEqual(wk["records"], {"zakum": 1, "horntail": 1})
        self.assertEqual((wk["subs"], wk["alerts"], wk["views"], len(wk["users"])), (1, 1, 1, 5))
        text = cool.stats_text(self.cfg, self.t0 + 24 * H + 2)
        self.assertIn("입장 기록 2건", text)
        self.assertIn("참여 인원 5명", text)

    def test_usage_log_shows_who(self):
        cool.record(self.cfg, "zakum", "5", ["6", "7"], "CH", now=self.t0)
        cool.subscribe(self.cfg, "p1", "6")
        cool.view("9")
        text = cool.usage_text(self.cfg, cool.now_ms())
        for u in ("<@5>", "<@6>", "<@9>"):
            self.assertIn(u, text)
        self.assertNotIn("<@7>", text.split("도입 전")[0])


class DrawBigPoolTest(unittest.TestCase):
    def test_big_pool_text_not_cut(self):
        pool = [str(10**17 + i) for i in range(59)]
        txt = cool.draw_text("투구", pool, pool[:1], "9", 0)
        self.assertIn("대상 59명", txt)
        self.assertIn("뽑은 사람", txt)


class DrawMatchNamesTest(unittest.TestCase):
    MS = [{"id": "1", "bot": False, "nick": "표웅식/나로/18N", "username": "a"},
          {"id": "2", "bot": False, "nick": "또추링 / 히어로/ 18N", "username": "b"},
          {"id": "3", "bot": False, "nick": "토벤이국룰 / 보마 / 180", "username": "c"},
          {"id": "4", "bot": False, "nick": "표창왕/나로/170", "username": "d"},
          {"id": "9", "bot": True, "nick": "에필로그 봇", "username": "bot"}]

    def test_prefix_and_full(self):
        self.assertEqual(cool.match_names(self.MS, "표웅, 또추, 토벤이국룰"), (["1", "2", "3"], []))

    def test_middle_part_and_spaces(self):
        self.assertEqual(cool.match_names(self.MS, "웅식 추링  토벤,보마"), (["1", "2", "3"], []))

    def test_exact_nick_wins_over_partial(self):
        ms = self.MS + [{"id": "5", "bot": False, "nick": "표웅식이/비숍/150", "username": "e"}]
        self.assertEqual(cool.match_names(ms, "표웅식")[0], ["1"])

    def test_ambiguous_missing_and_bot(self):
        ids, pr = cool.match_names(self.MS, "표, 없는사람, 에필로그")
        self.assertEqual(ids, [])
        self.assertEqual(len(pr), 3)
        self.assertIn("2명이 해당", pr[0])


if __name__ == "__main__":
    unittest.main()


class CalcTest(unittest.TestCase):
    def test_money(self):
        self.assertEqual(cool.money("1200만"), 12_000_000)
        self.assertEqual(cool.money("1억2000만"), 120_000_000)
        self.assertEqual(cool.money("1억 2000만"), 120_000_000)
        self.assertEqual(cool.money("12.5만"), 125_000)
        self.assertEqual(cool.money("1,200,000"), 1_200_000)
        self.assertEqual(cool.money("1200"), 12_000_000)  # 단위 없는 작은 숫자 = 만
        self.assertIsNone(cool.money("투구"))
        self.assertEqual(cool.meso(2_280_000), "228만")
        self.assertEqual(cool.meso(1_234_567), "123만 4,567")
        self.assertEqual(cool.meso(120_000_000), "1억 2000만")

    def test_calc_fee_shop_custom(self):
        lines, total, each = cool.calc("자쿰투구 1200만\n- 혼목 300만 상점\n장공 10 5000만 3%\n뭔가 템", 4)
        self.assertEqual(lines[0], "· 자쿰투구 1200만 (수수료 5%) → 1140만")
        self.assertEqual(lines[1], "· 혼목 300만 (상점) → 300만")
        self.assertEqual(lines[2], "· 장공 10 5000만 (수수료 3%) → 4850만")
        self.assertEqual(lines[3], "· 뭔가 템 (금액 미정)")
        self.assertEqual(total, 11_400_000 + 3_000_000 + 48_500_000)
        self.assertEqual(each, total // 4)
        self.assertEqual(cool.calc("", 4), ([], 0, 0))


class HiddenRaidTest(unittest.TestCase):
    setUp, tearDown, parties, posts = RaidTest.setUp, RaidTest.tearDown, RaidTest.parties, RaidTest.posts
    def test_horntail_hidden_but_old_records_safe(self):
        cfg = {"guild_id": "1", "staff_role_ids": ["staff"]}  # 기본값: 혼테일 숨김
        self.assertNotIn("raid:pick:horntail", str(cool.panel(cfg)))
        self.assertNotIn("혼테일", cool.panel(cfg)["content"])
        self.assertFalse(cool.record(cfg, "horntail", "5", [], "CH", now=self.t0)[0])
        # 숨기기 전에 남은 혼테일 기록: 일정표·달력·/쿨타임엔 안 나오고, 카드 처리는 그대로
        ok, _ = cool.record(self.cfg, "horntail", "5", [], "CH", now=self.t0)
        self.assertTrue(ok)
        parties = self.parties()
        self.assertNotIn("혼테일", cool.weekly(cfg, parties, self.t0 + 24 * H)["content"])
        self.assertEqual(cool.month_events(cfg, parties, 2026, 12), [])
        self.assertIn("기록된 입장이 없어요", cool.listing(cfg, "5", self.t0))
        self.assertIn("혼테일", cool.card(cfg, "p1", parties["p1"])["content"])
        self.assertIn("내 기록만", cool.delete(cfg, "p1", "6", []))

    def test_neotokyo_button_7days(self):
        import json as _j
        cfg = _j.load(open(os.path.join(os.path.dirname(__file__), "..", "epilogue_config.json"), encoding="utf-8"))
        panel = cool.panel(cfg)
        self.assertIn("raid:pick:neotokyo", str(panel))
        self.assertIn("🗼 네오도쿄 7일", panel["content"])
        self.assertNotIn("혼테일", panel["content"])
        self.assertEqual(len(panel["components"]), 1)  # 버튼 5개 = 한 줄
        ok, _ = cool.record(cfg, "neotokyo", "5", ["6"], "CH", now=self.t0)
        self.assertTrue(ok)
        self.assertIn("12/15(화) 21:30부터", self.posts()[0]["content"])


class PartyThreadTest(unittest.TestCase):
    """기본값: 입장 카드는 파티원만 보이는 비공개 스레드에."""
    setUp, tearDown, parties, posts = RaidTest.setUp, RaidTest.tearDown, RaidTest.parties, RaidTest.posts

    def test_card_in_private_thread_with_members(self):
        cfg = {"guild_id": "G", "staff_role_ids": ["staff"]}
        ok, note = cool.record(cfg, "zakum", "5", ["6", "7"], "CH", now=self.t0)
        self.assertTrue(ok)
        m, path, body = self.calls[0]
        self.assertEqual((m, path), ("POST", "/channels/CH/threads"))
        self.assertEqual(body["type"], 12)  # 비공개 스레드
        self.assertFalse(body["invitable"])
        self.assertNotIn("<@", body["name"])  # 스레드 이름에 이름 없음
        # 사람은 카드를 올린 뒤 '메시지 수정 멘션'으로 조용히 넣음 (사람마다 시스템 메시지·알림이 안 생김)
        seq = [(m, pa) for m, pa, b in self.calls]
        card_at = seq.index(("POST", "/channels/m1/messages"))
        edits = [(i, b) for i, (m, pa, b) in enumerate(self.calls) if m == "PATCH" and "/messages/" in pa]
        self.assertTrue(edits and edits[0][0] > card_at)
        self.assertEqual(edits[0][1]["content"], "<@5> <@6> <@7>")
        holder = [b for m, pa, b in self.calls[card_at + 1:] if m == "POST" and pa == "/channels/m1/messages"][0]
        self.assertEqual(holder["flags"], cool.SILENT)
        self.assertFalse([pa for m, pa, b in self.calls if "/thread-members/" in pa and m == "PUT"])
        p = self.parties()["p1"]
        self.assertEqual((p["ch"], p["parent"]), ("m1", "CH"))
        self.assertIn(("POST", "/channels/m1/messages"), [(m, pa) for m, pa, b in self.calls])
        self.assertIn("<#m1>", note)
        self.assertIn(("PUT", "/channels/m1/pins/m2"), [(m, pa) for m, pa, b in self.calls])  # 카드는 고정
        # 🔔 알림은 스레드 안에 카드 답글로
        cool.subscribe(cfg, "p1", "6")
        self.calls.clear()
        cool.due(cfg, self.t0 + 24 * H + 1)
        alert = [(pa, b) for m, pa, b in self.calls if m == "POST"]
        self.assertEqual(alert[0][0], "/channels/m1/messages")
        self.assertEqual(alert[0][1]["allowed_mentions"], {"users": ["6"]})
        # 알림의 '같은 파티로 입장 기록'(스레드 안)은 새 스레드·새 글 없이 그 기록의 시각만 갱신 (토이 12/27)
        self.calls.clear()
        ok, _ = cool.again(cfg, "p1", "5", "m1", now=self.t0 + 24 * H + 60000)
        self.assertTrue(ok)
        self.assertFalse([c for c in self.calls if c[1].endswith("/threads") or c[0] == "POST"])
        self.assertEqual(self.parties()["p1"]["at"], self.t0 + 24 * H + 60000)
        # 파티원을 바꿔 기록(새 기록)도 같은 스레드를 이어 쓰고 예전 카드는 지움
        self.calls.clear()
        ok, _ = cool.record(cfg, "zakum", "5", ["6", "8"], "m1", now=self.t0 + 24 * H + 60000 + 10 * 24 * H)
        self.assertTrue(ok)
        self.assertFalse([c for c in self.calls if c[1].endswith("/threads")])
        self.assertTrue([c for c in self.calls if c[0] == "DELETE" and "/messages/" in c[1]])

    def test_falls_back_to_public_card(self):
        cfg = {"guild_id": "G", "staff_role_ids": ["staff"]}
        real = bot.api

        def no_threads(method, path, body=None, reason=None):
            if path.endswith("/threads"):
                raise RuntimeError("POST -> 403 Missing Permissions")
            return real(method, path, body, reason)
        with mock.patch.object(bot, "api", no_threads):
            ok, _ = cool.record(cfg, "toad", "5", ["6"], "CH", now=self.t0)
        self.assertTrue(ok)
        p = self.parties()["p1"]
        self.assertEqual(p["ch"], "CH")
        self.assertNotIn("parent", p)

    def test_delete_removes_thread(self):
        cfg = {"guild_id": "G", "staff_role_ids": ["staff"]}
        cool.record(cfg, "toad", "5", ["6"], "CH", now=self.t0)
        self.calls.clear()
        cool.delete(cfg, "p1", "99", ["staff"])  # 운영진이 파티 전체 삭제 → 스레드째 삭제
        self.assertEqual(self.calls[0], ("DELETE", "/channels/m1", None))
        self.assertNotIn("p1", self.parties())
        # 파티원이 한 명씩 다 빠져도 마지막에 스레드 삭제
        cool.record(cfg, "toad", "5", ["6"], "CH", now=self.t0)
        th = self.parties()["p2"]["ch"]
        cool.delete(cfg, "p2", "5", [])
        self.assertNotIn(("DELETE", f"/channels/{th}", None), self.calls)  # 한 명 빠질 땐 그대로
        self.calls.clear()
        cool.delete(cfg, "p2", "6", [])
        self.assertIn(("DELETE", f"/channels/{th}", None), self.calls)

    def test_thread_deleted_by_hand_removes_record(self):
        cfg = {"guild_id": "G", "staff_role_ids": ["staff"]}
        cool.record(cfg, "toad", "5", ["6"], "CH", now=self.t0)
        cool.record(cfg, "zakum", "5", ["6"], "CH", now=self.t0)
        th = self.parties()["p1"]["ch"]
        self.assertEqual(cool.thread_gone(cfg, th), 1)
        self.assertEqual(list(self.parties()), ["p2"])
        ok, _ = cool.record(cfg, "toad", "5", ["6"], "CH", now=self.t0 + 60000)  # 다시 기록 가능
        self.assertTrue(ok)
        # 봇이 꺼져 있을 때 지워진 스레드는 반영 때 정리 (GET 404 → None)
        gone = self.parties()["p2"]["ch"]
        real = bot.api
        with mock.patch.object(bot, "api", lambda m, p, b=None, reason=None: None if p == f"/channels/{gone}" else real(m, p, b, reason)):
            self.assertEqual(cool.prune_gone(cfg), 1)
        self.assertNotIn("p2", self.parties())

    def test_delete_thread_fallback_archives(self):
        cfg = {"guild_id": "G", "staff_role_ids": ["staff"]}
        cool.record(cfg, "toad", "5", ["6"], "CH", now=self.t0)
        real = bot.api

        def no_delete(method, path, body=None, reason=None):
            if method == "DELETE" and path == "/channels/m1":
                raise RuntimeError("DELETE -> 403 Missing Permissions")
            return real(method, path, body, reason)
        self.calls.clear()
        with mock.patch.object(bot, "api", no_delete):
            cool.delete(cfg, "p1", "99", ["staff"])
        self.assertIn(("PATCH", "/channels/m1", {"archived": True}), self.calls)
        self.assertNotIn("p1", self.parties())

    def test_migrate_public_cards(self):
        cfg = {"guild_id": "G", "staff_role_ids": ["staff"], "cooldown": {"private_threads": False}}
        cool.record(cfg, "zakum", "5", ["6"], "CH", now=self.t0)
        cool.subscribe(cfg, "p1", "6")
        self.calls.clear()
        cfg["cooldown"]["private_threads"] = True
        self.assertEqual(cool.migrate_private(cfg), 1)
        p = self.parties()["p1"]
        self.assertEqual(p["parent"], "CH")
        self.assertEqual(p["subs"], ["6"])
        self.assertIn(("DELETE", "/channels/CH/messages/m1", None), self.calls)
        self.assertEqual(cool.migrate_private(cfg), 0)  # 두 번째는 할 일 없음


class DrawTest(unittest.TestCase):
    """아이템 추첨: 대상은 지금 파티원, 결과는 모두 보이게(멘션 알림 없음), 기록은 파티에 남김."""
    setUp, tearDown, posts, parties = RaidTest.setUp, RaidTest.tearDown, RaidTest.posts, RaidTest.parties

    def test_draw_from_party(self):
        import random
        cool.record(self.cfg, "toad", "5", ["6", "7"], "CH", now=self.t0)
        self.calls.clear()
        note = cool.draw(self.cfg, "p1", "6", [], "자쿰투구", "", now=self.t0, rng=random.Random(1))
        self.assertIn("추첨했어요", note)
        msg = self.posts()[0]
        self.assertEqual(msg["allowed_mentions"], {"parse": []})
        self.assertIn("🎲 **자쿰투구** 추첨 결과", msg["content"])
        d = self.parties()["p1"]["draws"][0]
        self.assertEqual(d["pool"], ["5", "6", "7"])
        self.assertEqual(len(d["win"]), 1)
        self.assertIn(d["win"][0], d["pool"])
        self.assertIn(f"당첨: <@{d['win'][0]}>", msg["content"])

    def test_left_member_not_in_pool(self):
        import random
        cool.record(self.cfg, "toad", "5", ["6", "7"], "CH", now=self.t0)
        cool.delete(self.cfg, "p1", "7", [])
        cool.draw(self.cfg, "p1", "5", [], "혼목", "", now=self.t0, rng=random.Random(1))
        self.assertEqual(self.parties()["p1"]["draws"][0]["pool"], ["5", "6"])

    def test_who_can_draw(self):
        cool.record(self.cfg, "toad", "5", ["6"], "CH", now=self.t0)
        self.assertIn("파티원이나 운영진만", cool.draw(self.cfg, "p1", "9", [], "투구", ""))
        self.assertIn("추첨했어요", cool.draw(self.cfg, "p1", "9", ["staff"], "투구", ""))

    def test_input_checks(self):
        cool.record(self.cfg, "toad", "5", ["6", "7"], "CH", now=self.t0)
        self.calls.clear()
        self.assertIn("아이템 이름", cool.draw(self.cfg, "p1", "5", [], "  ", ""))
        self.assertIn("1 이상의 숫자", cool.draw(self.cfg, "p1", "5", [], "투구", "0"))
        self.assertIn("2명까지", cool.draw(self.cfg, "p1", "5", [], "투구", "3"))
        self.assertEqual(self.posts(), [])
        self.assertNotIn("draws", self.parties()["p1"])
        cool.record(self.cfg, "malay", "8", [], "CH", now=self.t0)  # 혼자 기록
        self.assertIn("2명 이상", cool.draw(self.cfg, "p2", "8", [], "투구", ""))

    def test_many_winners_distinct(self):
        import random
        cool.record(self.cfg, "toad", "1", ["2", "3", "4", "5"], "CH", now=self.t0)
        cool.draw(self.cfg, "p1", "1", [], "주문서", "3명", now=self.t0, rng=random.Random(7))
        win = self.parties()["p1"]["draws"][0]["win"]
        self.assertEqual(len(set(win)), 3)

    def test_card_has_no_draw_button(self):  # 아이템 추첨은 별도 채널에서 해서 카드에서 뺌 (토이 12/20), /추첨 명령은 그대로
        cool.record(self.cfg, "toad", "5", ["6"], "CH", now=self.t0)
        ids = [b["custom_id"] for row in self.posts()[0]["components"] for b in row["components"]]
        self.assertNotIn("raid:draw:p1", ids)
        self.calls.clear()
        cool.record(self.cfg, "horntail", "5", [], "CH", now=self.t0)
        ids = [b["custom_id"] for row in self.posts()[0]["components"] for b in row["components"]]
        self.assertNotIn("raid:draw:p2", ids)
        self.assertIn("/추첨", cool.draw(self.cfg, "p2", "5", [], "투구", ""))

    def test_add_members(self):
        cool.record(self.cfg, "toad", "1", ["2"], "CH", now=self.t0)
        cool.record(self.cfg, "toad", "8", [], "CH", now=self.t0 + 24 * H * 30)  # 다른 날 별개 파티
        self.calls.clear()
        note = cool.add_members(self.cfg, "p1", "1", [], ["3", "2", "4"])
        self.assertEqual(self.parties()["p1"]["members"], ["1", "2", "3", "4"])
        self.assertIn("추가했어요", note)
        self.assertTrue(any(m == "PATCH" for m, _, _ in self.calls))  # 카드 갱신
        self.assertTrue(cool.in_party(self.parties()["p1"], "3"))
        self.assertIn("운영진만", cool.add_members(self.cfg, "p1", "9", [], ["5"]))
        self.assertIn("새 사람이 없어요", cool.add_members(self.cfg, "p1", "1", [], ["2"]))

    def test_add_member_clash_skipped(self):
        cool.record(self.cfg, "toad", "1", ["2"], "CH", now=self.t0)
        cool.record(self.cfg, "toad", "7", [], "CH", now=self.t0)
        note = cool.add_members(self.cfg, "p1", "1", [], ["7"])
        self.assertIn("못 넣었어요", note)
        self.assertNotIn("7", self.parties()["p1"]["members"])

    def test_add_member_back_from_out(self):
        cool.record(self.cfg, "toad", "1", ["2"], "CH", now=self.t0)
        cool.delete(self.cfg, "p1", "2", [])
        cool.add_members(self.cfg, "p1", "1", [], ["2"])
        p = self.parties()["p1"]
        self.assertIn("2", p["members"])
        self.assertNotIn("2", p.get("out", []))

    def test_free_draw(self):
        import random
        note = cool.draw_free(self.cfg, "CH2", "5", ["6", "7", "6"], "혼테일 목걸이", "", now=self.t0,
                              rng=random.Random(3))
        self.assertIn("이 채널에", note)
        msg = self.posts()[0]
        self.assertIn("대상 2명", msg["content"])
        self.assertEqual(msg["allowed_mentions"], {"parse": []})
        self.assertIn("2명 이상", cool.draw_free(self.cfg, "CH2", "5", ["6"], "투구", ""))

    def test_draw_button_follows_last_result(self):  # 추첨 채널: [🎲 아이템 추첨하기]는 마지막 결과 글에만 (토이 12/20)
        import random
        cool.draw_free(self.cfg, "CH2", "5", ["6", "7"], "투구", "", now=self.t0, rng=random.Random(1))
        first = self.posts()[0]
        self.assertEqual(first["components"][0]["components"][0]["custom_id"], "dr:next")
        first_id = bot.load_state()["group"]["draw_last"]["CH2"]
        self.assertIsInstance(first_id, str)
        self.calls.clear()
        cool.draw_free(self.cfg, "CH2", "5", ["6", "7"], "목걸이", "", now=self.t0, rng=random.Random(2))
        patches = [(p, b) for m, p, b in self.calls if m == "PATCH"]
        self.assertEqual(patches, [(f"/channels/CH2/messages/{first_id}", {"components": []})])  # 앞 글에서 뗌
        self.assertNotEqual(bot.load_state()["group"]["draw_last"]["CH2"], first_id)
        self.calls.clear()
        cool.draw_free(self.cfg, "CH9", "5", ["6", "7"], "투구", "", now=self.t0, rng=random.Random(1))  # 다른 채널은 따로
        self.assertEqual([c for c in self.calls if c[0] == "PATCH"], [])



    def test_draw_button_failed_removal_retried_next_time(self):
        import random
        cool.draw_free(self.cfg, "CH3", "5", ["6", "7"], "A", "", now=self.t0, rng=random.Random(1))
        a_id = bot.load_state()["group"]["draw_last"]["CH3"]
        real = bot.api

        def flaky(method, path, body=None, reason=None):
            if method == "PATCH" and a_id in path:
                raise RuntimeError("PATCH -> 500")
            return real(method, path, body, reason)
        with mock.patch.object(bot, "api", flaky):
            cool.draw_free(self.cfg, "CH3", "5", ["6", "7"], "B", "", now=self.t0, rng=random.Random(2))
        keep = bot.load_state()["group"]["draw_last"]["CH3"]
        self.assertIsInstance(keep, list)
        self.assertIn(a_id, keep)  # 못 뗀 글을 기억
        self.calls.clear()
        cool.draw_free(self.cfg, "CH3", "5", ["6", "7"], "C", "", now=self.t0, rng=random.Random(3))
        self.assertTrue(any(m == "PATCH" and a_id in p for m, p, b in self.calls))  # 다음엔 뗌
        self.assertIsInstance(bot.load_state()["group"]["draw_last"]["CH3"], str)
