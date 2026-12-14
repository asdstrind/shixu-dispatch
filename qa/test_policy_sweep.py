"""Exhaustive minute and permission cross-check using the eight course cases."""

import unittest
from copy import deepcopy
from itertools import combinations

from studio import course, solver, validator


class PolicySweepTests(unittest.TestCase):
    def check_free_minutes(self, snapshot, events, plan):
        # Independent oracle: remove individual occupied minutes, then group
        # adjacent free minutes. No use of the production interval-merging code.
        first = snapshot["as_of"]
        end = max(order["due"] for order in snapshot["orders"].values())
        report = solver.availability(snapshot, events, plan)
        self.assertEqual((report["start"], report["end"]), (first, end))
        for machine, resource in snapshot["machines"].items():
            minutes = set()
            if resource["status"] == "available":
                minutes.update(range(max(first, resource["available"]), end))
            for row in plan.values():
                if row["machine"] == machine:
                    minutes.difference_update(range(row["start"], row["end"]))
            for event in events:
                if event["kind"] != "material" and event["target"] == machine:
                    minutes.difference_update(range(event["start"], event["end"]))
            windows = []
            for minute in sorted(minutes):
                if not windows or windows[-1]["end"] != minute:
                    windows.append({"start": minute, "end": minute + 1})
                else:
                    windows[-1]["end"] += 1
            expected = dict(
                windows=windows,
                minutes=len(minutes),
                longest=max((w["end"] - w["start"] for w in windows), default=0),
            )
            self.assertEqual(report["machines"][machine], expected, machine)

    def check_candidates(self, snapshot, events, blocked):
        candidates = {}
        for method in ("right_shift", "substitute"):
            trials = solver.propose(snapshot, events, method, blocked=blocked)
            if method == "right_shift":
                self.assertEqual(len(trials), 1)
            for trial in trials:
                plan = trial["plan"]
                report = validator.validate(snapshot, events, plan, method, blocked=blocked)
                self.assertTrue(report["valid"], report["violations"])
                validator.check_metadata(snapshot, trial)
                self.assertFalse(any(row["machine"] in blocked.get(k, ()) for k, row in plan.items()))
                self.check_free_minutes(snapshot, events, plan)
                self.assertNotIn(report["plan_sha256"], candidates)
                candidates[report["plan_sha256"]] = set(trial["moves"].items())
        return candidates

    def test_every_policy_until_the_last_due_minute(self):
        for ref in ("S1", "S2", "S3", "E01", "E02", "E03", "E04", "E05"):
            snapshot = course.load(ref)
            before = deepcopy(snapshot)
            pairs = sorted(
                (key, machine)
                for key, task in snapshot["tasks"].items()
                if not task["protected"]
                for machine in task["eligible"]
                if machine != snapshot["before"][key]["machine"]
            )
            (fault,) = [event for event in snapshot["events"] if event["kind"] == "fault"]
            last = max(order["due"] for order in snapshot["orders"].values())
            for minute in range(fault["start"] + 1, last + 1):
                events = [dict(e, end=minute) if e is fault else dict(e) for e in snapshot["events"]]
                validator.check_events(snapshot, events)
                all_plans = self.check_candidates(snapshot, events, {})
                for n in range(1, len(pairs) + 1):
                    for banned in combinations(pairs, n):
                        with self.subTest(case=ref, minute=minute, restrictions=banned):
                            blocked = {}
                            for key, machine in banned:
                                blocked.setdefault(key, []).append(machine)
                            actual = self.check_candidates(snapshot, events, blocked)
                            expected = {
                                sig: moves for sig, moves in all_plans.items() if moves.isdisjoint(banned)
                            }
                            self.assertEqual(actual, expected)
            self.assertEqual(snapshot, before)
