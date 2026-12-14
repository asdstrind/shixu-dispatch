"""Read-only fixed-sequence studies over the supplied course snapshots."""

from copy import deepcopy
from unittest import TestCase
from uuid import uuid4

from qa.support import isolated
from studio import course, headroom, language, validator
from studio.agent import recheck
from studio.base import Problem
from studio.jobs import Jobs


class HeadroomTests(TestCase):
    def setUp(self):
        self.jobs = Jobs(isolated(self))
        self.addCleanup(self.jobs.close)

    def turn(self, ref, text=None, parent=None, expected="done"):
        s = course.load(ref)
        body = dict(
            ref=ref, text=text or s["description"] + s["instruction"], parent=parent, request_id=uuid4().hex
        )
        run = self.jobs.wait(self.jobs.submit(body)["id"])
        self.assertEqual(run["status"], expected, run["message"])
        return run

    def test_every_course_minute(self):
        for item in course.catalog():
            if item["ref"] == item["dataset"]:
                continue
            r = self.turn(item["ref"])["result"]
            for strategy, report in r["headroom"].items():
                c = r["candidates"][strategy]
                s, events = r["snapshot"], r["intent"]["events"]
                self.assertEqual(report["plan_sha256"], c["plan_sha256"])
                seq = headroom.Sequence(s, events, c)
                self.assertEqual(
                    set(report["tasks"]), {k for k, t in s["tasks"].items() if not t["protected"]}
                )
                for i, limit in report["tasks"].items():
                    with self.subTest(case=item["ref"], strategy=strategy, task=i):
                        for n in range(limit["minutes"] + 3):
                            p = seq.project(i, n)
                            self.assertEqual(p["extra"] == 0, n <= limit["minutes"])
                            if n == limit["minutes"]:
                                self.assertEqual(p["projection_sha256"], limit["safe_sha256"])
                            if n == limit["minutes"] + 1:
                                self.assertEqual(p["projection_sha256"], limit["breach_sha256"])
                                self.assertEqual(
                                    sorted(j for j, o in p["orders"].items() if o["extra"]), limit["limiting"]
                                )

    def test_queue_spill_and_protected_scope(self):
        r = self.turn("S2")["result"]
        trial = headroom.inspect(r, "substitute", "T05", 10)
        self.assertEqual(trial["limit"]["minutes"], 0)
        self.assertEqual(trial["moves"]["T02"]["parents"], {"T05": "queue"})
        self.assertEqual(trial["orders"]["J02"], dict(end=850, delay=10, extra=10))
        self.assertEqual(trial["orders"]["J05"]["extra"], 0)
        self.assertEqual(headroom.inspect(r, "right_shift", "T05", 10)["extra"], 0)
        for i, n in [
            ("T04", 1),
            ("T01", 12),
            ("T02", -1),
            ("T02", False),
            ("T02", 1.5),
            ("T02", 43201),
            ("?", 0),
        ]:
            with self.assertRaises(Problem):
                headroom.inspect(r, "right_shift", i, n)
        bad = deepcopy(r)
        bad["headroom"]["substitute"]["tasks"]["T05"]["minutes"] = 1
        with self.assertRaises(Problem):
            recheck(bad)
        base = r["candidates"]["substitute"]["plan"]
        with self.assertRaises(Problem):
            validator.check_projection(r["snapshot"], r["intent"]["events"], base, base, "T05", 1)

    def test_late_orders_and_calendar_discontinuity(self):
        r = self.turn("S3")["result"]
        trial = headroom.inspect(r, "right_shift", "T05", 1)
        self.assertEqual(trial["moves"]["T05"]["start"], 16 * 60)
        self.assertTrue(trial["moves"]["T05"]["waits"])
        trial = headroom.inspect(r, "right_shift", "T02", 1)
        self.assertEqual(trial["orders"]["J02"]["extra"], 1)
        self.assertEqual(trial["orders"]["J03"]["extra"], 1)
        self.assertEqual(trial["moves"]["T06"]["parents"], {"T03": "dependency"})
        self.assertEqual(trial["extra"], 2)

    def test_conversation_is_read_only(self):
        run = self.turn("S2")
        prev = run["id"]
        for question, expected in [
            ("T05 最晚几点开工不会增加延期？", "最迟 11:00"),
            ("J02 的开工余量是多少？", "同机或前序任务 T05"),
            ("哪些任务没有开工余量？", "T05 余量 0 分钟"),
            ("如果 T05 晚开工十分钟，影响哪些订单？", "J02 将于 14:10"),
            ("T05 晚开工 10 分会影响谁？", "J02 将于 14:10"),
            ("右移方案 T05 晚开工 10 分钟影响哪些订单？", "延期不增加"),
        ]:
            reply = self.turn("S2", question, prev)
            self.assertEqual(reply["context"], run["context"])
            self.assertIn(expected, str(reply["result"]["answer"]))
            if "没有开工余量" in question:
                self.assertNotIn("T03 余量", str(reply["result"]["answer"]))
            self.assertIn("project_start", [e.get("name") for e in reply["events"]])
            self.assertIn("D06", reply["result"]["evidence"])
            prev = reply["id"]
        self.turn("S2", "T04 最晚几点开工？", prev, "clarify")
        self.turn("S2", "T05 晚开工 1.5 分钟有影响吗？", prev, "clarify")
        self.turn("S2", "T02 和 T05 晚开工 10 分钟有什么影响？", prev, "clarify")
        self.turn("S2", "哪些任务没有开工余量？", None, "clarify")
        s = run["result"]["snapshot"]
        for text in ("M01 改为 13:00 恢复，重新比较", "如果不换机，M01 最晚几点恢复才不延期？"):
            self.assertNotIn("headroom", language.interpret(s, text, run["context"]))
