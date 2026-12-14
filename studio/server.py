"""Loopback HTTP interface. Only the application assets and explicit data routes are served."""

from __future__ import annotations

import csv
import io
import os
import re
import secrets
import threading
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import VERSION, brief, course, headroom, lab, recovery, solver
from .agent import recheck
from .base import WEB, Cancelled, Problem, clock, dump, local, parse, require, sha
from .chart import svg_plan
from .jobs import Jobs, archive_catalog, sample
from .transport import probe
from .validator import CHECKS, LABELS


def csv_plan(result):
    recheck(result)
    target = io.StringIO(newline="")
    w = csv.writer(target)
    w.writerow(
        [
            "任务",
            "订单",
            "状态",
            "原设备",
            "原开始",
            "原结束",
            "假设设备" if result["intent"].get("hypothetical") else "推荐设备",
            "开始",
            "结束",
            "开始偏移/分钟",
            "订单延期/分钟",
            "策略",
            "验证号",
        ]
    )
    c = result["candidates"][result["recommended"]]
    for i, t in result["snapshot"]["tasks"].items():
        p, b = c["plan"][i], result["before"][i]
        w.writerow(
            [
                i,
                t["order"],
                t["state"],
                b["machine"],
                clock(b["start"]),
                clock(b["end"]),
                p["machine"],
                clock(p["start"]),
                clock(p["end"]),
                p["start"] - b["start"],
                c["orders"][t["order"]]["delay"],
                result["recommended"],
                c["validation"],
            ]
        )
    return target.getvalue().encode("utf-8-sig")


def study_bytes(payload):
    """Cache only deterministic chart data. Each request checks the source before lookup."""
    return dump(recovery.measure(**parse(payload), detail=True)).encode()


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, port, root, control, backups):
        self.control = control
        self.backups = backups
        self.token = secrets.token_urlsafe(32)
        self.questions = {}
        self.stopped = {}
        self.tests = threading.BoundedSemaphore(2)
        self.studies = threading.BoundedSemaphore(2)
        self.study = lru_cache(maxsize=16)(study_bytes)
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        try:
            self.jobs = Jobs(root)
        except Exception:
            super().server_close()
            raise

    def server_close(self):
        super().server_close()
        if hasattr(self, "jobs"):
            with self.jobs.lock:
                for event in self.questions.values():
                    event.set()
            self.jobs.close()

    def handle_error(self, request, client_address):
        # Do not log requests, headers, credentials, raw provider bodies or user input.
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "Dispatch"
    sys_version = ""

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)
        self.sent = False
        self.body_read = False

    def headers_for(self, mime, size=None, status=200, download=None):
        self.sent = True
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if size is not None:
            self.send_header("Content-Length", str(size))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'",
        )
        self.send_header("Connection", "close")
        self.end_headers()

    def respond(self, data, mime="application/json; charset=utf-8", status=200, download=None):
        if data is None and self.sent:
            return
        raw = data if isinstance(data, bytes) else dump(data).encode()
        self.headers_for(mime, len(raw), status, download)
        self.wfile.write(raw)

    def static(self, path):
        name = "index.html" if path == "/" else path[1:]
        require(re.fullmatch(r"[a-z][a-z0-9-]*\.(?:css|js|svg|html|woff2)", name), "页面不存在。", 404)
        file = local(WEB / name)
        require(file.is_file() and file.parent == WEB, "资源不存在。", 404)
        data = file.read_bytes()
        if name == "index.html":
            data = data.replace(b"__DISPATCH_TOKEN__", self.server.token.encode())
        return self.respond(
            data,
            {
                ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8",
                ".svg": "image/svg+xml",
                ".html": "text/html; charset=utf-8",
                ".woff2": "font/woff2",
            }[file.suffix],
        )

    def stream(self, key, after):
        jobs = self.server.jobs
        start = time.monotonic()
        while True:
            require(key not in jobs.errors, "写入运行记录失败，分析已停止。", 503)
            row = jobs.history.updates(key, after)
            if not self.sent:
                self.headers_for("application/x-ndjson; charset=utf-8")
            if row["events"] or row["status"] != "running":
                self.wfile.write((dump(row) + "\n").encode())
                self.wfile.flush()
                after = row["count"]
            if row["status"] != "running" or time.monotonic() - start > 20:
                return
            time.sleep(0.15)

    def get_api(self, path, query):
        jobs = self.server.jobs
        if path == "/api/bootstrap":
            return dict(
                version=VERSION,
                catalog=jobs.catalog,
                checks=CHECKS,
                metrics=LABELS,
                connections=jobs.profiles.view(),
                kb_version=jobs.library.digest,
                documents=len(jobs.library.docs),
                recovered=jobs.recovered,
                archives=archive_catalog(),
            )
        if path == "/api/connections":
            return jobs.profiles.view()
        if match := re.fullmatch(r"/api/runs/([0-9a-f]{32})/brief", path):
            return brief.build(jobs.get(match[1]), query.get("strategy"))
        if path == "/api/lab/guide":
            from .guide import replay

            return replay(jobs)
        if path == "/api/lab/branches":
            return lab.saved(jobs)
        if path == "/api/knowledge":
            return dict(items=jobs.library.search(query.get("q", ""), query.get("kind", "all"), 40))
        if match := re.fullmatch(r"/api/snapshots/([A-Z0-9_]+)", path):
            s = course.load(match[1])
            return dict(
                snapshot=s,
                state=solver.states(s, s["events"]),
                windows=solver.windows(s, s["events"]),
                impact=solver.impact(s, s["events"]),
                capacity=solver.availability(s, s["events"], s["before"]),
            )
        if match := re.fullmatch(r"/api/requests/([0-9a-f-]{32,36})", path):
            return dict(id=jobs.history.submitted(match[1]))
        if path == "/api/runs":
            return jobs.history.list(
                int(query.get("limit", 60)),
                int(query.get("offset", 0)),
                query.get("ref", ""),
                query.get("status", ""),
                query.get("q", ""),
                query.get("mode", ""),
                query.get("session", ""),
            )
        if match := re.fullmatch(r"/api/runs/([0-9a-f]{32})(?:/(trail|stream|json|csv|svg|capacity))?", path):
            key, action = match.groups()
            if action == "trail":
                return jobs.trail(key)
            if action == "stream":
                return self.stream(key, int(query.get("after", "0")))
            record = jobs.get(key)
            if action == "capacity":
                result = record.get("result") or {}
                recheck(result)
                candidate = result["candidates"].get(query.get("strategy", result["recommended"]))
                require(candidate and candidate["valid"], "请选择已通过校验的方案。")
                return solver.availability(result["snapshot"], result["intent"]["events"], candidate["plan"])
            if action == "svg":
                return self.respond(
                    svg_plan(record), "image/svg+xml; charset=utf-8", download=f"dispatch-{key}.svg"
                )
            if action == "csv":
                return self.respond(
                    csv_plan(record.get("result") or {}),
                    "text/csv; charset=utf-8",
                    download=f"dispatch-{key}.csv",
                )
            if action == "json":
                if (record.get("result") or {}).get("kind") == "schedule":
                    recheck(record["result"])
                return self.respond(record, download=f"dispatch-{key}.json")
            return record
        if match := re.fullmatch(r"/api/samples/(S[123]|E0[1-5])", path):
            return sample(match[1], query.get("channel", "go"))
        raise Problem("接口不存在。", 404)

    def question(self, body, stop):
        # These ids apply to one service instance only. Neither the question nor
        # any model credential enters the cancellation registry or history.
        token = body.pop("request_id", None)
        require(type(token) is str and re.fullmatch(r"[a-f0-9]{32}", token), "追问编号无效。")
        app = self.server
        with app.jobs.lock:
            now = time.monotonic()
            app.stopped = {k: v for k, v in app.stopped.items() if v > now}
            if stop:
                require(not body, "停止追问仅需本次编号。")
                flag = app.questions.get(token)
                if flag:
                    flag.set()
                # A quick cancel can race the original POST onto another HTTP connection.
                if len(app.stopped) >= 256:
                    app.stopped.pop(next(iter(app.stopped)))
                app.stopped[token] = now + 60
                return dict(acknowledged=True)
            require(token not in app.stopped, "本次追问已停止。", 409)
            require(token not in app.questions, "正在处理同一条追问。", 409)
            flag = app.questions[token] = threading.Event()
        try:
            result = lab.handle(app.jobs, "ask", body, cancel=flag)
            require(not flag.is_set(), "已停止本次追问。", 409)
            return result
        except Cancelled as exc:
            raise Problem("已停止本次追问。", 409) from exc
        finally:
            with app.jobs.lock:
                app.questions.pop(token, None)

    def post_api(self, path, body):
        jobs = self.server.jobs
        if path == "/api/lab/cancel" or path == "/api/lab/ask" and "request_id" in body:
            return self.question(body, path == "/api/lab/cancel")
        if match := re.fullmatch(r"/api/lab/([a-z]+)", path):
            return lab.handle(jobs, match[1], body)
        if path in ("/api/preview", "/api/inspect"):
            return jobs.preview(body, incident_only=path == "/api/preview")
        if match := re.fullmatch(r"/api/runs/([0-9a-f]{32})/projection", path):
            require(set(body) == {"strategy", "task", "minutes"}, "请选择方案、任务和推迟分钟数。")
            result = jobs.get(match[1])["result"] or {}
            recheck(result)
            return headroom.inspect(result, **body)
        if match := re.fullmatch(r"/api/runs/([0-9a-f]{32})/recovery", path):
            require(
                set(body) <= {"event", "allow"}
                and type(body.get("event")) is str
                and type(body.get("allow", True)) is bool,
                "请选择故障与换机范围。",
            )
            require(self.server.studies.acquire(blocking=False), "有其他推演正在运行，请稍后重试。", 429)
            try:
                result = jobs.get(match[1])["result"] or {}
                if result.get("kind") == "query" and "recovery" in result:
                    require(result["snapshot"] == course.load(result["snapshot"]["ref"]), "快照已经变化。")
                    allow = result["recovery"]["allow"]
                else:
                    recheck(result)
                    allow = result["intent"]["allow"]
                return self.server.study(
                    dump(
                        dict(
                            s=result["snapshot"],
                            events=result["intent"]["events"],
                            allow=body.get("allow", allow),
                            event_id=body["event"],
                            blocked=result.get("recovery", result["intent"]).get("blocked", {}),
                        )
                    )
                )
            finally:
                self.server.studies.release()
        if path == "/api/runs":
            return jobs.submit(body)
        if match := re.fullmatch(r"/api/runs/([0-9a-f]{32})/(cancel|verify)", path):
            return (
                jobs.cancel(match[1]) if match[2] == "cancel" else recheck(jobs.get(match[1])["result"] or {})
            )
        if path == "/api/connections":
            return jobs.profiles.change(body)
        if path == "/api/connections/test":
            require(self.server.tests.acquire(blocking=False), "正在测试其他连接，请稍后重试。", 429)
            try:
                connection = jobs.profiles.resolve(body.get("id"), revision=body.get("revision"))
                return probe(connection, secrets.token_hex(16))
            finally:
                self.server.tests.release()
        if path == "/api/backup":
            with jobs.lock:
                require(not jobs.running, "请等待分析结束后备份。", 409)
                path, stats = jobs.history.backup(self.server.backups, details=True)
                return dict(name=path.name, **stats)
        raise Problem("接口不存在。", 404)

    def route(self):
        require(self.headers.get_all("Host") == [self.server.origin[7:]], "只允许本机工作台访问。", 403)
        require(
            self.headers.get("Origin", self.server.origin) == self.server.origin
            and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"),
            "已拒绝跨站请求。",
            403,
        )
        url = urlsplit(self.path)
        path = url.path
        require(not url.scheme and not url.netloc and len(self.path) < 8192, "请求路径无效。")
        if self.command == "GET" and path == "/api/health":
            return dict(
                app="workshop-dispatch",
                version=VERSION,
                ok=True,
                offline=os.getenv("DISPATCH_OFFLINE") == "1",
                instance=sha(["service", self.server.control])[:24],
            )
        if self.command == "GET" and not path.startswith("/api/"):
            return self.static(path)
        if path == "/api/stop" and self.command == "POST":
            require(
                secrets.compare_digest(self.headers.get("X-Control", ""), self.server.control),
                "停止令牌无效。",
                403,
            )
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return dict(stopping=True)
        require(
            secrets.compare_digest(self.headers.get("X-Dispatch", ""), self.server.token),
            "页面会话已过期，请刷新后继续。",
            403,
        )
        if self.command == "GET":
            query = {k: v[-1] for k, v in parse_qs(url.query, max_num_fields=10).items()}
            return self.get_api(path, query)
        require(
            self.headers.get_content_type() == "application/json"
            and not self.headers.get("Transfer-Encoding")
            and len(self.headers.get_all("Content-Length", [])) == 1,
            "请提交 JSON 请求。",
            415,
        )
        size = int(self.headers["Content-Length"])
        require(0 <= size <= 32768, "请求过长。", 413)
        self.body_read = True
        body = parse(self.rfile.read(size))
        require(isinstance(body, dict), "请提交对象。")
        return self.post_api(path, body)

    def dispatch(self):
        try:
            self.respond(self.route())
        except (TimeoutError, BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Problem as exc:
            if not self.sent:
                self.respond(dict(error=str(exc)), status=exc.status)
        except (ValueError, TypeError, KeyError):
            if not self.sent:
                self.respond(dict(error="请求字段或数据格式不正确。"), status=400)
        except Exception:
            if not self.sent:
                self.respond(dict(error="处理请求失败，请检查运行库与项目目录。"), status=500)

        finally:
            # A rejected POST can leave its payload in the socket. Closing directly
            # can reset the connection on Windows before the caller gets the error.
            if self.command == "POST" and self.sent and not self.body_read:
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) == 1 and re.fullmatch(r"[0-9]{1,5}", lengths[0]):
                    try:
                        self.connection.settimeout(0.15)
                        self.rfile.read(min(int(lengths[0]), 65536))
                    except OSError:
                        pass

    do_GET = dispatch
    do_POST = dispatch
