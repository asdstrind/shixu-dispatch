"""Exercise actual HTTP serialization and streaming on a local port. Never counted as cloud tests."""

import os
import secrets
import threading
import time
import unittest
from unittest.mock import patch

from qa.support import Provider, isolated
from studio import transport
from studio.base import Cancelled, Problem, dump
from studio.profiles import GO, Connection, Profiles, binding, clean, dpapi


def config(url, **override):
    base = {k: v for k, v in GO.items() if k != "id"}
    return dict(base | dict(name="本机协议测试", url=url, model="probe", timeout=3, retries=0) | override)


def response(obj, code=200):
    return code, "application/json", dump(obj).encode()


def sse(*rows):
    data = ": keepalive\r\n\r\n" + "".join("data: " + (dump(x) if x else "[DONE]") + "\r\n\r\n" for x in rows)
    return 200, "text/event-stream; charset=utf-8", data.encode()


def openai_tool(name="check_connection", args=None):
    return dict(index=0, type="function", function=dict(name=name, arguments=dump(args or {"status": "ok"})))


def chat(message, finish_reason="tool_calls"):
    return response(
        dict(
            choices=[dict(message=message, finish_reason=finish_reason)],
            usage=dict(prompt_tokens=7, completion_tokens=1),
        )
    )


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = isolated(self)
        self.config = Profiles(self.root)
        self.url = "http://127.0.0.1:10808/v1"

    def test_syntax(self):
        self.assertEqual(clean(config(self.url + "/chat/completions/"))["url"], self.url)
        self.assertEqual(
            clean(config("http://[::1]:8080/v1/messages", protocol="anthropic"))["url"],
            "http://[::1]:8080/v1",
        )
        self.assertEqual(
            clean(config(self.url, model="vendor/model-segment-number-one-segment-number-two-2026-12-01"))[
                "output"
            ],
            "tools",
        )
        for url in [
            "http://other.invalid/v1",
            "https://usr:pwd@other.invalid",
            "https://other.invalid/v1?x=1",
            "https://other.invalid/..",
            "https://other.invalid/v1#test",
            "file:///v1",
            "http://127.0.0.1:0/v1",
        ]:
            with self.subTest(url=url), self.assertRaises(Problem):
                clean(config(url))
        for edits in [
            dict(timeout=True),
            dict(timeout=181),
            dict(retries=4),
            dict(protocol="invalid"),
            dict(protocol="anthropic", output="schema"),
            dict(stream=1),
            dict(model="bad\nname"),
        ]:
            with self.assertRaises(Problem):
                clean(config(self.url, **edits))

    def test_edit_and_isolation(self):
        with self.assertRaises(Problem):
            self.config.change(dict(action="save", id="go", profile=config(self.url)))
        item = self.config.change(dict(action="save", profile=config(self.url), activate=True))["changed"]
        self.assertEqual(self.config.view()["active"], item)
        a = self.config.resolve()
        self.assertEqual(a.secret, "")
        self.config.change(dict(action="save", id=item, profile=config(self.url, model="second")))
        b = Profiles(self.root).resolve()
        self.assertNotEqual(a.identity()["revision"], b.identity()["revision"])
        stale = a.identity()["revision"]
        with self.assertRaisesRegex(Problem, "已在其他页面改动"):
            self.config.resolve(item, revision=stale)
        for action in ["save", "select", "delete"]:
            with self.assertRaisesRegex(Problem, "已在其他页面改动"):
                self.config.change(dict(action=action, id=item, revision=stale))
        self.assertEqual(
            self.config.resolve(item, revision=b.identity()["revision"]).identity(), b.identity()
        )
        self.assertEqual(a.profile["model"], "probe")
        self.assertEqual(b.profile["model"], "second")
        self.assertNotIn("url", b.identity())
        with patch.dict(os.environ, {"DISPATCH_OFFLINE": "1"}), self.assertRaises(Problem):
            self.config.resolve()
        self.config.change(dict(action="delete", id=item))
        self.assertEqual(self.config.view()["active"], "go")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_encryption_origin_binding(self):
        token = secrets.token_urlsafe(36)
        payload = dict(action="save", profile=config(self.url), secret=token, activate=True)
        saved = self.config.change(payload)
        key = saved["active"]
        c = Profiles(self.root).resolve(key)
        self.assertTrue(secrets.compare_digest(c.secret, token))
        self.assertNotIn("protected", dump(saved))
        self.assertFalse(
            any(token in x for x in [dump(saved), repr(c), self.config.path.read_text(encoding="utf8")])
        )
        blob = dpapi(token.encode(), binding(c.profile))
        with self.assertRaises(Problem):
            dpapi(blob, binding(c.profile | dict(url=self.url + "/other")), decrypt=True)
        with self.assertRaisesRegex(Problem, "重新填写"):
            self.config.change(dict(action="save", id=key, profile=config(self.url + "/other")))
        self.config.change(dict(action="save", id=key, profile=config(self.url, model="new-model")))
        self.assertTrue(secrets.compare_digest(self.config.resolve().secret, token))
        self.config.change(dict(action="save", id=key, profile=config(self.url), clear_key=True))
        self.assertFalse(Profiles(self.root).resolve().secret)


class AdapterTests(unittest.TestCase):
    def exchange(self, fn, **overrides):
        self.provider = Provider(self, fn)
        self.logs = []
        self.token = secrets.token_urlsafe(32)
        c = Connection(clean(config(self.provider.base, **overrides)), self.token)
        self.cancel = threading.Event()
        self.conn = c
        return lambda: transport.complete(
            c,
            transport.PROBE,
            {},
            "local-session",
            self.cancel,
            lambda event, **data: self.logs.append([event, data]),
        )

    def test_openai_stream(self):
        def handle(*_):
            a = openai_tool()
            a["function"]["arguments"] = '{"sta'
            b = dict(index=0, function=dict(arguments='tus":"ok"}'))
            return sse(
                *[dict(choices=[dict(delta=dict(tool_calls=[x]))]) for x in [a, b]],
                dict(choices=[], usage={"total_tokens": 3}),
                None,
            )

        result, meta = self.exchange(handle)()
        self.assertEqual(result, dict(status="ok"))
        url, h, b = self.provider.seen[0]
        self.assertTrue(h.get("Authorization") == "Bearer " + self.token)
        self.assertNotIn("x-api-key", h)
        self.assertNotIn("x-opencode-session", h)
        self.assertEqual(url, "/v1/chat/completions")
        self.assertTrue(b["stream"] and meta["stream"])
        self.assertEqual(meta["usage"], dict(total_tokens=3))
        self.assertEqual(b["tools"][0]["function"]["name"], "check_connection")
        self.assertIn("chunk", [k for k, d in self.logs])

    def test_messages_tool_stream_and_json(self):
        def handle(*_):
            return sse(
                dict(type="message_start", message=dict(usage=dict(input_tokens=4))),
                dict(
                    type="content_block_start",
                    index=1,
                    content_block=dict(type="tool_use", name="check_connection", input={}),
                ),
                dict(
                    type="content_block_delta",
                    index=1,
                    delta=dict(type="input_json_delta", partial_json='{"status":'),
                ),
                dict(
                    type="content_block_delta",
                    index=1,
                    delta=dict(type="input_json_delta", partial_json='"ok"}'),
                ),
                dict(type="message_delta", usage=dict(output_tokens=2)),
                dict(type="message_stop"),
            )

        result, meta = self.exchange(handle, protocol="anthropic")()
        self.assertEqual(meta["usage"]["total_tokens"], 6)
        url, h, b = self.provider.seen[0]
        self.assertTrue(h.get("x-api-key") == self.token)
        self.assertNotIn("Authorization", h)
        self.assertEqual(url, "/v1/messages")
        self.assertEqual(b["tools"][0]["name"], "check_connection")
        self.assertEqual(result, dict(status="ok"))
        f = self.exchange(
            lambda *_: response(dict(content=[dict(type="text", text='{"status":"ok"}')])),
            protocol="anthropic",
            output="json",
            stream=False,
        )
        self.assertTrue(transport.probe(self.conn, "test")["ok"])
        self.assertFalse(f()[1]["stream"])
        self.assertEqual(
            self.exchange(
                lambda *_: response(
                    dict(content=[dict(type="tool_use", name="check_connection", input=dict(status="ok"))])
                ),
                protocol="anthropic",
                stream=False,
            )()[0],
            dict(status="ok"),
        )

    def test_json_modes(self):
        for mode in ("json", "schema", "prompt"):
            with self.subTest(mode=mode):
                f = self.exchange(
                    lambda *_: chat({"content": '{"status":"ok"}'}, "stop"), stream=False, output=mode
                )
                result, meta = f()
                self.assertEqual(result, dict(status="ok"))
                self.assertEqual(meta["usage"]["total_tokens"], 8)
                body = self.provider.seen[0][2]
                self.assertNotIn("tools", body)
                if mode == "prompt":
                    self.assertNotIn("response_format", body)
                else:
                    self.assertEqual(
                        body["response_format"]["type"], "json_schema" if mode == "schema" else "json_object"
                    )

        def stream(*_):
            return sse(
                dict(choices=[dict(delta=dict(content='{"sta'))]),
                dict(choices=[dict(delta=dict(content='tus":"ok"}'), finish_reason="stop")]),
            )

        self.assertEqual(self.exchange(stream, output="json")()[0]["status"], "ok")

    def test_auto_switch_and_retry(self):
        def handle(_, index, body):
            if index == 1:
                return response({}, 429)
            if "tools" in body or "response_format" in body:
                return response({}, 400)
            return chat({"content": '{"status":"ok"}'}, "stop")

        r, meta = self.exchange(handle, output="auto", retries=1)()
        self.assertEqual(r["status"], "ok")
        self.assertEqual(meta["output"], "prompt")
        self.assertEqual([d["attempt"] for k, d in self.logs if k == "request"], [1, 2, 3, 4])
        self.assertEqual(len(self.provider.seen), 4)

    def test_forbidden_redirects_and_no_secret_echo(self):
        for status in (307, 401, 403):
            with self.subTest(status=status):
                f = self.exchange(
                    lambda *_, status=status: response(dict(error=self.token), status), retries=1
                )
                with self.assertRaises(transport.ProviderError) as exc:
                    f()
                self.assertEqual(len(self.provider.seen), 1)
                self.assertFalse(self.token in dump(self.logs) + str(exc.exception))

    def test_malformed_and_truncated(self):
        for output, bad in [
            ("tools", chat(dict(tool_calls=[openai_tool("different")]))),
            ("tools", chat(dict(tool_calls=[openai_tool(), openai_tool()]))),
            ("tools", chat(dict(tool_calls=[openai_tool(args={"status": True})]))),
            ("json", chat(dict(content='{"status":"ok","status":"ok"}'), "stop")),
            ("json", chat(dict(content='{"status":"ok","extra":1}'), "stop")),
            ("json", chat(dict(content='{"status":"ok"}'), "length")),
            ("json", sse(dict(choices=[dict(delta=dict(content='{"status":"ok"}'))]))),
            ("json", (200, "text/event-stream", b"x" * (transport.LIMIT + 1))),
        ]:
            with self.subTest(output=output), self.assertRaises(transport.ProviderError):
                self.exchange(lambda *_, bad=bad: bad, output=output)()

    def test_abort_and_deadline(self):
        def slow(p, *_):
            p.release.wait(8)
            return chat(dict(tool_calls=[openai_tool()]))

        f = self.exchange(slow)
        timer = threading.Timer(0.18, self.cancel.set)
        start = time.monotonic()
        timer.start()
        with self.assertRaises(Cancelled):
            f()
        self.assertTrue(self.provider.received.is_set())
        self.assertLess(time.monotonic() - start, 1.8)
        self.provider.release.set()
        f = self.exchange(slow)
        start = time.monotonic()
        with self.assertRaisesRegex(transport.ProviderError, "超时"):
            f()
        self.assertGreater(time.monotonic() - start, 2)
        self.assertLess(time.monotonic() - start, 5)
        self.provider.release.set()
