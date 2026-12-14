"""Execute only course tasks. Cross-check the event trace against independent interval/solver views."""

from collections import Counter
from copy import deepcopy
from unittest import TestCase

from studio import course, solver, validator
from studio.base import Problem, dump, parse, sha
from studio.simulation import simulate


def frame(run, at):
    return next(f for f in reversed(run["frames"]) if f["at"] <= at)


def disrupted(s, events=None):
    return simulate(s, s["events"] if events is None else events, s["before"], mode="disrupted")


def trial(s, strategy="substitute"):
    return solver.propose(s, s["events"], strategy)[0]["plan"]


class SimulationTests(TestCase):
    def check_trace(self, s, run):
        self.assertEqual(parse(dump(run)), run)
        self.assertEqual(run["snapshot"], s["digest"])
        self.assertEqual(run["calendar"], sha(run["events"]))
        records = run["frames"]
        times = [f["at"] for f in records]
        self.assertEqual(sorted(set(times)), times)
        self.assertIn(s["as_of"], times)
        self.assertEqual((times[0], times[-1]), (s["start"], run["end"]))
        plan, events = run["plan"], run["events"]
        self.assertEqual(run["plan_sha256"], sha(plan))
        self.assertEqual(run["finish"], max(p["end"] for p in plan.values()))
        bounds = [o["due"] for o in s["orders"].values()] + [e["end"] for e in events]
        self.assertEqual(run["end"], max([run["finish"], *bounds]))
        history = [(r["at"], c) for r in records for c in r["changes"]]
        for field, kind in (("start", "start"), ("end", "complete")):
            expected = [(p[field], i) for i, p in plan.items()]
            actual = [(at, c["task"]) for at, c in history if c["kind"] == kind]
            self.assertCountEqual(actual, expected)
            transitions = [(at, c["event"]) for at, c in history if c["kind"] == "event_" + field]
            self.assertCountEqual(transitions, [(e[field], e["id"]) for e in events])
        for field, kind in (("end", "deliver"), ("due", "due")):
            expected = [(o[field], j) for j, o in run["orders"].items()]
            actual = [(at, c["order"]) for at, c in history if c["kind"] == kind]
            self.assertCountEqual(actual, expected)
        # The event ledger accounts for every minute between nominal and actual start,
        # including planned holds without a physical blocker.
        for i, p in plan.items():
            cursor = s["before"][i]["start"]
            for span in run["waits"][i]:
                self.assertEqual(span["start"], cursor)
                self.assertGreater(span["end"], cursor)
                self.assertEqual(frame(run, cursor)["tasks"][i]["by"], span["by"])
                cursor = span["end"]
            self.assertEqual(cursor, max(p["start"], s["before"][i]["start"]))
        # Interval oracle: evaluate every production minute, never advance the engine.
        for at in range(run["start"], run["end"] + 1):
            r = frame(run, at)
            running = {p["machine"]: i for i, p in plan.items() if p["start"] <= at < p["end"]}
            done = {i for i, p in plan.items() if p["end"] <= at}
            self.assertEqual({i for i, t in r["tasks"].items() if t["state"] == "completed"}, done)
            self.assertEqual(
                {i for i, t in r["tasks"].items() if t["state"] == "running"}, set(running.values())
            )
            counts = Counter(t["state"] for t in r["tasks"].values())
            for k in ("running", "pending", "blocked", "completed"):
                self.assertEqual(r["counts"][k], counts[k])
            self.assertEqual(r["counts"]["delivered"], sum(o["end"] <= at for o in run["orders"].values()))
            self.assertEqual(
                r["counts"]["overdue"], sum(o["due"] <= at < o["end"] for o in run["orders"].values())
            )
            for m, state in r["machines"].items():
                active = [e["id"] for e in events if e["target"] == m and e["start"] <= at < e["end"]]
                queue = sorted(
                    (p["start"], i) for i, p in plan.items() if p["machine"] == m and p["start"] > at
                )
                self.assertEqual(state["task"], running.get(m))
                self.assertEqual(set(state["active"]), set(active))
                self.assertEqual(state["queue"], [i for _, i in queue])
                self.assertFalse(active and state["task"])

    def test_all_course_snapshots_all_candidates(self):
        for item in course.catalog():
            s = course.load(item["ref"])
            original = deepcopy(s)
            events = s["events"]
            with self.subTest(ref=item["ref"]):
                nominal = simulate(s, events, s["before"], mode="nominal")
                self.assertEqual(nominal["plan"], s["before"])
                self.assertEqual(nominal["metrics"]["task_changes"], 0)
                self.check_trace(s, nominal)
                impacted = disrupted(s)
                self.check_trace(s, impacted)
                for strategy in ("right_shift", "substitute"):
                    for proposal in solver.propose(s, events, strategy):
                        plan = proposal["plan"]
                        expected = validator.validate(s, events, plan, strategy)
                        self.assertTrue(expected["valid"], expected["violations"])
                        verified = simulate(s, events, plan)
                        self.assertEqual(verified["plan"], plan)
                        for key in ("plan_sha256", "metrics", "orders"):
                            self.assertEqual(verified[key], expected[key])
                        self.check_trace(s, verified)
                        if strategy == "right_shift":
                            for key in ("plan", "metrics", "orders", "frames", "waits"):
                                self.assertEqual(impacted[key], verified[key])
                self.assertEqual(s, original)

    def test_recovery_every_minute_independent_right_shift(self):
        for item in course.catalog():
            if item["ref"] == item["dataset"]:
                continue
            s = course.load(item["ref"])
            fault = next(e for e in s["events"] if e["kind"] == "fault")
            for end in range(fault["start"] + 1, 1 + max(o["due"] for o in s["orders"].values())):
                events = [dict(e, end=end) if e is fault else e for e in s["events"]]
                expected = solver.propose(s, events, "right_shift")[0]["plan"]
                self.assertEqual(disrupted(s, events)["plan"], expected, (item["ref"], end))

    def test_direct_queue_dependency_delivery_and_ties(self):
        s = course.load("S2")
        result = disrupted(s)
        self.assertEqual(frame(result, 599)["machines"]["M01"]["task"], "T01")
        at = frame(result, 600)
        self.assertEqual(at["tasks"]["T02"]["by"], [s["events"][0]["id"]])
        self.assertEqual(at["machines"]["M01"]["state"], "fault")
        self.assertEqual(at["machines"]["M02"]["task"], "T04")
        self.assertEqual(at["machines"]["M02"]["queue"], ["T05"])
        self.assertEqual(frame(result, 720)["tasks"]["T03"]["by"], ["T02"])
        self.assertEqual(frame(result, 780)["tasks"]["T06"]["by"], ["T03"])
        self.assertEqual(frame(result, 780)["machines"]["M03"]["state"], "waiting")
        self.assertEqual(frame(result, 840)["counts"]["overdue"], 1)
        self.assertEqual(frame(result, 930)["counts"]["overdue"], 0)
        self.assertEqual(result["orders"]["J03"]["delay"], 90)
        fixed = simulate(s, s["events"], trial(s))
        self.assertEqual(frame(fixed, 600)["tasks"]["T02"]["by"], ["T04", "T05"])
        actions = [c["kind"] for c in frame(fixed, 720)["changes"]]
        self.assertLess(actions.index("complete"), actions.index("event_end"))
        self.assertLess(actions.index("event_end"), actions.index("start"))
        self.assertEqual(fixed["orders"]["J03"]["end"], 810)
        self.assertTrue(all(c["met"] for c in frame(fixed, 840)["changes"] if c["kind"] == "due"))
        self.assertEqual(fixed["metrics"]["total_delay"], 0)

    def test_nominal_keeps_database_busy_only_and_cross_dataset_isolation(self):
        s = course.load("E04")
        baseline = simulate(s, [], s["before"], mode="nominal")
        self.assertEqual(frame(baseline, 630)["machines"]["M08"]["state"], "busy")
        self.assertEqual(frame(baseline, 630)["machines"]["M05"]["state"], "idle")
        impacted = disrupted(s)
        self.assertEqual(frame(impacted, 630)["machines"]["M05"]["state"], "busy")
        self.assertEqual(frame(impacted, 600)["machines"]["M06"]["task"], "B01T2")
        self.assertEqual(frame(impacted, 600)["machines"]["M04"]["state"], "fault")
        self.assertNotIn("M01", frame(impacted, 600)["machines"])
        base = course.load("S3")
        with self.assertRaises(Problem):
            simulate(s, s["events"], base["before"], mode="nominal")
        with self.assertRaises(Problem):
            simulate(base, base["events"][:1], trial(base, "right_shift"))

    def test_arrival_one_minute_too_late_for_contiguous_slot(self):
        s = course.load("S3")
        event = dict(kind="material", target="T05", id="U01", start=600, end=661, origin="user")
        result = disrupted(s, s["events"] + [event])
        self.assertEqual(frame(result, 660)["tasks"]["T05"]["by"], ["U01"])
        self.assertEqual(frame(result, 661)["tasks"]["T05"]["rules"], ["D19"])
        self.assertEqual(frame(result, 661)["machines"]["M02"]["state"], "waiting")
        self.assertEqual(frame(result, 720)["machines"]["M02"]["state"], "busy")
        self.assertEqual(result["plan"]["T05"]["start"], 960)
        self.assertEqual(result["orders"]["J05"]["delay"], 180)
        on_time = disrupted(s, s["events"] + [dict(event, end=660)])
        self.assertEqual(on_time["plan"]["T05"]["end"], 720)
        self.assertEqual(on_time["orders"]["J05"]["delay"], 0)

    def test_overlapping_and_adjacent_calendar_events(self):
        s = course.load("S2")
        events = s["events"] + [
            dict(kind="maintenance", target="M01", id="U01", start=700, end=780),
            dict(kind="busy", target="M01", id="U02", start=780, end=840),
        ]
        run = disrupted(s, events)
        self.assertEqual(len(frame(run, 700)["machines"]["M01"]["active"]), 2)
        self.assertEqual(frame(run, 700)["machines"]["M01"]["state"], "fault")
        self.assertEqual(frame(run, 720)["machines"]["M01"]["state"], "maintenance")
        self.assertEqual(frame(run, 780)["machines"]["M01"]["state"], "busy")
        self.assertEqual(run["plan"]["T02"]["start"], 840)
        self.assertEqual(disrupted(s, events[::-1])["frames"], run["frames"])

    def test_simultaneous_reasons_keep_stable_order_when_start_times_cross(self):
        s = course.load("S2")
        events = [
            dict(s["events"][0], end=1000),
            dict(id="U01", kind="material", target="T05", start=600, end=930),
            dict(id="U02", kind="maintenance", target="M02", start=800, end=900),
            dict(id="U03", kind="busy", target="M01", start=800, end=900),
        ]
        result = disrupted(s, events)
        rerun = simulate(s, events, result["plan"])
        self.assertEqual(result["frames"], rerun["frames"])
        changes = [c["task"] for c in frame(result, 800)["changes"] if c["kind"] == "blocked"]
        self.assertEqual(changes, ["T02", "T03", "T05"])

    def test_late_recovery_and_non_tick_clock(self):
        s = course.load("S2")
        recovery = 600 + 30 * 1440
        calendar = [dict(s["events"][0], end=recovery)]
        result = disrupted(s, calendar)
        self.assertEqual(result["finish"], recovery + 210)
        self.assertLess(len(result["frames"]), 15)
        self.assertIn("+30天", frame(result, 600)["tasks"]["T02"]["reason"])
        # Retain future changes after all orders have completed.
        late = s["events"] + [dict(kind="maintenance", target="M01", id="U01", start=1320, end=1510)]
        result = simulate(s, late, trial(s))
        self.assertEqual((result["finish"], result["end"]), (840, 1510))
        self.assertEqual(frame(result, 1441)["machines"]["M01"]["state"], "maintenance")
        self.assertEqual(frame(result, 1510)["machines"]["M01"]["state"], "idle")

    def test_manual_wait_and_loss_of_window_without_an_outage_yet(self):
        s = course.load("S3")
        plan = trial(s, "right_shift")
        plan["T05"].update(start=960, end=1020)
        run = simulate(s, s["events"], plan)
        self.assertEqual(frame(run, 660)["tasks"]["T05"]["state"], "pending")
        self.assertEqual(frame(run, 660)["tasks"]["T05"]["by"], [])
        self.assertEqual(frame(run, 661)["tasks"]["T05"]["rules"], ["D19"])
        self.assertEqual(frame(run, 720)["tasks"]["T05"]["rules"], ["D05"])
        self.assertEqual(run["plan"], plan)
        self.assertEqual(run["orders"]["J05"]["delay"], 180)
        run["plan"]["T05"]["start"] = 0
        run["events"][0]["end"] = 0
        self.assertEqual(plan["T05"]["start"], 960)
        self.assertEqual(s["events"][0]["end"], 840)

    def test_invalid_requests_are_not_silently_repaired(self):
        s = course.load("S2")
        plan = trial(s)
        events = s["events"]
        for task, changes in [
            ("T01", dict(start=481, end=601)),
            ("T04", dict(start=481, end=661)),
            ("T02", dict(machine="M03")),
            ("T02", dict(machine="M06")),
            ("T05", dict(machine="M01", start=840, end=900)),
            ("T03", dict(start=719, end=779)),
            ("T02", dict(start=719, end=839)),
            ("T06", dict(start=779, end=809)),
            ("T06", dict(end=811)),
            ("T06", dict(start=780.0)),
            ("T06", dict(start=True)),
            ("T06", dict(extra=1)),
        ]:
            bad = deepcopy(plan)
            bad[task].update(changes)
            with self.subTest(task=task, changes=changes), self.assertRaises(Problem):
                simulate(s, events, bad)
        for mode in ("nominal", "disrupted", "unknown"):
            with self.assertRaises(Problem):
                simulate(s, events, plan, mode=mode)
        for invalid in (None, [], {}, {"T01": None}, s["before"]):
            with self.assertRaises(Problem):
                simulate(s, events, invalid)
        with self.assertRaises(Problem):
            disrupted(s, events + [dict(kind="fault", target="M02", start=600, end=650, id="U01")])
