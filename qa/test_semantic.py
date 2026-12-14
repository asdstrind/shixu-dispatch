"""Controlled channel, dense rule retrieval and exact offline replay without a credential."""

import csv
import os
import secrets
import threading
import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from qa.support import Provider, isolated
from qa.test_transport import config, response
from studio import course, course_api, semantic, transport
from studio.agent import Agent
from studio.base import Problem, dump
from studio.knowledge import Library
from studio.profiles import Connection, Profiles


class CourseChannelTests(unittest.TestCase):
    def setUp(self):
        self.root = isolated(self)
        self.file = self.root / "test-apiKey-test.csv"
        self.policy = self.root / course_api.ALLOWLIST
        self.token = "sk-" + secrets.token_urlsafe(42)
        self.space = "llm-" + secrets.token_hex(8)
        host = self.space + ".cn-beijing.maas.aliyuncs.com"
        self.fields = dict(
            workspaceId=self.space,
            apiHost=host,
            apiKey=self.token,
            openAiCompatible="https://" + host + "/compatible-mode/v1",
            dashScope="https://" + host + "/api/v1",
        )
        self.policy.write_text(
            "允许访问的模型\n" + course_api.CHAT + "\n" + course_api.EMBED, encoding="utf-8-sig"
        )
        self.write()

    def write(self, **overrides):
        with self.file.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows((self.fields | overrides).items())

    def test_allowed_models_only(self):
        channel = course_api.read_course(self.root)
        self.assertTrue(channel.embedding == course_api.EMBED and channel.key == self.token)
        self.assertFalse(self.space in repr(channel) or self.token in repr(channel))
        self.policy.write_text(course_api.CHAT, encoding="utf8")
        self.assertFalse(course_api.read_course(self.root).embedding)
        self.policy.write_text("https://example.invalid/" + course_api.CHAT, encoding="utf8")
        with self.assertRaises(Problem):
            course_api.read_course(self.root)
        with patch.dict(os.environ, {"DISPATCH_OFFLINE": "1"}):
            self.assertIsNone(course_api.read_course(self.root))

    def test_read_only_course_pointer(self):
        from studio.base import COURSE

        location = self.root / "course-source.local.json"
        with (
            patch.object(course_api, "LOCATION", location),
            patch.object(course_api, "COURSE", self.root / COURSE.parent.name / COURSE.name),
        ):
            local = course_api.COURSE / "dynamic_dispatching.db"
            local.parent.mkdir(parents=True)
            local.write_bytes((COURSE / local.name).read_bytes())
            location.write_text(dump(dict(directory=str(COURSE.parent))), encoding="utf8")
            self.assertEqual(course_api.course_directory(), COURSE.parent)
            location.write_text(dump(dict(directory="../external")), encoding="utf8")
            with self.assertRaises(Problem):
                course_api.course_directory()
            with patch.dict(os.environ, {"DISPATCH_OFFLINE": "1"}):
                self.assertIsNone(course_api.read_course())

    def test_csv_cannot_redirect_or_mix_with_custom(self):
        with patch.object(course_api, "discover", return_value=(course_api.read_course(self.root), "")):
            p = Profiles(self.root)
            self.assertEqual(p.active, "course")
            self.assertFalse(any(s in dump(p.view()) for s in (self.token, self.space)))
            self.assertTrue(p.resolve().secret == self.token)
            self.assertEqual(p.resolve().profile["model"], course_api.CHAT)
            with self.assertRaises(Problem):
                p.change(dict(action="save", id="course", profile=config("https://example.invalid")))
            with self.assertRaises(Problem):
                p.change(dict(action="save", secret=self.token, profile=config("https://example.invalid")))
        self.write(openAiCompatible="https://example.invalid/compatible-mode/v1")
        with self.assertRaises(Problem):
            course_api.read_course(self.root)
        self.write(workspaceId="llm-other")
        with self.assertRaises(Problem):
            course_api.read_course(self.root)
        self.write()
        with self.file.open("a", encoding="utf8") as f:
            f.write("apiKey,other\n")
        with self.assertRaises(Problem):
            course_api.read_course(self.root)


class DenseTests(unittest.TestCase):
    def setUp(self):
        self.root = isolated(self)
        self.lib = Library()
        self.addCleanup(self.lib.close)
        self.index = semantic.Index(self.root, self.lib)
        self.cancel = threading.Event()
        self.logs = []
        self.queries = ["不能把加工时长分开，连续空档不够怎么办", "故障恢复时刻更正怎么办"]

    def log(self, kind, **row):
        self.logs.append(dict(type=kind, **row))

    def fake(self, handler=None):
        def default(p, n, b):
            return response(
                {
                    "data": [
                        dict(index=i, embedding=[1.0, i / 8.0, 0.12])
                        for i in reversed(range(len(b["input"])))
                    ],
                    "usage": {"total_tokens": 7},
                }
            )

        self.provider = Provider(self, handler or default)
        return Connection(config(self.provider.base, embedding="qa-vector") | {"id": "local"}, "")

    def test_rule_only_index_caching_and_corruption(self):
        conn = self.fake()
        packet = self.index.retrieve(conn, self.queries, self.cancel, self.log)
        self.assertEqual(len(self.provider.seen), 5)
        self.assertFalse(packet["cached"])
        all_input = [s for _, _, b in self.provider.seen[:4] for s in b["input"]]
        self.assertEqual(all_input, list(semantic.corpus(self.lib).values()))
        self.assertEqual(len(all_input), 32)
        self.assertEqual(int(packet["usage"]["total_tokens"]), 35)
        cache = next(self.index.root.glob("*.json"))
        self.assertNotIn(self.queries[0], cache.read_text(encoding="utf8"))
        self.assertNotIn(conn.profile["url"], cache.read_text(encoding="utf8"))
        next_packet = self.index.retrieve(conn, self.queries, self.cancel, self.log)
        self.assertTrue(next_packet["cached"])
        self.assertEqual(next_packet["rankings"], packet["rankings"])
        ranks = semantic.checked_ranks(self.lib, self.queries, packet)
        self.assertEqual(len(semantic.fuse(self.lib, self.queries[0], ranks[self.queries[0]])), 5)
        self.assertEqual([d["id"] for d in semantic.fuse(self.lib, "D07", ranks[self.queries[0]])], ["D07"])
        with self.assertRaises(Problem):
            semantic.checked_ranks(self.lib, self.queries[::-1], packet)
        other = deepcopy(packet)
        other["rankings"][0][0]["id"] = "HC-D01"
        with self.assertRaises(Problem):
            semantic.checked_ranks(self.lib, self.queries, other)
        cache.write_text("{}", encoding="utf8")
        rebuilt = self.index.retrieve(conn, self.queries, self.cancel, self.log)
        self.assertFalse(rebuilt["cached"])
        self.assertEqual(rebuilt["rankings"], packet["rankings"])

    def test_embedding_malformed_response(self):
        for data in [
            [],
            [dict(index=0, embedding=[0, 0])],
            [dict(index=4, embedding=[1, 1])],
            [dict(index=0, embedding=[1, "2"])],
            [dict(index=0, embedding=[True, 1])],
        ]:
            conn = self.fake(lambda *_, data=data: response({"data": data}))
            with self.assertRaises(transport.ProviderError):
                semantic.embed(conn, ["设备"], self.cancel)

    def test_failure_uses_only_local_rules_and_replays(self):
        conn = self.fake(lambda *_: response({}, 403))
        s = course.load("S2")
        text = s["description"] + s["instruction"]

        def agent(mode, **options):
            return Agent(self.lib, mode, uuid4().hex, self.log, self.cancel, index=self.index, **options)

        agent("offline").run("S2", text)
        decisions = {e["tool"]: e["args"] for e in self.logs if e["type"] == "local"}

        def reply(_c, spec, *_):
            return decisions[spec["name"]], {}

        self.logs = []
        with patch.object(transport, "complete", side_effect=reply):
            result = agent("live", connection=conn).run("S2", text)
        self.assertEqual(result["retrieval"]["status"], "fallback")
        self.assertEqual(result["recommended"], "substitute")
        records = [e for e in self.logs if e["type"] in ("decision", "semantic")]
        with patch.object(semantic, "embed", side_effect=AssertionError("cloud on replay")):
            replay = agent("replay", recorded=records).run("S2", text)
            self.assertTrue(result == replay)
