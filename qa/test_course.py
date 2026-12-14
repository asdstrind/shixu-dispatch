import unittest
from contextlib import closing
from copy import deepcopy

from studio import course, solver, validator
from studio.base import STRATEGIES, Problem, parse, sha
from studio.knowledge import Library


class CourseTests(unittest.TestCase):
    def test_sources_and_closed_scope(self):
        self.assertEqual(course.verify_files()["tables"], 13)
        items = course.catalog()
        self.assertEqual(sum(c["counts"]["tasks"] for c in items if c["ref"] == c["dataset"]), 32)
        self.assertEqual(len(items), 12)
        for ref in ("S2", "E03", "E05"):
            self.assertEqual(course.load(ref)["applied"][0]["matched"], 1)
        self.assertEqual(len(course.load("S3")["events"]), 2)
        self.assertEqual(len(course.load("S1")["events"]), 1)
        self.assertEqual(set(course.load("BASE")["machines"]), {"M01", "M02", "M03"})
        with self.assertRaises(Problem):
            course.load("LAB")

    def test_inputs_have_no_shared_writable_state(self):
        with closing(course.clone()) as left, closing(course.clone()) as right:
            tables = [row[0] for row in right.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            self.assertEqual(len(tables), 13)
            original = right.serialize()
            left.execute("CREATE TABLE isolated_copy(i INTEGER)")
            self.assertNotEqual(left.serialize(), original)
            self.assertEqual(right.serialize(), original)
            self.assertEqual(course.source(course.DB), original)

    def test_transaction_rollback(self):
        scene = parse(course.source("scenarios/required/S3.json"))
        with closing(course.clone()) as db:
            ds = db.execute("SELECT * FROM datasets WHERE dataset_id='BASE'").fetchone()
            edits = scene["state_changes"]
            with self.assertRaises(Problem):
                course.apply_changes(db, ds, edits + [edits[-1]])
            self.assertEqual(
                db.execute(
                    "SELECT expected_recovery_min FROM equipment_events WHERE dataset_id='BASE'"
                ).fetchone()[0],
                720,
            )
            self.assertFalse(
                db.execute("SELECT * FROM equipment_busy_periods WHERE dataset_id='BASE'").fetchall()
            )
            for change in (
                {"key": {"dataset_id": "BASE", "event_id": "missing"}},
                {"table": "original_schedules"},
                {"values": {"expected_recovery_min": True}},
            ):
                with self.assertRaises(Problem):
                    course.apply_changes(db, ds, [edits[0] | change])
            scene["task_scope"]["equipment_ids"].append("M05")
            with self.assertRaises(Problem):
                course.validate_scope(db, ds, scene)

    def test_invalid_origins(self):
        s = course.load("BASE")
        s["tasks"]["T03"]["after"] = ["T06"]
        with self.assertRaisesRegex(Problem, "成环"):
            course.check_snapshot(s)
        with self.assertRaises(Problem):
            parse('{"T02":1,"T02":2}')

    def test_knowledge(self):
        lib = Library()
        self.addCleanup(lib.close)
        self.assertEqual(len(lib.docs), 38)
        for i in lib.docs:
            self.assertEqual(lib.search(i, "all")[0]["id"], i)
        self.assertFalse(lib.search("HC-D01"))
        self.assertFalse(lib.search("今天的天气怎么样"))
        for q, ids in [
            ("替代设备正在加工怎么办", ["D01", "D04"]),
            ("工序依赖传播", ["D15"]),
            ("恢复时间变化", ["D31"]),
            ("急件优先，比较交期", ["D07"]),
            ("开工偏移总量", ["D29"]),
            ("整批工时", ["D23"]),
            ("最早完工下界", ["D30"]),
        ]:
            self.assertTrue(set(ids) <= {r["id"] for r in lib.search(q)}, q)


def trials(s):
    results = {}
    for strategy in STRATEGIES:
        rows = []
        for trial in solver.propose(s, s["events"], strategy):
            receipt = validator.validate(s, s["events"], trial["plan"], strategy)
            if not receipt["valid"]:
                raise AssertionError(receipt["violations"])
            rows.append(dict(receipt, plan=trial["plan"]))
        if rows:
            results[strategy] = min(rows, key=validator.score)
    return results


class RepairTests(unittest.TestCase):
    def test_required(self):
        expected = {
            "S1": ("right_shift", (0, 0, 0, 0, 90, 3), (0, 0, 0, 1, 120, 1)),
            "S2": ("substitute", (0, 1, 90, 0, 360, 3), (0, 0, 0, 1, 120, 1)),
            "S3": ("right_shift", (120, 2, 330, 0, 720, 3), (240, 2, 330, 1, 600, 3)),
        }
        for ref, (winner, a, b) in expected.items():
            s = course.load(ref)
            check = sha(s)
            pool = trials(s)
            self.assertEqual(validator.score(pool["right_shift"]), a)
            self.assertEqual(validator.score(pool["substitute"]), b)
            self.assertEqual(validator.compare(pool)["strategy"], winner)
            if ref == "S1":
                self.assertEqual(pool[winner]["plan"]["T06"]["end"], 840)
            if ref == "S2":
                self.assertEqual(pool[winner]["plan"]["T02"], dict(machine="M02", start=720, end=840))
                self.assertEqual(pool["right_shift"]["orders"]["J03"]["delay"], 90)
            if ref == "S3":
                w = solver.windows(s, s["events"])["T02"]
                self.assertEqual((w["end"], w["delay"]), (960, 120))
                self.assertEqual(w["options"]["M02"]["end"], 1080)
            pool[winner]["plan"]["T01"]["start"] += 1
            self.assertEqual(check, sha(s))

    def test_extended(self):
        for ref, strategy, total in [
            ("E01", "right_shift", 0),
            ("E02", "substitute", 0),
            ("E03", "right_shift", 0),
            ("E04", "substitute", 90),
            ("E05", "right_shift", 285),
        ]:
            s = course.load(ref)
            pool = trials(s)
            self.assertEqual(validator.compare(pool)["strategy"], strategy)
            self.assertEqual(pool[strategy]["metrics"]["total_delay"], total)
            if ref == "E02":
                self.assertEqual(len(solver.propose(s, s["events"], "substitute")), 4)
                self.assertEqual(pool[strategy]["metrics"]["machine_changes"], 2)
            if ref == "E05":
                w = solver.lower_bounds(s, solver.windows(s, s["events"]))
                self.assertEqual(w["JC02"]["delay"], 285)

    def test_reject_corruption(self):
        s = course.load("S2")
        best = trials(s)["substitute"]["plan"]
        for tid, edits, code in [
            ("T04", dict(start=490), "protected"),
            ("T02", dict(machine="M03"), "eligibility"),
            ("T02", dict(machine="M01"), "strategy"),
            ("T02", dict(end=839), "duration"),
            ("T06", dict(start=750, end=780), "precedence"),
            ("T02", dict(start=660, end=780), "overlap"),
            ("T02", dict(start=599, end=719), "release"),
            ("T05", dict(start=840, end=900), "locality"),
        ]:
            altered = deepcopy(best)
            altered[tid].update(edits)
            check = validator.validate(s, s["events"], altered, "substitute")
            self.assertIn(code, {v["check"] for v in check["violations"]})
            with self.assertRaises(Problem):
                validator.score(check)
        for plan in (s["before"], {}, best | {"T01": None}):
            self.assertFalse(validator.validate(s, s["events"], plan, "right_shift")["valid"])
        self.assertFalse(validator.validate(s, [], best, "substitute")["valid"])
        self.assertFalse(validator.validate(s, s["events"], best, "substitute", False)["valid"])

    def test_every_recovery_minute(self):
        # Vary only the end of the supplied fault and compare to an independent
        # closed form for this specific six-operation baseline.
        s = course.load("S1")
        for t in range(601, 1021):
            s["events"][0]["end"] = t
            pool = trials(s)
            self.assertEqual(pool["right_shift"]["plan"]["T06"]["end"], t + 210)
            self.assertEqual(pool["substitute"]["plan"]["T06"]["end"], max(720, t) + 90)
            self.assertEqual(validator.compare(pool)["strategy"], "right_shift" if t <= 630 else "substitute")

    def test_disabled_resource_and_protected_hit(self):
        s = course.load("S2")
        s["machines"]["M02"]["status"] = "unavailable"
        self.assertFalse(solver.propose(s, s["events"], "substitute"))
        with self.assertRaisesRegex(Problem, "在制"):
            validator.check_events(
                s, [*s["events"], dict(id="test", kind="fault", target="M02", start=600, end=720)]
            )
