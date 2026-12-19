"""분배 체크리스트(distribute) 시뮬레이션 테스트: 가짜 디스코드 API로 실제 흐름을 돌려 봄.
실행: python -m unittest discover -s tests
"""
import json
import os
import re
import sys
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402

G, FORUM, OTHER_FORUM = "1", "100", "999"
BOT, AUTHOR, STAFF, RANDO = "9", "10", "11", "12"
TAG_UNPAID, TAG_PART, TAG_DONE, TAG_ZAK = "t1", "t2", "t3", "t4"


_n = [0]


def snow(ms_ago=0):
    _n[0] += 1  # 같은 밀리초에 만든 글도 ID가 겹치지 않게
    ms = int(time.time() * 1000) - ms_ago
    return str(((ms - 1420070400000) << 22) + _n[0])


def user(uid, bot_=False):
    return {"id": uid, "username": f"u{uid}", "bot": bot_}


class FakeDiscord:
    def __init__(self):
        self.threads = {}   # tid -> {parent_id, applied_tags, archived}
        self.msgs = {}      # (ch, mid) -> message
        self.reacts = {}    # (ch, mid) -> {emoji: [uid]}
        self.members = {AUTHOR: [], STAFF: ["staff"], RANDO: [], "20": [], "21": []}
        self.seq = int(snow())
        self.calls = []
        self.forum = {"id": FORUM, "name": "카쿰-분배금", "available_tags": [
            {"id": TAG_UNPAID, "name": "🔴 미지급"}, {"id": TAG_PART, "name": "🟡 일부지급"},
            {"id": TAG_DONE, "name": "🟢 지급완료"}, {"id": TAG_ZAK, "name": "🔥 자쿰"}]}

    def new_id(self):
        self.seq += 1 << 22
        return str(self.seq)

    def post(self, mentions, author=AUTHOR, parent=FORUM, ago=0, tags=(TAG_UNPAID,)):
        tid = snow(ago)
        self.threads[tid] = {"id": tid, "parent_id": parent, "applied_tags": list(tags), "archived": False}
        self.msgs[(tid, tid)] = {"id": tid, "author": user(author, author == BOT), "content": "",
                                 "mentions": mentions, "edited_timestamp": None}
        return tid

    def react(self, tid, mid, emoji, uid):
        self.reacts.setdefault((tid, mid), {}).setdefault(emoji, []).append(uid)

    def unreact(self, tid, mid, emoji, uid):
        self.reacts[(tid, mid)][emoji].remove(uid)

    def __call__(self, method, path, body=None, reason=None):
        self.calls.append((method, path))
        path, _, _ = path.partition("?")
        if path == "/users/@me":
            return user(BOT, True)
        m = re.fullmatch(r"/channels/(\d+)/messages", path)
        if m and method == "GET":
            return [dict(v) for (ch, _), v in self.msgs.items() if ch == m[1]][::-1]
        m = re.fullmatch(r"/channels/(\d+)/threads/archived/public", path)
        if m:
            return {"threads": [t for t in self.threads.values() if t["archived"] and t["parent_id"] == m[1]]}
        m = re.fullmatch(r"/guilds/1/threads/active", path)
        if m:
            return {"threads": [t for t in self.threads.values() if not t["archived"]]}
        m = re.fullmatch(r"/guilds/1/members/(\d+)", path)
        if m:
            r = self.members.get(m[1])
            return None if r is None else {"roles": r, "user": user(m[1]), "nick": f"닉{m[1]}/비숍/120"}
        m = re.fullmatch(r"/channels/(\d+)", path)
        if m:
            if m[1] == FORUM:
                return self.forum
            t = self.threads.get(m[1])
            if method == "PATCH":
                if "applied_tags" in body and t["archived"]:
                    raise RuntimeError("PATCH -> 400 b'{\"code\": 50083}'")
                t.update(body)
            return t
        m = re.fullmatch(r"/channels/(\d+)/threads", path)
        if m and method == "POST":  # 봇이 포럼에 글 올리기 (멘션 목록은 일부러 비움: 봇 글은 등록된 대상만 씀)
            assert m[1] == FORUM and body["message"]["allowed_mentions"] == {"parse": []}
            tid = self.new_id()
            self.threads[tid] = {"id": tid, "parent_id": FORUM, "applied_tags": body.get("applied_tags", []),
                                 "archived": False, "name": body["name"]}
            self.msgs[(tid, tid)] = {"id": tid, "author": user(BOT, True), "content": body["message"]["content"],
                                     "mentions": [], "edited_timestamp": None}
            return self.threads[tid]
        m = re.fullmatch(r"/channels/(\d+)/messages", path)
        if m and method == "POST":
            if self.threads[m[1]]["archived"]:
                raise RuntimeError("POST -> 400 b'{\"code\": 50083}'")
            mid = self.new_id()
            self.msgs[(m[1], mid)] = {"id": mid, "author": user(BOT, True), "content": body["content"],
                                      "components": body.get("components")}
            assert body["allowed_mentions"] == {"parse": []}
            return self.msgs[(m[1], mid)]
        m = re.fullmatch(r"/channels/(\d+)/messages/(\d+)", path)
        if m:
            msg = self.msgs.get((m[1], m[2]))
            if msg is None:
                return None
            if method == "PATCH":
                if self.threads[m[1]]["archived"]:
                    raise RuntimeError("PATCH -> 400 b'{\"code\": 50083}'")
                msg["content"] = body["content"]
                msg["components"] = body.get("components")
            out = dict(msg)
            out["reactions"] = [{"emoji": {"name": e}, "count": len(us), "me": BOT in us}
                                for e, us in self.reacts.get((m[1], m[2]), {}).items() if us]
            return out
        m = re.fullmatch(r"/channels/(\d+)/messages/(\d+)/reactions/([^/]+)(/@me)?", path)
        if m:
            emoji = urllib.parse.unquote(m[3])
            if method == "PUT":
                if self.threads[m[1]]["archived"]:
                    raise RuntimeError("PUT -> 400 b'{\"code\": 50083}'")
                self.react(m[1], m[2], emoji, BOT)
                return None
            if method == "DELETE":
                self.unreact(m[1], m[2], emoji, BOT)
                return None
            us = self.reacts.get((m[1], m[2]), {}).get(emoji, [])
            return [user(u, u == BOT) for u in us]
        raise AssertionError(f"unexpected {method} {path}")


class Base(unittest.TestCase):
    def setUp(self):
        self.d = FakeDiscord()
        self.notes = []
        fd, self.state = tempfile.mkstemp()
        os.close(fd)
        os.remove(self.state)
        for name, val in (("api", self.d), ("notify", lambda cfg, text: self.notes.append(text)),
                          ("STATE_PATH", self.state), ("DRY", False), ("DIST_SEEN", {})):
            p = mock.patch.object(bot, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("epilogue_bot.time.sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = {"guild_id": G, "staff_role_ids": ["staff"], "forum_channel_ids": [FORUM],
                    "unpaid_tag_keywords": ["미지급", "일부지급"]}
        bot.distribute(self.cfg)  # 첫 실행: 기준 시각 기록
        with open(self.state, encoding="utf-8") as f:
            self.assertIn("since", json.load(f)["dist"])  # 저장 안 되면 이후 새 글을 영영 못 잡음

    def tearDown(self):
        if os.path.exists(self.state):
            os.remove(self.state)

    def st(self):
        with open(self.state, encoding="utf-8") as f:
            return json.load(f)["dist"]["threads"]

    def checklist(self, tid, i=0):
        return self.st()[tid]["msgs"][i]

    def body(self, tid, i=0):
        return self.d.msgs[(tid, self.checklist(tid, i))]["content"]



class DistributeTest(Base):
    def test_old_posts_ignored(self):
        self.d.post([user("20")], ago=3600_000)
        bot.distribute(self.cfg)
        self.assertFalse(any(m == "POST" for m, _ in self.d.calls))

    def test_full_flow(self):
        tid = self.d.post([user("20"), user("21"), user("20"), user(BOT, True), user(AUTHOR)])
        bot.distribute(self.cfg)
        b = self.body(tid)
        self.assertIn("(0/2 완료)", b)  # 중복·봇·글쓴이 제외
        mid = self.checklist(tid)
        self.assertEqual(sorted(self.d.reacts[(tid, mid)]), ["🇦", "🇧"])

        # 다른 사람이 누르면 무시
        self.d.react(tid, mid, "🇦", RANDO)
        bot.distribute(self.cfg)
        self.assertIn("(0/2 완료)", self.body(tid))

        # 글쓴이가 누르면 체크
        self.d.react(tid, mid, "🇦", AUTHOR)
        bot.distribute(self.cfg)
        self.assertIn("(1/2 완료)", self.body(tid))
        self.assertRegex(self.body(tid), r"🇦 ✅ <@20> \(\d+/\d+ \d\d:\d\d\)")

        # 아무 변화 없으면 수정·반응 조회 안 함
        self.d.calls.clear()
        bot.distribute(self.cfg)
        self.assertFalse([c for c in self.d.calls if c[0] == "PATCH" or "/reactions/" in c[1]])

        # 운영진이 나머지 체크 → 완료 + 태그 변경
        self.d.react(tid, mid, "🇧", STAFF)
        bot.distribute(self.cfg)
        self.assertIn("✅ **분배 완료** (2/2)", self.body(tid))
        self.assertNotIn("-#", self.body(tid))
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_DONE])

        # 잘못 눌러서 빼면 되돌림 + 태그 복구
        self.d.unreact(tid, mid, "🇧", STAFF)
        bot.distribute(self.cfg)
        self.assertIn("(1/2 완료)", self.body(tid))
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_UNPAID])

    def test_no_mentions_then_edit(self):
        tid = self.d.post([])
        bot.distribute(self.cfg)
        self.assertTrue(self.st()[tid]["none"])
        self.assertFalse(any(m == "POST" for m, _ in self.d.calls))
        self.d.msgs[(tid, tid)].update(mentions=[user("20")], edited_timestamp="2026-12-07T00:00:00")
        bot.distribute(self.cfg)
        self.assertIn("(0/1 완료)", self.body(tid))

    def test_edit_add_remove(self):
        tid = self.d.post([user("20"), user("21")])
        bot.distribute(self.cfg)
        mid = self.checklist(tid)
        self.d.react(tid, mid, "🇦", AUTHOR)
        bot.distribute(self.cfg)
        self.d.msgs[(tid, tid)].update(mentions=[user("20"), user(RANDO)], edited_timestamp="e1")
        bot.distribute(self.cfg)
        b = self.body(tid)
        self.assertIn("(1/2 완료)", b)  # 20은 체크 유지, 21 빠짐, 12 추가
        self.assertNotIn("<@21>", b)
        self.assertIn("🇨 ⬜ <@12>", b)  # 빠진 자리(🇧)는 재사용 안 함
        self.assertEqual(self.d.reacts[(tid, mid)]["🇧"], [])  # 빠진 사람 자리의 봇 반응 제거
        self.assertIn("🇨", self.d.reacts[(tid, mid)])

    def test_since_saved_then_later_post_detected(self):
        with open(self.state, encoding="utf-8") as f:
            st = json.load(f)
        st["dist"]["since"] -= 120_000  # 2분 전에 켠 것처럼
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(st, f)
        tid = self.d.post([user("20")], ago=60_000)  # 켠 뒤 1분 뒤 올라온 글
        bot.distribute(self.cfg)
        self.assertIn("(0/1 완료)", self.body(tid))

    def test_reuses_checklist_when_state_lost(self):
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        first = self.checklist(tid)
        with open(self.state, encoding="utf-8") as f:
            st = json.load(f)
        st["dist"]["threads"].pop(tid)  # state 저장(push) 실패 상황
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(st, f)
        bot.distribute(self.cfg)
        self.assertEqual(self.checklist(tid), first)
        self.assertEqual(sum(1 for m, p in self.d.calls if m == "POST"), 1)

    def test_tag_retry_after_permission_fixed(self):
        tid = self.d.post([user("20")], tags=(TAG_PART, TAG_ZAK))
        bot.distribute(self.cfg)
        real = self.d.__call__
        def deny(method, path, body=None, reason=None):
            if method == "PATCH" and path == f"/channels/{tid}" and "applied_tags" in (body or {}):
                raise RuntimeError("PATCH -> 403 b'missing'")
            return real(method, path, body)
        bot.api = deny
        self.d.react(tid, self.checklist(tid), "🇦", AUTHOR)
        bot.distribute(self.cfg)
        bot.distribute(self.cfg)
        self.assertEqual(len([n for n in self.notes if "포스트 관리하기" in n]), 1)  # 경고는 1번만
        bot.api = self.d  # 권한 켬
        bot.distribute(self.cfg)
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_DONE, TAG_ZAK])
        self.d.unreact(tid, self.checklist(tid), "🇦", AUTHOR)
        bot.distribute(self.cfg)
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_PART, TAG_ZAK])  # 일부지급으로 복구

    def test_swap_reactor_same_count(self):
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        mid = self.checklist(tid)
        self.d.react(tid, mid, "🇦", RANDO)
        bot.distribute(self.cfg)
        self.d.unreact(tid, mid, "🇦", RANDO)
        self.d.react(tid, mid, "🇦", AUTHOR)  # 개수는 그대로 2
        bot.distribute(self.cfg)
        self.assertIn("✅ **분배 완료**", self.body(tid))

    def test_more_than_20(self):
        ids = [str(1000 + i) for i in range(23)]
        for u in ids:
            self.d.members[u] = []
        tid = self.d.post([user(u) for u in ids])
        bot.distribute(self.cfg)
        recs = self.st()[tid]
        self.assertEqual(len(recs["msgs"]), 2)
        self.assertIn("(0/23 완료) · 1/2", self.body(tid, 0))
        self.assertIn("· 2/2", self.body(tid, 1))
        self.assertEqual(len(self.d.reacts[(tid, recs["msgs"][0])]), 20)
        self.assertEqual(len(self.d.reacts[(tid, recs["msgs"][1])]), 3)

    def test_other_forum_and_bot_post_ignored(self):
        self.d.post([user("20")], parent=OTHER_FORUM)
        self.d.post([user("20")], author=BOT)
        bot.distribute(self.cfg)
        self.assertFalse(any(m == "POST" for m, _ in self.d.calls))

    def test_archived_thread_unarchived_for_update(self):
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        mid = self.checklist(tid)
        self.d.threads[tid]["archived"] = True
        self.d.react(tid, mid, "🇦", AUTHOR)
        bot.distribute(self.cfg)
        self.assertIn("✅ **분배 완료** (1/1)", self.body(tid))
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_DONE])

    def test_checklist_deleted_stops_tracking(self):
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        del self.d.msgs[(tid, self.checklist(tid))]
        bot.distribute(self.cfg)
        self.assertTrue(self.st()[tid]["off"])
        n = len(self.d.calls)
        bot.distribute(self.cfg)
        self.assertFalse(any(m == "POST" for m, _ in self.d.calls[n:]))


class AutoCloseTest(Base):
    DAY = 86400_000

    def posts_in(self, tid):
        return [v["content"] for (ch, mid), v in self.d.msgs.items() if ch == tid and mid != tid]

    def test_old_unpaid_closed_once(self):
        old = self.d.post([], ago=15 * self.DAY, tags=(TAG_PART, TAG_ZAK))
        old_arch = self.d.post([], ago=40 * self.DAY)
        self.d.threads[old_arch]["archived"] = True
        young = self.d.post([], ago=13 * self.DAY)
        paid = self.d.post([], ago=20 * self.DAY, tags=(TAG_DONE,))
        bot.autoclose(self.cfg)
        self.assertEqual(self.d.threads[old]["applied_tags"], [TAG_DONE, TAG_ZAK])
        self.assertEqual(self.d.threads[old_arch]["applied_tags"], [TAG_DONE])
        self.assertIn("자동으로 완료", self.posts_in(old)[0])
        self.assertEqual(self.posts_in(old_arch)[0].count("자동으로 완료"), 1)
        self.assertEqual(self.d.threads[young]["applied_tags"], [TAG_UNPAID])
        self.assertEqual(self.posts_in(young) + self.posts_in(paid), [])
        self.assertTrue(any("자동 완료" in n and "2건" in n for n in self.notes))

        # 6시간 안엔 다시 안 봄, 누가 다시 미지급으로 바꿔도 재처리 안 함
        self.d.threads[old]["applied_tags"] = [TAG_UNPAID]
        bot.autoclose(self.cfg)
        with open(self.state, encoding="utf-8") as f:
            st = json.load(f)
        st["dist"]["autoclose_at"] = 0
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(st, f)
        bot.autoclose(self.cfg)
        self.assertEqual(self.d.threads[old]["applied_tags"], [TAG_UNPAID])
        self.assertEqual(len(self.posts_in(old)), 1)

    def test_tracked_checklist_stops_when_auto_closed(self):
        with open(self.state, encoding="utf-8") as f:
            st = json.load(f)
        st["dist"]["since"] -= 20 * self.DAY
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(st, f)
        tid = self.d.post([user("20")], ago=15 * self.DAY)
        bot.distribute(self.cfg)
        bot.autoclose(self.cfg)
        self.assertTrue(self.st()[tid]["off"])
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_DONE])


class BackfillTest(Base):
    def test_backfill_only_young_unpaid(self):
        young = self.d.post([user("20")], ago=5 * 86400_000)
        arch = self.d.post([user("21")], ago=3 * 86400_000, tags=(TAG_PART,))
        self.d.threads[arch]["archived"] = True
        paid = self.d.post([user("20")], ago=5 * 86400_000, tags=(TAG_DONE,))
        old = self.d.post([user("20")], ago=20 * 86400_000)
        bot.backfill(self.cfg)
        self.assertIn("(0/1 완료)", self.body(young))
        self.assertIn("(0/1 완료)", self.body(arch))  # 보관된 글도 풀어서 게시
        for t in (paid, old):
            self.assertNotIn(t, self.st())
        bot.backfill(self.cfg)  # 두 번 돌려도 중복 게시 없음
        self.assertEqual(sum(1 for (ch, mid) in self.d.msgs if ch != mid), 2)


if __name__ == "__main__":
    unittest.main()


class ButtonTest(Base):
    def setUp(self):
        super().setUp()
        self.cfg["distribute"] = {"buttons": True}

    def labels(self, tid):
        comps = self.d.msgs[(tid, self.checklist(tid))]["components"]
        return [(b["label"], b["style"]) for row in comps for b in row["components"]]

    def test_button_flow(self):
        tid = self.d.post([user("20"), user("21")])
        bot.distribute(self.cfg)
        mid = self.checklist(tid)
        self.assertNotIn((tid, mid), self.d.reacts)  # 반응 안 닮
        self.assertEqual(self.labels(tid), [("닉20 보냄", 2), ("닉21 보냄", 2)])
        self.assertNotIn("🇦", self.body(tid))

        self.assertEqual(bot.dist_toggle(self.cfg, tid, mid, 0, RANDO, [])[0], False)
        self.assertEqual(bot.dist_toggle(self.cfg, tid, mid, 0, AUTHOR, []), (True, None))
        self.assertIn("(1/2 완료)", self.body(tid))
        self.assertEqual(self.labels(tid)[0], ("✅ 닉20", 3))
        self.assertIn("못 받은 분배금** (1건)", bot.my_unpaid("21"))
        self.assertIn("<@21>", bot.my_unpaid(AUTHOR))
        self.assertNotIn("못 받은", bot.my_unpaid("20"))

        bot.dist_toggle(self.cfg, tid, mid, 1, RANDO, ["staff"])
        self.assertIn("✅ **분배 완료** (2/2)", self.body(tid))
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_DONE])
        self.assertIn("남은 분배금이 없어요", bot.my_unpaid("21"))

        # 주기 실행이 버튼 상태를 되돌리지 않음
        bot.distribute(self.cfg)
        self.assertIn("(2/2)", self.body(tid))

        bot.dist_toggle(self.cfg, tid, mid, 1, AUTHOR, [])  # 다시 누르면 취소
        self.assertIn("(1/2 완료)", self.body(tid))
        self.assertEqual(self.d.threads[tid]["applied_tags"], [TAG_UNPAID])


    def test_button_threads_rechecked_only_every_few_minutes(self):
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        self.d.calls.clear()
        bot.distribute(self.cfg)  # 방금 확인한 버튼식 글은 다시 조회하지 않음
        self.assertFalse([c for c in self.d.calls if f"/channels/{tid}/" in c[1]])
        bot.DIST_SEEN[tid] -= 11 * 60  # 10분 지나면 다시 확인
        bot.distribute(self.cfg)
        self.assertIn(("GET", f"/channels/{tid}/messages/{tid}"), self.d.calls)


class RaidPostTest(Base):
    """입장 카드 [📝 분배글 만들기] → 봇이 분배금 포럼에 글 → 체크리스트 글쓴이는 누른 사람."""

    def party(self, members):
        import epilogue_cool as cool
        st, r = cool._st()
        r["parties"]["p1"] = {"raid": "zakum", "at": int(time.time() * 1000), "members": members,
                              "by": AUTHOR, "subs": [], "ch": "555", "msg": None, "sent": False}
        bot.save_state(st)
        return cool

    def test_post_then_checklist_owned_by_clicker(self):
        self.d.forum["name"] = "🔥 카쿰-분배금"
        cool = self.party([AUTHOR, "20", "21"])
        note = cool.make_post(self.cfg, "p1", AUTHOR, [], {"drop": "자쿰투구"})
        tid = next(t for t in self.d.threads if self.d.threads[t].get("name"))
        self.assertIn(f"<#{tid}>", note)
        th = self.d.threads[tid]
        self.assertEqual(th["applied_tags"], [TAG_UNPAID, TAG_ZAK])
        self.assertIn("🔥 자쿰", th["name"])
        starter = self.d.msgs[(tid, tid)]["content"]
        self.assertIn("<@20> <@21>", starter)
        self.assertIn("· 자쿰투구 (금액 미정)", starter)
        self.assertIn("1인당 분배금: 미정", starter)  # 금액 자동 계산 없음
        self.assertNotIn(f"받을 사람: <@{AUTHOR}>", starter)
        # 다른 파티원이 누르면 새 글 없이 링크만, 올린 사람은 내용 고치기
        self.assertIn("이미 만든", cool.make_post(self.cfg, "p1", "20", [], {"each": "1억"}))
        self.assertEqual(cool.post_fields("p1")["drop"], "자쿰투구")
        self.assertIn("고쳤어요", cool.make_post(self.cfg, "p1", AUTHOR, [],
                                               {"drop": "자쿰투구 600만\n혼목 300만 상점", "memo": "<@20> 250만, <@21> 350만"}))
        starter = self.d.msgs[(tid, tid)]["content"]
        self.assertIn("· 자쿰투구 600만 (수수료 5%) → 570만", starter)
        self.assertIn("합계(수수료 뺀 금액): **870만** ÷ 나누는 인원 3명", starter)
        self.assertIn("1인당 분배금: **290만** (자동 계산)", starter)
        self.assertIn("<@21> 350만", starter)
        self.assertEqual(sum(1 for t in self.d.threads.values() if t.get("name")), 1)

        bot.distribute(self.cfg)
        rec = self.st()[tid]
        self.assertEqual(rec["author"], AUTHOR)
        self.assertEqual(sorted(x["u"] for x in rec["items"]), ["20", "21"])
        self.assertIn("(0/2 완료)", self.body(tid))
        bot.distribute(self.cfg)  # 다음 실행에도 봇 글이라고 꺼지지 않음
        self.assertFalse(self.st()[tid].get("off"))
        # 누른 사람(글쓴이)이 버튼 체크 가능, 다른 파티원은 불가
        mid = self.checklist(tid)
        slot = next(x["s"] for x in rec["items"] if x["u"] == "20")
        self.assertFalse(bot.dist_toggle(self.cfg, tid, mid, slot, "21", [])[0])
        self.assertTrue(bot.dist_toggle(self.cfg, tid, mid, slot, AUTHOR, [])[0])
        self.assertIn("(1/2 완료)", self.body(tid))

    def test_post_permissions(self):
        cool = self.party([AUTHOR, "20"])
        self.assertIn("파티원·운영진만", cool.make_post(self.cfg, "p1", RANDO, []))
        self.assertIn("포럼을 못 찾", cool.make_post(self.cfg, "p1", AUTHOR, []))  # 이름이 안 맞는 포럼뿐
        self.assertIn("없어", cool.make_post(self.cfg, "nope", AUTHOR, []))
        cool2 = self.party([AUTHOR])
        self.assertIn("파티원이 없어", cool2.make_post(self.cfg, "p1", AUTHOR, []))


class ExtraPostTest(Base):
    """/기타분배 → 기타-분배금 포럼에 콘텐츠 태그로 글 → 체크리스트·내용 고치기."""

    def test_extra_post_flow(self):
        import epilogue_cool as cool
        self.d.forum["name"] = "🎁 기타-분배금"
        self.d.forum["available_tags"].append({"id": "t9", "name": "네오도쿄"})
        note = cool.extra_post(self.cfg, "neotokyo", AUTHOR, ["20", AUTHOR, "21", "20"],
                               {"drop": "목걸이 3000만"})
        tid = next(t for t in self.d.threads if self.d.threads[t].get("name"))
        self.assertIn(f"<#{tid}>", note)
        th = self.d.threads[tid]
        self.assertEqual(th["applied_tags"], [TAG_UNPAID, "t9"])
        self.assertTrue(th["name"].startswith("🗼 네오도쿄 "))
        body = self.d.msgs[(tid, tid)]["content"]
        self.assertIn("받을 사람: <@20> <@21>", body)
        self.assertIn("÷ 나누는 인원 3명", body)
        self.assertIn("1인당 분배금: **950만** (자동 계산)", body)

        bot.distribute(self.cfg)
        rec = self.st()[tid]
        self.assertEqual(rec["author"], AUTHOR)
        self.assertIn("(0/2 완료)", self.body(tid))

        # 외부인 포함 6명으로 직접 지정
        cool.extra_edit(self.cfg, tid, AUTHOR, [], {"drop": "목걸이 3000만", "split": "6명"})
        body = self.d.msgs[(tid, tid)]["content"]
        self.assertIn("÷ 나누는 인원 6명 (직접 지정)", body)
        self.assertIn("1인당 분배금: **475만** (자동 계산)", body)
        self.assertIn("만 고칠 수", cool.extra_edit(self.cfg, tid, "20", [], {"each": "1억"}))
        self.assertIn("고쳤어요", cool.extra_edit(self.cfg, tid, STAFF, ["staff"], {"drop": "목걸이 6000만"}))
        self.assertIn("1900만", self.d.msgs[(tid, tid)]["content"])
        self.assertEqual(cool.extra_fields(tid)["drop"], "목걸이 6000만")

    def test_extra_tags_match_real_names(self):
        """실제 기타-분배금 포럼 태그: 길드대항전·혼테일·웨딩·기타 (네오도쿄 태그는 아직 없음 → 기타)."""
        import epilogue_cool as cool
        self.d.forum["name"] = "🎁 기타-분배금"
        self.d.forum["available_tags"] += [{"id": "w", "name": "길드대항전"}, {"id": "h", "name": "혼테일"},
                                           {"id": "e", "name": "웨딩"}, {"id": "g", "name": "기타"}]
        self.assertEqual(cool.extra_forum(self.cfg, "wedding")[1], [TAG_UNPAID, "e"])
        self.assertEqual(cool.extra_forum(self.cfg, "war")[1], [TAG_UNPAID, "w"])
        self.assertEqual(cool.extra_forum(self.cfg, "neotokyo")[1], [TAG_UNPAID, "g"])
        self.assertEqual(cool.extra_forum(self.cfg, "etc")[1], [TAG_UNPAID, "g"])

    def test_extra_needs_people_and_forum(self):
        import epilogue_cool as cool
        self.assertIn("1명 이상", cool.extra_post(self.cfg, "war", AUTHOR, [AUTHOR], {}))
        self.assertIn("포럼을 못 찾", cool.extra_post(self.cfg, "war", AUTHOR, ["20"], {}))


class GuestAndClickTest(Base):
    """외부인(디스코드에 없는 용병) 체크리스트·인원, 버튼 즉시 반영용 dist_click."""

    def test_guests_in_checklist_and_split(self):
        import epilogue_cool as cool
        self.d.forum["name"] = "🎁 기타-분배금"
        note = cool.extra_post(self.cfg, "war", AUTHOR, ["20"],
                               {"drop": "목걸이 4000만 상점", "guests": "용병철수, <@99>궁수 ,용병철수"})
        tid = next(t for t in self.d.threads if self.d.threads[t].get("name"))
        self.assertIn(f"<#{tid}>", note)
        body = self.d.msgs[(tid, tid)]["content"]
        self.assertIn("받을 사람: <@20> · 외부: 용병철수, 99궁수", body)
        self.assertIn("÷ 나누는 인원 4명", body)  # 나 + 태그 1 + 외부 2
        self.assertIn("1인당 분배금: **1000만**", body)
        self.cfg["distribute"] = {"buttons": True}
        bot.distribute(self.cfg)
        rec = self.st()[tid]
        self.assertEqual(sorted(x["u"] for x in rec["items"]), ["20", "x:99궁수", "x:용병철수"])
        cl = self.body(tid)
        self.assertIn("⬜ **용병철수** (외부)", cl)
        labels = [c["label"] for row in self.d.msgs[(tid, self.checklist(tid))]["components"] for c in row["components"]]
        self.assertIn("용병철수 보냄", labels)
        # 외부인 바꾸기 → 체크리스트도 맞춤
        cool.extra_edit(self.cfg, tid, AUTHOR, [], {"drop": "목걸이 4000만 상점", "guests": "용병철수, 영희"})
        rec = self.st()[tid]
        self.assertEqual(sorted(x["u"] for x in rec["items"]), ["20", "x:영희", "x:용병철수"])
        self.assertIn("영희", self.body(tid))

        # 버튼: dist_click은 디스코드 호출 없이 새 본문을 돌려줌
        mid = self.checklist(tid)
        slot = next(x["s"] for x in rec["items"] if x["u"] == "x:용병철수")
        self.d.calls.clear()
        ok, note, body = bot.dist_click(self.cfg, tid, mid, slot, AUTHOR, [])
        self.assertTrue(ok)
        self.assertEqual(self.d.calls, [])
        self.assertIn("✅ **용병철수** (외부)", body["content"])
        self.assertFalse(bot.dist_click(self.cfg, tid, mid, slot, "20", [])[0])


class ArchiveDoneTest(Base):
    def finish(self, tid):
        mid = self.checklist(tid)
        self.d.react(tid, mid, "🇦", AUTHOR)
        bot.distribute(self.cfg)
        self.assertTrue(self.st()[tid]["complete"])

    def set_done_ago(self, tid, hours):
        with open(self.state, encoding="utf-8") as f:
            s = json.load(f)
        s["dist"]["threads"][tid]["done_at"] -= int(hours * 3600000)
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(s, f)

    def test_archives_after_delay_only(self):
        self.cfg["distribute"] = {"archive_done_hours": 24}
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        bot.archive_done(self.cfg)
        self.assertFalse(self.d.threads[tid]["archived"])  # 아직 미완료
        self.finish(tid)
        bot.archive_done(self.cfg)
        self.assertFalse(self.d.threads[tid]["archived"])  # 완료 직후엔 그대로
        self.set_done_ago(tid, 25)
        bot.archive_done(self.cfg)
        self.assertTrue(self.d.threads[tid]["archived"])
        self.assertTrue(self.st()[tid]["archived"])
        self.assertEqual(self.notes, [])  # 알림·메시지 없음
        self.assertFalse(any(m == "POST" and p.endswith("/messages") and p.startswith(f"/channels/{tid}")
                             for m, p in self.d.calls[-3:]))

    def test_off_by_default(self):
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        self.finish(tid)
        self.set_done_ago(tid, 100)
        bot.archive_done(self.cfg)
        self.assertFalse(self.d.threads[tid]["archived"])

    def test_group_thread_waits_for_all_posts(self):
        self.cfg["distribute"] = {"archive_done_hours": 1}
        a, b = self.d.post([user("20")]), self.d.post([user("21")])
        grp = self.d.new_id()
        self.d.threads[grp] = {"id": grp, "parent_id": "77", "applied_tags": [], "archived": False}
        bot.distribute(self.cfg)
        s = bot.load_state()
        s["raid"] = {"parties": {"p1": {"src": grp, "post": a}, "p2": {"src": grp, "post": b}}}
        bot.save_state(s)
        self.finish(a)
        self.set_done_ago(a, 5)
        bot.archive_done(self.cfg)
        self.assertTrue(self.d.threads[a]["archived"])
        self.assertFalse(self.d.threads[grp]["archived"])  # 두 번째 분배글이 아직
        self.finish(b)
        self.set_done_ago(b, 5)
        bot.archive_done(self.cfg)
        self.assertTrue(self.d.threads[grp]["archived"])
        bot.archive_done(self.cfg)  # 다시 돌려도 중복 호출 없음
        self.assertEqual(bot.load_state()["dist"]["archived_src"], [grp])

    def test_permission_error_warns_once_and_backs_off(self):
        self.cfg["distribute"] = {"archive_done_hours": 1}
        tid = self.d.post([user("20")])
        bot.distribute(self.cfg)
        self.finish(tid)
        self.set_done_ago(tid, 5)
        orig = self.d.__call__

        def deny(method, path, body=None, reason=None):
            if method == "PATCH" and body == {"archived": True}:
                raise RuntimeError("PATCH -> 403 Missing Permissions")
            return orig(method, path, body, reason)
        with mock.patch.object(bot, "api", deny):
            bot.archive_done(self.cfg)
            bot.archive_done(self.cfg)
        self.assertEqual(len(self.notes), 1)
        self.assertFalse(self.d.threads[tid]["archived"])
