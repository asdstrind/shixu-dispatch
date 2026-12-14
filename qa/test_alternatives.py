"""Pin-aware local comparisons, including alternate seeds that lost the unpinned comparison."""

import unittest
from collections import Counter
from itertools import product
from types import SimpleNamespace

from qa.support import isolated
from studio import lab, manual, simulation, solver, validator
from studio.base import Problem, dump, parse, sha
from qa.support import local_case
from studio.knowledge import Library


def conditions(**kwargs):
    return dict(dict(recoveries={}, allow=True, blocked={}), **kwargs)


def pin(task="A02T1", machine="M02", start=720, method="exact", at=600):
    return dict(task=task, machine=machine, start=start, method=method, at=at)


def rank(row):
    return tuple(row["metrics"][k] for k in validator.PRIORITY)


def seeds(s):
    """Enumerate all proposals using the original course strategies, without Lab's seed index."""
    for strategy in ("right_shift", "substitute"):
        for candidate in solver.propose(s, s["events"], strategy):
            row = validator.validate(s, s["events"], candidate["plan"], strategy)
            if row["valid"]:
                yield candidate["plan"]


class AlternativesTests(unittest.TestCase):
    def test_e02_replay_before_ranking_and_issued_receipts(self):
        x = lab.Lab(None, "E02")
        report = x.replan(conditions())
        immutable = sha(report)
        default = report["tracks"]["substitute"]
        start = report["tracks"]["right_shift"]
        branch = x.evaluate(dict(start["recipe"], moves=[pin()]))
        self.assertEqual(rank(branch)[:3], (135, 2, 240))
        winner = x.alternative(branch, 600)
        self.assertTrue(winner["better"])
        self.assertEqual(rank(winner)[:3], (0, 1, 45))
        self.assertEqual(winner["criterion"], "urgent_delay")
        self.assertEqual(winner["pinned"], ["A02T1"])
        self.assertEqual({t["seed"] for t in winner["compared"]}, {"right_shift", "substitute"})
        self.assertEqual(winner["excluded"], {})
        variants = {trial["start_sha256"]: trial for trial in winner["attempts"]}
        self.assertEqual(winner["generated"], len(variants))
        self.assertEqual(set(variants), {sha(p) for p in seeds(x.s)})
        # The default substitution wants to drill before the pinned milling operation completes.
        self.assertIn("A02T2", variants[default["plan_sha256"]]["reason"])
        chosen = winner["recipe"]["start_sha256"]
        self.assertTrue(variants[chosen]["eligible"])
        self.assertNotEqual(chosen, default["plan_sha256"])
        selected = x.evaluate(winner["recipe"])
        self.assertEqual(selected["plan"]["A02T1"], branch["plan"]["A02T1"])
        self.assertEqual(selected["plan"]["A01T1"], dict(machine="M02", start=630, end=690))
        self.assertEqual(selected["receipt"], winner["receipt"])
        self.assertEqual(selected["audit"]["start_plan"], chosen)
        self.assertEqual(selected["comparison"]["variant"]["default_sha256"], default["plan_sha256"])
        self.assertEqual(selected["plan_sha256"], variants[chosen]["plan_sha256"])
        self.assertEqual(simulation.simulate(x.s, x.events, selected["plan"])["orders"], selected["orders"])
        self.assertFalse(x.alternative(selected, 600)["better"])
        self.assertEqual(sha(x.replan(conditions())), immutable)
        self.assertEqual(sha(report), immutable)

    def test_previous_winner_can_also_lose_after_a_gap_or_flow(self):
        for ref, move, score in [
            ("E02", pin("A03T3", "M08", 840, "gap"), (0, 2, 60)),
            ("E01", pin("A01T1", "M01", 720, "flow"), (75, 1, 75)),
        ]:
            with self.subTest(case=ref, method=move["method"]):
                x = lab.Lab(None, ref)
                base = x.evaluate(dict(seed="disrupted", moves=[move]))
                result = x.alternative(base, 600)
                self.assertEqual(rank(result)[:3], score)
                self.assertLess(rank(result), rank(base))
                replay = lab.Lab(None, ref).evaluate(parse(dump(result["recipe"])))
                self.assertEqual(replay["receipt"], result["receipt"])
                i = move["task"]
                self.assertEqual(replay["plan"][i], base["plan"][i])

    def test_every_seed_respects_execution_boundary_and_policy(self):
        x = lab.Lab(None, "E02")
        branch = x.evaluate(dict(seed="disrupted", moves=[pin()]))
        result = x.alternative(branch, 629)
        digest = result["recipe"]["start_sha256"]
        self.assertEqual(result["metrics"]["urgent_delay"], 0)
        # At 10:30, a different history in which A01T1 already started must not be accepted.
        later = x.alternative(branch, 630)
        attempt = next(t for t in later["attempts"] if t["start_sha256"] == digest)
        self.assertFalse(attempt["eligible"])
        self.assertIn("A01T1", attempt["reason"])
        self.assertEqual(later["metrics"]["urgent_delay"], 135)
        blocked = conditions(blocked={"A01T1": ["M02"]})
        restricted = x.evaluate(dict(branch["recipe"], scenario=blocked, seed="right_shift"))
        allowed = x.alternative(restricted, 600)
        checked = x.evaluate(allowed["recipe"])
        self.assertEqual(checked["plan"]["A01T1"]["machine"], "M01")
        self.assertEqual(checked["blocked"], blocked["blocked"])

        recipe = result["recipe"]
        for bad in [
            dict(recipe, start_sha256="f" * 64),
            dict(recipe, start_sha256=branch["plan_sha256"]),
            dict(recipe, start_sha256=True),
            dict(recipe, start_sha256=[digest]),
            dict(recipe, seed="right_shift"),
            dict(recipe, seed="nominal", moves=[]),
            dict(recipe, scenario=blocked),
            dict(recipe, scenario=conditions(allow=False)),
            dict(recipe, scenario=conditions(recoveries={"EV-A-01": 900})),
            dict(recipe, plan=branch["plan"]),
            dict(seed="substitute", moves=[pin()], start_sha256=digest),
        ]:
            with self.subTest(bad=bad), self.assertRaises(Problem):
                x.evaluate(bad)

    def test_offline_ask_save_review_reload_and_add_an_edit(self):
        source = local_case(self, "E02")
        original = sha(source)
        lib = Library()
        self.addCleanup(lib.close)
        jobs = SimpleNamespace(
            history=SimpleNamespace(root=isolated(self)), library=lib, get=lambda key: source
        )
        x = lab.Lab(jobs, "E02", source["id"])
        ctx = dict(ref=x.s["ref"], run=x.run, key=x.key)
        recipe = dict(seed="right_shift", moves=[pin()])
        branch = x.evaluate(recipe)
        query = dict(
            mode="offline",
            text="保留人工指定，重新比较。",
            at=600,
            focus="A02T1",
            compare=dict(seed="right_shift", moves=[]),
        )
        response = lab.handle(jobs, "ask", dict(ctx, recipe=recipe, receipt=branch["receipt"], query=query))
        suggestion = response["suggestion"]
        self.assertEqual(response["model"]["requests"], 0)
        self.assertTrue(suggestion["better"])
        self.assertIn("start_sha256", suggestion["recipe"])
        selected = dict(ctx, recipe=suggestion["recipe"], receipt=suggestion["receipt"])
        lab.handle(jobs, "save", dict(selected, name="保留 A02T1 时段"))
        (archived,) = lab.saved(jobs, x.key)["items"]
        self.assertNotIn("plan", archived)
        self.assertEqual(archived["recipe"], suggestion["recipe"])
        restored = lab.handle(jobs, "evaluate", dict(ctx, recipe=archived["recipe"]))
        self.assertEqual(restored["receipt"], suggestion["receipt"])
        self.assertEqual(lab.handle(jobs, "review", selected)["execution"], restored)
        follow = dict(archived["recipe"], moves=[pin(), pin("A03T3", "M08", 705, at=610)])
        extended = lab.handle(jobs, "evaluate", dict(ctx, recipe=follow))
        self.assertEqual(extended["log"][1]["before_sha256"], restored["plan_sha256"])
        self.assertEqual(extended["plan"]["A02T1"], restored["plan"]["A02T1"])
        self.assertEqual(extended["plan"]["A03T3"]["start"], 705)
        self.assertEqual(x.alternative(extended, 610)["pinned"], ["A02T1", "A03T3"])
        self.assertEqual(sha(source), original)

    def test_legacy_s2_sandbox_recipe_still_uses_default_start(self):
        x = lab.Lab(None, "S2")
        recipe = dict(seed="substitute", scenario=conditions(), moves=[pin("T05", "M02", 670, "flow")])
        branch = x.evaluate(recipe)
        improved = x.alternative(branch, 600)
        self.assertEqual(improved["recipe"], dict(recipe, seed="right_shift"))
        self.assertNotIn("variant", branch["comparison"])
        replay = lab.Lab(None, "S2").evaluate(improved["recipe"])
        self.assertEqual(replay["receipt"], improved["receipt"])
        self.assertEqual(replay["plan"]["T05"], branch["plan"]["T05"])
        self.assertEqual(rank(replay)[:3], (0, 1, 90))


def sweep():
    """python -B -m qa.test_alternatives compares every 30-minute move against all validated seeds."""
    test, counts = unittest.TestCase(), Counter()
    for ref in ("E01", "E02"):
        x = lab.Lab(None, ref)
        s = x.s
        study = x.replan(conditions())
        initial = list(seeds(s))
        for track in study["tracks"].values():
            for i, task in s["tasks"].items():
                if task["protected"]:
                    continue
                for method, m, start in product(manual.METHODS, task["eligible"], range(600, 1081, 30)):
                    move = pin(i, m, start, method)
                    requested = manual.edit(s, x.events, track["plan"], move)
                    if not requested["valid"] or requested["plan"] == track["plan"]:
                        continue
                    branch = x.evaluate(dict(track["recipe"], moves=[move]))
                    chosen = x.alternative(branch, 600)
                    scores = [rank(branch)]
                    for p in initial:
                        alternative = manual.edit(s, x.events, p, move)
                        counts["checked"] += 1
                        if alternative["valid"] and alternative["plan"][i] == branch["plan"][i]:
                            scores.append(rank(alternative))
                    test.assertEqual(rank(chosen), min(scores), (ref, track["recipe"], move))
                    counts["branches"] += 1
                    counts["non_default"] += "start_sha256" in chosen["recipe"]
                    # Keep the opt-in comparison bounded like individual HTTP requests.
                    x.cache.clear()
    return dict(counts)


if __name__ == "__main__":
    print(dump(sweep()))
