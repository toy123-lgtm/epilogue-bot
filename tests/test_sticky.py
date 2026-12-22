"""📣 줄 맨 아래로 다시 올리기 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

ME = "999"


def sticky(mid):
    return {"id": mid, "author": {"id": ME}, "components": cool.sticky_body()["components"]}


def human(mid):
    return {"id": mid, "author": {"id": "1"}, "content": "hi"}


class StickyTest(unittest.TestCase):
    def run_with(self, msgs):
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            return msgs if method == "GET" else {"id": "new"}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "DRY", False):
            return cool.sticky_repost({}, "9", ME), calls

    def test_reposts_and_deletes_old(self):
        card = {"id": "c", "author": {"id": ME},  # 카드·고정 버튼 메시지(tt:tag)는 지우지 않음
                "components": [{"type": 1, "components": [{"type": 2, "custom_id": "tt:tag"}]}]}
        ok, calls = self.run_with([human("3"), human("2"), sticky("1"), card])
        self.assertTrue(ok)
        post = [c for c in calls if c[0] == "POST"]
        self.assertEqual(len(post), 1)
        body = post[0][2]
        self.assertEqual(body["flags"], cool.SILENT)  # 알림 없음
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertEqual([c[1] for c in calls if c[0] == "DELETE"], ["/channels/9/messages/1"])

    def test_already_at_bottom(self):
        ok, calls = self.run_with([sticky("5"), human("4")])
        self.assertFalse(ok)
        self.assertEqual([c[0] for c in calls], ["GET"])

    def test_other_bot_sticky_not_deleted(self):
        other = dict(sticky("1"), author={"id": "123"})
        _, calls = self.run_with([human("2"), other])
        self.assertEqual([c for c in calls if c[0] == "DELETE"], [])

    def test_conf(self):
        self.assertEqual(cool.sticky_after({}), 5)
        self.assertEqual(cool.sticky_after({"thread_tools": {"sticky_after": 0}}), 0)
        cfg = {"thread_tools": {"panel_parent_ids": ["7"]}, "group": {"record_channel_id": "8", "private_channel_id": "7"}}
        self.assertEqual(cool.sticky_parents(cfg), {"7", "8"})


if __name__ == "__main__":
    unittest.main()


class StickyAllTest(unittest.TestCase):
    def test_only_matching_parents(self):
        cfg = {"guild_id": "g", "group": {"record_channel_id": "8"}}
        threads = {"threads": [{"id": "1", "parent_id": "8"}, {"id": "2", "parent_id": "99"}, {"id": "3", "parent_id": "8"}]}
        done = []

        def api(method, path, body=None, **kw):
            return threads if path.endswith("/threads/active") else None
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "log", lambda *a: None), \
                mock.patch.object(bot, "DRY", False), \
                mock.patch.object(cool, "sticky_repost", lambda c, tid, me: done.append(tid) or tid != "3"):
            self.assertEqual(cool.sticky_all(cfg, ME), 1)
        self.assertEqual(done, ["1", "3"])
