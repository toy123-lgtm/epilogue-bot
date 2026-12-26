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

    def party(self, **kw):
        p = {"raid": "zakum", "members": ["1", "2", "3"], "by": "1", "subs": ["2"], "ch": "9", "parent": "55", "msg": "m"}
        p.update(kw)
        return {"p1": p}

    def run_remove(self, parties, uid, ids, roles=None, thread=("1", "2", "3")):
        with Fake(list(thread), parties=parties) as f, mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "save_state", lambda s: None), mock.patch.object(cool, "refresh_board", lambda *a, **k: None), \
                mock.patch.object(cool, "_edit_card", lambda *a, **k: None):
            return cool.tt_remove_members(dict(CFG, staff_role_ids=["S"]), "9", uid, ids, ME, roles), f

    def test_party_thread_removes_from_record_and_thread(self):
        parties = self.party()
        note, f = self.run_remove(parties, "1", ["2"])
        self.assertIn("뺐어요", note)
        self.assertEqual(parties["p1"]["members"], ["1", "3"])  # 기록(쿨타임·카드)에서도 빠짐
        self.assertEqual(parties["p1"]["out"], ["2"])
        self.assertEqual(parties["p1"]["subs"], [])
        self.assertEqual(f.deleted, ["2"])  # 스레드에서도

    def test_party_cannot_remove_everyone(self):
        parties = self.party(members=["1", "2"])
        note, f = self.run_remove(parties, "1", ["1", "2"])
        self.assertIn("모두 뺄 수는", note)
        self.assertEqual(parties["p1"]["members"], ["1", "2"])
        self.assertEqual(f.deleted, [])

    def test_party_permissions(self):  # 파티원·운영진만 (스레드에 수동으로 들어온 사람 X)
        parties = self.party()
        note, f = self.run_remove(parties, "9", ["2"], thread=("1", "2", "3", "9"))
        self.assertIn("만 뺄 수", note)
        self.assertEqual(parties["p1"]["members"], ["1", "2", "3"])
        note, f = self.run_remove(parties, "9", ["2"], roles=["S"], thread=("1", "2", "3"))  # 스레드 밖 운영진
        self.assertIn("뺐어요", note)

    def test_party_removed_recorder_loses_credit_and_skipped_reported(self):
        parties = self.party()
        note, f = self.run_remove(parties, "2", ["1", "7"])
        self.assertEqual(parties["p1"]["by"], "2")
        self.assertIn("파티원이 아니라 건너뛰었어요", note)
        self.assertIn("<@7>", note)

    def test_party_member_ids_from_record(self):
        parties = self.party(members=["1", "2"])
        with Fake([], parties=parties):
            self.assertEqual(cool.party_member_ids("9"), ["1", "2"])
            self.assertIsNone(cool.party_member_ids("77"))


class ButtonsTest(unittest.TestCase):
    def test_group_and_party_buttons(self):
        rows = cool.group_buttons(CFG)
        self.assertEqual([[c["custom_id"] for c in r["components"]] for r in rows],
                         [["grp:rec", "grp:xd"], ["tt:tag", "tt:add", "tt:del", "tt:dist"]])
        with mock.patch.object(cool, "next_at", lambda cfg, p: 0), mock.patch.object(cool, "label", lambda c, k: k), \
                mock.patch.object(cool, "_who", lambda *a, **k: ""):
            p = {"raid": "zakum", "at": 0, "members": ["1"], "by": "1", "ch": "9", "parent": "55"}
            rows = cool.card({}, "p1", p)["components"]
            ids = [c["custom_id"] for r in rows for c in r["components"]]
            self.assertNotIn("tt:tag", ids)  # 토이 12/26: 📣는 채팅이 쌓이면 맨 아래 줄로 따라와서 카드에서 뺌
            self.assertIn("raid:mem:p1", ids)  # 인원 추가·빼기를 하나로
            self.assertNotIn("tt:del", ids)
            room = cool.card({}, "p1", dict(p, room=True))["components"]
            self.assertNotIn("tt:tag", [c["custom_id"] for r in room for c in r["components"]])  # 대화방엔 버튼 줄에 이미 있음
        self.assertTrue(all(len(r["components"]) <= 5 for r in rows))

    def test_conf_default_members(self):
        self.assertEqual(cool.tt_conf({})["who"], "members")
        self.assertEqual(cool.tt_conf({})["parent_ids"], set())


if __name__ == "__main__":
    unittest.main()

