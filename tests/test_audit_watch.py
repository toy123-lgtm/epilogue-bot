"""서버 설정 변경 감시 시험 (디스코드 대신 가짜 응답). 실행: python -m unittest discover -s tests"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
import epilogue_audit_watch as watch  # noqa: E402

CONFIG = os.path.join(ROOT, "epilogue_config.json")
with open(CONFIG, encoding="utf-8") as f:
    LOG_ID = json.load(f)["log_channel_id"]


def sid(hours_ago, n=0):
    return str((int(time.time() * 1000 - hours_ago * 3600000) - watch.EPOCH << 22) + n)


class AuditWatchTest(unittest.TestCase):
    def run_watch(self, entries, posted=(), dry="false", users=()):
        sent = []

        def call(_self, method, path, body=None):
            if method == "POST":
                sent.append((path, body))
            elif "/audit-logs" in path:
                return {"audit_log_entries": entries, "users": [{"id": "1", "username": "toy"}, *users]}
            elif path.endswith("/channels"):
                return [{"id": LOG_ID, "name": "로그", "type": 0}]
            elif path.endswith("/roles"):
                return [{"id": "77", "name": "길드원"}]
            else:
                return [{"embeds": [{"footer": {"text": "audit:" + i}}]} for i in posted]

        with mock.patch.object(watch.Discord, "call", call), mock.patch.object(watch.time, "sleep"), \
                mock.patch.object(sys, "argv", ["x", CONFIG]), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.dict(os.environ, {"DISCORD_TOKEN": "t", "DRY_RUN": dry}):
            watch.main()
        return sent

    def role_deleted(self, hours_ago=1, user="1"):
        return {"id": sid(hours_ago), "action_type": 32, "user_id": user, "target_id": "77", "changes": []}

    def test_risky_change_posted_without_ping(self):
        e = self.role_deleted()
        [(path, body)] = self.run_watch([e])
        self.assertEqual(path, f"/channels/{LOG_ID}/messages")
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertIn("길드원", body["embeds"][0]["description"])
        self.assertEqual(body["embeds"][0]["footer"]["text"], "audit:" + e["id"])

    def test_skips_posted_old_bot_and_harmless(self):
        done = self.role_deleted()
        harmless = {"id": sid(1, 5), "action_type": 10, "user_id": "1", "target_id": "5", "changes": []}
        entries = [done, harmless, self.role_deleted(2, user="9"), self.role_deleted(30)]
        self.assertEqual(self.run_watch(entries, [done["id"]], users=[{"id": "9", "username": "b", "bot": True}]), [])

    def test_dry_run_posts_nothing(self):
        self.assertEqual(self.run_watch([self.role_deleted()], dry="true"), [])

    def test_wrapper_alerts_once_after_three_failures(self):
        with tempfile.TemporaryDirectory() as d:
            def run(cmd):
                env = dict(os.environ, EPILOGUE_DATA_DIR=d, AUDIT_WATCH_CMD=cmd, ALERT_WEBHOOK="")
                return subprocess.run(["bash", os.path.join(ROOT, "deploy", "audit-watch.sh")],
                                      env=env, capture_output=True, text=True, check=True).stdout
            self.assertEqual(["실패" in run("false") for _ in range(5)], [False, False, True, False, False])
            self.assertFalse(os.path.exists(os.path.join(d, "audit_watch_ok")))
            self.assertIn("다시 정상", run("true"))
            self.assertEqual(run("true"), "")
            self.assertTrue(os.path.exists(os.path.join(d, "audit_watch_ok")))


if __name__ == "__main__":
    unittest.main()
