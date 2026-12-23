"""백업·복구 스크립트 시험 (서버 대신 임시 폴더에서). 실행: python -m unittest discover -s tests"""
import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
import epilogue_bot as bot  # noqa: E402

BACKUP = os.path.join(ROOT, "deploy", "backup.sh")
RESTORE = os.path.join(ROOT, "deploy", "restore.sh")


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.svc_log = os.path.join(self.d, "svc.log")
        svc = os.path.join(self.d, "fake-systemctl")
        with open(svc, "w") as f:  # sudo systemctl 대신: 받은 명령만 적고 is-active 엔 active
            f.write(f'#!/bin/sh\necho "$@" >> {self.svc_log}\n[ "$1" = is-active ] && echo active\nexit 0\n')
        os.chmod(svc, 0o755)
        self.env = dict(os.environ, EPILOGUE_DATA_DIR=self.d, EPILOGUE_SVC_CMD=svc, BACKUP_RETRY_SEC="0",
                        RESTORE_WAIT_SEC="0", BACKUP_WEBHOOK="", ALERT_WEBHOOK="")
        self.day = date.today().isoformat()

    def put(self, name, data):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def read(self, name):
        with open(os.path.join(self.d, name), encoding="utf-8") as f:
            return json.load(f)

    def run_sh(self, *args):
        return subprocess.run(["bash", *args], env=self.env, capture_output=True, text=True, timeout=60)

class BackupRestoreTest(Base):
    def test_backup_then_restore_by_date(self):
        self.put("state.json", {"raid": {"a": 1}})
        self.put("confess_state.json", {"confess": {"next": 3}})
        self.put("usage_log.json", {"ev": []})
        r = self.run_sh(BACKUP)
        self.assertIn("백업 완료: 3개", r.stdout)
        self.assertIn("서버 밖 사본 꺼짐", r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.d, "backup_last_ok")))
        self.put("state.json", "{깨진 파일")  # 사고: 기록이 깨짐
        r = self.run_sh(RESTORE, self.day)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read("state.json"), {"raid": {"a": 1}})
        self.assertEqual(self.read("confess_state.json"), {"confess": {"next": 3}})
        with open(self.svc_log) as f:
            calls = f.read().split("\n")
        self.assertEqual(calls[0], "stop epilogue-bot")  # 봇을 먼저 끄고
        self.assertIn("start epilogue-bot", calls)       # 다시 켬
        kept = [n for n in os.listdir(os.path.join(self.d, "backups")) if n.startswith("before-restore-")]
        self.assertEqual(len(kept), 3)  # 덮어쓰기 전 기록 보관

    def test_restore_only_state(self):
        self.put("state.json", {"v": 1})
        self.put("confess_state.json", {"v": 1})
        self.run_sh(BACKUP)
        self.put("state.json", {"v": 2})
        self.put("confess_state.json", {"v": 2})
        r = self.run_sh(RESTORE, self.day, "state")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.read("state.json"), {"v": 1})
        self.assertEqual(self.read("confess_state.json"), {"v": 2})

    def test_broken_file_is_not_kept_as_backup(self):
        self.put("state.json", "{깨진 파일")
        r = self.run_sh(BACKUP)
        self.assertIn("백업 실패: state.json", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.d, "backups", f"state-{self.day}.json")))

    def test_old_unchanged_file_backup_is_not_cleaned_right_away(self):
        self.put("confess_state.json", {"v": 1})
        old = time.time() - 30 * 86400  # 한 달 동안 안 바뀐 대숲 기록
        os.utime(os.path.join(self.d, "confess_state.json"), (old, old))
        self.run_sh(BACKUP)
        self.assertTrue(os.path.exists(os.path.join(self.d, "backups", f"confess_state-{self.day}.json")))

    def test_restore_from_downloaded_gz_file(self):
        self.put("state.json", {"v": "now"})
        src = os.path.join(tempfile.mkdtemp(), "state-2026-12-19.json.gz")
        with gzip.open(src, "wt", encoding="utf-8") as f:
            json.dump({"v": "from-discord"}, f)
        r = self.run_sh(RESTORE, src)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.read("state.json"), {"v": "from-discord"})

    def test_restore_refuses_broken_source_and_keeps_bot_running(self):
        self.put("state.json", {"v": "now"})
        os.makedirs(os.path.join(self.d, "backups"))
        self.put(f"backups/state-{self.day}.json", "{깨짐")
        r = self.run_sh(RESTORE, self.day)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.read("state.json"), {"v": "now"})
        self.assertFalse(os.path.exists(self.svc_log))  # 봇을 끄지도 않음

    def test_list(self):
        self.put("state.json", {"v": 1})
        self.run_sh(BACKUP)
        r = self.run_sh(RESTORE, "list")
        self.assertIn("state.json: 정상", r.stdout)
        self.assertIn(f"{self.day}: state", r.stdout)


class OffsiteFallbackTest(Base):
    """BACKUP_WEBHOOK 이 없으면 운영진 전용으로 확인된 고장 알림 채널에만 보냄."""

    def backup(self, check, **env):
        sent = os.path.join(self.d, "curl.log")
        curl = os.path.join(self.d, "curl")
        with open(curl, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {sent}\ncat {self.d}/backups/.offsite-*.tmp >> {sent} 2>/dev/null\nexit 0\n')
        os.chmod(curl, 0o755)
        self.env.update(PATH=self.d + os.pathsep + os.environ["PATH"], PRIVATE_CHECK_CMD=check,
                        ALERT_WEBHOOK="https://alert", **env)
        self.put("state.json", {"v": 1, "confess": {"entries": {"1": {"uid": "SECRET-AUTHOR"}}}})
        self.run_sh(BACKUP)
        self.assertEqual([n for n in os.listdir(os.path.join(self.d, "backups")) if n.startswith(".offsite")], [])
        if not os.path.exists(sent):
            return ""
        with open(sent) as f:
            text = f.read()
        os.remove(sent)
        return text

    def test_private_alert_channel_gets_file(self):
        out = self.backup("true")
        self.assertIn("state-", out)
        self.assertIn('{"v": 1}', out)
        self.assertNotIn("SECRET-AUTHOR", out)  # 대숲 작성자는 서버 밖으로 나가면 안 됨
        self.assertIn("https://alert", out)

    def test_public_channel_gets_one_warning_and_no_file(self):
        first = self.backup("false")
        self.assertNotIn("file=@", first)
        self.assertIn("백업하지 않았어요", first)
        self.assertEqual(self.backup("false"), "")

    def test_explicit_backup_webhook_wins(self):
        self.assertIn("https://backup", self.backup("true", BACKUP_WEBHOOK="https://backup"))

    def test_explicit_backup_webhook_is_checked_too(self):
        self.assertNotIn("file=@", self.backup("false", BACKUP_WEBHOOK="https://backup"))


class PrivateChannelTest(unittest.TestCase):
    def test_is_private(self):
        sys.path.insert(0, os.path.join(ROOT, "deploy"))
        import channel_is_private as p
        roles = [{"id": "9", "managed": True}]

        def ch(*rows):
            return {"permission_overwrites": [{"id": i, "type": int(i.startswith("u")), "allow": a, "deny": d}
                                              for i, a, d in rows]}

        hidden = ("1", "0", str(p.VIEW))
        members = {"u1": {"roles": ["5"]}, "u2": {"roles": ["7"]}, "u3": {"roles": [], "user": {"bot": True}}}
        ok = lambda c: p.is_private(c, roles, {"5"}, "1", members.__getitem__)
        self.assertTrue(ok(ch(hidden, ("5", str(p.VIEW), "0"), ("9", str(p.VIEW), "0"))))
        self.assertFalse(ok(ch()))
        self.assertFalse(ok(ch(hidden, ("7", str(p.VIEW), "0"))))
        self.assertTrue(ok(ch(hidden, ("u1", str(p.VIEW), "0"), ("u3", str(p.VIEW), "0"))))
        self.assertFalse(ok(ch(hidden, ("u2", str(p.VIEW), "0"))))  # 운영진 아닌 사람에게 따로 열어 둔 경우


class SaveStateAtomicTest(unittest.TestCase):
    def test_save_replaces_whole_file(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "state.json")
        with mock.patch.object(bot, "STATE_PATH", p), mock.patch.object(bot, "DRY", False):
            bot.save_state({"a": 1})
            self.assertEqual(bot.load_state(), {"a": 1})
            self.assertEqual(os.listdir(d), ["state.json"])  # 임시 파일이 남지 않음


if __name__ == "__main__":
    unittest.main()
