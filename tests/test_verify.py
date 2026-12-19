import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402

CFG = {"guild_id": "1", "verify_channel_id": "9", "staff_role_ids": ["staff"],
       "emoji_roles": {"✅": {"add": "guild"}}, "auto_reactions": ["✅"]}


def msg(mid, count, me=True):
    return {"id": mid, "author": {"id": "u" + mid, "username": "n"}, "type": 0,
            "reactions": [{"emoji": {"name": "✅"}, "count": count, "me": me}]}


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.msgs, self.calls = [], []
        for name, val in (("api", self.api), ("notify", lambda c, t: None), ("DRY", False),
                          ("VERIFY_SEEN", {}), ("VERIFY_SEEN_AT", [10 ** 12])):
            p = mock.patch.object(bot, name, val)
            p.start()
            self.addCleanup(p.stop)

    def api(self, method, path, body=None, reason=None):
        self.calls.append((method, path))
        if path.startswith("/channels/9/messages?"):
            return self.msgs
        if "/reactions/" in path and method == "GET":
            return [{"id": "boss"}]
        if path.startswith("/guilds/1/members/"):
            return {"roles": ["staff"] if path.endswith("boss") else []}
        return None

    def reaction_gets(self):
        return [c for c in self.calls if c[0] == "GET" and "/reactions/" in c[1]]

    def test_bot_only_reaction_is_not_looked_up(self):
        self.msgs = [msg("100", 1)]
        bot.verify(CFG)
        self.assertEqual(self.reaction_gets(), [])

    def test_unchanged_reactions_checked_once(self):
        self.msgs = [msg("100", 2)]
        bot.verify(CFG)
        self.assertEqual(len(self.reaction_gets()), 1)
        self.assertIn(("PUT", "/guilds/1/members/u100/roles/guild"), self.calls)
        self.calls.clear()
        bot.verify(CFG)  # 반응 그대로 → 다시 조회 안 함
        self.assertEqual(self.reaction_gets(), [])
        self.msgs = [msg("100", 3)]
        bot.verify(CFG)  # 반응이 바뀌면 다시 확인
        self.assertEqual(len(self.reaction_gets()), 1)


if __name__ == "__main__":
    unittest.main()
