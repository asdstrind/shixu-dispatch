"""Exercise the real HTTP boundary on an ephemeral loopback port and temporary database."""

import http.client
import secrets
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from dispatch import listen, owner, service_lock, status
from qa.support import isolated
from studio.base import Problem, dump, parse
from studio.server import Server


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.root = isolated(self)
        self.key = secrets.token_hex(32)
        self.app = Server(0, self.root, self.key, self.root / "backups")
        self.addCleanup(self.app.server_close)
        t = threading.Thread(target=self.app.serve_forever, args=(0.02,), daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(self.app.shutdown)

    def http(self, path, body=None, *, headers=None, status=200, token=True):
        h = {"X-Dispatch": self.app.token} if token else {}
        if body is not None:
            h["Content-Type"] = "application/json"
            if not isinstance(body, bytes):
                body = dump(body).encode()
        h.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.app.server_port, timeout=4)
        try:
            conn.request("POST" if body is not None else "GET", path, body, headers=h)
            response = conn.getresponse()
            content = response.read()
            self.assertEqual(response.status, status, path)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
            self.assertNotIn(self.key.encode(), content)
            return (
                parse(content)
                if response.getheader("Content-Type").startswith("application/json")
                else content
            )
        finally:
            conn.close()

    def test_only_local_ui(self):
        self.assertIn(self.app.token.encode(), self.http("/", token=False))
        self.assertIn(b"incidentEditor", self.http("/incidents.js", token=False))
        self.assertTrue(self.http("/api/health", token=False)["ok"])
        self.http("/api/bootstrap", status=403, token=False)
        for headers in [
            {"Origin": "https://example.invalid"},
            {"Host": "not-local.invalid"},
            {"Sec-Fetch-Site": "cross-site"},
        ]:
            self.http("/api/runs", headers=headers, status=403)
            self.http("/api/backup", {}, headers=headers, status=403)
        for path in [
            "/../studio/base.py",
            "/doc/data",
            "/%2e%2e/private.js",
            "/connections.local.json",
            "/api/missing",
        ]:
            self.http(path, status=404)
        self.http("/api/stop", {}, headers={"X-Control": self.app.token}, status=403)
        self.assertEqual(self.http("/api/bootstrap")["documents"], 38)

    def test_read_only_projection(self):
        body = dict(text="比较两种方案", ref="S2", request_id=uuid4().hex)
        key = self.http("/api/runs", body)["id"]
        record = self.app.jobs.wait(key)
        url = f"/api/runs/{key}/projection"
        data = dict(task="T05", strategy="substitute", minutes=1)
        self.assertEqual(self.http(url, data)["orders"]["J02"]["extra"], 1)
        base = f"/api/runs/{key}/brief?strategy="
        self.http(base + "missing", status=400)
        for strategy, mode in [("right_shift", "备选预览"), ("substitute", "推荐方案")]:
            brief = self.http(base + strategy)
            candidate = record["result"]["candidates"][strategy]
            self.assertEqual(brief["plan_sha256"], candidate["plan_sha256"])
            self.assertIn(mode, brief["text"])
            self.assertIn(record["id"], brief["text"])
            self.assertNotIn(body["text"], brief["text"])
        for invalid in [dict(task="T01"), dict(minutes=True), dict(strategy=[]), dict(events=[])]:
            self.http(url, data | invalid, status=400)
        self.assertEqual(self.app.jobs.get(key), record)

    def test_validate_requests_before_storage(self):
        for bad in [b'{"text":null,"text":1}', b"[]", b'{"value":NaN}', b"\xff", b'{"query":1.2}']:
            self.http("/api/preview", bad, status=400)
        self.http("/api/runs", b"x" * 32769, status=413)
        self.http("/api/runs", {}, headers={"Content-Type": "text/plain"}, status=415)
        self.http("/api/preview", dict(ref="BASE", text="M01在10点故障", profile="go"), status=400)
        self.http("/api/preview", dict(text="a" * 601), status=400)
        self.http("/api/preview", dict(text="M01 与 M02 哪些设备可用？"), status=400)
        self.assertEqual(self.http("/api/runs")["total"], 0)

    def test_editor_is_read_only_and_inherits_constraints(self):
        report = "M01 从 10:00 到 14:00 故障；M02 从 12:00 到 16:00 外部占用。请分析影响并给出调整方案。"
        before = self.http("/api/snapshots/BASE")
        p = self.http("/api/preview", dict(text=report))
        self.assertEqual(
            [(c["target"], c["kind"], c["start"], c["end"]) for c in p["changes"]],
            [("M01", "fault", 600, 840), ("M02", "busy", 720, 960)],
        )
        self.assertIn("T02", p["direct"])
        self.assertTrue(p["allow"])
        error = self.http("/api/preview", dict(text=report.replace("12:00", "10:00")), status=400)
        self.assertIn("T04", error["error"])
        self.http("/api/preview", dict(ref="S3", text=report.replace("16:00", "15:00")), status=400)
        self.assertEqual(self.http("/api/runs")["total"], 0)
        job = self.http("/api/runs", dict(text="禁止换机，比较当前异常的方案", request_id=uuid4().hex))
        self.assertEqual(self.app.jobs.wait(job["id"])["status"], "done")
        p = self.http("/api/preview", dict(text=report, parent=job["id"]))
        self.assertFalse(p["allow"])
        self.http("/api/preview", dict(ref="S3", text=report, parent=job["id"]), status=409)
        self.assertEqual(self.http("/api/runs")["total"], 1)
        self.assertEqual(self.http("/api/snapshots/BASE"), before)

    def test_interrupted_acknowledgement_resolves_once(self):
        request = str(uuid4())
        path = "/api/requests/" + request
        self.http(path, status=403, token=False)
        self.assertIsNone(self.http(path)["id"])
        payload = dict(text="比较当前异常的方案", request_id=request)
        run = self.http("/api/runs", payload)
        self.assertEqual(self.http(path), {"id": run["id"]})
        self.assertTrue(self.http("/api/runs", payload)["duplicate"])
        self.assertEqual(self.app.jobs.wait(run["id"])["status"], "done")
        self.assertEqual(self.http(path), {"id": run["id"]})
        self.assertEqual(self.http("/api/runs")["total"], 1)

    def test_read_only_inspection_and_policy_what_if(self):
        before = self.http("/api/snapshots/BASE")
        inspect = "/api/inspect"
        self.http(inspect, dict(text="M01 10点故障"), status=400)
        self.http(inspect, dict(text="请比较方案", mode="live"), status=400)
        text = "M01 故障恢复时间改成 12:00。禁止将 T02 改派至 M02。请重新比较调整方案。"
        draft = self.http(inspect, dict(text=text))
        self.assertEqual(draft["action"], "schedule")
        self.assertEqual(draft["blocked"], {"T02": ["M02"]})
        self.assertEqual(draft["direct"], ["T02"])
        self.assertEqual(draft["possible"], ["T03", "T06"])
        self.assertEqual(draft["protected"], ["T01", "T04"])
        self.assertEqual(self.http("/api/runs")["total"], 0)
        job = self.http("/api/runs", dict(text=text, request_id=uuid4().hex))
        run = self.app.jobs.wait(job["id"])
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["result"]["intent"]["events"], draft["events"])
        hypothetical = self.http(
            inspect, dict(text="如果允许 T02 换机，最晚几点恢复才能全部按期？", parent=job["id"])
        )
        self.assertTrue(hypothetical["study"])
        self.assertEqual(hypothetical["blocked"], {})
        self.assertEqual(self.http("/api/runs")["total"], 1)
        self.assertEqual(self.app.jobs.get(job["id"]), run)
        self.assertEqual(self.http("/api/snapshots/BASE"), before)

    def test_study_cache_separates_policy_and_events(self):
        def schedule(text):
            run = self.app.jobs.wait(self.http("/api/runs", dict(text=text, request_id=uuid4().hex))["id"])
            return "/api/runs/" + run["id"] + "/recovery", run

        path, run = schedule("比较当前异常的方案")
        event = next(e["id"] for e in run["context"]["events"] if e["kind"] == "fault")
        self.http(path, dict(event=event, allow=1), status=400)
        self.http(path, dict(event=event, blocked={}), status=400)
        first = self.http(path, dict(event=event))
        self.assertEqual(first["all_on_time"][-1]["last"], 750)
        other = self.http(path, dict(event=event, allow=False))
        self.assertEqual(other["all_on_time"][-1]["last"], 630)
        self.assertEqual(self.http(path, dict(event=event, allow=True)), first)
        self.assertEqual(self.app.study.cache_info().hits, 1)
        locked_path, _ = schedule("T02 只能留在原机，请比较调整方案")
        limited = self.http(locked_path, dict(event=event, allow=True))
        self.assertEqual(limited["blocked"], {"T02": ["M02"]})
        self.assertEqual(limited["all_on_time"], other["all_on_time"])
        self.assertEqual(self.app.study.cache_info().misses, 3)
        self.assertEqual(self.app.jobs.get(run["id"]), run)

    def test_automatic_port_fallback_and_discovery(self):
        port = self.app.server_port
        other = isolated(self)
        key = secrets.token_hex(32)
        self.assertTrue(status(other, port)["occupied"])
        with patch("dispatch.PORT", port):
            with self.assertRaises(OSError):
                listen(port, other, key, other / "backups")
            server = listen(None, other, key, other / "backups")
        self.addCleanup(server.server_close)
        self.assertNotEqual(server.server_port, port)
        t = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(server.shutdown)
        path = other / "control.local.json"
        path.write_text(dump(dict(token=key, port=server.server_port)), encoding="utf8")
        state = status(other)
        self.assertTrue(state["ok"])
        self.assertEqual(state["url"], server.origin + "/")
        self.assertNotIn(key, dump(state))
        self.assertTrue(self.http("/api/health", token=False)["ok"])
        path.write_bytes(b"bad control")
        self.assertFalse(status(other)["ok"])

    def test_instance_lock_and_ownership(self):
        with service_lock(self.root):
            with self.assertRaises(Problem), service_lock(self.root):
                self.fail("a second service acquired the same database")
        health = self.http("/api/health", token=False)
        port = self.app.server_port
        control = self.root / "control.local.json"
        self.assertIsNone(owner(self.root, port, health))
        control.write_text(dump(dict(token="unrelated", port=port)), encoding="utf8")
        self.assertIsNone(owner(self.root, port, health))
        control.write_text(dump(dict(token=self.key, port=port)), encoding="utf8")
        self.assertIsNone(owner(self.root, port + 1, health))
        self.assertIsNotNone(owner(self.root, port, health))
