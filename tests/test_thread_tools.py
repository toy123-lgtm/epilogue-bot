"""스레드 [📣 멤버 전체 태그]·[➕ 멤버 추가] 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

CFG = {"group": {"forum_channel_ids": ["77"]}}
ME = "999"


class Fake:
    def __init__(self, members=None, fail=False, parties=None):
        self.members, self.fail, self.sent, self.put, self.deleted = members or [], fail, [], [], []
        self.parties = parties or {}

    def api(self, method, path, body=None, **kw):
        if path.endswith("/thread-members") and method == "GET":
            if self.fail:
                raise RuntimeError("GET -> 403 Missing Access")
            return [{"user_id": u} for u in self.members]
        if path.endswith("/messages/9"):  # 소그룹 첫 글 (대체 경로)
            return {"author": {"id": "1"}, "mentions": [{"id": "2"}]}
        if "/messages" in path and method == "GET":
            return []
        if method == "PUT":
            self.put.append(path.rsplit("/", 1)[1])
            return None
        if method == "DELETE":
            self.deleted.append(path.rsplit("/", 1)[1])
            return None
        if method == "POST":
            self.sent.append(body)
            return {"id": "m"}

    def __enter__(self):
        st = {"raid": {"parties": self.parties, "seq": 0}}
        self.ps = [mock.patch.object(bot, "api", self.api), mock.patch.object(bot, "log", lambda *a: None),
                   mock.patch.object(bot, "load_state", lambda: st)]
        for p in self.ps:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.ps:
            p.stop()


class TagAllTest(unittest.TestCase):
    def test_tags_only_thread_members_without_presser_or_bot(self):
        with Fake(["1", "2", "3", ME]) as f:
            note = cool.tag_all(CFG, "9", "1", ME)
        self.assertEqual(note, "2명을 불렀어요.")
        body = f.sent[0]
        self.assertEqual(body["allowed_mentions"], {"parse": [], "users": ["2", "3"]})  # @everyone·역할 알림 없음
        self.assertIn("<@2> <@3>", body["content"])
        self.assertNotIn("<@1> <@", body["content"])

    def test_non_member_refused_by_default(self):
        with Fake(["2", "3"]) as f:
            self.assertIn("멤버만", cool.tag_all(CFG, "9", "1", ME))
        self.assertEqual(f.sent, [])

    def test_anyone_mode(self):
        cfg = dict(CFG, thread_tools={"who": "anyone"})
        with Fake(["2", "3"]) as f:
            cool.tag_all(cfg, "9", "1", ME)
        self.assertEqual(f.sent[0]["allowed_mentions"]["users"], ["2", "3"])

    def test_alone(self):
        with Fake(["1"]) as f:
            self.assertEqual(cool.tag_all(CFG, "9", "1", ME), "부를 다른 멤버가 없어요.")
        self.assertEqual(f.sent, [])

    def test_chunks_and_cap(self):
        ids = [str(i) for i in range(100, 100 + 80)]
        bodies = cool.tag_bodies("1", ids)
        self.assertEqual(sum(len(b["allowed_mentions"]["users"]) for b in bodies), cool.TAG_MAX)
        self.assertTrue(all(len(b["content"]) < 2000 for b in bodies))
        self.assertTrue(all(b["allowed_mentions"]["parse"] == [] for b in bodies))

    def test_fallback_party_members_when_list_fails(self):
        parties = {"p1": {"raid": "zakum", "members": ["1", "5", "6"], "ch": "9", "parent": "55"}}
        with Fake(fail=True, parties=parties) as f:
            cool.tag_all(CFG, "9", "1", ME)
        self.assertEqual(f.sent[0]["allowed_mentions"]["users"], ["5", "6"])

    def test_fallback_group_post(self):
        with Fake(fail=True) as f:
            cool.tag_all(CFG, "9", "1", ME)
        self.assertEqual(f.sent[0]["allowed_mentions"]["users"], ["2"])


class AddMembersTest(unittest.TestCase):
    def test_adds_new_only(self):
        with Fake(["1", "2"]) as f:
            note = cool.tt_add_members(CFG, "9", "1", ["2", "3", "3", "4"], ME)
        self.assertEqual(f.put, ["3", "4"])
        self.assertIn("<@3> <@4>", note)

    def test_non_member_refused(self):
        with Fake(["2"]) as f:
            self.assertIn("멤버만", cool.tt_add_members(CFG, "9", "1", ["3"], ME))
        self.assertEqual(f.put, [])

    def test_party_thread_points_to_card(self):
        parties = {"p1": {"raid": "zakum", "members": ["1"], "ch": "9", "parent": "55"}}
        with Fake(["1"], parties=parties) as f:
            self.assertIn("인원 추가", cool.tt_add_members(CFG, "9", "1", ["3"], ME))
        self.assertEqual(f.put, [])


class RemoveMembersTest(unittest.TestCase):
    def test_removes_only_current_members(self):
        with Fake(["1", "2", "3"]) as f:
            note = cool.tt_remove_members(CFG, "9", "1", ["2", "2", "8"], ME)
        self.assertEqual(f.deleted, ["2"])
        self.assertIn("<@2>", note)

    def test_non_member_refused(self):
        with Fake(["2"]) as f:
            self.assertIn("멤버만", cool.tt_remove_members(CFG, "9", "1", ["2"], ME))
        self.assertEqual(f.deleted, [])

    def test_nobody_to_remove(self):
        with Fake(["1"]) as f:
            self.assertIn("뺄 사람이 없어요", cool.tt_remove_members(CFG, "9", "1", ["5"], ME))
        self.assertEqual(f.deleted, [])

    def test_party_thread_points_to_card(self):
        parties = {"p1": {"raid": "zakum", "members": ["1", "2"], "ch": "9", "parent": "55"}}
        with Fake(["1", "2"], parties=parties) as f:
            self.assertIn("내 기록 빼기", cool.tt_remove_members(CFG, "9", "1", ["2"], ME))
        self.assertEqual(f.deleted, [])


class ButtonsTest(unittest.TestCase):
    def test_group_and_party_buttons(self):
        rows = cool.group_buttons(CFG)
        self.assertEqual([[c["custom_id"] for c in r["components"]] for r in rows],
                         [["grp:rec", "grp:xd"], ["tt:tag", "tt:add", "tt:del", "tt:dist"]])
        with mock.patch.object(cool, "next_at", lambda cfg, p: 0), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""):
            p = {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "9", "parent": "55"}
            rows = cool.card({}, "p1", p)["components"]
            self.assertNotIn("tt:tag", [c["custom_id"] for r in rows for c in r["components"]])  # 파티 스레드 카드엔 없음
        self.assertTrue(all(len(r["components"]) <= 5 for r in rows))

    def test_conf_default_members(self):
        self.assertEqual(cool.tt_conf({})["who"], "members")
        self.assertEqual(cool.tt_conf({})["parent_ids"], set())


if __name__ == "__main__":
    unittest.main()


class ConfirmTest(unittest.TestCase):
    """[✅ 이 멤버로 확정]: 운영진만, 시트 replace 반영, 멘션은 새로 확정된 사람만 1번."""
    CFG = {"staff_role_ids": ["staff"], "guild_id": "G", "group": {"forum_channel_ids": ["77"]}}

    def run_confirm(self, members, st, res=None, roles=("staff",), by="1"):
        sent, posts = [], []

        def sheet(url, label, names, mode=None):
            sent.append((label, names, mode))
            return res or {"status": "ok", "round": 7, "replaced": True, "matched": names}
        ps = [mock.patch.object(bot, "env_url", lambda n: "https://x"), mock.patch.object(bot, "DRY", False),
              mock.patch.object(bot, "att_names", lambda cfg, ids: ([f"n{u}" for u in ids if u != "9"], 1 if "9" in ids else 0)),
              mock.patch.object(bot, "sheet_post", sheet), mock.patch.object(bot, "notify", lambda *a: None),
              mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None),
              mock.patch.object(bot, "thread_call", lambda tid, m, p, b=None, **k: posts.append(b)),
              mock.patch.object(cool, "thread_member_ids", lambda cfg, tid, me=None: list(members))]
        for p in ps:
            p.start()
        try:
            note = cool.tt_confirm(self.CFG, "T", by, list(roles), "12/20(일)", ME)
        finally:
            for p in ps:
                p.stop()
        return note, sent, posts

    def test_staff_only(self):
        note, sent, _ = self.run_confirm(["1", "2"], {}, roles=())
        self.assertIn("운영진만", note)
        self.assertEqual(sent, [])

    def test_replace_and_ping_new_only(self):
        st = {}
        note, sent, posts = self.run_confirm(["1", "2", "3", "9"], st)
        self.assertEqual(sent, [("12/20(일)", ["n1", "n2", "n3"], "replace")])  # 손님(9) 제외
        self.assertEqual(posts[0]["allowed_mentions"], {"parse": [], "users": ["2", "3", "9"]})  # 누른 사람 빼고
        self.assertIn("손님·용병 1명 제외", note)
        # 멤버를 바꿔 다시 확정: 시트는 다시 맞추고, 멘션은 새로 들어온 4만
        note, sent, posts = self.run_confirm(["1", "2", "4"], st)
        self.assertEqual(sent[0][1], ["n1", "n2", "n4"])
        self.assertEqual(posts[0]["allowed_mentions"]["users"], ["4"])
        # 바뀐 사람이 없으면 멘션 없음
        note, _, posts = self.run_confirm(["1", "2", "4"], st)
        self.assertEqual(posts, [])
        self.assertIn("멘션은 안 보냈어요", note)

    def test_old_sheet_script(self):
        note, _, posts = self.run_confirm(["1", "2"], {}, res={"status": "exists", "round": 7})
        self.assertIn("옛 버전", note)
        self.assertEqual(posts, [])

    def test_labels_and_panel(self):
        labs = cool.confirm_labels(now=1797000000000)  # 2026-12-12 (토) 무렵 KST
        self.assertEqual(len(labs), 3)
        self.assertRegex(labs[1], r"^\d\d/\d\d\([월화수목금토일]\)$")
        ids = [c["custom_id"] for c in cool.tt_panel({})["components"][0]["components"]]
        self.assertEqual(ids[-1], "tt:ok")
        off = cool.tt_panel({"attendance": {"confirm_button": False}})["components"][0]["components"]
        self.assertNotIn("tt:ok", [c["custom_id"] for c in off])

    def test_refresh_old_panels(self):
        old = {"id": "m", "author": {"id": ME},
               "components": [{"components": [{"custom_id": c} for c in ("tt:tag", "tt:add", "tt:del", "tt:dist")]}]}
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path))
            if path.endswith("/threads/active"):
                return {"threads": [{"id": "T", "parent_id": "300"}, {"id": "U", "parent_id": "1"}]}
            if path.endswith("/pins"):
                return [old]
            return {}
        cfg = {"guild_id": "G", "thread_tools": {"panel_parent_ids": ["300"]}}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None):
            self.assertEqual(cool.tt_refresh_panels(cfg, ME), 1)
        self.assertIn(("PATCH", "/channels/T/messages/m"), calls)
        self.assertNotIn(("GET", "/channels/U/pins"), calls)
