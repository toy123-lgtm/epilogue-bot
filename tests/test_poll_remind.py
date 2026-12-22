import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402

POLL = {"id": "10", "poll": {"expiry": "2999-01-01T08:00:00+00:00",
                             "answers": [{"answer_id": 1}, {"answer_id": 2}]}}


def fake_api(posts, users):
    def f(method, path, body=None, *a, **k):
        if method == "POST":
            posts.append(body)
            return {"id": "99"}
        if "/answers/" in path:
            n = path.split("/answers/")[1].split("?")[0]
            return {"users": users[n]}
        return POLL
    return f


class T(unittest.TestCase):
    def run_remind(self, state, cfg=None):
        posts, saved = [], {}
        users = {"1": [{"id": "a"}, {"id": "b"}, {"id": "bot", "bot": True}], "2": [{"id": "b"}, {"id": "c"}]}
        with mock.patch.object(bot, "api", fake_api(posts, users)), \
             mock.patch.object(bot, "load_state", lambda: dict(state, **saved)), \
             mock.patch.object(bot, "save_state", lambda s: saved.update(s)), \
             mock.patch.object(bot, "DRY", False):
            bot.poll_remind(cfg or {})
        return posts, saved

    def test_posts_reply_once_with_unique_count_and_no_mentions(self):
        posts, saved = self.run_remind({"poll_message": {"channel_id": "5", "id": "10"}})
        self.assertEqual(len(posts), 1)
        self.assertIn("3명", posts[0]["content"])
        self.assertEqual(posts[0]["allowed_mentions"], {"parse": []})
        self.assertEqual(posts[0]["message_reference"]["message_id"], "10")
        self.assertEqual(saved["poll_remind_for"], "10")

    def test_role_mention_only_when_configured(self):
        cfg = {"poll": {"mention_role_id": "77"}}
        posts, _ = self.run_remind({"poll_message": {"channel_id": "5", "id": "10"}}, cfg)
        self.assertTrue(posts[0]["content"].startswith("<@&77> "))
        self.assertEqual(posts[0]["allowed_mentions"], {"parse": [], "roles": ["77"]})
        cfg["poll_remind"] = {"mention_role": False}
        posts, _ = self.run_remind({"poll_message": {"channel_id": "5", "id": "10"}}, cfg)
        self.assertEqual(posts[0]["allowed_mentions"], {"parse": []})

    def test_skips_if_already_reminded(self):
        posts, _ = self.run_remind({"poll_message": {"channel_id": "5", "id": "10"}, "poll_remind_for": "10"})
        self.assertEqual(posts, [])


if __name__ == "__main__":
    unittest.main()
