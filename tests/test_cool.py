"""레이드 입장 쿨타임 알림 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

KST = timezone(timedelta(hours=9))
H = 3600 * 1000


def ms(y, mo, d, h, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=KST).timestamp() * 1000)


class ParseTest(unittest.TestCase):
    NOW = ms(2026, 12, 8, 22, 0)  # 화 22:00

    def test_forms(self):
        p = lambda s: cool.parse_at(s, self.NOW)  # noqa: E731
        self.assertEqual(p(""), self.NOW)
        self.assertEqual(p("21:30"), ms(2026, 12, 8, 21, 30))
        self.assertEqual(p("23:00"), ms(2026, 12, 7, 23, 0))  # 아직 안 됨 → 어제
        self.assertEqual(p("어제 21:30"), ms(2026, 12, 7, 21, 30))
        self.assertEqual(p("오후 9시"), ms(2026, 12, 8, 21, 0))
        self.assertEqual(p("12/6 20:10"), ms(2026, 12, 6, 20, 10))
        self.assertEqual(p("30분전"), self.NOW - 30 * 60000)
        self.assertEqual(p("2시간 전"), self.NOW - 2 * H)
        self.assertIsNone(p("아무거나"))
        self.assertIsNone(p("11/20 20:00"))  # 8일 넘게 지남
        self.assertIsNone(p("25:00"))


class CoolTest(unittest.TestCase):
    def setUp(self):
        fd, self.state = tempfile.mkstemp()
        os.close(fd)
        os.remove(self.state)
        self.calls = []

        def api(method, path, body=None, reason=None):
            self.calls.append((method, path, body))
            if path == "/users/@me/channels":
                if body["recipient_id"] == "closed":
                    raise RuntimeError("POST /users/@me/channels -> 403 b'{\"code\": 50007}'")
                return {"id": "dm" + body["recipient_id"]}
            return {"id": "m1"}
        for name, val in (("api", api), ("STATE_PATH", self.state), ("DRY", False)):
            p = mock.patch.object(bot, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.cfg = {"guild_id": "1", "cooldown": {"fallback_channel_id": "777"}}

    def tearDown(self):
        if os.path.exists(self.state):
            os.remove(self.state)

    def posts(self):
        return [(p, b) for m, p, b in self.calls if m == "POST" and p.endswith("/messages")]

    def test_record_remind_once_then_chain(self):
        t0 = ms(2026, 12, 8, 21, 30)
        msg = cool.record(self.cfg, "5", "zakum", "", now_ms=t0)
        self.assertIn("12/15(화) 21:30", msg)
        self.assertEqual(cool.due(self.cfg, t0 + 167 * H), 0)
        self.assertEqual(cool.due(self.cfg, t0 + 168 * H + 60000), 1)
        (path, body), = self.posts()
        self.assertEqual(path, "/channels/dm5/messages")
        self.assertIn("자쿰", body["content"])
        self.assertEqual(body["components"][0]["components"][0]["custom_id"], "cool:in:zakum")
        self.assertEqual(cool.due(self.cfg, t0 + 169 * H), 0)  # 한 번만
        self.assertIn("지금 입장 가능", cool.listing(self.cfg, "5", t0 + 169 * H))
        # 알림의 '방금 입장함' → 다음 주 예약
        t1 = t0 + 170 * H
        cool.record(self.cfg, "5", "zakum", "", now_ms=t1)
        self.assertEqual(cool.due(self.cfg, t1 + 168 * H), 1)

    def test_snooze_and_stop(self):
        t0 = ms(2026, 12, 8, 21, 30)
        cool.record(self.cfg, "5", "toad", "", now_ms=t0)
        due = t0 + 168 * H
        cool.due(self.cfg, due)
        cool.snooze(self.cfg, "5", "toad", now_ms=due)
        self.assertEqual(cool.due(self.cfg, due + 30 * 60000), 0)
        self.assertEqual(cool.due(self.cfg, due + 61 * 60000), 1)
        cool.cancel(self.cfg, "5", "toad")
        self.assertIn("기록된 입장이 없어요", cool.listing(self.cfg, "5"))

    def test_dm_closed_falls_back_to_channel_mention(self):
        t0 = ms(2026, 12, 8, 21, 30)
        cool.record(self.cfg, "closed", "zakum", "", now_ms=t0)
        cool.due(self.cfg, t0 + 168 * H)
        (path, body), = self.posts()
        self.assertEqual(path, "/channels/777/messages")
        self.assertTrue(body["content"].startswith("<@closed>"))
        self.assertEqual(body["allowed_mentions"], {"users": ["closed"]})

    def test_independent_per_person_and_raid(self):
        t0 = ms(2026, 12, 8, 21, 30)
        cool.record(self.cfg, "5", "zakum", "", now_ms=t0)
        cool.record(self.cfg, "5", "cwk", "", now_ms=t0 + 26 * H)
        cool.record(self.cfg, "6", "zakum", "", now_ms=t0 + 3 * H)
        self.assertEqual(cool.due(self.cfg, t0 + 168 * H + 1), 1)
        self.assertEqual(cool.due(self.cfg, t0 + 171 * H + 1), 1)
        self.assertEqual(cool.due(self.cfg, t0 + 194 * H + 1), 1)

    def test_skip_stale_after_downtime(self):
        t0 = ms(2026, 12, 8, 21, 30)
        cool.record(self.cfg, "5", "zakum", "", now_ms=t0)
        self.assertEqual(cool.due(self.cfg, t0 + 168 * H + 13 * H), 0)
        self.assertEqual(self.posts(), [])

    def test_panel_buttons(self):
        p = cool.panel(self.cfg)
        ids = [b["custom_id"] for row in p["components"] for b in row["components"]]
        self.assertEqual(ids[-1], "cool:list")
        self.assertIn("cool:in:horntail", ids)
        self.assertTrue(all(len(r["components"]) <= 5 for r in p["components"]))


if __name__ == "__main__":
    unittest.main()
