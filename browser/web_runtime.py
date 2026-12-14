"""Web-only adapters. The engine, validators, routes and database schema stay shared."""

from __future__ import annotations

import asyncio
import base64
import re
import threading
from functools import lru_cache
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from studio import jobs
from studio.base import BACKUPS, DATA, Problem, dump, local, parse, require
from studio.profiles import Connection, clean
from studio.server import Handler, study_bytes


class DeviceProfiles:
    """Model keys live in the worker vault. Python sees public descriptors only."""

    def __init__(self, _root):
        self.connections = dict(active="", offline=False, profiles=[])

    def view(self):
        return self.connections

    def resolve(self, key=None, *, revision=None):
        selected = key or self.connections["active"]
        for item in self.connections["profiles"]:
            if item["id"] == selected:
                require(revision == item["revision"], "模型连接已变更，请重新选择。", 409)
                # Transport looks up the key by the verified id and revision.
                return Connection(item.copy(), "")
        raise Problem("请先在此浏览器配置模型连接。")


class LocalQueue:
    """Start each coroutine only after the initial SQLite transaction is durably saved."""

    def __init__(self, **_options):
        self.pending = {}

    def submit(self, work, *args):
        self.pending[args[0]["id"]] = work, args

    def shutdown(self, **_options):
        self.pending.clear()


jobs.ThreadPoolExecutor = LocalQueue
jobs.Profiles = DeviceProfiles


def create_service():
    return SimpleNamespace(
        jobs=jobs.Jobs(),
        questions={},
        stopped={},
        tests=threading.BoundedSemaphore(2),
        studies=threading.BoundedSemaphore(2),
        study=lru_cache(maxsize=12)(study_bytes),
        backups=BACKUPS,
    )


service = None


def start_workspace():
    global service
    require(service is None, "工作区已经启动。")
    service = create_service()
    return int(service.jobs.recovered)


def check_profile(raw):
    try:
        p = clean(parse(raw))
        require(p["url"].startswith("https://"), "网页版仅允许 HTTPS 模型接口。")
        return dump(p)
    except Problem as exc:
        return dump(dict(error=str(exc)))


def configure(raw):
    data = parse(raw)
    for item in data["profiles"]:
        require("secret" not in item and item["has_key"], "连接信息不完整。")
    service.jobs.profiles.connections = data


async def run_job(key):
    work, args = service.jobs.pool.pending.pop(key)
    await work(*args)
    return key not in service.jobs.errors


def attachment(data, mime, filename):
    return dict(file=base64.b64encode(data).decode(), mime=mime, name=filename)


class WorkerRoutes(Handler):
    def __init__(self):
        self.server = service

    def respond(self, data, mime="application/json; charset=utf-8", status=200, download=None):
        content = data if isinstance(data, bytes) else dump(data).encode()
        return attachment(content, mime, download)

    # No sockets, HTTP tokens or cross-origin requests are used for internal calls.
    async def api(self, raw):
        job = None
        try:
            request = parse(raw)
            url = urlsplit(request["path"])
            path = url.path
            require(not url.scheme and not url.netloc and len(request["path"]) <= 8192, "请求地址无效。")
            require(path.startswith("/api/") and path != "/api/stop", "此操作不适用浏览器。")
            if request["method"] == "GET":
                query = {k: v[-1] for k, v in parse_qs(url.query, max_num_fields=10).items()}
                stream = re.fullmatch(r"/api/runs/([0-9a-f]{32})/stream", path)
                if stream:
                    key = stream[1]
                    after = int(query.get("after", "0"))
                    updates = self.server.jobs.history.updates
                    value = updates(key, after)
                    if not value["events"] and value["status"] == "running":
                        await asyncio.sleep(0.12)
                        value = updates(key, after)
                    require(key not in service.jobs.errors, "无法写入本地历史，请重新加载。")
                else:
                    value = await self.get_api(path, query)
            else:
                require(request["method"] == "POST" and path != "/api/connections", "操作无效。")
                require(len(request["body"].encode()) <= 32768, "请求过长。", 413)
                body = parse(request["body"])
                require(type(body) is dict, "请求格式错误。")
                value = await self.post_api(path, body)
                if path == "/api/runs" and not value.get("duplicate"):
                    job = value["id"]
                if path == "/api/backup":
                    target = local(BACKUPS / value["name"])
                    try:
                        value["attachment"] = attachment(target.read_bytes(), "application/zip", target.name)
                    finally:
                        target.unlink(missing_ok=True)
            return dump(dict(status=200, value=value, job=job))
        except Problem as exc:
            return dump(dict(status=exc.status, value=dict(error=str(exc))))
        except (ValueError, KeyError, TypeError):
            return dump(dict(status=400, value=dict(error="请求字段不完整，请重新核对。")))
        except Exception as exc:
            # Only a class name is returned for diagnostics, never an exception, header or body.
            return dump(
                dict(status=500, value=dict(error="浏览器计算失败，请重新加载。", code=type(exc).__name__))
            )


async def dispatch(raw):
    return await WorkerRoutes().api(raw)


def workspace_files():
    files = ["history.sqlite3"]
    files += [
        "sandbox/" + p.name
        for p in sorted((DATA / "sandbox").glob("*.json"))
        if re.fullmatch("[a-f0-9]{64}[.]json", p.name)
    ]
    return dump(files)
