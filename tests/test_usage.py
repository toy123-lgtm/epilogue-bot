"""사용 기록 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_usage as usage  # noqa: E402

CFG = {"owner_user_ids": ["1"]}


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p = mock.patch.object(bot, "STATE_PATH", os.path.join(self.tmp, "state.json"))
        self.d = mock.patch.object(bot, "DRY", False)
        self.p.start(), self.d.start()

    def tearDown(self):
        self.p.stop(), self.d.stop()

    def test_key_of(self):
        self.assertEqual(usage.key_of("raid:pick:zakum"), "raid:pick")
        self.assertEqual(usage.key_of("dist:3"), "dist")
        self.assertEqual(usage.key_of("tt:tag"), "tt:tag")

    def test_owner_only(self):
        self.assertTrue(usage.is_owner(CFG, 1))
        self.assertFalse(usage.is_owner(CFG, 2))
        self.assertTrue(usage.is_owner({"confess": {"lookup_user_ids": ["5"]}}, "5"))

    def test_report_lists_used_and_unused(self):
        usage.add("cmd:달력", "7", now=1_000_000_000_000)
        usage.add("dist", "7", "<@8> 몫 ✅ 지급 체크 (분배글 <#9>)", now=1_000_000_000_000)
        now = 1_000_000_000_000 + 3600_000
        s = usage.report(CFG, "요약", 14, now)
        self.assertIn("/달력 — 1회·1명", s)
        self.assertIn("안 쓰인 것", s)
        self.assertNotIn("/달력", usage.report(CFG, "미사용", 14, now))
        self.assertIn("<@7> → <@8>", usage.report(CFG, "분배표", 14, now))
        self.assertIn("<@7> 2회", usage.report(CFG, "사람별", 14, now))

    def test_empty(self):
        self.assertIn("아직 사용 기록이 없어요", usage.report(CFG, "요약"))


if __name__ == "__main__":
    unittest.main()
