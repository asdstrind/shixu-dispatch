"""Independently reconcile the machine inspector with completed and in-progress slots."""

import unittest
from types import SimpleNamespace

from studio import coach, course, lab, simulation
from studio.base import Problem, sha
from studio.knowledge import Library


class OccupationTests(unittest.TestCase):
    def test_every_snapshot_at_all_transitions(self):
        refs = [row["ref"] for row in course.catalog()]
        self.assertEqual(len(refs), 12)
        for ref in refs:
            session = lab.Lab(None, ref)
            tracks = session.replan({"allow": True, "recoveries": {}, "blocked": {}})["tracks"]
            for seed in ("disrupted", "nominal"):
                tracks[seed] = session.evaluate(dict(seed=seed, moves=[]))
            end = max(t["end"] for t in tracks.values())
            for t in tracks.values():
                before = sha(t)
                moments = {
                    at
                    for f in t["frames"]
                    for at in (f["at"] - 1, f["at"], f["at"] + 1)
                    if t["start"] <= at <= end
                }
                for m in session.s["machines"]:
                    jobs = [p for p in t["plan"].values() if p["machine"] == m]
                    locked = set()
                    for e in t["events"]:
                        if e["target"] == m:
                            locked.update(range(max(e["start"], t["start"]), e["end"]))
                    for at in moments | {end}:
                        row = simulation.occupation(t, m, at, end)
                        self.assertEqual(row["restricted"], sum(n < at for n in locked))
                        self.assertEqual(sum(row["totals"].values()), at - t["start"])
                        self.assertEqual(
                            row["totals"]["running"],
                            sum(max(min(at, p["end"]) - p["start"], 0) for p in jobs),
                        )
                        parts = row["segments"]
                        self.assertEqual(parts[0]["start"], t["start"])
                        self.assertEqual(parts[-1]["end"], end)
                        self.assertTrue(
                            all(x["end"] == y["start"] for x, y in zip(parts[:-1], parts[1:], strict=True))
                        )
                        self.assertEqual(row["percent"] is None, at == t["start"])
                self.assertEqual(sha(t), before)

    def test_paired_receipt_scope_and_explanation(self):
        lib = Library()
        self.addCleanup(lib.close)
        jobs = SimpleNamespace(library=lib)
        instance = lab.Lab(jobs, "S2")
        a = instance.replan({"allow": True, "recoveries": {}, "blocked": {}})["tracks"]["substitute"]
        b = instance.evaluate(dict(seed="disrupted", moves=[]))
        payload = dict(
            ref="S2",
            run=None,
            key=instance.key,
            recipe=a["recipe"],
            receipt=a["receipt"],
            compare=b["recipe"],
            reference=b["receipt"],
            at=750,
            machine="M02",
        )
        facts = lab.handle(jobs, "station", payload)
        self.assertEqual(facts["current"]["totals"]["running"], 270)
        self.assertEqual(facts["other"]["totals"]["running"], 240)
        self.assertEqual(facts["other"]["totals"]["idle"], 30)
        self.assertEqual(facts["current"]["percent"], 100)
        for patch in (
            dict(machine="M99"),
            dict(at=True),
            dict(reference="0" * 64),
            dict(at=931),
            dict(machine=[]),
        ):
            with self.assertRaises(Problem):
                lab.handle(jobs, "station", dict(payload, **patch))
        reply = coach.ask(
            instance,
            a,
            dict(
                mode="offline",
                at=600,
                focus="T05",
                text="12:30 M02 加工占比和累计加工时间与对照相比？",
                compare=b["recipe"],
            ),
        )
        self.assertEqual(reply["action"], "status")
        self.assertEqual(reply["at"], 750)
        self.assertIn("加工 270 分钟，比对照多 30 分钟，加工占比 100%", str(reply["lines"]))
        self.assertEqual(simulation.occupation(b, "M03", 840, b["end"])["totals"]["waiting"], 60)
        self.assertEqual(simulation.occupation(b, "M01", 720, b["end"])["totals"]["fault"], 120)


if __name__ == "__main__":
    unittest.main()
