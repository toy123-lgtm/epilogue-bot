import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402

CH = [{"id": "1", "type": 0, "name": "📅｜혼테일-일정-투표"}, {"id": "2", "type": 0, "name": "혼테일-일정-투표-로그"},
      {"id": "3", "type": 2, "name": "혼테일 일정 투표"}]


def find(poll):
    with mock.patch.object(bot, "api", return_value=CH):
        return bot.poll_channel({"guild_id": "9", "poll": poll})


class T(unittest.TestCase):
    def test_id_wins(self):
        self.assertEqual(find({"channel_id": 55, "channel_name": "x"}), "55")

    def test_emoji_hyphen_name(self):
        self.assertEqual(find({"channel_name": "혼테일 일정 투표"}), "1")

    def test_missing_raises(self):
        with self.assertRaises(RuntimeError):
            find({"channel_name": "없는채널"})


if __name__ == "__main__":
    unittest.main()
