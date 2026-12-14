"""Scoped permissions, calendar corrections and verified replay on the supplied course scopes."""

import unittest
from copy import deepcopy
from uuid import uuid4

from qa.support import isolated
from studio import course, language, recovery, solver, validator
from studio.agent import recheck
from studio.base import Clarify, Problem, dump
from studio.jobs import Jobs


class SchedulingPolicyTests(unittest.TestCase):
    def setUp(self):
        self.s = course.load("BASE")

    def parse(self, text, context=None):
        return language.interpret(self.s, text, context)

    def test_long_disruption_dates_survive_clock_labels(self):
        for text in ("M01 从 10 点故障三天", "M01 10点到 +3天 10:00 故障", "M01 10点故障72小时"):
            event = self.parse(text)["changes"][0]
            self.assertEqual((event["start"], event["end"]), (600, 4920))
        self.assertEqual(self.parse("M02从后天 10:00到后天 11:00外占")["changes"][0]["end"], 3540)
        self.assertEqual(self.parse("M02 +3天 09:35-10:05外占")["changes"][0]["end"], 4925)
        self.assertEqual(self.parse("M01从10点到+31天00:00维护")["changes"][0]["end"], 44640)
        for label in ("+31天 00:01", "第3天 11点", "大后天 11点", "3天后 11点", "+123天 11点"):
            with self.subTest(label=label), self.assertRaises(Clarify):
                self.parse("M01 10点起发生故障，预计" + label + "恢复")

    def test_one_task_is_not_a_global_ban(self):
        for text in (
            "不要把 T02 换到 M02",
            "T02禁止换机",
            "禁止将任务T02改派至M02",
            "T02 只能留在原机",
            "T02 只能用 M01",
            "T02请不要派到M02",
            "不准将T02交给M02",
            "禁止T02在M02加工",
            "不要让T02去M02",
            "不要允许 T02 换机",
            "M02 不能加工 T02",
            "M02 不接受 T02",
        ):
            with self.subTest(text=text):
                frame = self.parse(text)
                self.assertTrue(frame["allow"])
                self.assertEqual(frame["blocked"], {"T02": ["M02"]})
                self.assertEqual(frame["action"], "schedule")
                allowed = self.parse("允许 T02 换机", frame)
                self.assertNotIn("blocked", allowed)
                self.assertEqual(self.parse("禁止换机", frame)["blocked"], frame["blocked"])
                self.assertNotIn("blocked", self.parse("解除全部任务换机限制。允许换机。", frame))
                self.assertEqual(frame["events"], self.s["events"])

    def test_partial_limit_keeps_another_transfer_available(self):
        s = course.load("E01")
        f = language.interpret(s, "M01 10:00到14:00故障；禁止 A01T1 换机；请重新比较")
        self.assertEqual(f["blocked"], {"A01T1": ["M02"]})
        proposals = solver.propose(s, f["events"], "substitute", blocked=f["blocked"])
        self.assertTrue(proposals)
        for p in proposals:
            self.assertEqual(p["moves"], {"A02T1": "M02"})
            report = validator.validate(s, f["events"], p["plan"], "substitute", blocked=f["blocked"])
            self.assertTrue(report["valid"])
            self.assertIn("policy_sha256", report)
        unrestricted = solver.propose(s, f["events"], "substitute")
        bad = next(p for p in unrestricted if "A01T1" in p["moves"])
        rejected = validator.validate(s, f["events"], bad["plan"], "substitute", blocked=f["blocked"])
        self.assertFalse(rejected["valid"])
        self.assertIn("strategy", [e["check"] for e in rejected["violations"]])

    def test_formatted_reports_and_unambiguous_removal(self):
        ctx = self.parse("M01 10:00-12:00故障\r\nM02 12:00-16:00外占\nM02 17:00-18:00外占")
        self.assertEqual(len(ctx["events"]), 3)
        original = deepcopy(ctx)
        for msg in ("撤销M02外占", "撤销M02从12点到15点的外占", "撤销M01 10点到12点故障"):
            with self.assertRaises(Clarify):
                self.parse(msg, ctx)
        changed = self.parse("撤销M02从12点到16点外占", ctx)
        self.assertTrue(changed["remove"])
        self.assertEqual([e["start"] for e in changed["events"]], [600, 1020])
        self.assertEqual(original, ctx)
        self.assertEqual(self.parse("M01现在停机两小时")["changes"][0]["end"], 720)

    def test_fail_closed_on_ambiguous_limits(self):
        for msg in (
            "不允许拿 M02 代替",
            "不要解除全部换机限制",
            "禁止T02换机，允许T02换机",
            "T02必须安排在M02",
            "禁止把T02调至M03",
            "T02只能用M02",
            "禁止T04换机",
            "禁止T02转M02和T03转M03",
        ):
            with self.subTest(msg=msg), self.assertRaises(Clarify):
                self.parse(msg)
        for bad in ([], {"T02": ["M01"]}, {"T02": ["M03"]}, {"T02": ["M02", "M02"]}, {"T99": []}):
            with self.assertRaises(Problem):
                validator.check_policy(self.s, True, bad)

    def test_limits_are_applied_in_studies_and_time_answers(self):
        jobs = Jobs(isolated(self))
        self.addCleanup(jobs.close)

        def ask(q, prev=None):
            key = jobs.submit(dict(request_id=uuid4().hex, parent=prev and prev["id"], text=q))["id"]
            item = jobs.wait(key)
            self.assertEqual(item["status"], "done", item["message"])
            return item

        a = ask("比较当前异常的两种方案")
        self.assertEqual(a["result"]["recommended"], "substitute")
        conditional = ask("如果 T02 不换机，M01 最晚几点恢复？", a)
        self.assertEqual(conditional["result"]["kind"], "query")
        self.assertNotIn("blocked", conditional["context"])
        self.assertEqual(conditional["result"]["recovery"]["all_on_time"][-1]["last"], 630)
        b = ask("禁止把T02换到M02，重排", conditional)
        r = b["result"]
        self.assertEqual(r["recommended"], "right_shift")
        self.assertFalse(r["candidates"]["substitute"]["valid"])
        self.assertEqual(set(r["windows"]["T02"]["options"]), {"M01"})
        self.assertTrue(recheck(r)["valid"])
        altered = deepcopy(r)
        del altered["intent"]["blocked"]
        with self.assertRaises(Problem):
            recheck(altered)
        q = ask("T02能在M02从12点开始加工吗？", b)
        self.assertIn("禁止 T02", dump(q["result"]["answer"]))
        q2 = ask("请分析M01最迟什么时候恢复还能全部按期", q)
        self.assertEqual(q2["result"]["recovery"]["all_on_time"][-1]["last"], 630)
        self.assertEqual(q2["context"]["last"], b["id"])
        c = ask("解除 T02 换机限制，再比较", q2)
        self.assertEqual(c["result"]["recommended"], "substitute")
        self.assertEqual(jobs.get(b["id"]), b)
        self.assertEqual(jobs.history.verify()["runs"], 6)

    def test_hypothetical_is_not_the_next_confirmed_calendar(self):
        jobs = Jobs(isolated(self))
        self.addCleanup(jobs.close)

        def ask(text, parent=None):
            key = jobs.submit(dict(request_id=uuid4().hex, parent=parent and parent["id"], text=text))["id"]
            row = jobs.wait(key)
            self.assertEqual(row["status"], "done", row["message"])
            return row

        first = ask("请比较当前异常的调整方案")
        for prompt in (
            "假设 M01 到14点恢复、M02 从12点到16点被占用，交期如何？",
            "如果 T02 不允许换机呢？",
            "如果不换机，J03 会延误多久？",
            "如果M01再停30分钟，会影响交付吗？",
        ):
            with self.subTest(prompt=prompt):
                sim = ask(prompt, first)
                self.assertTrue(sim["result"]["intent"]["hypothetical"])
                self.assertTrue(recheck(sim["result"])["valid"])
                self.assertEqual(sim["context"], first["context"])
                self.assertTrue(jobs.trail(sim["id"])[-1]["hypothetical"])
                self.assertTrue(jobs.history.list(term=sim["id"])["items"][0]["hypothetical"])
                query = ask("T02 现在在哪加工？", sim)
                self.assertEqual(query["context"]["last"], first["id"])
                self.assertIn("M02 12:00", dump(query["result"]["answer"]))
        root = ask("如果 M01 再停 30 分钟呢？")
        self.assertNotIn("last", root["context"])
        self.assertEqual(root["result"]["intent"]["events"][0]["end"], 750)
        self.assertEqual(root["context"]["events"], self.s["events"])
        self.assertEqual(jobs.history.verify()["runs"], 10)

    def test_recovery_checks_the_same_constraints(self):
        frame = self.parse("禁止 T02 换机")
        data = recovery.measure(
            self.s, frame["events"], True, frame["events"][0]["id"], blocked=frame["blocked"], detail=True
        )
        self.assertEqual(data["blocked"], frame["blocked"])
        self.assertTrue(all(set(p["metrics"]) == {"right_shift"} for p in data["points"]))
        self.assertEqual(data["all_on_time"], [{"first": 601, "last": 630, "value": True}])
