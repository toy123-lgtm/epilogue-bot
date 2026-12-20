"""혼테일 출발 알림의 [✅ 이 멤버로 확정]·비공개 대화 버튼 줄 갱신 테스트. 실행: python -m unittest discover -s tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_bot as bot  # noqa: E402
import epilogue_cool as cool  # noqa: E402

CFG = {"staff_role_ids": ["staff"], "guild_id": "G"}


def item(**kw):
    x = {"date": "2026-12-20", "day": "일", "depart": 20, "ids": ["1", "2", "3"], "done": True,
         "remind_ch": "CH", "att_map": {"가나": "1", "다라": "2"}}
    x.update(kw)
    return x


class HorntailConfirmTest(unittest.TestCase):
    def run_confirm(self, st, text, roles=("staff",), res=None, by="1"):
        sent, posts = [], []

        def sheet(url, label, names, mode=None):
            sent.append((label, names, mode))
            return res or {"status": "ok", "round": 8, "replaced": True, "matched": names}

        def api(method, path, body=None, **kw):
            posts.append((path, body))
            return {}
        ps = [mock.patch.object(bot, "env_url", lambda n: "https://x"), mock.patch.object(bot, "DRY", False),
              mock.patch.object(bot, "sheet_post", sheet), mock.patch.object(bot, "notify", lambda *a: None),
              mock.patch.object(bot, "load_state", lambda: st), mock.patch.object(bot, "save_state", lambda s: None),
              mock.patch.object(bot, "api", api),
              mock.patch.object(bot, "resolve_names", lambda cfg, names: (["4"] if "마바" in names else [], []))]
        for p in ps:
            p.start()
        try:
            return bot.hc_confirm(CFG, "2026-12-20", by, list(roles), text), sent, posts
        finally:
            for p in ps:
                p.stop()

    def test_prefill_from_voters_then_confirmed(self):
        st = {"remind": {"items": [item()]}}
        with mock.patch.object(bot, "load_state", lambda: st):
            self.assertEqual(bot.hc_prefill("2026-12-20"), ("12/20(일) 20시 확정 명단", "가나\n다라"))
            self.assertEqual(bot.hc_prefill("2026-12-19"), (None, ""))

    def test_staff_only(self):
        note, sent, _ = self.run_confirm({"remind": {"items": [item()]}}, "가나", roles=())
        self.assertIn("운영진만", note)
        self.assertEqual(sent, [])

    def test_replace_ping_once_and_block_auto(self):
        st = {"remind": {"items": [item()]}}
        note, sent, posts = self.run_confirm(st, "가나\n다라\n마바\n")
        self.assertEqual(sent, [("12/20(일)", ["가나", "다라", "마바"], "replace")])
        self.assertEqual(posts[0][0], "/channels/CH/messages")
        self.assertEqual(posts[0][1]["allowed_mentions"], {"parse": [], "users": ["2", "4"]})  # 누른 사람(1) 빼고
        x = st["remind"]["items"][0]
        self.assertTrue(x["att"] and x["confirmed"])  # 출발 1시간 뒤 자동 반영이 덮어쓰지 않음
        # 파티가 바뀌어 다시 확정: 시트는 다시 맞추고 멘션은 새 사람만, 입력창엔 지난 확정 명단
        note, sent, posts = self.run_confirm(st, "가나, 마바")
        self.assertEqual(sent[0][1], ["가나", "마바"])
        self.assertEqual(posts, [])
        self.assertIn("멘션은 안 보냈어요", note)
        with mock.patch.object(bot, "load_state", lambda: st):
            self.assertEqual(bot.hc_prefill("2026-12-20")[1], "가나\n마바")

    def test_old_sheet_script(self):
        note, _, posts = self.run_confirm({"remind": {"items": [item()]}}, "가나", res={"status": "exists"})
        self.assertIn("옛 버전", note)
        self.assertEqual(posts, [])

    def test_attendance_skips_confirmed(self):
        st = {"remind": {"items": [item(att=True, confirmed=True)]}}
        with mock.patch.object(bot, "env_url", lambda n: "https://x"), \
                mock.patch.object(bot, "load_state", lambda: st), \
                mock.patch.object(bot, "sheet_post", lambda *a, **k: self.fail("덮어쓰면 안 됨")):
            bot.attendance(CFG)

    def test_remind_has_button(self):
        self.assertEqual(bot.hc_buttons(item())[0]["components"][0]["custom_id"], "hc:ok:2026-12-20")


class RefreshPanelsTest(unittest.TestCase):
    def test_refresh_old_panels(self):
        old = {"id": "m", "author": {"id": "999"},
               "components": [{"components": [{"custom_id": c} for c in ("tt:tag", "tt:add", "tt:del", "tt:dist", "tt:ok")]}]}
        calls = []

        def api(method, path, body=None, **kw):
            calls.append((method, path, body))
            if path.endswith("/threads/active"):
                return {"threads": [{"id": "T", "parent_id": "300"}, {"id": "U", "parent_id": "1"}]}
            if path.endswith("/pins"):
                return [old]
            return {}
        cfg = {"guild_id": "G", "thread_tools": {"panel_parent_ids": ["300"]}}
        with mock.patch.object(bot, "api", api), mock.patch.object(bot, "DRY", False), \
                mock.patch.object(bot, "log", lambda *a: None):
            self.assertEqual(cool.tt_refresh_panels(cfg, "999"), 1)
        patch = [b for m, p, b in calls if m == "PATCH"][0]
        self.assertEqual([c["custom_id"] for c in patch["components"][0]["components"]],
                         ["tt:tag", "tt:add", "tt:del", "tt:dist", "tt:rec"])
        self.assertNotIn(("GET", "/channels/U/pins", None), calls)
