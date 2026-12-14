"""Sandbox invariants and independent oracles using only topic 3 course snapshots."""

import unittest
from collections import Counter
from copy import deepcopy
from random import Random
from unittest.mock import patch

from studio import course, headroom, manual, manual_checks, simulation, solver, validator
from studio.base import Problem, dump, sha


def plans(s, events):
    for strategy in ("right_shift", "substitute"):
        for item in solver.propose(s, events, strategy):
            plan = item["plan"]
            report = validator.validate(s, events, plan, strategy)
            if report["valid"]:
                yield dict(report, plan=plan)


def scene(ref, strategy="right_shift"):
    s = course.load(ref)
    candidates = (c for c in plans(s, s["events"]) if c["strategy"] == strategy)
    return s, min(candidates, key=validator.score)["plan"]


def edit(s, p, task, start, method="flow", *, machine=None, at=None, **policy):
    move = dict(
        task=task,
        machine=machine or p[task]["machine"],
        start=start,
        at=at if at is not None else s["as_of"],
        method=method,
    )
    return manual.edit(s, s["events"], p, move, **policy)


class ManualTests(unittest.TestCase):
    def rejected(self, report, check):
        self.assertFalse(report["valid"])
        self.assertEqual(report["checks"], [])
        self.assertTrue(report["violations"])
        self.assertIn(check, {v["check"] for v in report["violations"]})
        self.assertFalse({"metrics", "orders", "on_time", "changes", "steps"}.intersection(report))
        return " ".join(v["message"] for v in report["violations"] if v["check"] == check)

    def test_one_move_three_methods_no_aliases(self):
        s, p = scene("S2", "substitute")
        before = deepcopy((s, p))
        exact = edit(s, p, "T05", 670, "exact")
        message = self.rejected(exact, "overlap")
        for text in ("M02", "T05", "T02", "12:00", "12:10", "10 分钟"):
            self.assertIn(text, message)
        gap = edit(s, p, "T05", 670, "gap")
        self.assertTrue(gap["valid"])
        self.assertEqual(set(gap["steps"]), {"T05"})
        self.assertEqual(gap["plan"]["T05"]["start"], 840)
        self.assertEqual(gap["orders"]["J05"]["delay"], 60)
        self.assertEqual(gap["orders"]["J02"]["delay"], 0)
        flow = edit(s, p, "T05", 670)
        self.assertEqual(flow["checks"], list(manual_checks.CHECKS))
        self.assertEqual(flow["plan"]["T02"]["start"], 730)
        self.assertEqual(flow["orders"]["J02"]["delay"], 10)
        self.assertEqual(flow["orders"]["J05"]["delay"], 0)
        self.assertIn("T05", str(flow["steps"]["T02"]))
        self.assertEqual(flow["metrics"]["total_shift"], 140)  # Always relative to the course baseline.
        self.assertEqual(flow["plan_sha256"], sha(flow["plan"]))
        self.assertEqual(flow["previous_sha256"], sha(p))
        # A feasible manual branch is not necessarily a valid formal algorithm result.
        self.assertFalse(validator.validate(s, s["events"], flow["plan"], "substitute")["valid"])
        flow["plan"]["T01"]["start"] += 1
        flow["changes"]["T05"]["before"]["start"] += 1
        self.assertEqual((s, p), before)

    def test_availability_edges_and_earlier_start(self):
        s, p = scene("S3")
        self.assertTrue(edit(s, p, "T05", 660, "exact")["valid"])
        self.assertIn("外部占用", self.rejected(edit(s, p, "T05", 661, "exact"), "calendar"))
        self.assertIn("故障", self.rejected(edit(s, p, "T02", 839, "exact"), "calendar"))
        no_change = edit(s, p, "T02", 839, "gap")
        self.assertEqual(no_change["steps"], {})
        self.assertIn("故障", str(no_change["explanation"]))
        for method in ("gap", "flow"):
            out = edit(s, p, "T05", 661, method)
            self.assertEqual(out["plan"]["T05"]["start"], 960)
            self.assertIn("59 分钟", str(out["steps"]))
            self.assertEqual(out["orders"]["J05"]["delay"], 180)
        s, p = scene("E04")
        # Moving the turning operation to the other lathe must preserve the previous running batch
        # and its immediately adjacent external reservation. An earlier finish does not pull successors.
        out = edit(s, p, "B02T1", 600, "flow", machine="M05")
        self.assertTrue(out["valid"])
        self.assertEqual(out["plan"]["B02T1"]["start"], 750)
        self.assertEqual(set(out["steps"]), {"B02T1"})
        self.assertIn("B03T1", str(out["steps"]))
        self.assertIn("外部占用", str(out["steps"]))
        self.assertEqual(out["plan"]["B02T2"], p["B02T2"])

    def test_ties_authorization_and_order_of_operations(self):
        s, right = scene("S2")
        _, alt = scene("S2", "substitute")
        for policy in (dict(allow=False), dict(blocked={"T02": ["M02"]})):
            for method in manual.METHODS:
                self.rejected(edit(s, right, "T02", 720, method, machine="M02", **policy), "policy")
            # At 12:00 incoming T02 precedes unstarted T03. Returning to source is still lawful.
            back = edit(s, alt, "T02", 720, "flow", machine="M01", **policy)
            self.assertTrue(back["valid"], back["violations"])
            self.assertEqual(back["plan"], right)
            self.assertIn("T03", str(back["steps"]["T06"]))
        for machine in ("M02", "M03", "M08"):
            self.rejected(edit(s, right, "T03", 720, machine=machine), "eligibility")
        # T03 and T06 must stay in order in a single-slot edit.
        self.assertIn("T03", self.rejected(edit(s, right, "T06", 899, "exact"), "precedence"))
        self.assertIn("T06", self.rejected(edit(s, right, "T03", 841, "gap"), "precedence"))
        # A task moved within the same lane keeps its position in flow and may change it in gap.
        self.assertEqual(edit(s, right, "T02", 900, "flow")["plan"]["T03"]["start"], 1020)
        self.assertEqual(edit(s, right, "T02", 900, "gap")["plan"]["T03"]["start"], 840)

    def test_snapshot_and_playback_freeze(self):
        s, p = scene("S2", "substitute")
        for method in manual.METHODS:
            for task in ("T01", "T04"):
                self.rejected(edit(s, p, task, p[task]["start"], method), "protected")
            for at in (660, 719, 720, 900):
                self.rejected(edit(s, p, "T05", 670, method, at=at), "frozen")
        moved = edit(s, p, "T05", 670, at=659)["plan"]
        self.assertTrue(edit(s, moved, "T02", 740, at=729)["valid"])
        self.rejected(edit(s, moved, "T02", 740, at=730), "frozen")
        self.rejected(edit(s, moved, "T02", 690, "exact", at=710), "frozen")
        # T05 is now executing on M02. A transfer to an earlier requested slot must queue behind it.
        _, right = scene("S2")
        keep = edit(s, right, "T02", 600, "flow", machine="M02", at=660)
        self.assertEqual(keep["plan"]["T05"], right["T05"])
        self.assertEqual(keep["plan"]["T02"]["start"], 720)
        self.assertTrue(keep["valid"])
        s, p = scene("E03")
        self.assertEqual(p["B01T2"]["start"], s["as_of"])
        self.assertTrue(edit(s, p, "B01T2", 601, at=600)["valid"])
        self.rejected(edit(s, p, "B01T2", 601, at=601), "frozen")

    def test_hypothetical_material_maintenance_and_cross_day(self):
        s, _ = scene("S2")
        events = [
            *s["events"],
            dict(id="wait", kind="material", target="T05", start=600, end=690),
            dict(id="hold", kind="maintenance", target="M02", start=740, end=800),
        ]
        p = next(plans(s, events))["plan"]
        move = dict(task="T05", machine="M02", start=680, at=600, method="exact")
        self.assertIn("待料", self.rejected(manual.edit(s, events, p, move), "calendar"))
        self.assertEqual(manual.edit(s, events, p, dict(move, method="gap"))["plan"]["T05"]["start"], 800)
        trial = manual.edit(s, events, p, dict(move, start=1460, method="flow"))
        self.assertEqual(trial["orders"]["J05"]["end"], 1520)
        self.assertIn("次日", str(trial["steps"]))
        self.assertEqual(len(s["events"]), 1)

    def test_reject_tampering_even_on_physically_feasible_rows(self):
        s, p = scene("S2", "substitute")
        for method in manual.METHODS:
            start = 865 if method == "exact" else 670
            move = dict(task="T05", machine="M02", start=start, at=600, method=method)
            trial = manual.edit(s, s["events"], p, move)
            self.assertTrue(trial["valid"])
            altered = deepcopy(trial["plan"])
            # Alter a slot without creating overlaps. A static feasibility check alone would miss this.
            key = "T02" if method == "flow" else "T05"
            altered[key]["start"] += 1
            altered[key]["end"] += 1
            with patch.object(solver, "gap", side_effect=AssertionError("solver must not run")):
                self.assertTrue(manual_checks.validate(s, s["events"], altered)["valid"])
                checked = manual_checks.validate(s, s["events"], altered, previous=p, move=move)
                self.rejected(checked, "edit")
        for data, check in (
            ({i: row for i, row in p.items() if i != "T06"}, "scope"),
            (p | {"T02": dict(p["T02"], start=True)}, "scope"),
            (p | {"T02": dict(p["T02"], end=830)}, "duration"),
            (p | {"T04": dict(p["T04"], start=490, end=670)}, "protected"),
            (p | {"T02": dict(p["T02"], machine="M03")}, "eligibility"),
        ):
            self.rejected(manual_checks.validate(s, s["events"], data), check)
        self.rejected(manual_checks.validate(s, [], p), "calendar")
        self.rejected(manual_checks.validate(s, s["events"], p, previous=s["before"]), "scope")
        self.rejected(edit(s, p, "T05", 590, "exact"), "release")
        self.rejected(manual_checks.validate(s, s["events"], p, blocked={"T02": ["M01"]}), "policy")

    def test_malformed_inputs_and_cycle(self):
        s, p = scene("S2")
        move = dict(task="T02", machine="M01", start=740, at=600, method="flow")
        for key, value in (
            ("task", "A01T1"),
            ("machine", []),
            ("start", True),
            ("start", -1),
            ("start", 681.25),
            ("at", 599),
            ("method", "auto"),
            ("end", 860),
        ):
            with self.assertRaises(Problem):
                manual.edit(s, s["events"], p, move | {key: value})
        with self.assertRaises(Problem):
            manual.edit(s, s["events"], s["before"], move)
        with self.assertRaises(Problem):
            manual_checks.validate(s, s["events"], p, at=630)
        # Deliberately corrupt the algorithm's queue, without modifying any course data.
        with patch.object(manual, "_queue_parents", return_value={"T03": "T06"}):
            out = manual.edit(s, s["events"], p, move)
        reason = self.rejected(out, "precedence")
        for part in ("循环", "T03", "T06"):
            self.assertIn(part, reason)

    def test_against_headroom_on_every_valid_strategy(self):
        for item in course.catalog():
            s = course.load(item["ref"])
            for candidate in plans(s, s["events"]):
                p = candidate["plan"]
                seq = headroom.Sequence(s, s["events"], candidate)
                for i, limit in seq.limits()["tasks"].items():
                    for delay in {0, 1, 10, 1440, limit["minutes"], limit["minutes"] + 1}:
                        with self.subTest(ref=s["ref"], key=candidate["strategy"], task=i, delay=delay):
                            expected = seq.project(i, delay)
                            report = edit(s, p, i, p[i]["start"] + delay)
                            self.assertTrue(report["valid"], report["violations"])
                            self.assertEqual(report["plan_sha256"], expected["projection_sha256"])
                            self.assertEqual(set(report["steps"]), set(expected["moves"]))
                            self.assertTrue(all(report["steps"].values()))
                            self.assertEqual(
                                report["metrics"]["total_delay"] - candidate["metrics"]["total_delay"],
                                expected["extra"],
                            )

    def test_first_gap_against_independent_minute_occupancy(self):
        for item in course.catalog():
            s = course.load(item["ref"])
            p = next(plans(s, s["events"]))["plan"]
            for i, task in s["tasks"].items():
                if task["protected"]:
                    continue
                for m in task["eligible"]:
                    floor = max(
                        [s["as_of"], task["release"], s["machines"][m]["available"]]
                        + [p[pre]["end"] for pre in task["after"]]
                    )
                    occupied = set()
                    for j, q in p.items():
                        if j != i and q["machine"] == m:
                            occupied.update(range(q["start"], q["end"]))
                    for event in s["events"]:
                        if event["target"] == m:
                            occupied.update(range(event["start"], event["end"]))
                    upper = min(
                        (p[j]["start"] for j, t in s["tasks"].items() if i in t["after"]), default=10**8
                    )
                    for start in {floor, floor + 1, p[i]["start"] - 1, p[i]["start"], p[i]["start"] + 1}:
                        with self.subTest(ref=s["ref"], task=i, machine=m, start=start):
                            earliest = max(floor, start)
                            while not occupied.isdisjoint(range(earliest, earliest + task["duration"])):
                                earliest += 1
                            trial = edit(s, p, i, start, "gap", machine=m)
                            self.assertEqual(trial["plan"][i]["start"], earliest)
                            if earliest + task["duration"] > upper:
                                self.rejected(trial, "precedence")
                            else:
                                self.assertTrue(trial["valid"], trial["violations"])
                                self.assertTrue(set(trial["steps"]) <= {i})


def sweep():
    """Run via python -B -m qa.test_manual. Extra cross-checks outside the routine fast test suite."""
    check = unittest.TestCase()
    counts, rng = Counter(), Random(20261214)

    def replay(s, trial):
        run = simulation.simulate(s, s["events"], trial["plan"])
        for field in ("plan_sha256", "metrics", "orders"):
            check.assertEqual(run[field], trial[field])
        counts["executions"] += 1

    def verify(s, p, move):
        result = manual.edit(s, s["events"], p, move)
        if result["valid"]:
            check.assertEqual(set(result["steps"]), {i for i in p if p[i] != result["plan"][i]})
            check.assertTrue(all(result["steps"].values()))
        else:
            check.assertNotEqual(move["method"], "flow", result["violations"])
            check.assertNotIn("edit", {v["check"] for v in result["violations"]})
        return result

    for item in course.catalog():
        s = course.load(item["ref"])
        counts["snapshots"] += 1
        for candidate in plans(s, s["events"]):
            counts["candidates"] += 1
            p = candidate["plan"]
            baseline = sha([s, p])
            seq = headroom.Sequence(s, s["events"], candidate)
            for i, task in s["tasks"].items():
                if task["protected"]:
                    continue
                for delay in (0, 1, 7, 30, 60, 120, 300, 900, 43200):
                    trial = edit(s, p, i, p[i]["start"] + delay)
                    check.assertTrue(trial["valid"], trial["violations"])
                    check.assertEqual(trial["plan_sha256"], seq.project(i, delay)["projection_sha256"])
                    replay(s, trial)
                    counts["projections"] += 1
                for machine in task["eligible"]:
                    for minute in range(s["as_of"], s["as_of"] + 601, 10):
                        for method in manual.METHODS:
                            move = dict(task=i, machine=machine, start=minute, at=s["as_of"], method=method)
                            out = verify(s, p, move)
                            counts[method + ("_valid" if out["valid"] else "_rejected")] += 1
                            if out["valid"] and minute in (600, 660, 710, 780, 1100):
                                replay(s, out)
            check.assertEqual(sha([s, p]), baseline)
        for strategy in ("right_shift", "substitute"):
            _, source = scene(item["ref"], strategy)
            baseline = sha([s, source])
            for _ in range(30):
                p, at = source, s["as_of"]
                for _step in range(8):
                    pending = [
                        i
                        for i, t in s["tasks"].items()
                        if not t["protected"] and (at == s["as_of"] or p[i]["start"] > at)
                    ]
                    if not pending:
                        break
                    i = rng.choice(pending)
                    move = dict(
                        task=i,
                        machine=rng.choice(s["tasks"][i]["eligible"]),
                        start=max(0, p[i]["start"] + rng.randint(-120, 120)),
                        at=at,
                        method=rng.choice(("gap", "exact", "flow", "flow")),
                    )
                    original = sha(p)
                    out = verify(s, p, move)
                    check.assertEqual(sha(p), original)
                    if not out["valid"]:
                        counts["walk_rejected"] += 1
                        continue
                    for j, row in p.items():
                        if s["tasks"][j]["protected"] or (at > s["as_of"] and row["start"] <= at):
                            check.assertEqual(out["plan"][j], row)
                        else:
                            check.assertGreaterEqual(out["plan"][j]["start"], at)
                    replay(s, out)
                    counts["walk_valid"] += 1
                    p = out["plan"]
                    at += rng.randint(0, 30)
            check.assertEqual(sha([s, source]), baseline)
    return dict(seed=20261214, **counts)


if __name__ == "__main__":
    print(dump(sweep()))
