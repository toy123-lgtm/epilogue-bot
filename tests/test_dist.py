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
