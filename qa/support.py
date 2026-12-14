"""Temporary roots and a loopback-only protocol double. No model or business fixture."""

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from studio.base import ROOT, parse


def isolated(test):
    path = ROOT / "tmp"
    path.mkdir(exist_ok=True)
    work = TemporaryDirectory(dir=path, prefix="dispatch-test-")
    test.addCleanup(work.cleanup)
    local = patch("studio.profiles.external_key", return_value="")
    local.start()
    test.addCleanup(local.stop)
    local_course = patch("studio.course_api.discover", return_value=(None, ""))
    local_course.start()
    test.addCleanup(local_course.stop)
    env = patch.dict(os.environ, {"DISPATCH_OFFLINE": "0"})
    env.start()
    test.addCleanup(env.stop)
    return Path(work.name)


class Provider:
    def __init__(self, test, handler):
        self.seen = []
        self.received = threading.Event()
        self.release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(inner, *args):
                pass

            def do_POST(inner):
                body = parse(inner.rfile.read(int(inner.headers["Content-Length"])))
                self.seen.append((inner.path, inner.headers, body))
                self.received.set()
                response = handler(self, len(self.seen), body)
                if response is None:
                    return
                code, mime, content = response
                try:
                    inner.send_response(code)
                    inner.send_header("Content-Type", mime)
                    inner.send_header("Content-Length", str(len(content)))
                    if code == 307:
                        inner.send_header("Location", self.base + "/redirected")
                    inner.end_headers()
                    inner.wfile.write(content)
                except (OSError, ConnectionError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:" + str(self.server.server_address[1]) + "/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()
        test.addCleanup(self.close)

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)


SCENES = parse((ROOT / "qa" / "expected.json").read_bytes())


def local_case(test, ref):
    from uuid import uuid4

    from studio import course
    from studio.jobs import Jobs

    jobs = Jobs(isolated(test))
    try:
        s = course.load(ref)
        request = dict(text=s["description"] + s["instruction"], ref=ref,
                       mode="offline", request_id=uuid4().hex)
        run = jobs.wait(jobs.submit(request)["id"])
        test.assertEqual(run["status"], "done")
        return run
    finally:
        jobs.close()
