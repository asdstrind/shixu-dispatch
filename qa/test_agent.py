"""Fault injection and offline recomputation. Neither test makes an external connection."""

import sqlite3
import threading
import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4
from xml.etree.ElementTree import fromstring

from studio import course, solver, transport, validator
from studio.agent import Agent, recheck
from studio.base import Clarify, Problem, parse, sha
from studio.chart import svg_plan
from qa.support import SCENES, local_case
from studio.knowledge import Library


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.addCleanup(self.lib.close)
        self.events = []

    def run_agent(self, ref, mode="offline", *, recorded=None, text=None):
        self.events = []
        s = course.load(ref)

        def log(kind, **data):
            self.events.append(dict(type=kind, **data))

        agent = Agent(
            self.lib,
            mode,
            uuid4().hex,
            log,
            threading.Event(),
            connection=object() if mode == "live" else None,
            recorded=recorded,
        )
        return agent.run(ref, text or s["description"] + s["instruction"])

    def test_time_specific_capacity_answers(self):
        for question, answer in [
            ("M02 在11点到12点有空吗？", "T05 11:00–12:00"),
            ("M02 在16点可用吗？", "没有已知占用"),
            ("为什么不能把 T02 提前到 11 点？", "故障 10:00–14:00"),
            ("T02 可以在 M02 11:00 开工吗？", "T05 11:00–12:00、外部占用 12:00–16:00"),
            ("T02 在 M03 11点开工可以吗？", "不是 T02 的可用候选设备"),
            ("T04 可以在 M02 10:00 开工吗？", "已完成或在制"),
        ]:
            with self.subTest(question=question):
                r = self.run_agent("S3", text=question)
                self.assertEqual(r["kind"], "query")
                self.assertIn(answer, r["answer"]["lines"][0])
                self.assertEqual(r["context"]["events"], r["snapshot"]["events"])

    def test_vector_plan_uses_verified_data(self):
        for ref in SCENES:
            with self.subTest(ref=ref):
                run = local_case(self, ref)
                r = run["result"]
                winner = r["candidates"][r["recommended"]]
                data = svg_plan(run)
                root = fromstring(data)
                self.assertNotIn(b"<script", data)
                self.assertNotIn(b"href=", data)
                for attr, plan in [("data-before", r["before"]), ("data-after", winner["plan"])]:
                    self.assertCountEqual(
                        [node.get(attr) for node in root.iter() if node.get(attr)], plan.keys()
                    )
                self.assertIn(winner["plan_sha256"][:16].encode(), data)
                self.assertIn("离线试算".encode(), data)
                first = next(iter(winner["plan"].values()))
                first["end"] += 1
                with self.assertRaises(Problem):
                    svg_plan(run)

    def test_tool_retry_and_fail_closed(self):
        original = self.lib.search
        failures = [1]

        def transient(*a, **kw):
            if failures:
                failures.pop()
                raise sqlite3.OperationalError("busy")
            return original(*a, **kw)

        with patch.object(self.lib, "search", side_effect=transient):
            result = self.run_agent("S2")
        self.assertEqual(result["recommended"], "substitute")
        self.assertEqual([e["retry"] for e in self.events if e["type"] == "tool_error"], [True])
        with (
            patch.object(self.lib, "search", side_effect=TimeoutError()),
            self.assertRaisesRegex(Problem, "工具"),
        ):
            self.run_agent("S2")
        self.assertEqual([e["retry"] for e in self.events if e["type"] == "tool_error"], [True, False])
        with (
            patch.object(solver, "propose", side_effect=RuntimeError()),
            self.assertRaisesRegex(Problem, "工具"),
        ):
            self.run_agent("S2")

    def test_mutated_candidate_never_compared(self):
        fn = solver.propose

        def malicious(s, events, strategy):
            options = fn(s, events, strategy)
            if strategy == "substitute":
                for option in options:
                    option["plan"]["T02"].update(start=600, end=720)
            s["before"].clear()
            events.clear()
            return options

        with patch.object(solver, "propose", side_effect=malicious):
            result = self.run_agent("S2")
        self.assertEqual(result["recommended"], "right_shift")
        self.assertEqual(result["before"], course.load("S2")["before"])
        self.assertFalse(result["candidates"]["substitute"]["valid"])
        self.assertTrue(any(e["type"] == "invalid" for e in self.events))
        self.assertTrue(recheck(result)["valid"])
        with (
            patch.object(solver, "propose", return_value=[]),
            self.assertRaisesRegex(Problem, "没有经过验证"),
        ):
            self.run_agent("S2")
        self.assertFalse(any(e.get("name") == "publish" for e in self.events))

    def test_recheck_connects_trials_explanations_and_actual_assignments(self):
        result = self.run_agent("E02")
        self.assertTrue(recheck(result)["valid"])
        for field in (
            "moves",
            "reasons",
            "references",
            "metrics",
            "trials",
            "comparison",
            "risk",
            "calendar",
        ):
            with self.subTest(field=field), self.assertRaises(Problem):
                bad = deepcopy(result)
                choice = bad["candidates"][bad["recommended"]]
                if field == "moves":
                    choice["moves"].clear()
                elif field == "reasons":
                    choice["reasons"].pop(next(iter(choice["reasons"])))
                elif field == "references":
                    choice["validation"] += 1
                elif field == "metrics":
                    choice["metrics"]["late_orders"] = False
                elif field == "trials":
                    bad["trials"].pop()
                elif field == "comparison":
                    bad["comparison"] = bad["verified"]
                elif field == "risk":
                    bad["explanation"]["summary"] = ""
                else:
                    bad["impact"]["direct"].clear()
                recheck(bad)

    def test_decision_refinement(self):
        self.run_agent("E01")
        rows = {e["tool"]: e["args"] for e in self.events if e["type"] == "local"}
        packets = []

        def fake(connection, spec, facts, *args):
            packets.append((spec["name"], facts))
            answer = rows[spec["name"]].copy()
            if spec["name"] == "recommend_plan" and "correction" not in facts:
                answer.update(strategy="substitute", criterion="total_shift")
            return answer, dict(usage={})

        with patch.object(transport, "complete", side_effect=fake):
            r = self.run_agent("E01", "live")
        self.assertEqual(r["recommended"], "right_shift")
        initial = packets[0][1]["time_check"]["readings"]
        self.assertEqual((initial[0]["start"], initial[0]["end_clock"]), (600, "10:30"))
        first = next(p for k, p in packets if k == "recommend_plan")
        self.assertEqual([v["criterion"] for v in first["ordered_comparison"]], list(validator.PRIORITY))
        self.assertEqual(first["required_references_by_strategy"]["right_shift"], ["D07"])
        self.assertNotIn("smaller_strategy", first)
        self.assertNotIn("comparison_receipt", first)
        comparison = packets[-1][1]["ordered_comparison"]
        self.assertEqual(comparison[-1]["criterion"], "machine_changes")
        self.assertEqual([k for k, _ in packets].count("recommend_plan"), 2)
        rows["recommend_plan"].update(strategy="substitute", criterion="total_shift")
        with (
            patch.object(transport, "complete", side_effect=fake),
            self.assertRaisesRegex(Problem, "停止推荐"),
        ):
            self.run_agent("E01", "live")

    def test_unverified_resource_edit_and_tool_selection(self):
        self.run_agent("S2")
        rows = {e["tool"]: e["args"] for e in self.events if e["type"] == "local"}
        rows["interpret_report"]["changes"][0]["end"] += 1

        def mock(connection, spec, facts, *a):
            return rows[spec["name"]], dict(usage={})

        # The preset has a verified clock. A model's one-minute discrepancy is
        # still rejected twice and must not be blamed on missing operator input.
        with patch.object(transport, "complete", side_effect=mock), self.assertRaises(Problem) as err:
            self.run_agent("S2", "live")
        self.assertEqual(err.exception.status, 502)
        self.assertNotIsInstance(err.exception, Clarify)
        self.assertIn("未执行调度", str(err.exception))
        self.assertEqual(len([e for e in self.events if e["type"] == "rejected"]), 2)
        self.assertFalse([e for e in self.events if e["type"] == "tool"])
        first = self.run_agent("S2", text="请先试设备替代方案，再比较任务右移")
        self.assertEqual(first["first"]["strategy"], "substitute")
        self.assertTrue(any(e["type"] == "feedback" for e in self.events))

    def test_optimistic_and_reserved_windows(self):
        s = course.load("S3")
        w = solver.windows(s, s["events"])
        self.assertGreaterEqual(w["T06"]["reserved"]["M03"]["start"], w["T03"]["end"])
        self.assertLessEqual(w["T02"]["end"], min(t["end"] for t in w["T02"]["reserved"].values()))
        s = course.load("S2")
        p = solver.propose(s, s["events"], "substitute")[0]["plan"]
        p["T02"].update(start=780, end=900)
        report = validator.validate(s, s["events"], p, "substitute")
        self.assertIn("earliest", [v["check"] for v in report["violations"]])

    def test_recorded_decisions_and_changed_digest(self):
        result = self.run_agent("S1")
        records = [e for e in self.events if e["type"] == "local"]
        with patch.object(transport, "complete", side_effect=AssertionError("online")):
            self.run_agent("S1", "replay", recorded=records)
            self.assertNotIn("request", [e["type"] for e in self.events])
            stale = deepcopy(records)
            stale[0]["input_sha256"] = sha(result)
            with self.assertRaisesRegex(Problem, "回放输入"):
                self.run_agent("S1", "replay", recorded=stale)
            with self.assertRaisesRegex(Problem, "未使用"):
                self.run_agent("S1", "replay", recorded=records + records[:1])

    def test_plan_order_and_metric_hashes(self):
        for ref, (strategy, baseline) in SCENES.items():
            with self.subTest(scene=ref):
                result = self.run_agent(ref)
                self.assertTrue(recheck(result)["valid"])
                self.assertEqual(result["recommended"], strategy)
                for key, expected in baseline.items():
                    row = result["candidates"][key]
                    self.assertEqual(sha([row["plan"], row["metrics"], row["orders"]]), expected)

    def test_no_inherited_credentials(self):
        import os
        from studio import course_api, profiles

        with patch.dict(os.environ, {"MI_GO_API_KEY": "ignored", "OPENCODE_GO_API_KEY": "ignored"}):
            self.assertFalse(profiles.external_key())
            with patch.object(course_api, "read_course", side_effect=AssertionError("automatic discovery")):
                self.assertEqual(course_api.discover(), (None, ""))

    def test_public_input_set(self):
        self.assertEqual(len(course.MANIFEST), 9)
        self.assertEqual(len(SCENES), 8)
        self.assertTrue(all(k.endswith((".db", ".json")) for k in course.MANIFEST))
