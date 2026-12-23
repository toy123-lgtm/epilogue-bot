"""비밀값 입력 스크립트 시험 (서버 대신 임시 파일에서). 실행: python -m unittest discover -s tests"""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "deploy", "set-secrets.sh")


class SetSecretsTest(unittest.TestCase):
    def run_script(self, typed, **extra):
        with tempfile.TemporaryDirectory() as d:
            env_file, sudo = os.path.join(d, "env"), os.path.join(d, "sudo")
            with open(env_file, "w") as f:
                f.write("DISCORD_TOKEN=t\nALERT_WEBHOOK=a\nSHEET_WEBHOOK=s?key=1\nBACKUP_WEBHOOK=b\n")
            with open(sudo, "w") as f:
                f.write('#!/bin/sh\nexec "$@"\n')
            os.chmod(sudo, 0o755)
            with open(SCRIPT, encoding="utf-8") as f:
                code = f.read().replace("F=/etc/epilogue-bot.env", "F=" + env_file)
            env = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], TERM="xterm", **extra)
            subprocess.run(["bash", "-c", code], input=typed, env=env, capture_output=True, text=True, check=True)
            with open(env_file) as f:
                return f.read().splitlines()[2:]

    def test_blank_keeps_every_value(self):
        want = ["DISCORD_TOKEN=t", "ALERT_WEBHOOK=a", "SHEET_WEBHOOK=s?key=1", "BACKUP_WEBHOOK=b"]
        self.assertEqual(self.run_script("\n\n\n\n"), want)
        self.assertEqual(self.run_script("\n\n\n\n", SHOW="1"), want)

    def test_new_value_replaces_only_its_own(self):
        self.assertEqual(self.run_script("new\n\n\n\n")[0], "DISCORD_TOKEN=new")
        self.assertEqual(self.run_script("\n\n\nhttps://x/y\n")[3], "BACKUP_WEBHOOK=https://x/y")


if __name__ == "__main__":
    unittest.main()
