"""소그룹 글 버튼·음성 후보 테스트. 실행: python -m unittest discover -s tests"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

CFG = {"group": {"forum_channel_ids": ["77"], "record_channel_id": "55"}}


def u(i, bot_=False):
    return {"id": str(i), "bot": bot_}


class GroupMembersTest(unittest.TestCase):
    def run_with(self, first, msgs):
        def api(method, path, body=None, **kw):
            return first if path.endswith("/messages/9") else msgs
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "log", lambda *a: None):
            return cool.group_members(CFG, "9")

    def test_order_and_filters(self):
        first = {"author": u(1), "mentions": [u(2), u(3), u(99, True), u(2)]}
        msgs = [{"author": u(4)}, {"author": u(2)}, {"author": u(99, True)}, {"author": u(1)}]  # 최신순
        self.assertEqual(self.run_with(first, msgs), ["2", "3", "1", "4"])

    def test_cap(self):
        first = {"author": u(1), "mentions": [u(i) for i in range(2, 40)]}
        self.assertEqual(len(self.run_with(first, [])), 24)

    def test_api_failure_is_empty(self):
        def api(*a, **k):
            raise RuntimeError("403")
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "log", lambda *a: None):
            self.assertEqual(cool.group_members(CFG, "9"), [])

    def test_forums_and_intro(self):
        self.assertEqual(cool.group_forums(CFG), {"77"})
        self.assertEqual(cool.group_forums({}), set())
        sent = []
        with mock.patch.object(bot, "thread_call", lambda tid, m, p, b=None, **k: sent.append((p, b))):
            self.assertTrue(cool.group_intro(CFG, "9"))
        rows = sent[0][1]["components"]
        self.assertEqual([[c["custom_id"] for c in r["components"]] for r in rows],
                         [["grp:rec", "grp:xd"], ["tt:tag", "tt:add", "tt:del", "tt:dist"]])
        self.assertEqual(sent[0][1]["flags"], cool.SILENT)  # 안내 버튼은 알림 없이
        # 비공개 대화 채널이 있으면 [🔒 이 멤버로 비공개 대화]
        cfg = dict(CFG, thread_tools={"panel_parent_ids": ["300"]})
        self.assertEqual(cool.private_channel(cfg), "300")
        self.assertEqual([c["custom_id"] for c in cool.group_buttons(cfg)[0]["components"]],
                         ["grp:rec", "grp:xd", "grp:pv"])
        off = dict(cfg, group=dict(CFG["group"], private_channel_id=""))
        self.assertIsNone(cool.private_channel(off))


class FakeDiscord:
    """quiet_add·group_private용 가짜 디스코드. edit_adds=False면 '수정 멘션'으로 아무도 안 들어감."""

    def __init__(self, inside=(), edit_adds=True, fail_patch=False):
        self.inside, self.edit_adds, self.fail_patch = set(inside), edit_adds, fail_patch
        self.calls, self.state, self.n = [], {}, 0

    def api(self, method, path, body=None, **kw):
        self.calls.append((method, path, body))
        if method == "GET" and path.endswith("/thread-members"):
            return [{"user_id": x} for x in sorted(self.inside)]
        if method == "GET" and path == "/channels/9/messages/9":
            return {"author": u(1), "mentions": [u(2), u(3)]}
        if method == "GET" and "/messages" in path:
            return [{"author": u(4)}]
        if method == "GET" and path == "/channels/9":
            return {"name": "토요일 자쿰"}
        if method == "GET":
            return {"id": path.rsplit("/", 1)[1]}
        if method == "PATCH" and "/messages/" in path:
            if self.fail_patch:
                raise RuntimeError("PATCH -> 403")
            if self.edit_adds:
                self.inside |= set(body["allowed_mentions"]["users"])
            return {}
        if method == "PUT" and "/thread-members/" in path:
            self.inside.add(path.rsplit("/", 1)[1])
            return None
        self.n += 1
        return {"id": f"x{self.n}"}

    def __enter__(self):
        st = self.state
        self.ps = [mock.patch.object(bot, "api", self.api), mock.patch.object(bot, "log", lambda *a: None),
                   mock.patch.object(bot, "DRY", False), mock.patch.object(cool, "ADD_WAIT", 0),
                   mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None)]
        for p in self.ps:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.ps:
            p.stop()

    def of(self, method, frag=""):
        return [(pa, b) for m, pa, b in self.calls if m == method and frag in pa]


class QuietAddTest(unittest.TestCase):
    def test_edit_mention_no_put(self):
        with FakeDiscord() as f:
            ok, bad = cool.quiet_add("T", ["1", "2", "2"])
        self.assertEqual((ok, bad), (["1", "2"], []))
        self.assertEqual(f.of("POST")[0][1]["flags"], cool.SILENT)
        self.assertEqual(f.of("PATCH", "/messages/")[0][1]["content"], "<@1> <@2>")
        self.assertEqual(f.of("PUT"), [])
        self.assertTrue(f.of("DELETE", "/messages/"))  # 넣기용 메시지는 지움

    def test_falls_back_to_put_for_missing(self):
        with FakeDiscord(edit_adds=False) as f:
            ok, _ = cool.quiet_add("T", ["1", "2"])
        self.assertEqual(ok, ["1", "2"])
        self.assertEqual(len(f.of("PUT", "/thread-members/")), 2)

    def test_patch_failure_puts_everyone(self):
        with FakeDiscord(fail_patch=True) as f:
            ok, _ = cool.quiet_add("T", ["1", "2"])
        self.assertEqual(ok, ["1", "2"])
        self.assertEqual(len(f.of("PUT", "/thread-members/")), 2)


class GroupPrivateTest(unittest.TestCase):
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]})

    def test_creates_thread_invites_quietly_and_pings_once(self):
        with FakeDiscord() as f:
            note = cool.group_private(self.CFG, "9", "4", me="999")
            th = f.of("POST", "/channels/300/threads")
            self.assertEqual(th[0][1]["type"], 12)
            self.assertEqual(th[0][1]["name"], "🔒 토요일 자쿰")
            tid = "x1"
            self.assertIn(f"<#{tid}>", note)
            self.assertEqual(f.state["group"]["private"], {"9": tid})
            posts = [b for pa, b in f.of("POST", f"/channels/{tid}/messages")]
            self.assertEqual(posts[0]["flags"], cool.SILENT)  # 버튼(아무도 없을 때)
            self.assertIn("<#9>", posts[0]["content"])
            added = f.of("PATCH", "/messages/")[0][1]["allowed_mentions"]["users"]
            self.assertEqual(added, ["4", "2", "3", "1"])  # 누른 사람 + 첫 글 태그 + 글쓴이 + 댓글러
            ping = posts[-1]
            self.assertEqual(ping["allowed_mentions"], {"parse": [], "users": ["2", "3", "1"]})  # 누른 사람은 안 부름
            self.assertNotIn("flags", ping)
            self.assertEqual(len([b for b in posts if "users" in b.get("allowed_mentions", {})]), 1)  # 멘션 메시지 1개
            self.assertEqual(f.of("PUT", "/thread-members/"), [])
            # 같은 글에서 다시 누르면 새로 안 만들고, 새 사람이 없으면 그대로
            f.calls.clear()
            self.assertIn("이미 열려", cool.group_private(self.CFG, "9", "4", me="999"))
            self.assertEqual(f.of("POST", "/threads"), [])

    def test_no_channel(self):
        self.assertIn("설정", cool.group_private(CFG, "9", "4"))

    def test_ping_off(self):
        cfg = dict(self.CFG, group=dict(CFG["group"], private_ping=False))
        with FakeDiscord() as f:
            cool.group_private(cfg, "9", "4", me="999")
        self.assertFalse([b for pa, b in f.of("POST", "/messages") if b.get("allowed_mentions", {}).get("users")])


class PickPrivateTest(unittest.TestCase):
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]})

    def test_creates_with_picked_members(self):
        with FakeDiscord() as f:
            note = cool.pick_private(self.CFG, "4", ["5", "6", "4", "999"], me="999", name="자쿰 · 토이")
            th = f.of("POST", "/channels/300/threads")
            self.assertEqual(len(th), 1)
            self.assertEqual(th[0][1]["name"], "🔒 자쿰 · 토이")
            self.assertIn("<#x1>", note)
            posts = [b for pa, b in f.of("POST", "/channels/x1/messages")]
            ids = [c["custom_id"] for r in posts[0]["components"] for c in r["components"]]
            self.assertIn("tt:rec", ids)  # 비공개 대화엔 입장 기록 버튼
            self.assertEqual(f.of("PATCH", "/messages/")[0][1]["allowed_mentions"]["users"], ["4", "5", "6"])
            self.assertEqual(posts[-1]["allowed_mentions"]["users"], ["5", "6"])  # 누른 사람·봇 제외, 멘션 1번
            self.assertNotIn("private", f.state.get("group", {}))  # 소그룹 글 연결 기록은 안 남김

    def test_needs_someone_else(self):
        with FakeDiscord() as f:
            self.assertIn("한 명 이상", cool.pick_private(self.CFG, "4", ["4"], me="999"))
            self.assertEqual(f.of("POST", "/threads"), [])

    def test_no_channel(self):
        self.assertIn("설정", cool.pick_private(dict(CFG, group={}), "4", ["5"]))

    def test_forum_buttons_have_no_duplicate_rec(self):
        ids = [c["custom_id"] for r in cool.group_buttons(self.CFG) for c in r["components"]]
        self.assertEqual(ids.count("grp:rec"), 1)
        self.assertNotIn("tt:rec", ids)


class PickViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = os.path.join(os.path.dirname(__file__), "..", "epilogue_config.json")
        with mock.patch.object(sys, "argv", ["x", cfg]):
            import epilogue_live as live
        cls.live = live

    def comps(self, token):
        async def go():
            return self.live.pick_view(token).to_components()
        return asyncio.run(go())[0:]

    def test_raid_buttons_and_defaults(self):
        t = self.live.new_pick("1", ["2", "3"], "rec")
        rows = self.comps(t)
        sel = rows[0]["components"][0]
        self.assertEqual([d["id"] for d in sel["default_values"]], [2, 3])
        ids = [c["custom_id"] for r in rows[1:] for c in r["components"]]
        self.assertTrue(all(i.startswith(f"gp:go:{t}:") for i in ids) and len(ids) == 5)

    def test_voice_strict_ignores_others_channel(self):
        from types import SimpleNamespace as N
        busy = N(name="음성1", voice_states={5: 1, 6: 1})
        inter = N(user=N(id=1), guild=N(voice_channels=[busy]))
        self.assertEqual(self.live.voice_candidates(inter)[1], ["5", "6"])  # 기록: 바쁜 채널 하나면 그곳
        self.assertEqual(self.live.voice_candidates(inter, strict=True), (None, []))  # 비공개 대화: 내가 없으면 안 채움

    def test_fixed_raid_and_extra(self):
        t = self.live.new_pick("1", [], "rec", "zakum")
        rows = self.comps(t)
        self.assertEqual([c["custom_id"] for r in rows[1:] for c in r["components"]], [f"gp:go:{t}:zakum", f"gp:pv:{t}"])
        t = self.live.new_pick("1", ["2"], "pv", "zakum")
        rows = self.comps(t)
        self.assertEqual([c["custom_id"] for r in rows[1:] for c in r["components"]], [f"gp:pv:{t}", f"gp:pvn:{t}"])
        t = self.live.new_pick("1", ["2"], "xd")
        rows = self.comps(t)
        self.assertTrue(all(c["custom_id"].startswith(f"gp:xd:{t}:") for r in rows[1:] for c in r["components"]))


if __name__ == "__main__":
    unittest.main()


class ExtrasListTest(unittest.TestCase):
    def test_raids_first_then_extras_without_duplicates(self):
        cfg = {}
        keys = list(cool.extras(cfg))
        self.assertEqual(keys[:5], ["zakum", "cwk", "toad", "malay", "neotokyo"])
        self.assertEqual(keys[5:], ["war", "wedding", "etc"])
        self.assertTrue(cool.extras(cfg)["zakum"]["raid"])
        self.assertNotIn("horntail", keys)  # 숨김 레이드 제외

    def test_raid_content_uses_raid_forum(self):
        with mock.patch.object(cool, "forum_for", lambda cfg, key: ({"id": "f", "name": key}, ["t"])):
            self.assertEqual(cool.extra_forum({}, "zakum")[1], ["t"])


class PanelPinTest(unittest.TestCase):
    def test_panel_posted_then_pinned(self):
        calls = []

        def fake(tid, method, path, body=None, **kw):
            calls.append((method, path))
            return {"id": "m1"} if method == "POST" else None
        notice = [{"id": "s1", "type": 6, "message_reference": {"message_id": "m1"}}, {"id": "m1", "type": 0}]
        with mock.patch.object(bot, "thread_call", fake), mock.patch.object(bot, "api", lambda *a, **k: notice):
            self.assertTrue(cool.tt_post_panel({}, "t1"))
        # 버튼 올리고 고정한 뒤 '고정했어요' 시스템 메시지는 지움
        self.assertEqual(calls, [("POST", "/channels/t1/messages"), ("PUT", "/channels/t1/pins/m1"),
                                 ("DELETE", "/channels/t1/messages/s1")])

    def test_pin_failure_keeps_panel(self):
        def fake(tid, method, path, body=None, **kw):
            if method == "PUT":
                raise RuntimeError("50013 Missing Permissions")
            return {"id": "m1"}
        with mock.patch.object(bot, "thread_call", fake):
            self.assertTrue(cool.tt_post_panel({}, "t1"))


class NoForumTest(unittest.TestCase):
    """소그룹 포럼을 지운 뒤(group.forum_channel_ids 비어 있음)에도 오류 없이 도는지."""
    def test_empty_forum_list(self):
        import json
        cfg = json.load(open(os.path.join(os.path.dirname(__file__), "..", "epilogue_config.json")))
        self.assertEqual(cfg["group"]["forum_channel_ids"], [])
        self.assertEqual(cool.group_forums(cfg), set())
        self.assertEqual(cool.group_forums({}), set())
        self.assertEqual(cool.group_forums({"group": {}}), set())
        ids = [c["custom_id"] for r in cool.group_buttons(cfg) for c in r["components"]]
        self.assertIn("grp:pv", ids)
        with FakeDiscord():  # 포럼 글이 없어도 비공개 대화는 만들어짐
            self.assertIn("만들었어요", cool.pick_private(cfg, "4", ["5"], me="999"))


class PvPanelTest(unittest.TestCase):
    """비공개 대화 채널의 [🔒 비공개 그룹방 만들기] 안내: 없으면 1번 올려 고정, 있으면 재사용(중복 없음)."""
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]})

    def run_with(self, state, pins=(), saved_exists=True, pins_fail=False):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if method == "GET" and path.endswith("/pins"):
                if pins_fail:
                    raise RuntimeError("GET -> 403")
                return list(pins)
            if method == "GET" and "/messages/" in path:
                if not saved_exists:
                    raise RuntimeError("GET -> 404")
                return {"id": path.rsplit("/", 1)[1]}
            if method == "GET":
                return []
            if method == "POST":
                return {"id": "M1"}
            return {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "thread_call", api), \
                mock.patch.object(bot, "DRY", False), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "load_state", lambda: state), mock.patch.object(bot, "save_state", lambda s: None):
            res = cool.pv_ensure_panel(self.CFG, "999")
        return res, calls

    def posts(self, calls):
        return [b for m, p, b in calls if m == "POST" and p == "/channels/300/messages"]

    def test_posts_and_pins_once(self):
        st = {}
        res, calls = self.run_with(st)
        self.assertEqual(res, "posted")
        body = self.posts(calls)[0]
        self.assertEqual(body["flags"], cool.SILENT)
        self.assertEqual(body["components"][0]["components"][0]["custom_id"], "pv:new")
        self.assertIn(("PUT", "/channels/300/pins/M1", None), calls)
        self.assertEqual(st["group"]["private_panel"], {"ch": "300", "mid": "M1"})
        res, calls = self.run_with(st)  # 다시 켜도 새로 안 올림
        self.assertEqual(res, "updated")
        self.assertEqual(self.posts(calls), [])

    def test_finds_pinned_panel_when_state_lost(self):
        pin = {"id": "P", "author": {"id": "999"}, "components": [{"components": [{"custom_id": "pv:new"}]}]}
        st = {}
        res, calls = self.run_with(st, pins=[pin])
        self.assertEqual(res, "updated")
        self.assertEqual(self.posts(calls), [])
        self.assertEqual(st["group"]["private_panel"]["mid"], "P")

    def test_deleted_saved_message_reposts(self):
        st = {"group": {"private_panel": {"ch": "300", "mid": "OLD"}}}
        res, calls = self.run_with(st, saved_exists=False)
        self.assertEqual(res, "posted")
        self.assertEqual(st["group"]["private_panel"]["mid"], "M1")

    def test_missing_channel_returns_none(self):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path))
            return None  # 404 = None
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), mock.patch.object(bot, "load_state", lambda: {}), \
                mock.patch.object(bot, "save_state", lambda s: None):
            self.assertIsNone(cool.pv_ensure_panel(self.CFG, "999"))
        self.assertNotIn(("PUT", "/channels/300/pins/None"), calls)

    def test_pins_unreadable_does_not_post(self):
        res, calls = self.run_with({}, pins_fail=True)
        self.assertIsNone(res)
        self.assertEqual(self.posts(calls), [])

    def test_off(self):
        cfg = dict(self.CFG, group=dict(CFG["group"], private_panel=False))
        self.assertIsNone(cool.pv_ensure_panel(cfg, "999"))
        self.assertIsNone(cool.pv_ensure_panel(dict(CFG, group={}, thread_tools={}), "999"))


class DropRoomTest(unittest.TestCase):
    """비공개 대화 [🗑️ 방 삭제]: 만든 사람·운영진만, 비공개 대화 채널 아래 스레드만, 지우면 연결 기록 정리."""
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]}, staff_role_ids=["S"])

    def run_with(self, state, fn, *args, thread=None, fail_delete=False):
        calls = []
        th = thread or {"id": "T", "parent_id": "300", "type": 12, "owner_id": "999"}

        def api(method, path, body=None, **kw):
            calls.append((method, path))
            if method == "GET" and path == "/channels/T":
                return th
            if method == "DELETE" and fail_delete:
                raise RuntimeError("DELETE -> 403")
            return {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), mock.patch.object(bot, "load_state", lambda: state), \
                mock.patch.object(bot, "save_state", lambda s: None):
            return fn(*args), calls

    def test_creator_can_delete_and_state_cleaned(self):
        st = {"group": {"rooms": {"T": "4"}, "private": {"9": "T", "8": "U"}}}
        res, calls = self.run_with(st, cool.drop_room, self.CFG, "T", "4", [], "999")
        self.assertEqual(res, "방을 지웠어요.")
        self.assertIn(("DELETE", "/channels/T"), calls)
        self.assertEqual(st["group"]["rooms"], {})
        self.assertEqual(st["group"]["private"], {"8": "U"})

    def test_others_cannot(self):
        st = {"group": {"rooms": {"T": "4"}}}
        res, calls = self.run_with(st, cool.drop_room, self.CFG, "T", "5", [], "999")
        self.assertIn("만든 사람", res)
        self.assertNotIn(("DELETE", "/channels/T"), calls)

    def test_staff_can(self):
        res, calls = self.run_with({"group": {"rooms": {"T": "4"}}}, cool.drop_room, self.CFG, "T", "5", ["S"], "999")
        self.assertEqual(res, "방을 지웠어요.")

    def test_old_bot_room_staff_only(self):  # 기록 없는 예전 방: owner가 봇이면 운영진만
        res, calls = self.run_with({}, cool.drop_check, self.CFG, "T", "4", [], "999")
        self.assertFalse(res[0])
        self.assertIn("운영진만", res[1])

    def test_hand_made_thread_owner(self):
        th = {"id": "T", "parent_id": "300", "type": 12, "owner_id": "7"}
        res, _ = self.run_with({}, cool.drop_check, self.CFG, "T", "7", [], "999", thread=th)
        self.assertTrue(res[0])

    def test_only_private_channel_threads(self):  # 파티 스레드 등 다른 곳에선 안 됨 (운영진도)
        th = {"id": "T", "parent_id": "555", "type": 12}
        res, calls = self.run_with({"group": {"rooms": {"T": "4"}}}, cool.drop_room, self.CFG, "T", "4", ["S"], "999",
                                   thread=th)
        self.assertIn("비공개 대화 방에서만", res)
        self.assertNotIn(("DELETE", "/channels/T"), calls)

    def test_delete_fails(self):
        st = {"group": {"rooms": {"T": "4"}}}
        res, _ = self.run_with(st, cool.drop_room, self.CFG, "T", "4", [], "999", fail_delete=True)
        self.assertIn("권한", res)
        self.assertEqual(st["group"]["rooms"], {"T": "4"})

    def test_panel_has_drop_row(self):
        comps = cool.tt_panel()["components"]
        self.assertEqual(len(comps[0]["components"]), 5)
        self.assertEqual([c["custom_id"] for c in comps[1]["components"]], ["tt:name", "tt:close", "tt:drop"])

    def test_rename(self):
        st = {"group": {"rooms": {"T": "4"}}}
        res, calls = self.run_with(st, cool.rename_room, self.CFG, "T", "4", [], "  토요일   자쿰 ", "999")
        self.assertIn("🔒 토요일 자쿰", res)
        res, calls = self.run_with(st, cool.rename_room, self.CFG, "T", "5", [], "남의 방", "999")
        self.assertIn("바꿀 수", res)
        self.assertNotIn(("PATCH", "/channels/T"), calls)

    def test_creator_saved_on_open(self):
        with FakeDiscord() as f:
            cool.pick_private(dict(CFG, thread_tools={"panel_parent_ids": ["300"]}), "4", ["5"], me="999")
        self.assertEqual(f.state["group"]["rooms"], {"x1": "4"})


class RoomMergeTest(unittest.TestCase):
    """비공개 대화방에서 입장 기록 → 새 파티 스레드 없이 그 방에 카드 (방 하나로 합침)."""
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]})

    def test_record_in_room(self):
        CCFG = {"guild_id": "G", "staff_role_ids": ["staff"]}
        with FakeDiscord() as f, mock.patch.object(cool, "refresh_board", lambda *a, **k: None):
            ok, note = cool.record(CCFG, "zakum", "4", ["5"], "R", room_parent="300")
            self.assertTrue(ok, note)
            self.assertIn("이 대화방", note)
            self.assertEqual(f.of("POST", "/threads"), [])  # 새 스레드 안 만듦
            self.assertTrue(f.of("POST", "/channels/R/messages"))  # 카드는 방에
            p = list(f.state["raid"]["parties"].values())[0]
            self.assertEqual((p["ch"], p["parent"], p["room"]), ("R", "300", True))
            # 지워도 방은 남김 (카드만)
            f.calls.clear()
            cool._remove_card(p)
            self.assertNotIn(("DELETE", "/channels/R", None), f.calls)
            # 같은 방에서 또 기록해도 방에 (부모 채널로 새지 않음)
            ok, note = cool.record(CCFG, "toad", "4", ["5"], "R")  # 알림의 '같은 파티로' 버튼처럼 room_parent 없이
            self.assertEqual(f.of("POST", "/threads"), [])
            self.assertTrue(list(f.state["raid"]["parties"].values())[-1].get("room"))
            self.assertIsNone(cool._party_of("R"))  # ➕/➖ 멤버 버튼은 계속 됨

    def test_owner_from_ping_message(self):
        calls = []

        def api(method, path, body=None, **kw):
            if path == "/channels/T":
                return {"id": "T", "parent_id": "300", "type": 12, "owner_id": "999"}
            if "messages?after=0" in path:
                return [{"author": {"id": "999"}, "content": "-# 🧵 비공개 대화예요."},
                        {"author": {"id": "999"}, "content": "<@4>님이 비공개 대화를 열었어요\n<@5>"}]
            return {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "load_state", lambda: {}):
            self.assertEqual(cool.room_owner("T"), "4")
            self.assertTrue(cool.drop_check(self.CFG, "T", "4", [], "999")[0])
            self.assertFalse(cool.drop_check(self.CFG, "T", "5", [], "999")[0])


class ClosePromptTest(unittest.TestCase):
    """[📁 닫기]와 '닫을까요?' 질문: 스레드 멤버·운영진이 눌러야 접고, 분배 끝난 뒤 스레드당 1번만 묻고, 계속 쓰기는 7일 뒤로."""
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]}, staff_role_ids=["S"])

    def state(self, done_at, **extra):
        p = {"raid": "zakum", "at": 0, "members": ["1", "2"], "by": "1", "ch": "T", "parent": "300", "post": "D",
             "msg": "m"}
        p.update(extra)
        return {"raid": {"parties": {"p1": p}, "seq": 1},
                "dist": {"threads": {"D": {"complete": True, "done_at": done_at}}}}

    def run_due(self, st, now, fail=False):
        posts = []

        def api(method, path, body=None, **kw):
            if method == "POST":
                if fail:
                    raise RuntimeError("POST -> 403")
                posts.append((path, body))
                return {"id": "Q1"}
            return {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "thread_call", lambda tid, *a, **k: api(*a)), \
                mock.patch.object(bot, "DRY", False), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None):
            self.changed = cool.close_prompts(self.CFG, st, st["raid"], now)
            return posts

    def test_prompt_once_after_24h(self):
        day = cool.DAY
        st = self.state(done_at=1)
        self.assertEqual(self.run_due(st, 23 * cool.H), [])  # 아직
        posts = self.run_due(st, day + 2)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][0], "/channels/T/messages")
        self.assertEqual(posts[0][1]["flags"], cool.SILENT)
        self.assertEqual([c["custom_id"] for c in posts[0][1]["components"][0]["components"]], ["tt:close", "tt:keep"])
        self.assertTrue(self.changed)
        self.assertEqual(self.run_due(st, 2 * day), [])  # 1번만

    def test_once_per_thread_even_with_two_records(self):
        st = self.state(done_at=1)
        st["raid"]["parties"]["p2"] = dict(st["raid"]["parties"]["p1"])
        self.assertEqual(len(self.run_due(st, 2 * cool.DAY)), 1)

    def test_failed_post_retries_in_an_hour_not_forever(self):
        st = self.state(done_at=1)
        self.assertEqual(self.run_due(st, 2 * cool.DAY, fail=True), [])
        self.assertTrue(self.changed)  # 상태 저장됨
        self.assertEqual(self.run_due(st, 2 * cool.DAY + 30 * 60000), [])  # 1시간 전엔 다시 안 함
        self.assertEqual(len(self.run_due(st, 2 * cool.DAY + 2 * cool.H)), 1)

    def run_keep(self, st, now, archived=True):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            return {"thread_metadata": {"archived": archived}} if method == "GET" else {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None):
            cool.keep_open(self.CFG, st, st["raid"], now)
        return [c for c in calls if c[0] == "PATCH"]

    def test_keep_open_reopens_unpaid_thread_hourly(self):
        st = self.state(done_at=None)
        st["dist"]["threads"]["D"]["complete"] = False
        self.assertEqual(self.run_keep(st, 10 * cool.DAY), [("PATCH", "/channels/T", {"archived": False})])
        self.assertEqual(self.run_keep(st, 10 * cool.DAY + 60000), [])  # 1시간 안엔 다시 확인 안 함
        self.assertEqual(len(self.run_keep(st, 10 * cool.DAY + 2 * cool.H)), 1)

    def test_keep_open_skips_done_closed_and_open(self):
        st = self.state(done_at=1)  # 분배 완료
        self.assertEqual(self.run_keep(st, 10 * cool.DAY), [])
        st = self.state(done_at=None)
        st["dist"]["threads"]["D"]["complete"] = False
        st["group"] = {"closed": {"T": 1}}  # 사람이 직접 닫음
        self.assertEqual(self.run_keep(st, 10 * cool.DAY), [])
        st = self.state(done_at=None)
        st["dist"]["threads"]["D"]["complete"] = False
        self.assertEqual(self.run_keep(st, 10 * cool.DAY, archived=False), [])  # 이미 열림

    NOW = 1798000000000  # 2026-12-23 KST

    TID = str(int(1798000000000 - 20 * 24 * 3600000 - 1420070400000) << 22)

    def snow(self, days_ago):
        return str(int(self.NOW - days_ago * cool.DAY - 1420070400000) << 22)

    def run_quiet(self, st, name="🔥 자쿰 12/8(화) 21:16 파티", msgs=(), owner="BOT", dist_name="x", fail=""):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if fail and path == fail:
                raise RuntimeError("GET -> 500")
            if path == "/users/@me":
                return {"id": "BOT"}
            if path.endswith("/threads/active"):
                return {"threads": [{"id": self.TID, "name": name, "owner_id": owner}]}
            if path == "/channels/D":
                return {"name": dist_name}
            return list(msgs) if method == "GET" else {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "save_state", lambda s: None):
            cool.quiet_archive(dict(self.CFG, guild_id="G"), st, st["raid"], self.NOW)
        self.posts = [c for c in calls if c[0] == "POST"]
        return [c for c in calls if c[0] == "PATCH"] == [("PATCH", "/channels/" + self.TID, {"archived": True})]

    def gone(self, **dist):
        """입장 기록은 이미 정리되고 스레드만 남은 상태."""
        return {"raid": {"parties": {}}, "dist": {"threads": {"D": dist} if dist else {}}}

    def test_quiet_archives_old_party_once_an_hour(self):
        st = self.gone()
        self.assertTrue(self.run_quiet(st))
        self.assertFalse(self.run_quiet(st))  # 1시간 안엔 다시 안 봄
        self.assertTrue(self.run_quiet(self.state(done_at=1, ch=self.TID)))

    def test_quiet_keeps_a_week_and_new_backdated_threads(self):
        self.assertFalse(self.run_quiet(self.gone(), name="🔥 자쿰 12/15(화) 21:16 파티"))  # 8일 전
        old, self.TID = self.TID, self.snow(1)
        self.assertFalse(self.run_quiet(self.gone()))  # 방금 만든 스레드에 옛 시각
        self.TID = old

    def test_quiet_only_old_bot_party_threads(self):
        self.assertFalse(self.run_quiet(self.gone(), name="🔥 자쿰 12/22(화) 21:20 파티"))
        self.assertFalse(self.run_quiet(self.gone(), name="🔒 주말 모임"))
        self.assertFalse(self.run_quiet(self.gone(), name="주말 파티"))  # 날짜 모름
        self.assertFalse(self.run_quiet(self.gone(), owner="1"))
        self.assertFalse(self.run_quiet(self.state(done_at=1, ch=self.TID, at=self.NOW + cool.DAY)))
        self.assertFalse(self.run_quiet(self.state(done_at=1, ch=self.TID, room=True)))

    def test_quiet_keeps_distribution_in_progress(self):
        st = self.state(done_at=None, ch=self.TID)
        st["dist"]["threads"]["D"]["complete"] = False
        self.assertFalse(self.run_quiet(st))
        title = "🔥 자쿰 12/8(화) 21:16 분배"  # 입장 기록이 정리된 뒤엔 분배글 제목으로 짝을 찾음
        self.assertFalse(self.run_quiet(self.gone(items=[1]), dist_name=title))
        self.assertTrue(self.run_quiet(self.gone(items=[1], complete=True), dist_name=title))
        self.assertFalse(self.run_quiet(self.gone(items=[1]), fail="/channels/D"))  # 확인 못 하면 안 닫음

    def test_quiet_counts_talk_not_bot_lines(self):
        def m(days, **kw):
            return dict({"id": self.snow(days), "type": 0, "author": {"id": "1"}, "content": "ㅎㅇ"}, **kw)
        b = {"id": "BOT", "bot": True}
        self.assertFalse(self.run_quiet(self.gone(), msgs=[m(0, author=b, content=""), m(1)]))
        self.assertTrue(self.run_quiet(self.gone(), msgs=[m(0, author=b, content=""), m(1, type=1), m(12)]))
        self.assertFalse(self.run_quiet(self.gone(), msgs=[m(1, author=b, content="🔔 다시 입장")]))

    def test_week_old_thread_gets_buttons_then_closes_two_days_later(self):
        st = self.gone()
        name = "🔥 자쿰 12/15(화) 21:16 파티"  # 8일 전
        self.assertFalse(self.run_quiet(st, name=name))
        ids = [c["custom_id"] for c in self.posts[0][2]["components"][0]["components"]]
        self.assertEqual(ids, ["tt:again", "tt:close"])
        self.assertEqual(self.posts[0][2]["flags"], cool.SILENT)
        st["group"]["quiet_at"] = 0
        self.assertFalse(self.run_quiet(st, name=name))
        self.assertEqual(self.posts, [])  # 1번만
        st["group"]["quiet_at"] = 0
        st["group"]["prompted"][self.TID] = self.NOW - 1 * cool.DAY
        old = "🔥 자쿰 12/8(화) 21:16 파티"
        self.assertFalse(self.run_quiet(st, name=old))  # 버튼 올리고 이틀 전
        st["group"]["quiet_at"] = 0
        st["group"]["prompted"][self.TID] = self.NOW - 2 * cool.DAY
        self.assertTrue(self.run_quiet(st, name=old))

    def again(self, st, uid, name="🔥 자쿰 12/15(화) 21:16 파티"):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if path.endswith("/thread-members"):
                return [{"user_id": "1"}, {"user_id": "2"}, {"user_id": "BOT"}]
            if method == "GET":
                return {"name": name, "parent_id": "300", "type": 12}
            return {"id": "M"}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "thread_call", lambda tid, *a, **k: api(*a)), \
                mock.patch.object(bot, "DRY", False), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None), \
                mock.patch.object(cool, "quiet_add", lambda *a: None), \
                mock.patch.object(cool, "refresh_board", lambda *a, **k: None):
            ok = cool.thread_again(self.CFG, "T", uid, "BOT", now=self.NOW)[0]
        return ok, calls

    def test_again_reuses_thread_from_record_snapshot_or_members(self):
        rec = {"raid": "zakum", "at": 0, "members": ["1", "2"], "by": "1", "ch": "T", "parent": "300", "subs": ["2"]}
        snap = {"raid": "zakum", "at": 0, "members": ["1", "2"], "parent": "300"}
        for parties, group in (({"p1": rec}, {}), ({}, {"snap": {"T": snap}}), ({}, {})):
            st = {"raid": {"parties": dict(parties), "seq": 1}, "group": dict(group, closed={"T": 1})}
            ok, calls = self.again(st, "1")
            self.assertTrue(ok)
            new, = st["raid"]["parties"].values()
            self.assertEqual((new["ch"], new["parent"], new["members"]), ("T", "300", ["1", "2"]))
            self.assertFalse([c for c in calls if c[1].endswith("/threads")])  # 새 스레드 없음
            self.assertIn(("PATCH", "/channels/T", {"name": f"🔥 자쿰 {cool.when(self.NOW)} 파티"}), calls)
            self.assertNotIn("T", st["group"]["closed"])
        self.assertFalse(self.again({"raid": {"parties": {}, "seq": 1}}, "9")[0])  # 파티원 아님
        self.assertFalse(self.again(st, "1")[0])  # 두 번 눌러도 한 번만 기록
        self.assertEqual(len(st["raid"]["parties"]), 1)

    def redo(self, st, uid, now):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            return {"id": "M"}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "thread_call", lambda tid, *a, **k: api(*a)), \
                mock.patch.object(bot, "DRY", False), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None), \
                mock.patch.object(cool, "refresh_board", lambda *a, **k: None):
            res = cool.party_redo(self.CFG, "T", uid, "BOT", now=now)
        return res, calls

    def test_redo_keeps_card_and_thread_changes_only_time(self):
        rec = {"raid": "zakum", "at": 0, "members": ["1", "2"], "by": "1", "ch": "T", "parent": "300",
               "msg": "C", "subs": ["2"], "post": "D", "sent": True}
        st = {"raid": {"parties": {"p1": rec}, "seq": 1}, "group": {"closed": {"T": 1}}}
        (ok, note, inplace), calls = self.redo(st, "1", 1)  # 쿨타임 중
        self.assertFalse(ok)
        self.assertEqual(calls, [])
        now = self.NOW + 30 * cool.DAY
        (ok, note, inplace), calls = self.redo(st, "1", now)
        self.assertTrue(ok and inplace)
        p = st["raid"]["parties"]["p1"]
        self.assertEqual((p["at"], p["subs"], p["sent"], p["msg"]), (now, ["2"], False, "C"))
        self.assertNotIn("post", p)
        self.assertEqual(len(st["raid"]["parties"]), 1)
        self.assertTrue([c for c in calls if c[0] == "PATCH" and c[1] == "/channels/T/messages/C"])  # 같은 카드 수정
        self.assertFalse([c for c in calls if c[0] == "POST"])  # 새 메시지·스레드 없음
        self.assertFalse(self.redo(st, "9", now)[0][0])  # 파티원 아님

    def test_pruned_record_keeps_members_for_button(self):
        st = self.state(done_at=1)
        with mock.patch.object(cool, "_st", lambda: (st, st["raid"])), \
                mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None), \
                mock.patch.object(bot, "api", lambda *a, **k: {}), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(cool, "refresh_board", lambda *a, **k: None):
            cool.due(self.CFG, now=self.NOW)
        self.assertEqual(st["raid"]["parties"], {})
        self.assertEqual(st["group"]["snap"]["T"]["members"], ["1", "2"])

    def test_quiet_respects_keep_using(self):
        st = self.gone()
        st["group"] = {"ask": {self.TID: self.NOW + cool.DAY}}
        self.assertFalse(self.run_quiet(st))
        st["group"] = {"ask": {self.TID: 10 ** 15}}  # 물었지만 답 없음
        self.assertTrue(self.run_quiet(st))

    def test_keep_delays_seven_days(self):
        st = self.state(done_at=1)
        with mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None):
            cool.ask_keep(self.CFG, "T", now=1000)
        self.assertEqual(st["group"]["ask"]["T"], 1000 + cool.ASK_EVERY)
        self.assertEqual(self.run_due(st, 3 * cool.DAY), [])  # 7일 전엔 안 물음
        self.assertEqual(len(self.run_due(st, 9 * cool.DAY)), 1)

    def test_not_complete_not_asked(self):
        st = self.state(done_at=1)
        st["dist"]["threads"]["D"]["complete"] = False
        self.assertEqual(self.run_due(st, 5 * cool.DAY), [])

    def close_with(self, st, members, uid, roles, parent="300", ptype=12):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if method == "GET" and path.endswith("/thread-members"):
                return [{"user_id": m} for m in members]
            if method == "GET":
                return {"id": "T", "parent_id": parent, "type": ptype}
            return {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), mock.patch.object(bot, "load_state", lambda: st):
            return cool.close_room(self.CFG, "T", uid, roles, "999"), calls

    def test_close_members_and_staff_only(self):
        st = self.state(done_at=1)
        res, calls = self.close_with(st, ["1", "2"], "9", [])
        self.assertIn("멤버나 운영진", res)
        self.assertNotIn(("PATCH", "/channels/T", {"archived": True}), calls)
        for uid, roles in (("1", []), ("2", []), ("9", ["S"])):
            res, calls = self.close_with(st, ["1", "2"], uid, roles)
            self.assertIn("닫았어요", res)
            self.assertIn(("PATCH", "/channels/T", {"archived": True}), calls)

    def test_prompt_deleted_before_archive(self):
        st = self.state(done_at=1)
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path))
            if method == "GET" and path.endswith("/thread-members"):
                return [{"user_id": "1"}]
            return {"id": "T", "parent_id": "300", "type": 12} if method == "GET" else {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), mock.patch.object(bot, "load_state", lambda: st):
            cool.close_room(self.CFG, "T", "1", [], "999", "Q1")
            cool.close_room(self.CFG, "T", "9", [], "999", "Q2")  # 권한 없으면 안 지움
        dels = [c for c in calls if c[0] == "DELETE"]
        self.assertEqual(dels, [("DELETE", "/channels/T/messages/Q1")])
        self.assertLess(calls.index(("DELETE", "/channels/T/messages/Q1")), calls.index(("PATCH", "/channels/T")))

    def test_archived_thread_not_asked_or_reopened(self):
        st = self.state(done_at=1)
        posts = []

        def api(method, path, body=None, **kw):
            if method == "POST":
                posts.append(path)
            return {"id": "T", "thread_metadata": {"archived": True}} if method == "GET" else {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), mock.patch.object(bot, "save_state", lambda s: None):
            cool.close_prompts(self.CFG, st, st["raid"], 2 * cool.DAY)
        self.assertEqual(posts, [])
        self.assertEqual(st["group"]["ask"]["T"], 10 ** 15)

    def test_close_works_after_record_pruned(self):  # 기록이 정리돼도 스레드 멤버면 닫을 수 있음
        res, _ = self.close_with({"raid": {"parties": {}}}, ["5"], "5", [])
        self.assertIn("닫았어요", res)

    def test_close_only_known_places(self):
        res, calls = self.close_with({}, ["5"], "5", ["S"], parent="555")
        self.assertIn("에서만 닫을", res)
        self.assertNotIn(("PATCH", "/channels/T", {"archived": True}), calls)

    def test_party_card_has_close_and_members(self):
        with mock.patch.object(cool, "next_at", lambda cfg, p: 0), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""):
            p = {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "9", "parent": "55"}
            ids = [c["custom_id"] for r in cool.card({}, "p1", p)["components"] for c in r["components"]]
        self.assertIn("tt:close", ids)
        self.assertIn("raid:mem:p1", ids)

    def test_party_card_has_rejoin_only_in_party_thread(self):
        with mock.patch.object(cool, "next_at", lambda cfg, p: 0), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""):
            base = {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "9", "parent": "55"}
            ids = lambda p: [c["custom_id"] for r in cool.card({}, "p1", p)["components"] for c in r["components"]]
            self.assertIn("tt:redo", ids(base))
            self.assertNotIn("tt:redo", ids(dict(base, room=True)))
            self.assertNotIn("tt:redo", ids(dict(base, parent=None)))
        self.assertTrue(all(len(r["components"]) <= 5 for r in cool.card({}, "p1", dict(base, parent="55"))["components"]))

    def test_pin_card_failure_is_harmless(self):
        def boom(*a):
            raise RuntimeError("403 50013")
        with mock.patch.object(bot, "log", lambda *a: None):
            self.assertFalse(cool.pin_card("T", "M", boom))


class RefreshCardsTest(unittest.TestCase):
    def test_old_cards_get_new_buttons_and_archived_skipped(self):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if path.endswith("/messages/m2"):
                raise RuntimeError("PATCH -> 400 50083 archived")
            return {}
        st = {"raid": {"seq": 3, "parties": {
            "p1": {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "T1", "parent": "55", "msg": "m1"},
            "p2": {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "T2", "parent": "55", "msg": "m2"},
            "p3": {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "T3", "parent": "55"}}}}
        saved = []
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None), mock.patch.object(bot, "load_state", lambda: st), \
                mock.patch.object(cool, "next_at", lambda cfg, p: cool.now_ms()), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""), mock.patch.object(bot, "save_state", saved.append):
            self.assertEqual(cool.refresh_cards({}), 1)
            self.assertEqual(st["group"]["cards_v"], cool.CARD_V)
            calls.clear()
            self.assertEqual(cool.refresh_cards({}), 0)  # 다시 켜도 또 안 함
            self.assertEqual(calls, [])
        body = None
        calls[:] = []
        with mock.patch.object(bot, "api", lambda m, p, b=None, **k: calls.append((m, p, b)) or {}), \
                mock.patch.object(bot, "DRY", False), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", saved.append), \
                mock.patch.object(cool, "next_at", lambda cfg, p: cool.now_ms()), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""):
            st["group"]["cards_v"] = 0
            cool.refresh_cards({})
        body = [c for c in calls if c[0] == "PATCH"][0][2]
        ids = [c["custom_id"] for r in body["components"] for c in r["components"]]
        self.assertIn("tt:close", ids)
        self.assertEqual(set(body), {"components"})  # 내용·멘션은 안 건드림


class PartyRenameTest(unittest.TestCase):
    CFG = dict(CFG, thread_tools={"panel_parent_ids": ["300"]}, staff_role_ids=["S"])

    def run_rename(self, uid, roles, name="새 이름"):
        calls = []
        st = {"raid": {"seq": 1, "parties": {"p1": {"raid": "zakum", "at": 0, "members": ["1", "2"], "by": "1",
                                                    "ch": "T", "parent": "55", "msg": "m"}}}}

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            return {}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "thread_call", lambda tid, *a, **k: api(*a)), \
                mock.patch.object(bot, "DRY", False), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "load_state", lambda: st):
            return cool.rename_room(self.CFG, "T", uid, roles, name, "999"), calls

    def test_party_members_and_staff(self):
        res, calls = self.run_rename("1", [])
        self.assertIn("새 이름", res)
        self.assertEqual([c for c in calls if c[0] == "PATCH"], [("PATCH", "/channels/T", {"name": "새 이름"})])  # 🔒 안 붙임
        self.assertIn("바꿨어요", self.run_rename("9", ["S"])[0])
        res, calls = self.run_rename("9", [])
        self.assertIn("파티원이나 운영진", res)
        self.assertEqual(calls, [])

    def test_party_card_has_rename(self):
        with mock.patch.object(cool, "next_at", lambda cfg, p: 0), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""):
            p = {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "9", "parent": "55"}
            rows = cool.card({}, "p1", p)["components"]
        self.assertIn("tt:name", [c["custom_id"] for r in rows for c in r["components"]])
        self.assertTrue(all(len(r["components"]) <= 5 for r in rows))
