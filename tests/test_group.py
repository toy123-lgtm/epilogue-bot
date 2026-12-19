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

    def test_fixed_raid_and_extra(self):
        t = self.live.new_pick("1", [], "rec", "zakum")
        rows = self.comps(t)
        self.assertEqual([c["custom_id"] for r in rows[1:] for c in r["components"]], [f"gp:go:{t}:zakum"])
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
        with mock.patch.object(bot, "thread_call", fake):
            self.assertTrue(cool.tt_post_panel({}, "t1"))
        self.assertEqual(calls, [("POST", "/channels/t1/messages"), ("PUT", "/channels/t1/pins/m1")])

    def test_pin_failure_keeps_panel(self):
        def fake(tid, method, path, body=None, **kw):
            if method == "PUT":
                raise RuntimeError("50013 Missing Permissions")
            return {"id": "m1"}
        with mock.patch.object(bot, "thread_call", fake):
            self.assertTrue(cool.tt_post_panel({}, "t1"))
