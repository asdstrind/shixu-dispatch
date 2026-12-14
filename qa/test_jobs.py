"""Persistent scenarios, parent branches, recovery and failure boundaries."""

import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from qa.support import Provider, isolated
from qa.test_transport import config
from studio import course
from studio.agent import recheck
from studio.base import Clarify, Problem, dump, now, parse, sha
from studio.history import History, validate_export
from studio.jobs import Jobs


class JobTests(unittest.TestCase):
    def setUp(self):
        self.root = isolated(self)
        self.jobs = Jobs(self.root)
        self.addCleanup(self.close)

    def close(self):
        if self.jobs is not None:
            self.jobs.close()

    def turn(self, text, parent=None, ref="BASE", expect="done", **kwargs):
        msg = dict(
            text=text, ref=ref, parent=parent["id"] if parent else None, request_id=uuid4().hex, **kwargs
        )
        key = self.jobs.submit(msg)["id"]
        run = self.jobs.wait(key, timeout=12)
        self.assertEqual(run["status"], expect, run["message"])
        return run

    def test_verified_choice_review_follows_branch_without_rescheduling(self):
        first = self.turn("M01恢复时间改为10:30，重新比较")
        second = self.turn("恢复时间改为12点，重新比较", first)
        third = self.turn("M01 改为14点恢复，M02从12点到16点被占用", second)
        for parent, title, details in [
            (
                first,
                "右移不用换机",
                ("D07", "M01，10:30", "M02，12:00", "调整 3 项", "调整 1 项", "90 分钟", "120 分钟"),
            ),
            (second, "换机能少 1 单延期", ("J03", "13:30", "15:30")),
            (third, "急单少延期 120 分钟", ("J02", "16:00", "18:00", "J03")),
        ]:
            with self.subTest(parent=parent["id"]):
                q = self.turn("右移比换机好在哪里", parent)
                result = q["result"]
                self.assertEqual(result["kind"], "query")
                self.assertEqual(result["intent"]["topic"], "why")
                self.assertEqual(result["answer"]["based_on"], parent["id"])
                self.assertEqual(q["context"], parent["context"])
                self.assertIn(title, result["answer"]["title"])
                for token in details:
                    self.assertIn(token, dump(result["answer"]))
                self.assertIn("D07", result["evidence"])
                self.assertFalse(
                    any(e.get("name") in ("right_shift", "substitute", "compare") for e in q["events"])
                )
                self.assertEqual(self.jobs.get(parent["id"]), parent)

    def test_explanation_does_not_lift_policy_promote_hypothesis_or_discard_pending(self):
        official = self.turn("M01 改为10:30恢复，禁止T02换机")
        q = self.turn("为啥不换机", official)
        self.assertEqual(q["context"], official["context"])
        self.assertIn("只有右移", q["result"]["answer"]["title"])
        self.assertIn("T02", dump(q["result"]["answer"]))
        self.assertNotIn("开工总偏移", dump(q["result"]["answer"]))
        sim = self.turn("假设 M01 要到 14 点才能恢复，允许换机，重新比较", q)
        self.assertTrue(sim["result"]["intent"]["hypothetical"])
        review = self.turn("右移有何优势", sim)
        self.assertEqual(review["result"]["answer"]["based_on"], official["id"])
        pending = self.turn("M03 13 点故障，恢复时刻未定", review, expect="clarify")
        follow = self.turn("两种方案的区别", pending)
        self.assertEqual(follow["context"], pending["context"])
        resolved = self.turn("预计14点恢复", follow)
        self.assertTrue(any(e["target"] == "M03" and e["end"] == 840 for e in resolved["context"]["events"]))

    def test_unanswered_history_has_an_explicit_read_only_supplement(self):
        base = self.turn("比较当前异常的方案")
        with patch("studio.jobs.Agent.run", side_effect=Clarify("模型未能核实异常")):
            prior = self.turn("换机比右移强在哪", base, expect="clarify")
        before = self.jobs.history.verify()
        with patch("studio.transport.complete", side_effect=AssertionError("unexpected model call")):
            card = self.jobs.trail(prior["id"])[-1]
        self.assertEqual(card["status"], "clarify")
        self.assertEqual(card["message"], prior["message"])
        self.assertEqual(card["supplement"]["based_on"], base["id"])
        self.assertIn("J03", dump(card["supplement"]))
        self.assertEqual(self.jobs.history.verify(), before)
        self.assertEqual(self.jobs.get(prior["id"]), prior)
        incomplete = self.turn("M03 13点故障", base, expect="clarify")
        self.assertNotIn("supplement", self.jobs.trail(incomplete["id"])[-1])

    def test_follow_up_preserves_reference_queue(self):
        plan = self.turn("M01改为14点恢复，M02从12点到16点另有外部占用")
        check = self.turn("T02 可以在 M02 11:00 开工吗？", plan)
        self.assertIn("T05 11:00–12:00、外部占用 12:00–16:00", check["result"]["answer"]["lines"][0])
        next_turn = self.turn("那16点呢？", check)
        self.assertIn("从 16:00 开工，需连续加工至 18:00", next_turn["result"]["answer"]["lines"][0])
        self.assertEqual(next_turn["context"]["events"], plan["context"]["events"])
        self.assertEqual(next_turn["result"]["answer"]["based_on"], plan["id"])
        query = self.turn("M02在12:00至15:00被占用吗？", next_turn)
        self.assertEqual(query["context"]["events"], plan["context"]["events"])
        self.assertEqual(query["context"]["last"], plan["id"])

    def test_recovery_questions_do_not_change_the_current_plan(self):
        start = self.turn("比较当前故障的调整方案")
        check = self.turn("如果不允许换机，M01最迟几点恢复？", start)
        self.assertEqual(check["result"]["kind"], "query")
        self.assertIn("10:30", check["result"]["answer"]["lines"][0])
        self.assertTrue(check["context"]["allow"])
        self.assertFalse(check["result"]["recovery"]["allow"])
        self.assertEqual(check["context"]["last"], start["id"])
        normal = self.turn("M01 最迟几点恢复还能保证全部按期？", check)
        self.assertIn("12:30", normal["result"]["answer"]["lines"][0])
        self.assertTrue(any(e.get("name") == "measure_recovery" for e in normal["events"]))
        self.assertEqual(start["context"]["events"], normal["context"]["events"])

    def test_multi_turn_fork_and_rollback(self):
        missing = self.turn("M01上午十点故障，恢复时间未定", expect="clarify")
        first = self.turn("中午恢复", missing)
        self.assertEqual(first["result"]["recommended"], "substitute")
        which = self.turn("T02现在在哪里加工？", first)
        self.assertIn("M02 12:00", dump(which["result"]["answer"]))
        why = self.turn("为什么推荐这个方案？", which)
        self.assertIn("J03", dump(why["result"]["answer"]))
        no = self.turn("M01改为14点恢复，不允许换机", why)
        self.assertFalse(no["result"]["candidates"]["substitute"]["valid"])
        question = self.turn("查一下M02的状态", no)
        again = self.turn("允许换机了，M02从12点到16点另有外部占用", question)
        self.assertEqual(again["result"]["candidates"]["right_shift"]["orders"]["J02"]["delay"], 120)
        self.assertTrue(again["result"]["candidates"]["substitute"]["valid"])
        branch = self.turn("恢复时间提前到十点半", first)
        self.assertEqual(branch["session"], first["session"])
        self.assertEqual(len(self.jobs.trail(branch["id"])), 3)
        self.assertEqual(self.jobs.history.list(session=first["session"])["total"], 8)
        self.assertEqual(self.jobs.history.list(session=uuid4().hex)["total"], 0)
        page = list(self.jobs.history.lineage(branch["id"], limit=2))
        self.assertEqual([p["id"] for p in page], [branch["id"], first["id"]])
        self.assertEqual(page[-1]["parent"], missing["id"])
        self.assertEqual(len(self.jobs.trail(again["id"])), 7)
        self.assertEqual(branch["result"]["candidates"]["right_shift"]["metrics"]["total_delay"], 0)
        self.assertEqual(first, self.jobs.get(first["id"]))
        for run in [first, no, again, branch]:
            self.assertEqual(run, validate_export(parse(dump(run))))
            self.assertTrue(recheck(run["result"])["valid"])
        with self.assertRaises(Problem):
            self.turn("请执行", branch, "S3")
        self.assertEqual(self.jobs.history.verify()["runs"], 8)
        self.assertEqual(self.jobs.history.list(status="clarify")["total"], 1)

    def test_all_scenarios_logs_and_scoped_evidence(self):
        for row in course.catalog():
            if row["ref"] == row["dataset"]:
                continue
            ref = row["ref"]
            s = course.load(ref)
            run = self.turn(s["description"] + s["instruction"], ref=ref)
            r = run["result"]
            self.assertEqual(r["snapshot"], s)
            self.assertTrue(recheck(r)["valid"])
            self.assertTrue(set(r["evidence"]) >= {"D01", "D03", "D04", "D07", "D08", "D30"})
            self.assertTrue(all(k.startswith("D") for k in r["evidence"]))
            events = run["events"]
            names = [e["name"] for e in events if e["type"] == "tool"]
            self.assertNotIn("request", [e["type"] for e in events])
            self.assertTrue(
                {
                    "right_shift",
                    "substitute",
                    "validate_plan",
                    "search_knowledge",
                    "compare",
                    "verify_recommendation",
                }
                <= set(names)
            )
            self.assertEqual(names.count("validate_plan"), len(r["trials"]))
            self.assertTrue([e for e in events if e["type"] == "feedback"])
            self.assertEqual(len(self.jobs.history.updates(run["id"], 2)["events"]), len(events) - 2)
            if ref == "S3":
                self.assertIn("60 分钟", dump(r["explanation"]["proof"]))
                self.assertIn("16:00", dump(r["explanation"]["proof"]))
            if ref == "S2":
                self.assertIn("recheck_windows", names)
        self.assertEqual(self.jobs.history.list(1, 0, mode="offline")["total"], 8)
        self.assertEqual(self.jobs.history.list(term="jC02")["total"], 1)
        self.assertEqual(self.jobs.history.list(limit=2, before=2)["total"], 8)

    def test_knowledge_and_queries(self):
        for prompt, expected in [
            ("查询M02设备状态", "T04"),
            ("T02可以用哪些设备，最早什么时候能加工？", "M02 12:00"),
            ("查看原计划", "T06"),
            ("受影响的任务有哪些？", "T02"),
            ("为什么要右移？", "没有推荐计划"),
            ("查D01", "D01"),
            ("查一下历史案例HC-D01", "HC-D01"),
            ("当前有哪些急单？", "J02"),
        ]:
            with self.subTest(text=prompt):
                run = self.turn(prompt)
                self.assertEqual(run["result"]["kind"], "query")
                self.assertIn(expected, dump(run["result"]["answer"]))
        self.assertNotIn("J01", dump(run["result"]["answer"]))

    def test_free_windows_follow_the_selected_queue_and_as_of(self):
        before = self.turn("M02 在交期前还有多长空闲时间？")
        self.assertIn("12:00–14:00（120 分钟）", dump(before["result"]["answer"]))
        shorter = self.turn("有没有连续 1.5 小时的空档？", before)
        self.assertIn("M02 可容纳连续 90 分钟", dump(shorter["result"]["answer"]))
        self.assertNotIn("M03", dump(shorter["result"]["answer"]))
        over = self.turn("哪些设备的空档超过 2 小时？")
        self.assertIn("M02 无连续 121 分钟", dump(over["result"]["answer"]))
        self.assertIn("M03 可容纳连续 121 分钟", dump(over["result"]["answer"]))
        recommendation = self.turn("请比较调整方案")
        after = self.turn("M02 有 90 分钟的空档吗？", recommendation)
        self.assertIn("M02 无连续 90 分钟", dump(after["result"]["answer"]))
        original = self.turn("原计划的 M02 有空闲时段吗？", after)
        self.assertIn("12:00–14:00", dump(original["result"]["answer"]))
        prior = self.turn("原来的推荐里 T02 在哪里？", recommendation)
        self.assertIn("M02 12:00", dump(prior["result"]["answer"]))
        self.assertIn("上轮推荐", self.jobs.trail(prior["id"])[-1]["title"])
        original_task = self.turn("原计划里 T02 在哪里？", prior)
        self.assertIn("M01 10:00", dump(original_task["result"]["answer"]))
        chain = self.turn("T03 的直接后序是什么？")
        self.assertIn("直接后序为 T06", dump(chain["result"]["answer"]))

    def test_idempotent_race(self):
        msg = dict(request_id=uuid4().hex, text="比较方案")
        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(lambda _: self.jobs.submit(msg), range(8)))
        self.assertEqual(len({x["id"] for x in attempts}), 1)
        self.assertEqual(sum(not x["duplicate"] for x in attempts), 1)
        self.jobs.wait(attempts[0]["id"])
        again = self.jobs.submit(dict(msg, request_id=uuid4().hex))
        self.assertTrue(again["duplicate"])
        forced = self.turn("比较方案", force=True)
        self.assertNotEqual(forced["id"], again["id"])
        with self.assertRaises(Problem):
            self.jobs.submit(dict(msg, text="查询生产计划"))
        self.assertEqual(self.jobs.history.verify()["runs"], 2)
        with self.assertRaises(Problem):
            self.jobs.history.finish(forced["id"], "failed")
        with self.assertRaises(Problem):
            self.jobs.history.append(forced["id"], {})

    def test_live_clarification_is_not_reported_as_a_model_call(self):
        self.jobs.profiles.change(
            dict(action="save", profile=config("http://127.0.0.1:10808/v1"), activate=True)
        )
        run = self.turn("M01 上午十点故障，恢复时间未定", mode="live", expect="clarify")
        self.assertEqual(run["mode"], "live")
        self.assertFalse(any(x["type"] == "request" for x in run["events"]))
        self.assertEqual(self.jobs.trail(run["id"])[0]["display"], "local")
        self.assertEqual(self.jobs.history.list(mode="local")["total"], 1)
        self.assertEqual(self.jobs.history.list(mode="live")["total"], 0)

    def test_cancel_and_restart(self):
        def hold(provider, *args):
            provider.release.wait(6)

        endpoint = Provider(self, hold)
        self.jobs.profiles.change(dict(action="save", profile=config(endpoint.base), activate=True))
        msg = dict(mode="live", request_id=uuid4().hex, text="请比较方案")
        key = self.jobs.submit(msg)["id"]
        self.assertTrue(endpoint.received.wait(3))
        with self.assertRaises(Problem):
            self.jobs.history.backup(self.root / "backups")
        self.jobs.cancel(key)
        self.assertEqual(self.jobs.wait(key, 2)["status"], "cancelled")
        self.assertEqual(self.jobs.history.list(mode="live")["total"], 1)
        self.assertEqual(self.jobs.trail(key)[0]["display"], "live")
        self.assertFalse(self.jobs.cancel(key)["requested"])
        key2 = self.jobs.submit(dict(msg, request_id=uuid4().hex))["id"]
        self.jobs.close()
        self.jobs = Jobs(self.root)
        self.assertEqual(self.jobs.get(key2)["status"], "interrupted")
        self.assertIsNone(self.jobs.get(key2)["result"])
        self.assertEqual(self.jobs.history.verify()["runs"], 2)
        self.assertEqual(self.jobs.profiles.resolve().profile["model"], "probe")

    def test_unclean_shutdown_recovery(self):
        # Simulate the durable state after a stop between two journal commits.
        previous = self.turn("比较方案")
        self.jobs.close()
        self.jobs = None
        h = History(self.root)
        info = {k: previous[k] for k in ("session", "ref", "mode", "text", "profile", "replay_of")}
        info.update(id=uuid4().hex, created=now(), parent=previous["id"], fingerprint=sha(previous))
        key, _ = h.begin(uuid4().hex, sha(info), info, previous["context"])
        h.append(key, dict(type="stage", at=now(), name="understand"))
        self.jobs = Jobs(self.root)
        self.assertEqual(self.jobs.recovered, 1)
        interrupted = self.jobs.get(key)
        self.assertEqual(interrupted["status"], "interrupted")
        self.assertEqual(interrupted["count"], 1)
        child = self.turn("为什么？", interrupted)
        self.assertEqual(child["result"]["answer"]["based_on"], previous["id"])
        self.assertEqual(h.verify()["runs"], 3)

    def test_backup_restore_and_integrity(self):
        backup_dir = self.root / "backups"
        run = self.turn("比较方案")
        h = self.jobs.history
        backup = h.backup(backup_dir)
        with ZipFile(backup) as z:
            self.assertEqual(sorted(z.namelist()), ["history.sqlite3", "manifest.json"])
        later = self.turn("为什么推荐这个方案", run)
        self.jobs.close()
        self.jobs = None
        stats = h.restore(backup, backup_dir)
        self.assertEqual(stats["runs"], 1)
        self.assertEqual(h.get(run["id"]), run)
        with self.assertRaises(Problem):
            h.get(later["id"])
        h.restore(backup_dir / stats["previous"], backup_dir)
        self.assertEqual(h.get(later["id"]), later)
        broken = backup_dir / "broken.zip"
        with ZipFile(backup) as src, ZipFile(broken, "w") as z:
            z.writestr("manifest.json", src.read("manifest.json"))
            z.writestr("history.sqlite3", src.read("history.sqlite3")[:-50])
        with self.assertRaises(Problem):
            h.restore(broken, backup_dir)
        self.assertEqual(h.verify()["runs"], 2)
        with h.connect(write=True) as db:
            db.execute("UPDATE events SET entry='{}' WHERE run=? AND seq=1", (run["id"],))
        with self.assertRaises(Problem):
            h.verify()
        with self.assertRaises(Problem):
            h.backup(backup_dir)
        recovery = h.restore(backup, backup_dir)
        self.assertTrue(recovery["previous"].startswith("pre-restore-"))
        self.assertEqual(h.get(run["id"]), run)
        changed = deepcopy(run)
        changed["events"][0]["name"] = "unknown"
        with self.assertRaises(Problem):
            validate_export(changed)
        with self.assertRaises(Problem):
            validate_export(run | dict(extra=True))
        with self.assertRaises(Problem):
            recheck(dict(run["result"], recommended="right_shift"))

    def test_incomplete_or_sensitive_submission(self):
        for body in [
            dict(text=""),
            dict(text="   "),
            dict(text="a" * 605),
            dict(text="API Key = " + secrets.token_urlsafe(18)),
            dict(text="M01", ref="E99"),
            dict(text="compare", mode="bogus"),
            dict(text="比较", mode="replay", sample="../other"),
        ]:
            with self.assertRaises(Problem):
                self.jobs.submit(dict(body, request_id=uuid4().hex))
        self.assertEqual(self.jobs.history.verify()["runs"], 0)
