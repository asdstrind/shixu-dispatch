"""Execution conversation contracts. Only course snapshots, isolated tools and local questions."""

import unittest
from copy import deepcopy
from types import SimpleNamespace

from studio import coach, lab
from studio.base import Problem, sha
from studio.knowledge import Library


class CoachTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.addCleanup(self.lib.close)
        self.run_lab = lab.Lab(SimpleNamespace(library=self.lib), "S2")
        self.tracks = self.run_lab.replan(dict(allow=True, blocked={}, recoveries={}))["tracks"]
        self.sub = self.tracks["substitute"]
        self.ref = self.tracks["right_shift"]

    def ask(self, text, track=None, ref=None, at=600, focus="T02", previous=None, **kwargs):
        track = track or self.sub
        ref = ref or self.ref
        q = dict(text=text, mode="offline", focus=focus, at=at, compare=ref["recipe"], **kwargs)
        if previous:
            q["prior"] = dict(
                task=previous["task"],
                receipt=previous["receipt"],
                at=previous["at"],
                move=previous.get("move"),
            )
        digest = sha(track)
        value = coach.ask(self.run_lab, track, q)
        self.assertEqual(sha(track), digest)
        self.assertEqual(value["receipt"], track["receipt"])
        self.assertTrue(value["evidence"])
        self.assertEqual(value["model"]["requests"], 0)
        return value

    def test_multi_turn_moves_stay_within_receipt_and_clock(self):
        a = self.ask("T05 晚开工十分钟会怎么样？")
        self.assertEqual(a["action"], "move")
        self.assertEqual(a["move"]["start"], 670)
        b = self.ask("那再晚一分钟呢？", previous=a)
        self.assertEqual(b["move"], dict(at=600, task="T05", machine="M02", start=671))
        self.assertIn("14:11", str(b["lines"]))
        c = self.ask("那 11:05 呢？", previous=b)
        self.assertEqual(c["move"]["start"], 665)
        d = self.ask("它最晚几点开工？", previous=c)
        self.assertEqual(d["task"], "T05")
        self.assertEqual(d["limit"]["minutes"], 0)
        self.assertIn("J02", d["limit"]["limiting"])
        # T05 runs 11:00–12:00, with no later M02 slot and a 14:00 due time.
        limit = self.ask("T05 最迟几点开工？", track=self.ref)["limit"]
        self.assertEqual((limit["minutes"], limit["latest"]), (120, 780))
        for n, delay in ((120, 0), (121, 1)):
            tested = self.run_lab.preview(self.ref, dict(at=600, task="T05", machine="M02", start=660 + n))
            self.assertEqual(tested["choices"]["flow"]["orders"]["J05"]["delay"], delay)
        with self.assertRaises(Problem):
            self.ask("那再晚一分钟呢？", previous=b, track=self.ref)
        with self.assertRaises(Problem):
            self.ask("它还可以晚一分钟吗？", previous=b, at=650)

    def test_point_time_and_cause(self):
        r = self.ask("12:15 M01 正在加工什么？")
        self.assertEqual(r["at"], 735)
        self.assertIn("T03 还需 45 分钟", str(r["lines"]))
        q = self.ask("T02 为什么在等？")
        self.assertIn("同机排队", str(q["lines"]))
        self.assertIn("T04", str(q["lines"]))
        order = self.ask("为什么 J03 迟交？", track=self.ref, at=780)
        self.assertEqual(order["task"], "T06")
        self.assertIn("T03", str(order["lines"]))
        self.assertIn("T02", str(order["lines"]))
        self.assertNotIn("前序为 T02", str(order["lines"]))
        self.assertIn("J03", str(order["lines"]))
        self.assertEqual(self.ask("M01 为什么没有开工？", track=self.ref)["task"], "T02")
        self.assertIn("15:30", str(self.ask("T06 当前进度？", track=self.ref)["lines"]))

    def test_paired_clock_after_first_finish(self):
        self.assertGreater(self.ref["end"], self.sub["end"])
        with self.assertRaises(Problem):
            self.ask("现在有几台设备在做？", at=900)
        answer = self.ask("现在车间状态如何？", at=900, synchronized=True)
        self.assertTrue(all("空闲" in line for line in answer["lines"]))
        with self.assertRaises(Problem):
            self.ask("现在车间状态如何？", at=931, synchronized=True)
        with self.assertRaises(Problem):
            self.ask("还剩多少开工余量？", at=900, synchronized=True)

    def test_replan_keeps_pins_and_never_attributes_candidate_log_to_user(self):
        move = dict(task="T05", machine="M02", start=670, at=600, method="flow")
        branch = self.run_lab.evaluate(dict(self.sub["recipe"], moves=[move]))
        a = self.ask("重新比较，保住急单。", track=branch, ref=self.sub)
        self.assertTrue(a["suggestion"]["better"])
        self.assertEqual(a["suggestion"]["criterion"], "urgent_delay")
        self.assertIn("总延期从 10 分钟变为 90 分钟", str(a["lines"]))
        self.assertIn("J03", str(a["lines"]))
        self.assertNotIn("最后一次指定", str(a))
        b = self.ask("我刚才调整后有什么变化？", track=branch, ref=self.sub)
        self.assertIn("T02、T05", str(b["lines"]))
        frozen = self.ask("如何改进？", track=branch, ref=self.sub, at=750)
        self.assertFalse(frozen["suggestion"]["better"])
        self.assertIn("冻结", str(frozen["lines"]))

    def test_policy_never_becomes_a_forbidden_move(self):
        for query, blocked, allow in (
            ("如果 M01 在 12:00 恢复，禁止换机，请重新算。", {}, False),
            ("请禁止 T02 改派到 M02，重新求解。", {"T02": ["M02"]}, True),
            ("如果 M01 12:00 修复，T02 不要转到 M02 呢？", {"T02": ["M02"]}, True),
            ("不允许换机能按期吗？", {}, False),
            ("保持原机试算", {}, False),
        ):
            with self.subTest(query=query):
                a = self.ask(query, track=self.ref)
                self.assertEqual(a["action"], "recovery")
                self.assertNotIn("move", a)
                t = self.run_lab.evaluate(a["suggestion"]["recipe"])
                self.assertEqual(t["allow"], allow)
                self.assertEqual(t["blocked"], blocked)
                self.assertEqual(t["orders"]["J03"]["delay"], 90)
                self.assertEqual(t["plan"]["T02"]["machine"], "M01")
                self.assertIn("90 分钟", str(a["lines"]))
        t = self.run_lab.evaluate(a["suggestion"]["recipe"])
        permit = self.ask("如果允许换机，再算一次。", track=t)
        allowed = self.run_lab.evaluate(permit["suggestion"]["recipe"])
        self.assertEqual(allowed["plan"]["T02"]["machine"], "M02")
        self.assertEqual(allowed["metrics"]["total_delay"], 0)
        with self.assertRaises(Problem):
            self.ask("禁止换机，也允许换机。")
        with self.assertRaises(Problem):
            self.ask("禁止调到 M02。")
        with self.assertRaises(Problem):
            self.ask("T05 晚 10 分钟，禁止换机。")

    def test_order_in_move_qualifies_impact_not_intent(self):
        a = self.ask("T05 晚开工十分钟会不会延误 J02？")
        self.assertEqual(a["action"], "move")
        self.assertEqual(a["move"]["task"], "T05")
        self.assertIn("14:10 完工，预计晚 10 分钟", str(a["lines"]))
        self.assertIn("14:00 完工，压线按期", str(a["lines"]))
        self.assertEqual(self.ask("J02 会晚 10 分钟吗？")["action"], "delivery")
        b = self.ask("那 12:15 M01 在做什么？", previous=a)
        self.assertEqual(b["action"], "status")
        self.assertIn("T03 还需 45 分钟", str(b["lines"]))

    def test_causal_path_and_machine_are_grounded_in_target_frame(self):
        a = self.ask("14:15 M01 为什么还在工作？", track=self.ref)
        self.assertEqual((a["at"], a["task"]), (855, "T03"))
        self.assertIn("剩余 45 分钟", str(a["lines"]))
        b = self.ask("T06 为什么在等？", track=self.ref, at=780)
        self.assertIn("T02", str(b["lines"]))
        self.assertIn("T03", str(b["lines"]))
        self.assertIn("M01", str(b["lines"]))
        self.assertNotIn("前序为 T02", str(b["lines"]))
        with self.assertRaises(Problem):
            self.ask("10:00 和 12:15 M01 在做什么？")

    def test_invalid_data(self):
        for q in (
            "把 T09 挪到 M02 11:00",
            "把 T02 挪到 M08",
            "T05 晚开工 1.5 分钟",
            "T05 同时提前 5 分钟和 10 分钟",
            "直接下发",
        ):
            with self.subTest(q=q), self.assertRaises(Problem):
                self.ask(q)
        invalid = deepcopy(self.sub["recipe"])
        invalid["plan"] = self.sub["plan"]
        with self.assertRaises(Problem):
            self.run_lab.evaluate(invalid)


if __name__ == "__main__":
    unittest.main()
