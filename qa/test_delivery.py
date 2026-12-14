"""Delivery requests may ask both a question and for an actionable repair."""

import threading
import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from qa.support import isolated
from studio import course, language, transport
from studio.agent import Agent, recheck
from studio.base import Clarify, Problem
from studio.jobs import Jobs


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.jobs = Jobs(isolated(self))
        self.addCleanup(self.jobs.close)
        self.scene = course.load("E05")
        self.prompt = self.scene["description"] + self.scene["instruction"]

    def turn(self, text, parent=None, ref="E05"):
        request = dict(text=text, ref=ref, parent=parent, request_id=uuid4().hex, force=True)
        return self.jobs.wait(self.jobs.submit(request)["id"], timeout=15)

    def structured_args(self):
        return {
            "interpret_report": dict(
                action="schedule",
                allow=True,
                changes=[],
                goals=["due"],
                queries=["紧急订单 JC02 最早完工", "M01 故障影响", "局部调整方案"],
                subjects=["JC02"],
                topic="orders",
            ),
            "choose_repair": dict(rule="D03", strategy="right_shift", task=""),
            "recommend_plan": dict(
                criterion="urgent_delay", references=["D07", "D08"], strategy="right_shift"
            ),
        }

    def exercise(self, text, records=None):
        self.log = []
        a = Agent(
            self.jobs.library,
            "replay" if records else "live",
            uuid4().hex,
            lambda kind, **data: self.log.append(dict(type=kind, **data)),
            threading.Event(),
            recorded=records,
            connection=object() if not records else None,
        )
        return a.run("E05", text)

    def test_conditional_request_is_distinct_from_hypothetical_calendar(self):
        for q in (
            self.prompt,
            self.scene["instruction"],
            "JC02 能否按期？如果不能，请给出可执行的调整方案。",
            self.scene["description"] + "请核实能否交付，若不能，请提供局部调整方案。",
            "请判断 JC02 能否按时交付，如果不行请给个调整方案。",
        ):
            with self.subTest(q=q):
                f = language.interpret(self.scene, q)
                self.assertEqual((f["action"], f["delivery"]), ("schedule", "repair"))
                self.assertFalse(f.get("hypothetical"))
                self.assertEqual(f["events"], self.scene["events"])
        trial = language.interpret(self.scene, "假如 M01 到 13:00 恢复，JC02 能否按期？请给出局部调整。")
        self.assertTrue(trial["hypothetical"])
        self.assertEqual(trial["events"][0]["end"], 780)
        self.assertNotIn("delivery", language.interpret(self.scene, self.prompt, version="4.2.0"))

    def test_mixed_request_with_query_only_model_preserves_actual_decisions_and_replays(self):
        rows = self.structured_args()
        frame = language.interpret(self.scene, self.prompt)
        for topic, edits in (("why", frame["changes"]), ("orders", [])):
            with self.subTest(topic=topic):
                rows["interpret_report"].update(action="query", topic=topic, changes=edits)

                def complete(conn, spec, facts, *args):
                    if spec["name"] == "interpret_report":
                        self.assertEqual(facts["request_scope"]["action"], "schedule")
                    return deepcopy(rows[spec["name"]]), {}

                with patch.object(transport, "complete", side_effect=complete):
                    r = self.exercise(self.prompt)
                self.assertTrue(recheck(r)["valid"])
                self.assertEqual(r["intent"]["action"], "schedule")
                self.assertEqual(r["intent"]["resolution"]["model_action"], "query")
                self.assertEqual(r["intent"]["events"], self.scene["events"])
                self.assertEqual(r["recommended"], "right_shift")
                self.assertEqual(r["bounds"]["JC02"]["end"], 1095)
                self.assertEqual(r["candidates"]["right_shift"]["orders"]["JC02"]["delay"], 285)
                self.assertEqual(r["candidates"]["substitute"]["orders"]["JC02"]["delay"], 315)
                self.assertEqual(len([e for e in self.log if e["type"] == "intent_resolution"]), 1)
                records = [e for e in self.log if e["type"] == "decision"]
                self.assertEqual(records[0]["args"]["action"], "query")
                self.assertEqual(
                    [e["tool"] for e in records], ["interpret_report", "choose_repair", "recommend_plan"]
                )
                with patch.object(transport, "complete", side_effect=AssertionError("unexpected network")):
                    self.assertEqual(self.exercise(self.prompt, records), r)

    def test_query_part_does_not_authorize_changed_facts_or_permissions(self):
        read = self.structured_args()["interpret_report"]
        original = language.interpret(self.scene, self.prompt)["changes"]
        for override in (
            {"changes": [dict(original[0], end=original[0]["end"] + 1)]},
            {"changes": original * 2},
            {"subjects": ["unknown"]},
            {"allow": False},
            {"queries": []},
            {"action": "clarify"},
        ):
            bad = dict(read, action="query", changes=[]) | override
            with self.subTest(override=override), patch.object(transport, "complete", return_value=(bad, {})):
                with self.assertRaises(Problem) as err:
                    self.exercise(self.prompt)
                self.assertEqual(err.exception.status, 502)
                self.assertEqual(len([e for e in self.log if e["type"] == "rejected"]), 2)
                self.assertFalse(any(e["type"] in ("tool", "intent_resolution") for e in self.log))
        for q, allow in (
            ("M01 改为 13:00 恢复，JC02能否按期？请给出可执行的局部调整。", True),
            ("假如 M01 到 15:00 恢复，JC02 能否按期？请给出局部调整。", True),
            ("禁止换机。JC02能否按期？请给出可执行的局部调整。", False),
        ):
            f = language.interpret(self.scene, q)
            bad = dict(read, action="query", changes=f["changes"], allow=allow)
            with self.subTest(q=q), patch.object(transport, "complete", return_value=(bad, {})):
                with self.assertRaisesRegex(Problem, "操作类型核对"):
                    self.exercise(q)
                self.assertFalse(any(e["type"] == "tool" for e in self.log))

    def test_read_only_cannot_be_promoted_and_retry_includes_corrective_action(self):
        q = "JC02能否按期？只给出原因，不用给出调整方案。"
        read = self.structured_args()["interpret_report"]
        calls = []

        def wrong(*args):
            calls.append(args[2])
            return dict(read, action="schedule", changes=[]), {}

        with patch.object(transport, "complete", side_effect=wrong):
            with self.assertRaisesRegex(Problem, "操作类型核对") as err:
                self.exercise(q)
        self.assertNotIsInstance(err.exception, Clarify)
        self.assertEqual(calls[0]["selected_instruction"], "")
        self.assertEqual(calls[0]["request_scope"]["action"], "query")
        self.assertEqual(calls[1]["expected_action"], "query")
        self.assertEqual(calls[1]["submitted_action"], "schedule")
        self.assertFalse(any(e["type"] == "tool" for e in self.log))

    def test_read_only_uses_calendar_bounds_and_keeps_verified_branch(self):
        for q in (
            "JC02 能否按期？",
            "JC02 可以按时交货吗？",
            self.scene["description"] + "请说明是否满足交期，给出可验证的原因。",
            "JC02 能否按期？不用给出调整方案。",
            "只查 JC02 交期能否满足，不要重排。",
            "JC02是否会延期，为什么要给出局部调整？",
        ):
            with self.subTest(q=q):
                run = self.turn(q)
                r = run["result"]
                self.assertEqual(r["kind"], "query")
                self.assertTrue(r["answer"]["delivery_check"])
                self.assertTrue({"D19", "D30"} <= r["evidence"].keys())
                answer = "".join(r["answer"]["lines"])
                for word in ("JC02 无法按期", "18:15", "285 分钟"):
                    self.assertIn(word, answer)
                self.assertIn("M02", "".join(r["answer"]["proof"]))
                self.assertNotIn("异常前", answer)
                self.assertIsNone(run["context"]["last"])
                tools = {e["name"] for e in run["events"] if e["type"] == "tool"}
                self.assertTrue({"delivery_bounds", "resource_windows", "lookup"} <= tools)
                self.assertFalse({"right_shift", "substitute", "compare", "validate_plan"} & tools)
        plan = self.turn(self.prompt)
        follow = self.turn("JC02能否按期？", plan["id"])
        self.assertEqual(follow["context"], plan["context"])
        self.assertEqual(follow["result"]["answer"]["based_on"], plan["id"])
        self.assertIn("已达到", "".join(follow["result"]["answer"]["lines"]))
        self.assertEqual(self.jobs.get(plan["id"]), plan)

    def test_optimistic_bound_is_not_a_promise_and_deadline_lookup_is_read_only(self):
        r = self.turn("J02 能否按期？", ref="S1")["result"]
        self.assertEqual(r["kind"], "query")
        self.assertIn("无法确认按期", "".join(r["answer"]["lines"]))
        q = self.turn("请给出JC02的交期。")["result"]
        self.assertEqual(q["kind"], "query")
        self.assertIn("13:30", "".join(q["answer"]["lines"]))
        self.assertNotIn("按期", "".join(q["answer"]["lines"]))

    def test_mismatched_deadline_or_unconfirmed_read_only_edit_cannot_commit(self):
        with self.assertRaisesRegex(Clarify, "JC02.*13:30.*15:00"):
            language.interpret(self.scene, self.prompt.replace("交期为13:30", "交期为15:00"))
        with self.assertRaisesRegex(Clarify, "只查询交期"):
            language.interpret(self.scene, "M01 改为13:00恢复，JC02能否按期？只查交期，不要调整。")
        self.assertEqual(self.scene, course.load("E05"))

    def test_only_verified_legacy_misroute_has_read_only_recovery(self):
        message = "模型未能核实异常，请明确设备、类型和时段。请区分现场查询和要求试算的指令。当前文字已核对为计划调整。"

        def rejected(agent, *args):
            agent.log("rejected", tool="interpret_report", submitted={"action": "query", "topic": "why"})
            raise Clarify(message)

        with patch.object(Agent, "run", autospec=True, side_effect=rejected):
            old = self.turn(self.prompt)
        self.assertEqual(old["status"], "clarify")
        with patch.object(transport, "complete", side_effect=AssertionError("unexpected model")):
            reply = self.jobs.trail(old["id"])[-1]["supplement"]
        self.assertTrue(reply["preset"])
        self.assertIn("18:15", "".join(reply["lines"]))
        self.assertEqual(self.jobs.get(old["id"]), old)
        partial = self.turn("M01 于 10:00 故障，JC02能按期吗？请给出可执行的局部调整。")
        self.assertEqual(partial["status"], "clarify")
        self.assertTrue(partial["context"]["pending"])
        self.assertNotIn("supplement", self.jobs.trail(partial["id"])[-1])
        with patch.object(Agent, "run", side_effect=Clarify(message)):
            other = self.turn(self.prompt)
        self.assertNotEqual(old["id"], other["id"])
        self.assertNotIn("supplement", self.jobs.trail(other["id"])[-1])
