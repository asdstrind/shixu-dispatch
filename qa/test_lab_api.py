"""Exercise the execution sandbox solely through the loopback HTTP application.

All production records are obtained via snapshots or locally computed plans.
No external model, prior history, production file or user connection is needed.
"""

import os
import secrets
import socket
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from qa import test_service
from qa.support import Provider, isolated
from qa.test_transport import chat, config, openai_tool, response
from studio.base import dump, parse, sha
from studio.server import Server


class LabApiTests(unittest.TestCase):
    http = test_service.ServiceTest.http

    def setUp(self):
        self.root = isolated(self)
        self.enterContext(patch.dict(os.environ, {"DISPATCH_OFFLINE": "1"}))
        # Include the HTTP model adapters in the test but prevent even DNS for any other host.
        resolver, external = socket.getaddrinfo, []
        self.addCleanup(self.assertEqual, external, [])

        def local_only(host, *args, **options):
            if host != "127.0.0.1":
                external.append(host)
                raise OSError("Non-loopback networking is disabled in this test.")
            return resolver(host, *args, **options)

        self.enterContext(patch("socket.getaddrinfo", local_only))
        self.start()
        self.addCleanup(self.stop)

    def start(self):
        self.key = secrets.token_hex(32)
        self.app = Server(0, self.root, self.key, self.root / "backups")
        self.thread = threading.Thread(target=self.app.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    def stop(self):
        self.app.shutdown()
        self.thread.join(2)
        self.app.server_close()

    def turn(self, ref="S2", text=None, **fields):
        if text is None and "sample" not in fields:
            row = self.http("/api/snapshots/" + ref)["snapshot"]
            text = row["description"] + row["instruction"]
        body = dict(ref=ref, request_id=uuid4().hex, **fields)
        if text is not None:
            body["text"] = text
        key = self.http("/api/runs", body)["id"]
        self.http(f"/api/runs/{key}/stream")
        saved = self.http(f"/api/runs/{key}/json")
        self.assertEqual(saved["status"], "done", saved["message"])
        self.assertEqual(saved["ref"], ref)
        return saved

    def open_lab(self, ref="S2", record=None):
        body = dict(ref=ref, run=record["id"] if record else None)
        self.lab = self.http("/api/lab/open", body)
        self.source = dict(**body, key=self.lab["context"]["key"])
        return self.lab["tracks"]

    def call(self, route, track=None, *, status=200, **params):
        body = self.source | params
        if track:
            body.update(recipe=track["recipe"], receipt=track["receipt"])
        return self.http("/api/lab/" + route, body, status=status)

    def ask(self, track, text, *, focus="T05", at=600, compare=None, status=200, **options):
        other = compare or self.lab["tracks"]["disrupted"]
        query = dict(mode="offline", text=text, at=at, focus=focus, compare=other["recipe"]) | options
        reply = self.call("ask", track, query=query, status=status)
        if status == 200:
            self.assertEqual(reply["receipt"], track["receipt"])
            self.assertEqual(reply["reference"], other["receipt"])
            self.assertTrue(reply["evidence"])
            if query["mode"] == "offline":
                self.assertEqual(reply["model"]["requests"], 0)
        return reply

    def check_track(self, track, snapshot):
        """Reconstruct the resulting jobs from frame transitions without any solver imports."""
        opened, closed, delivered = {}, {}, {}
        for frame in track["frames"]:
            for item in frame["changes"]:
                if item["kind"] == "start":
                    self.assertNotIn(item["task"], opened)
                    opened[item["task"]] = dict(machine=item["machine"], start=frame["at"])
                elif item["kind"] == "complete":
                    self.assertNotIn(item["task"], closed)
                    closed[item["task"]] = frame["at"]
                elif item["kind"] == "deliver":
                    self.assertNotIn(item["order"], delivered)
                    delivered[item["order"]] = frame["at"]
        self.assertEqual(set(opened), set(closed))
        plan = {i: dict(p, end=closed[i]) for i, p in opened.items()}
        before = snapshot["before"]
        self.assertEqual(set(plan), set(before))
        self.assertEqual(plan, track["plan"])
        self.assertEqual(track["finish"], max(closed.values()))
        self.assertEqual(set(delivered), set(snapshot["orders"]))
        delays = {}
        for j, order in snapshot["orders"].items():
            end = max(closed[i] for i, t in snapshot["tasks"].items() if t["order"] == j)
            self.assertEqual(delivered[j], end)
            self.assertEqual(track["orders"][j]["end"], end)
            delays[j] = max(0, end - order["due"])
            self.assertEqual(track["orders"][j]["delay"], delays[j])
        self.assertEqual(
            track["metrics"],
            dict(
                urgent_delay=sum(x for j, x in delays.items() if snapshot["orders"][j]["priority"] == 1),
                total_delay=sum(delays.values()),
                late_orders=sum(x > 0 for x in delays.values()),
                machine_changes=sum(p["machine"] != before[i]["machine"] for i, p in plan.items()),
                task_changes=sum(p != before[i] for i, p in plan.items()),
                total_shift=sum(abs(p["start"] - before[i]["start"]) for i, p in plan.items()),
            ),
        )
        audit = track["audit"]
        self.assertEqual(audit["source"], self.source["key"])
        self.assertEqual(audit["snapshot"], snapshot["digest"])
        self.assertEqual(audit["plan"], sha(plan))
        self.assertEqual(audit["calendar"], sha(track["events"]))
        self.assertEqual(audit["frames"], sha(track["frames"]))
        self.assertEqual(audit["operations"], track["log"])
        self.assertEqual(track["receipt"], sha(audit))

    def test_s2_disruption_to_manual_replay_and_official_exports(self):
        initial = self.http("/api/snapshots/S2")
        before = self.open_lab()
        self.assertEqual(set(before), {"nominal", "disrupted"})
        self.assertEqual(before["nominal"]["plan"], initial["snapshot"]["before"])
        self.assertEqual(before["disrupted"]["orders"]["J03"]["delay"], 90)
        reply = self.ask(before["disrupted"], "T06 为什么不能开工？", focus="T06", at=780)
        self.assertEqual(reply["action"], "cause")
        self.assertIn("T03", str(reply["lines"]))
        self.assertIn("D06", {doc["id"] for doc in reply["evidence"]})
        self.assertEqual(self.http("/api/runs")["total"], 0)

        record = self.turn()
        path = "/api/runs/" + record["id"]
        exports = [self.http(path + ext) for ext in ("/csv", "/svg")]
        tracks = self.open_lab(record=record)
        self.assertEqual(self.lab["context"]["recommended"], "substitute")
        self.assertEqual(tracks["disrupted"]["plan"], tracks["right_shift"]["plan"])
        self.assertEqual(tracks["disrupted"]["frames"], before["disrupted"]["frames"])
        for track in tracks.values():
            self.check_track(track, initial["snapshot"])
        base = tracks["substitute"]
        move = dict(task="T05", machine="M02", start=670, at=600)
        preview = self.call("preview", base, move=move)["choices"]
        self.assertFalse(preview["exact"]["valid"])
        self.assertNotIn("metrics", preview["exact"])
        self.assertIn("overlap", {v["check"] for v in preview["exact"]["violations"]})
        self.assertEqual(preview["gap"]["slot"]["start"], 840)
        self.assertEqual(preview["gap"]["orders"]["J05"]["delay"], 60)
        flow = preview["flow"]
        branch = self.call("evaluate", recipe=dict(seed="substitute", moves=[flow["move"]]))
        self.check_track(branch, initial["snapshot"])
        self.assertEqual(branch["metrics"], flow["metrics"])
        self.assertEqual(branch["plan_sha256"], flow["plan_sha256"])
        self.assertEqual(branch["orders"]["J02"]["delay"], 10)
        self.assertEqual(branch["plan"]["T02"]["start"], 730)
        self.assertEqual(set(branch["delta"]), {"T02", "T05"})
        self.assertTrue(branch["manual"])
        projection = self.http(path + "/projection", dict(task="T05", minutes=10, strategy="substitute"))
        self.assertEqual(branch["plan_sha256"], projection["projection_sha256"])
        reply = self.ask(branch, "人工调整后有哪些变化？", compare=base)
        self.assertEqual(reply["action"], "compare")
        self.assertIn("14:10", str(reply["lines"]))
        self.assertIn("J02", str(reply["lines"]))
        recommendation = self.call("alternative", branch, at=600)
        self.assertEqual(recommendation["pinned"], ["T05"])
        self.assertTrue(recommendation["better"])
        self.assertEqual(recommendation["criterion"], "urgent_delay")
        proposal = self.call("evaluate", recipe=recommendation["recipe"])
        self.assertEqual(proposal["receipt"], recommendation["receipt"])
        self.assertEqual(proposal["plan"]["T05"], branch["plan"]["T05"])
        self.assertEqual(proposal["metrics"]["urgent_delay"], 0)
        self.assertEqual(proposal["orders"]["J03"]["delay"], 90)
        self.check_track(proposal, initial["snapshot"])
        reviewed = self.call("review", branch)
        self.assertEqual(reviewed["execution"], branch)
        self.assertEqual(reviewed["baseline"], initial["snapshot"]["before"])
        self.assertEqual(self.http(path + "/json"), record)
        self.assertEqual([self.http(path + ext) for ext in ("/csv", "/svg")], exports)
        self.assertEqual(self.http("/api/snapshots/S2"), initial)
        self.assertEqual(self.http("/api/runs")["total"], 1)
        self.assertEqual(self.http("/api/lab/branches")["items"], [])

    def test_manual_transfer_before_first_agent_run_can_recover_successors(self):
        source = self.open_lab()["disrupted"]
        # Moving just the blocked task leaves the old downstream reservations.
        move = dict(task="T02", machine="M02", start=720, at=600, method="exact")
        branch = self.call("evaluate", recipe=dict(seed="disrupted", moves=[move]))
        self.assertEqual(branch["orders"]["J03"]["delay"], 90)
        self.assertEqual(set(branch["delta"]), {"T02"})
        advice = self.ask(branch, "保留手动调整再比较", focus="T02")
        suggestion = advice["suggestion"]
        self.assertTrue(suggestion["better"])
        self.assertEqual(suggestion["pinned"], ["T02"])
        repaired = self.call("evaluate", recipe=suggestion["recipe"])
        self.assertEqual(repaired["plan"]["T02"], branch["plan"]["T02"])
        self.assertEqual(repaired["metrics"]["total_delay"], 0)
        self.assertEqual(set(suggestion["delta"]), {"T03", "T06"})
        # At 12:01, retroactively pulling T03 to 12:00 is no longer legitimate.
        self.assertFalse(self.call("alternative", branch, at=721)["better"])
        self.assertEqual(self.call("evaluate", recipe=source["recipe"]), source)
        self.assertEqual(self.http("/api/runs")["total"], 0)

    def test_concurrent_forks_are_scoped_to_the_source_record(self):
        record = self.turn()
        self.open_lab(record=record)
        first = self.source
        self.open_lab()
        second = self.source

        def fork(source, seed, minute):
            cmd = dict(task="T05", machine="M02", start=minute, at=600, method="flow")
            recipe = dict(seed=seed, moves=[cmd])
            track = self.http("/api/lab/evaluate", dict(source, recipe=recipe))
            payload = dict(source, name=f"{seed} {minute}", recipe=recipe, receipt=track["receipt"])
            saved = self.http("/api/lab/save", payload)
            self.assertEqual(saved["source"], source["key"])
            self.assertEqual(saved["metrics"], track["metrics"])
            delay = minute - 660 if seed == "substitute" else 0
            self.assertEqual(track["orders"]["J02"]["delay"], delay)
            return saved["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            a = [pool.submit(fork, first, "substitute", n) for n in (670, 675)]
            b = [pool.submit(fork, second, "disrupted", n) for n in (670, 675)]
        ids = {f.result() for f in a + b}
        self.assertEqual(len(ids), 4)
        all_saved = self.http("/api/lab/branches")
        self.assertEqual({r["id"] for r in all_saved["items"]}, ids)
        self.assertEqual(all_saved["unreadable"], 0)
        for parent, group in ((record, a), (None, b)):
            self.open_lab(record=parent)
            self.assertEqual({r["id"] for r in self.lab["branches"]["items"]}, {f.result() for f in group})
        self.assertEqual(self.http("/api/runs/" + record["id"]), record)

    def test_frozen_time_and_non_retroactive_choice(self):
        tracks = self.open_lab(record=self.turn())
        delayed, base = tracks["right_shift"], tracks["substitute"]
        self.assertTrue(self.call("alternative", delayed, at=719)["better"])
        locked = self.call("alternative", delayed, at=720)
        self.assertFalse(locked["better"])
        self.assertIn("substitute", locked["excluded"])
        move = dict(task="T05", machine="M02", start=670, at=659)
        result = self.call("preview", base, move=move)
        self.assertTrue(result["choices"]["flow"]["valid"])
        later = self.call("preview", base, move=dict(move, at=660))
        for choice in later["choices"].values():
            self.assertFalse(choice["valid"])
            self.assertIn("frozen", {v["check"] for v in choice["violations"]})
        rejected = dict(move, at=660, method="flow")
        self.call("evaluate", recipe=dict(seed="substitute", moves=[rejected]), status=400)
        first = dict(move, method="flow")
        branch = self.call("evaluate", recipe=dict(seed="substitute", moves=[first]))
        self.assertEqual(branch["floor"], 659)
        second = dict(task="T02", machine="M02", start=740, at=729, method="exact")
        both = self.call("evaluate", recipe=dict(seed="substitute", moves=[first, second]))
        self.assertEqual(both["floor"], 729)
        self.assertEqual(both["orders"]["J02"]["delay"], 20)
        self.assertEqual(both["log"][1]["before_sha256"], branch["plan_sha256"])
        for at in (658, 730):
            bad = dict(seed="substitute", moves=[first, dict(second, at=at)])
            self.call("evaluate", recipe=bad, status=400)
        self.call("alternative", both, at=720, status=400)
        self.call("preview", both, move=move, status=400)
        self.assertEqual(self.call("evaluate", recipe=base["recipe"]), base)

    def test_e04_preserves_immutable_reservations_after_recovery_update(self):
        record = self.turn("E04")
        tracks = self.open_lab("E04", record)
        snapshot = record["result"]["snapshot"]
        base = tracks["substitute"]
        self.assertEqual(base["plan"]["B02T1"]["start"], 750)
        self.assertEqual(base["orders"]["JB02"]["delay"], 90)
        busy = [e for e in base["events"] if e["kind"] == "busy"]
        self.assertEqual(len(busy), 2)
        answer = self.ask(base, "M05 现在是什么状态？", focus="B02T1", at=640)
        self.assertIn("12:30", str(answer["lines"]))
        self.assertIn("外部占用", str(answer["lines"]))
        key = next(e["id"] for e in base["events"] if e["kind"] == "fault")
        policy = dict(allow=True, blocked={"B02T1": ["M05"]}, recoveries={key: 660})
        res = self.call("replan", scenario=policy)
        self.assertEqual(set(res["tracks"]), {"right_shift"})
        other = res["tracks"]["right_shift"]
        self.check_track(other, snapshot)
        self.assertEqual(other["orders"]["JB02"]["end"], 840)
        self.assertEqual(other["metrics"]["late_orders"], 0)
        self.assertEqual([e for e in other["events"] if e["kind"] == "busy"], busy)
        self.assertEqual(other["origin"], "scenario")
        for invalid in [{busy[0]["id"]: 720}, {key: 600}, {key: True}, {key: 43801}]:
            self.call("replan", scenario=dict(policy, recoveries=invalid), status=400)
        self.call("replan", scenario=dict(policy, blocked={"B02T1": ["M04"]}), status=400)
        self.call("replan", scenario=dict(policy, blocked={"T02": ["M02"]}), status=400)
        self.call("replan", scenario=dict(policy, events=[]), status=400)
        self.assertEqual(self.call("evaluate", recipe=base["recipe"]), base)
        self.assertEqual(self.http("/api/runs/" + record["id"]), record)

    def test_inherited_transfer_policy_and_hypothesis_are_distinct(self):
        first = self.turn("E02")
        record = self.turn("E02", "只禁止 A02T1 改派到 M02，重新比较。", parent=first["id"])
        tracks = self.open_lab("E02", record)
        base = tracks["substitute"]
        self.assertEqual(base["blocked"], {"A02T1": ["M02"]})
        self.assertEqual(base["orders"]["JA02"]["delay"], 45)
        move = dict(task="A02T1", machine="M02", start=690, at=600)
        for choice in self.call("preview", base, move=move)["choices"].values():
            self.assertFalse(choice["valid"])
            self.assertIn("policy", {v["check"] for v in choice["violations"]})
            self.call("evaluate", recipe=dict(seed="substitute", moves=[choice["move"]]), status=400)
        query = self.ask(base, "如果 M01 在 12:00 恢复怎么办？", focus="A02T1")
        resumed = self.call("evaluate", recipe=query["suggestion"]["recipe"])
        self.assertEqual(resumed["blocked"], base["blocked"])
        self.assertEqual(resumed["plan"]["A02T1"]["machine"], "M01")
        hyp = self.turn("E02", "假如所有任务都不允许换机，试算一次。", parent=record["id"])
        self.assertEqual(hyp["context"], record["context"])
        other = self.open_lab("E02", hyp)
        self.assertTrue(self.lab["context"]["hypothetical"])
        self.assertNotIn("substitute", other)
        self.assertEqual(other["right_shift"]["origin"], "hypothesis")
        self.assertFalse(other["right_shift"]["allow"])
        self.assertEqual(other["right_shift"]["metrics"]["total_delay"], 240)
        self.assertEqual(self.open_lab("E02", record)["substitute"], base)
        self.assertEqual(self.http("/api/runs/" + first["id"]), first)

    def test_save_reopen_restart_and_corrupt_branch(self):
        record = self.turn()
        base = self.open_lab(record=record)["substitute"]
        move = dict(task="T05", machine="M02", start=670, at=600, method="flow")
        track = self.call("evaluate", recipe=dict(seed="substitute", moves=[move]))
        self.call("save", base, name="原始记录", status=400)
        for name in ("", " \t ", "密钥=保密", "分" * 37):
            self.call("save", track, name=name, status=400)
        saved = self.call("save", track, name=" T05 晚十分钟 ")
        self.assertEqual(saved["name"], "T05 晚十分钟")
        self.assertEqual(saved["receipt"], track["receipt"])
        self.assertEqual(saved["recipe"], track["recipe"])
        self.assertFalse({"plan", "events", "text", "profile", "frames"}.intersection(saved))
        self.assertEqual(self.http("/api/lab/branches"), dict(items=[saved], unreadable=0))
        self.open_lab()
        self.assertEqual(self.lab["branches"]["items"], [])
        self.stop()
        self.start()
        self.assertEqual(self.http("/api/runs/" + record["id"]), record)
        self.open_lab(record=record)
        self.assertEqual(self.lab["branches"]["items"], [saved])
        self.assertEqual(self.call("evaluate", recipe=saved["recipe"]), track)
        # Simulate a damaged local file only in this disposable instance.
        path = self.root / "sandbox" / (saved["id"] + ".json")
        path.write_text(dump(dict(saved, finish=0)), encoding="utf8")
        self.assertEqual(self.http("/api/lab/branches"), dict(items=[], unreadable=1))
        self.assertEqual(self.call("review", track)["execution"], track)
        self.assertEqual(self.http("/api/runs")["total"], 1)

    def test_bad_scope_stale_receipt_and_read_only_boundary(self):
        self.http("/api/lab/branches", token=False, status=403)
        self.http("/api/lab/open", dict(ref="S2", run=None), token=False, status=403)
        self.http("/api/lab/unknown", {}, status=404)
        record = self.turn()
        self.http("/api/lab/open", dict(ref="S1", run=record["id"]), status=400)
        question = self.turn("S2", "J02 能否按期？", parent=record["id"])
        self.http("/api/lab/open", dict(ref="S2", run=question["id"]), status=400)
        cold = self.open_lab()
        old_key = self.source["key"]
        self.call("evaluate", recipe=dict(seed="substitute", moves=[]), status=400)
        base = self.open_lab(record=record)["substitute"]
        self.call("evaluate", recipe=base["recipe"], key=old_key, status=409)
        self.call("review", recipe=base["recipe"], receipt=cold["disrupted"]["receipt"], status=409)
        self.call("save", recipe=base["recipe"], receipt="stale", name="失效", status=409)
        self.call("evaluate", recipe=base["recipe"], plan=base["plan"], status=400)
        cmd = dict(task="T05", machine="M02", start=670, at=600, method="flow")
        for bad in [
            None,
            [],
            dict(seed="unknown", moves=[]),
            dict(seed="nominal", moves=[cmd]),
            dict(seed="disrupted", scenario={}, moves=[]),
            dict(seed="substitute", moves=[cmd], plan=base["plan"]),
            dict(seed="substitute", moves=[cmd] * (self.lab["context"]["max_edits"] + 1)),
            dict(seed="substitute", moves=[dict(cmd, task="A01T1")]),
            dict(seed="substitute", moves=[dict(cmd, start=670.5)]),
            dict(seed="substitute", moves=[dict(cmd, at=False)]),
            dict(seed="substitute", moves=[dict(cmd, method="exact", machine="M06")]),
            dict(seed="substitute", moves=[dict(cmd, task="T04")]),
            dict(seed="substitute", moves=[dict(cmd, task="T01")]),
        ]:
            with self.subTest(bad=bad):
                self.call("evaluate", recipe=bad, status=400)
        self.ask(base, "下发新计划", status=400)
        self.ask(base, "请给出当前进度", at=base["end"] + 1, status=400)
        self.ask(base, "查看状态", focus="B01T1", status=400)
        self.ask(base, "查看状态", mode="live", profile="go", status=400)
        self.assertEqual(self.http("/api/lab/branches")["items"], [])
        self.assertEqual(self.http("/api/runs/" + record["id"]), record)

    def test_slow_question_can_be_stopped_without_history_or_retries(self):
        t = self.open_lab()["disrupted"]
        begun, release = threading.Event(), threading.Event()

        def slow(provider, count, body):
            begun.set()
            release.wait(2)
            return chat(
                dict(tool_calls=[openai_tool("inspect_execution", dict(action="delivery", query="交期"))])
            )

        with patch.dict(os.environ, {"DISPATCH_OFFLINE": "0"}):
            endpoint = Provider(self, slow)
            profile = config(endpoint.base, protocol="openai", stream=False)
            marker = secrets.token_hex(8) if os.name == "nt" else ""
            saved = self.http(
                "/api/connections", dict(action="save", profile=profile, activate=True, secret=marker)
            )
            p = next(p for p in saved["profiles"] if p["id"] == saved["active"])
            query = dict(
                mode="live",
                profile=p["id"],
                revision=p["revision"],
                focus="T02",
                at=600,
                text="J02 能按期吗？",
                compare=self.lab["tracks"]["nominal"]["recipe"],
            )
            token = uuid4().hex
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.call, "ask", t, request_id=token, query=query, status=409)
                try:
                    self.assertTrue(begun.wait(1.6))
                    self.call("ask", t, request_id=token, query=query, status=409)
                    self.http("/api/lab/cancel", dict(request_id=token))
                    self.assertIn("停止", pending.result(1.5)["error"])
                finally:
                    release.set()
            self.assertEqual(len(endpoint.seen), 1)
            token = uuid4().hex
            self.http("/api/lab/cancel", dict(request_id=token))
            self.call("ask", t, request_id=token, query=query, status=409)
            self.assertEqual(len(endpoint.seen), 1)
            self.assertEqual(self.http("/api/runs")["total"], 0)
            self.assertFalse(self.app.questions)
            self.assertEqual(self.call("evaluate", recipe=t["recipe"]), t)

    def test_read_only_model_tool_on_local_protocol_doubles(self):
        base = self.open_lab(record=self.turn())["substitute"]
        alias = "inspect_execution"

        def handle(provider, count, _body):
            # The first call attempts a move instead of a requested delivery check.
            action = "move" if count == 1 else "delivery"
            args = dict(action=action, query="订单交期")
            if provider.seen[-1][0].endswith("/messages"):
                return response(dict(content=[dict(type="tool_use", name=alias, input=args)]))
            return chat(dict(tool_calls=[openai_tool(alias, args)]))

        with patch.dict(os.environ, {"DISPATCH_OFFLINE": "0"}):
            for protocol in ("openai", "anthropic"):
                endpoint = Provider(self, handle)
                profile = config(endpoint.base, protocol=protocol, stream=False)
                marker = secrets.token_hex(8) if os.name == "nt" else ""
                saved = self.http(
                    "/api/connections", dict(action="save", profile=profile, activate=True, secret=marker)
                )
                profile = next(p for p in saved["profiles"] if p["id"] == saved["active"])
                params = dict(mode="live", profile=profile["id"], revision=profile["revision"])
                self.ask(base, "J02 能按期吗？", status=409, **dict(params, revision="stale"))
                if marker:
                    self.ask(base, "J02 能按期吗？ " + marker, status=400, **params)
                self.assertEqual(endpoint.seen, [])
                reply = self.ask(base, "J02 能按期吗？", **params)
                self.assertEqual(len(endpoint.seen), 2)
                self.assertEqual(reply["model"]["requests"], 2)
                self.assertEqual(reply["action"], "delivery")
                self.assertIn("14:00", str(reply["lines"]))
                facts = parse(endpoint.seen[-1][2]["messages"][-1]["content"])
                self.assertIn("correction", facts)
                self.assertEqual(facts["metrics"], base["metrics"])
                self.assertFalse({"recipe", "audit", "events", "plan", "profile"}.intersection(facts))
        self.assertEqual(self.call("evaluate", recipe=base["recipe"]), base)
        self.assertEqual(self.http("/api/runs")["total"], 1)
