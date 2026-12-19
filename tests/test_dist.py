import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import epilogue_dist as dist  # noqa: E402


class DistCalcTest(unittest.TestCase):
    def test_example(self):
        e = copy.deepcopy(dist.EXAMPLE)
        r = dist.calc(e["items"], e["spend"], e["people"], e["extras"])
        self.assertEqual((r["total"], r["fee"], r["inc"], r["spend"]), (65_000_000, 2_100_000, 2_500_000, 1_000_000))
        self.assertEqual(r["pool"], 59_400_000)
        self.assertEqual(r["base"], 11_780_000)
        by = {x["label"]: x["final"] for x in r["rows"]}
        self.assertEqual(by["홍길동"], 14_280_000)
        self.assertEqual(by["달토끼"], 12_280_000)
        self.assertEqual(by["바람"], 11_780_000)

    def test_total_matches_pool(self):
        e = copy.deepcopy(dist.EXAMPLE)
        e["extras"]["n:꼬마"] = -300_000
        r = dist.calc(e["items"], e["spend"], e["people"], e["extras"])
        self.assertEqual(sum(x["final"] for x in r["rows"]) + r["left"], r["pool"] + r["inc"])

    def test_no_people(self):
        r = dist.calc([], [], [], {})
        self.assertEqual(r["base"], 0)

    def test_inc_without_recipient_ignored(self):
        it = [{"name": "a", "price": 10_000_000, "fee": 5, "inc": 5, "to": None}]
        r = dist.calc(it, [], [{"key": "n:a", "label": "a"}], {})
        self.assertEqual(r["inc"], 0)
        self.assertTrue(dist.hints(it, [{"key": "n:a"}]))

    def test_money_text(self):
        self.assertEqual(dist.m(14_280_000), "1428만")
        self.assertEqual(dist.m(-500_000), "-50만")
        self.assertEqual(dist.m(0), "0")


if __name__ == "__main__":
    unittest.main()


class DistUiTest(unittest.TestCase):
    def test_panel_has_dist_button_and_ui_builds(self):
        import asyncio
        import epilogue_cool as cool
        import epilogue_dist_ui as ui
        ids = [c["custom_id"] for c in cool.tt_panel()["components"][0]["components"]]
        self.assertIn("tt:dist", ids)

        async def build():
            st = ui.new_state(1, "토이")
            st.update(copy.deepcopy(dist.EXAMPLE))
            v = ui.DistView(st, "1")
            e, r = ui.compose(st)
            self.assertEqual(len(e.fields), 4)
            self.assertEqual(len(ui.PostedView(st, r).children), 5)
            self.assertEqual(len(ui.result_embed(st, r, "1").fields), 3)
            ui.ItemModal(v)
            ui.SpendModal(v)
            ui.ExtraModal(v)
        asyncio.run(build())

    def test_parse_signed(self):
        import epilogue_dist_ui as ui
        self.assertEqual(ui.parse_signed("+50만"), 500_000)
        self.assertEqual(ui.parse_signed("-30만"), -300_000)
        self.assertIsNone(ui.parse_signed("abc"))


class DistFlowTest(unittest.TestCase):
    """가짜 상호작용으로 버튼·입력창 흐름을 끝까지 돌려 봄."""

    def test_flow(self):
        import asyncio
        from types import SimpleNamespace as NS
        import epilogue_dist_ui as ui

        class Resp:
            def __init__(self):
                self.calls = []

            async def edit_message(self, **kw):
                self.calls.append(("edit", kw))

            async def send_message(self, *a, **kw):
                self.calls.append(("send", a, kw))

        class Chan:
            def __init__(self):
                self.sent = []

            async def send(self, **kw):
                self.sent.append(kw)

        def inter(ch):
            return NS(response=Resp(), user=NS(id=1), channel=ch)

        async def run():
            st = ui.new_state(1, "토이")
            v = ui.DistView(st, "1")
            ch = Chan()
            i = inter(ch)
            await v.b_example.callback(i)
            self.assertEqual(len(st["items"]), 3)
            self.assertEqual(len(st["people"]), 5)
            # 아이템 입력창 제출 (선택 목록은 가짜 값)
            m = ui.ItemModal(v)
            m.name._value = "새템"
            m.price._value = "1억 2000만"
            m.fee._values = ["0"]
            m.inc._values = ["0"]
            m.to._values = []
            i2 = inter(ch)
            await m.on_submit(i2)
            self.assertEqual(st["items"][-1]["price"], 120_000_000)
            self.assertEqual(st["items"][-1]["fee"], 0)
            # 금액이 틀리면 안내만 하고 추가 안 됨
            m2 = ui.ItemModal(v)
            m2.name._value = "x"
            m2.price._value = "가나다"
            m2.fee._values = ["5"]
            m2.inc._values = []
            m2.to._values = []
            n = len(st["items"])
            await m2.on_submit(inter(ch))
            self.assertEqual(len(st["items"]), n)
            await v.b_post.callback(inter(ch))
            self.assertEqual(len(ch.sent), 1)
            await v.b_reset.callback(inter(ch))
            self.assertEqual(st["items"], [])
            i3 = inter(ch)
            await v.b_post.callback(i3)  # 비었으면 올리지 않음
            self.assertEqual(len(ch.sent), 1)
        asyncio.run(run())
