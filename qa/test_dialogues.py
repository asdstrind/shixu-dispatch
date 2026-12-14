"""Checks against local operator sequences and adversarial branches of the course snapshots."""

import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from qa.dialogue_cases import THREADS
from qa.support import isolated
from qa.thread_check import assert_turn, initial, prompt
from studio import course, decisions, followup, transport
from studio.base import Clarify, Problem
from studio.jobs import Jobs


class TranscriptTests(unittest.TestCase):
    def test_all_99_turns_offline(self):
        jobs = Jobs(isolated(self))
        self.addCleanup(jobs.close)
        with patch.object(transport, "send", side_effect=AssertionError("No model traffic")):
            for ref, rows in THREADS.items():
                s = course.load(ref)
                prior = initial(s)
                previous = confirmed = None
                for n, case in enumerate(rows, 1):
                    request = dict(
                        text=prompt(s, case),
                        ref=ref,
                        mode="offline",
                        request_id=uuid4().hex,
                        parent=previous["id"] if previous else None,
                    )
                    run = jobs.wait(jobs.submit(request)["id"])
                    with self.subTest(ref=ref, turn=n):
                        assert_turn(s, n, run, prior, previous, confirmed)
                    prior, previous = run["context"], run
                    if run["id"] == prior.get("last"):
                        confirmed = run
        proof = jobs.history.verify()
        self.assertEqual((proof["integrity"], proof["runs"]), ("ok", 99))


class ThreadSafetyTests(unittest.TestCase):
    def setUp(self):
        self.jobs = Jobs(isolated(self))
        self.addCleanup(self.jobs.close)

    def turn(self, text, ref="E01", parent=None):
        body = dict(request_id=uuid4().hex, text=text, ref=ref, parent=parent["id"] if parent else None)
        return self.jobs.wait(self.jobs.submit(body)["id"])

    def test_task_choice_duration_and_sibling_branches(self):
        root = self.turn("比较两种调整方案。")
        a = self.turn("A01T2 最迟几点开工？", parent=root)
        b = self.turn("A02T2 最迟几点开工？", parent=root)
        x = self.turn("那它晚开工 15 分钟会怎样？", parent=a)
        y = self.turn("那它晚开工 15 分钟会怎样？", parent=b)
        for branch, task in ((x, "A01T2"), (y, "A02T2")):
            current = self.turn("再晚一分钟呢？", parent=branch)
            self.assertEqual(current["context"], root["context"])
            proof = current["result"]["answer"]
            self.assertEqual(proof["projection"]["task"], task)
            self.assertEqual(proof["projection"]["minutes"], 16)
            self.assertEqual(proof["reference"]["parent"], branch["id"])
            self.assertEqual(
                self.jobs.preview(
                    dict(ref="E01", text=current["text"], parent=branch["id"]), incident_only=False
                )["headroom"]["minutes"],
                16,
            )
        self.assertEqual(self.jobs.get(root["id"]), root)
        # The displayed boundary + 1 example is not a previous user-specified duration.
        self.assertEqual(self.turn("再晚一分钟呢？", parent=a)["status"], "clarify")
        ambiguous = self.turn("A01T2 和 A02T2 分别在哪台设备？", parent=root)
        self.assertEqual(self.turn("它最迟几点开工？", parent=ambiguous)["status"], "clarify")

    def test_strategy_and_protected_state_survive_followups(self):
        official = self.turn("比较右移和换机。", "S2")
        read = self.turn("右移方案 T05 晚开工10分钟会怎样？", "S2", official)
        again = self.turn("再晚两分钟呢？", "S2", read)
        self.assertEqual(again["result"]["answer"]["strategy"], "right_shift")
        self.assertEqual(again["result"]["answer"]["projection"]["minutes"], 12)
        self.assertEqual(again["context"], official["context"])
        current = self.turn("T04 可以挪动吗？", "S2", again)
        self.assertIn("D01", current["result"]["evidence"])
        self.assertIn("锁定", current["result"]["answer"]["lines"][0])
        self.assertEqual(current["context"], official["context"])
        denied = self.turn("把 T04 改派到 M01，重新计算。", "S2", current)
        self.assertEqual(denied["status"], "clarify")
        self.assertEqual(denied["context"]["last"], official["id"])
        self.assertFalse(any(e["type"] == "tool" for e in denied["events"]))

    def test_pending_report_survives_inserted_query(self):
        original = self.turn("比较原设备和替代设备。", "S2")
        pending = self.turn("M03 在 13 点故障，预计恢复时间未定。", "S2", original)
        self.assertTrue(pending["context"]["pending"])
        query = self.turn("M02 上正在加工哪项任务？", "S2", pending)
        self.assertEqual(query["context"], pending["context"])
        confirmed = self.turn("预计 14 点恢复。", "S2", query)
        self.assertEqual(confirmed["status"], "done")
        self.assertIn(
            ("M03", 780, 840), [(e["target"], e["start"], e["end"]) for e in confirmed["context"]["events"]]
        )
        self.assertFalse(confirmed["context"].get("pending"))

    def test_indirect_release_needs_exactly_one_active_restriction(self):
        s = course.load("E02")
        for blocked, allow in (
            ({}, True),
            ({"A01T1": ["M02"], "A02T1": ["M02"]}, True),
            ({"A01T1": ["M02"]}, False),
        ):
            with self.assertRaises(Clarify):
                followup.interpret(s, "解除这项限制，重新比较。", dict(blocked=blocked, allow=allow))
        f = followup.interpret(s, "解除这项限制，重新比较。", dict(blocked={"A02T1": ["M02"]}, allow=True))
        self.assertFalse(f.get("blocked"))
        self.assertIn("A02T1", f["followup"]["reason"])
        self.assertTrue(followup.interpret(s, "解除这项限制，重新比较。", {"allow": False})["allow"])

    def test_checked_recalculation_and_temporary_restriction_are_bounded(self):
        s = course.load("S2")
        ctx = dict(snapshot=s["digest"], last=uuid4().hex, events=s["events"], allow=True)
        for user in ("请用当前条件再比较一次。", "那如果不允许换机呢？"):
            frame = followup.interpret(s, user, ctx)
            submitted = {k: frame[k] for k in ("topic", "subjects", "queries", "goals", "allow", "changes")}
            submitted["action"] = "query"

            def run(row, user=user, frame=frame):
                log = []
                dec = decisions.Decisions(
                    "live",
                    lambda kind, **info: log.append(dict(type=kind, **info)),
                    uuid4().hex,
                    connection=object(),
                )
                with patch.object(transport, "complete", return_value=(row, {})):
                    out = decisions.read_report(dec, s, user, ctx, frame)
                self.assertEqual(out["action"], "schedule")
                self.assertEqual(log[0]["args"]["action"], "query")
                self.assertEqual(log[-1]["type"], "intent_resolution")
                self.assertEqual(bool(out.get("hypothetical")), not out["allow"])

            run(deepcopy(submitted))
            for invalid in (
                dict(submitted, allow=not submitted["allow"]),
                dict(submitted, action="clarify"),
                dict(submitted, changes=[{"target": "M01", "kind": "fault", "start": 600, "end": 721}]),
            ):
                with self.assertRaises(Problem):
                    run(invalid)
        self.assertTrue(ctx["allow"])
        self.assertEqual(ctx["events"], course.load("S2")["events"])

    def test_bad_retrieval_questions_get_precise_feedback(self):
        s = course.load("S3")
        ctx = dict(snapshot=s["digest"], last=uuid4().hex, events=s["events"], allow=True)
        question = "如果 M01 在 12:00 恢复，试算一下。"
        frame = followup.interpret(s, question, ctx)
        correct = {
            k: frame[k] for k in ("action", "topic", "subjects", "queries", "goals", "allow", "changes")
        }
        dec = decisions.Decisions("live", lambda *a, **k: None, uuid4().hex, connection=object())
        with patch.object(
            transport, "complete", side_effect=[(dict(correct, queries=[]), {}), (correct, {})]
        ) as remote:
            actual = decisions.read_report(dec, s, question, ctx, frame)
        self.assertTrue(actual["hypothetical"])
        packet = remote.call_args_list[-1].args[2]
        self.assertEqual(packet["checked_changes"], [dict(target="M01", kind="fault", start=600, end=720)])
        self.assertEqual(packet["query_count"], 0)
        self.assertEqual(actual["events"][0]["end"], 720)
        self.assertEqual(ctx["events"][0]["end"], 840)
