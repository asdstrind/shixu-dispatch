"""Additional opt-in pull-forward checks after explicitly pinning slots."""

import unittest
from types import SimpleNamespace

from studio import coach, course, lab, simulation
from studio.base import Problem, sha
from studio.knowledge import Library


def midpoint():
    x = lab.Lab(None, "E02")
    origin = x.evaluate(
        dict(seed="disrupted", moves=[dict(at=600, task="A02T1", machine="M02", start=720, method="exact")])
    )
    base = x.evaluate(x.alternative(origin, 600)["recipe"])
    return x, base


class CompactTests(unittest.TestCase):
    def test_ordered_pull_forward_retains_existing_pins(self):
        x, base = midpoint()
        before = sha(base)
        self.assertEqual(base["orders"]["JA02"]["delay"], 45)
        result = x.compact(base, 600)
        self.assertEqual([i["task"] for i in result["explicit"]], ["A02T2", "A02T3"])
        self.assertEqual(result["pinned"], ["A02T1"])
        final = x.evaluate(result["recipe"])
        self.assertEqual(final["plan"]["A02T1"], base["plan"]["A02T1"])
        self.assertEqual(final["plan"]["A02T2"]["start"], 810)
        self.assertEqual(final["orders"]["JA02"]["end"], 885)
        self.assertEqual(final["metrics"]["late_orders"], 0)
        self.assertEqual(final["orders"], simulation.simulate(x.s, base["events"], final["plan"])["orders"])
        self.assertFalse(x.compact(final, 600)["better"])
        self.assertEqual(before, sha(base))
        self.assertEqual(lab.Lab(None, "E02").evaluate(result["recipe"])["receipt"], result["receipt"])

    def test_no_backdating_even_one_minute(self):
        x, t = midpoint()
        for at in (809, 810, 825, 869, 870, 871, 945):
            result = x.compact(t, at)
            p = x.evaluate(result["recipe"])["plan"]
            if at < 870:
                self.assertEqual(p["A02T2"]["start"], max(810, at + 1))
            else:
                self.assertEqual(p, t["plan"])
            self.assertTrue(all(m["start"] > at for m in result["explicit"]))
        for at in (479, 599, 946):
            with self.assertRaises(Problem):
                x.compact(t, at)
        with self.assertRaises(Problem):
            x.compact(x.evaluate(dict(seed="nominal", moves=[])), 600)

    def test_queues_and_execution_frozen_on_all_case_tracks(self):
        for scene in course.catalog():
            x = lab.Lab(None, scene["ref"])
            tracks = x.replan(dict(recoveries={}, allow=True, blocked={}))["tracks"]
            tracks["waiting"] = x.evaluate(dict(seed="disrupted", moves=[]))
            for t in tracks.values():
                for at in (x.s["as_of"], x.s["as_of"] + 30, t["end"]):
                    result = x.compact(t, at)
                    new = x.evaluate(result["recipe"])

                    def lanes(plan, m):
                        return [
                            i for i in sorted(plan, key=lambda k: plan[k]["start"]) if plan[i]["machine"] == m
                        ]

                    for m in x.s["machines"]:
                        self.assertEqual(lanes(t["plan"], m), lanes(new["plan"], m))
                    for i, p in t["plan"].items():
                        q = new["plan"][i]
                        self.assertLessEqual(q["start"], p["start"])
                        if p["start"] <= at and at > x.s["as_of"] or x.s["tasks"][i]["protected"]:
                            self.assertEqual(p, q)
                        if p != q:
                            self.assertGreaterEqual(q["start"], x.s["before"][i]["start"])

    def test_read_only_assistant_offer(self):
        x, t = midpoint()
        lib = Library()
        self.addCleanup(lib.close)
        x.jobs = SimpleNamespace(library=lib)
        query = dict(
            at=600,
            focus="A02T1",
            text="利用空档提前加工，保留指定。",
            mode="offline",
            compare={"seed": "disrupted", "moves": []},
        )
        a = coach.ask(x, t, query)
        self.assertTrue(a["suggestion"]["better"])
        self.assertIn("14:45", str(a["lines"]))
        self.assertIn("45 分钟变为 0 分钟", str(a["lines"]))
        self.assertEqual(t["metrics"]["total_delay"], 45)
        self.assertIn("D20", [d["id"] for d in a["evidence"]])


if __name__ == "__main__":
    unittest.main()
