"""Sensitivity analysis changes one end time on copies only. Verify against independent runs."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from studio import course, recovery, validator
from studio.base import Clarify, Problem, clock
from qa.support import SCENES, local_case
from studio.language import interpret


class RecoveryTests(unittest.TestCase):
    def study(self, case, allowed=True):
        s = course.load(case)
        reference = deepcopy(s)
        event = next(e for e in s["events"] if e["kind"] == "fault")
        study = recovery.measure(s, s["events"], allowed, event["id"], detail=True)
        self.assertEqual(reference, s)
        self.assertEqual(study["rejected"], 0)
        self.assertEqual(study["count"], len(study["points"]))
        return study

    def test_changed_release_threshold_by_minute(self):
        for case, allowed, boundary in [("S2", True, 750), ("S2", False, 630), ("S3", True, 630)]:
            with self.subTest(case=case, allowed=allowed):
                data = self.study(case, allowed)
                self.assertEqual(data["all_on_time"], [dict(first=601, last=boundary, value=True)])
                self.assertEqual(data["urgent_on_time"][-1]["last"], 840 if allowed and case == "S2" else 720)
                by_minute = {p["minute"]: p for p in data["points"]}
                for minute in [boundary - 1, boundary, boundary + 1]:
                    p = by_minute[minute]
                    expected = "substitute" if allowed and case == "S2" else "right_shift"
                    self.assertEqual(p["strategy"], expected)
                    self.assertEqual(
                        p["metrics"][expected]["total_delay"], max(0, minute - boundary), clock(minute)
                    )
                    self.assertEqual("substitute" in p["metrics"], allowed)
                if case == "S2" and allowed:
                    self.assertEqual(by_minute[630]["strategy"], "right_shift")
                    self.assertEqual(by_minute[631]["strategy"], "substitute")

    def test_same_time_matches_verified_plans_across_all_scopes(self):
        for case in SCENES:
            with self.subTest(case=case):
                study = self.study(case)
                event = study["event"]
                if event["end"] <= study["last"]:
                    point = study["points"][event["end"] - study["first"]]
                    result = local_case(self, case)["result"]
                    self.assertEqual(result["recommended"], point["strategy"])
                    for key, metrics in point["metrics"].items():
                        self.assertEqual(metrics, result["candidates"][key]["metrics"])
                else:
                    self.assertLess(study["last"], event["end"])
                    self.assertEqual(case, "E05")

    def test_conflicting_or_ambiguous_intervals(self):
        s = course.load("BASE")
        events = interpret(s, "M01 13点到14点又故障，M03 13点到14点故障")["events"]
        with self.assertRaises(Clarify):
            recovery.asked_event(s, interpret(s, "M01 最迟几点恢复？", dict(events=events)))
        with self.assertRaises(Problem):
            recovery.measure(s, events, True, "missing")
        first = recovery.measure(s, events, True, events[0]["id"])
        self.assertEqual(first["last"], 780)
        self.assertNotIn("points", first)

    def test_proposals_must_survive_independent_review(self):
        s = course.load("S2")
        real = validator.validate

        def without_substitute(snapshot, events, plan, strategy, allow):
            report = real(snapshot, events, plan, strategy, allow)
            if strategy == "substitute":
                report["valid"] = False
            return report

        with patch.object(validator, "validate", side_effect=without_substitute):
            study = recovery.measure(s, s["events"], True, s["events"][0]["id"])
            self.assertGreater(study["rejected"], 0)
            self.assertEqual(study["all_on_time"][-1]["last"], 630)
            self.assertEqual([b["value"] for b in study["strategies"]], ["right_shift"])
