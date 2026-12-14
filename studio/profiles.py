"""Per-project connection profiles. Public views contain neither secrets nor ciphertext."""

from __future__ import annotations

import base64
import ctypes
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import course_api
from .base import DATA, Problem, dump, local, parse, require, sensitive, sha

GO = dict(
    id="go",
    name="本机试算",
    protocol="openai",
    url="https://opencode.ai/zen/go/v1",
    model="deepseek-v4.1-flash",
    output="tools",
    stream=True,
    timeout=50,
    retries=1,
)
FIELDS = set(GO) - {"id"}


def external_key():
    """No inherited desktop, course or shell credentials in this distribution."""
    return ""


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    def __init__(self, data=b""):
        self.buffer = ctypes.create_string_buffer(data)
        super().__init__(len(data), ctypes.addressof(self.buffer))


def dpapi(data, binding, *, decrypt=False):
    require(os.name == "nt", "本机密钥保存使用 Windows DPAPI。请使用离线试算或浏览器版。")
    input_blob, extra, out = Blob(data), Blob(binding.encode()), Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    ok = fn(ctypes.byref(input_blob), None, ctypes.byref(extra), None, None, 1, ctypes.byref(out))
    require(ok, "本机密钥保护失败，请在当前 Windows 用户下重新填写密钥。")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.memset(out.data, 0, out.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def binding(p):
    return sha(["WorkshopDispatch", p["id"], p["protocol"], p["url"]])


def clean(p):
    require(type(p) is dict and set(p) in (FIELDS, FIELDS | {"embedding"}), "模型配置字段不完整。")
    profile = p.copy()
    for key in ("name", "model", "url", "protocol", "output"):
        value = profile[key]
        require(
            type(value) is str
            and value.strip()
            and all(c.isprintable() for c in value)
            and not sensitive(value, identifier=key in ("url", "model")),
            "配置内容无效。密钥请仅填在密钥栏。",
        )
        profile[key] = value.strip()
    require(
        len(profile["name"]) <= 46
        and len(profile["model"]) <= 128
        and not re.search(r"\s", profile["model"]),
        "请检查配置名称和 Model ID。",
    )
    require(
        profile["protocol"] in ("openai", "anthropic")
        and profile["output"] in ("auto", "tools", "json", "schema", "prompt"),
        "请选择支持的模型协议和输出方式。",
    )
    require(
        profile["output"] not in ("schema", "prompt") or profile["protocol"] == "openai",
        "此协议请使用工具调用或 JSON 输出。",
    )
    embed = profile.get("embedding", "")
    require(
        type(embed) is str
        and (
            not embed
            or profile["protocol"] == "openai"
            and len(embed) <= 128
            and all(c.isprintable() and not c.isspace() for c in embed)
            and not sensitive(embed, identifier=True)
        ),
        "向量模型须使用同地址的 OpenAI 兼容接口，请检查 Model ID。",
    )
    profile["embedding"] = embed
    for field_name, low, high in (("timeout", 3, 180), ("retries", 0, 3)):
        n = profile[field_name]
        require(type(n) is int and low <= n <= high, "超时须为 3–180 秒，重试须为 0–3 次。")
    require(type(profile["stream"]) is bool, "流式响应选项不正确。")
    url = profile["url"].rstrip("/")
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError as exc:
        raise Problem("服务地址或端口不正确。") from exc
    require(
        host
        and parsed.username is None
        and "@" not in parsed.netloc
        and re.fullmatch(r"[A-Za-z0-9.:\[\]_-]+", parsed.netloc)
        and port != 0
        and "?" not in url
        and "#" not in url
        and len(url) <= 280
        and re.fullmatch(r"[A-Za-z0-9./_~-]*", parsed.path)
        and ".." not in parsed.path
        and (
            parsed.scheme == "https" or parsed.scheme == "http" and host in ("localhost", "127.0.0.1", "::1")
        ),
        "使用 HTTPS Base URL，不能包含用户信息、参数或密钥。本机回环地址可用 HTTP。",
    )
    suffix = "/chat/completions" if profile["protocol"] == "openai" else "/messages"
    profile["url"] = url.removesuffix(suffix).rstrip("/")
    return profile


@dataclass(frozen=True)
class Connection:
    profile: dict
    secret: str = field(repr=False)

    def identity(self):
        return {
            k: self.profile[k]
            for k in (
                "id",
                "name",
                "model",
                "protocol",
                "output",
                "stream",
                "timeout",
                "retries",
                "revision",
                "embedding",
            )
            if k in self.profile and self.profile[k] != ""
        }


class Profiles:
    def __init__(self, root=DATA):
        self.lock = threading.RLock()
        self.path = local(Path(root) / "connections.local.json")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.reload()

    def reload(self):
        with self.lock:
            self.items = {}
            channel, issue = course_api.discover()
            self.active = "course" if channel or issue else "go"
            if self.path.exists():
                data = parse(self.path.read_bytes())
                for item in data["profiles"]:
                    key = item["id"]
                    require(re.fullmatch(r"[0-9a-f]{32}", key) and key not in self.items, "连接标识异常。")
                    revision = item.get("revision", key)
                    require(
                        type(revision) is str
                        and re.fullmatch(r"[0-9a-f]{32}", revision)
                        and type(item.get("protected")) is str,
                        "模型配置版本或密文格式无效。",
                    )
                    self.items[key] = dict(
                        clean({k: item[k] for k in FIELDS} | {"embedding": item.get("embedding", "")}),
                        id=key,
                        protected=item["protected"],
                        revision=revision,
                    )
                self.active = data["active"]
                require(self.active in ("go", "course") or self.active in self.items, "当前连接不存在。")

    def save(self, items, active):
        tmp = local(self.path.with_suffix(".tmp"))
        with tmp.open("wb") as f:
            f.write(dump(dict(profiles=list(items.values()), active=active)).encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self.items, self.active = items, active

    def view(self):
        with self.lock:
            go = dict(GO, model="本地规则", url="", builtin=True, has_key=False)
            channel, issue = course_api.discover()
            presets = []
            if channel or issue or self.active == "course":
                presets.append(
                    dict(
                        course_api.PRESET,
                        builtin=True,
                        has_key=bool(channel),
                        embedding=channel.embedding if channel else "",
                        url="课程 CSV 内指定的百炼专属地址",
                        notice=issue or ("只读加载课程密钥及模型清单。" if channel else "未读取课程文件。"),
                    )
                )
            items = [
                dict(
                    {k: v for k, v in p.items() if k != "protected"},
                    builtin=False,
                    has_key=bool(p["protected"]),
                )
                for p in self.items.values()
            ]
            return dict(
                active=self.active,
                profiles=[*presets, go, *items],
                offline=os.getenv("DISPATCH_OFFLINE") == "1",
            )

    def change(self, payload):
        with self.lock:
            require(
                isinstance(payload, dict)
                and set(payload)
                <= {"action", "id", "profile", "secret", "clear_key", "activate", "revision"},
                "请检查连接参数。",
            )
            action = payload.get("action")
            key = payload.get("id")
            items = self.items.copy()
            active = self.active
            require(
                key is None or type(key) is str and (key in ("go", "course") or key in items), "连接不存在。"
            )
            if key in items:
                self.check_revision(items[key], payload.get("revision"))
            channel, issue = course_api.discover()
            if action == "select":
                require(key, "请选择模型连接。")
                if key == "course":
                    require(channel, issue or "未找到课程密钥与许可清单。")
                active = key
            elif action == "delete":
                require(key in items, "只能删除自行添加的配置。")
                del items[key]
                if active == key:
                    active = "course" if channel or issue else "go"
            else:
                require(action == "save" and key not in ("go", "course"), "预置连接只读，请新建独立配置。")
                require(key or len(items) < 60, "连接数量过多，请先清理不用的连接。")
                profile = clean(payload.get("profile"))
                token = payload.get("secret", "")
                require(
                    type(token) is str and len(token) <= 4096 and all(32 < ord(c) < 127 for c in token),
                    "请检查 API Key 是否包含空格或换行。",
                )
                require(
                    not token
                    or all(
                        not (token == profile[k] or len(token) >= 8 and token in profile[k])
                        for k in ("model", "url", "name", "embedding")
                    ),
                    "请勿在配置名称或服务地址中包含密钥。",
                )
                require(not (token and payload.get("clear_key") is True), "请勿同时填写和清除密钥。")
                require(not channel or token != channel.key, "课程密钥仅可用于预置的课程连接。")
                old = items.get(key)
                key = key or uuid4().hex
                profile["id"] = key
                if token:
                    blob = base64.b64encode(dpapi(token.encode(), binding(profile))).decode()
                elif payload.get("clear_key") is True:
                    blob = ""
                elif old and old["protected"]:
                    require(binding(old) == binding(profile), "更改地址或协议后须重新填写密钥，或明确清除。")
                    blob = old["protected"]
                else:
                    blob = ""
                items[key] = dict(profile, protected=blob, revision=uuid4().hex)
                if payload.get("activate") is True:
                    active = key
            self.save(items, active)
            return dict(self.view(), changed=key)

    @staticmethod
    def check_revision(profile, revision):
        require(
            revision is None or revision == profile["revision"],
            "连接已在其他页面改动，请刷新并确认模型后重试。",
            409,
        )

    def resolve(self, key=None, *, revision=None):
        with self.lock:
            key = key or self.active
            require(os.getenv("DISPATCH_OFFLINE") != "1", "服务处于离线模式，未调用模型。")
            if key == "course":
                channel, issue = course_api.discover()
                require(channel, issue or "课程连接不可用，请检查 CSV 和模型清单。")
                profile = dict(course_api.PRESET, url=channel.endpoint, embedding=channel.embedding)
                return Connection(profile, channel.key)
            if key == "go":
                token = external_key()
                require(token, "未读取到 Go 凭证。请在模型连接中添加 API，或使用离线试算。")
                return Connection(GO.copy(), token)
            require(type(key) is str and key in self.items, "模型连接不存在。")
            p = self.items[key].copy()
            self.check_revision(p, revision)
            protected = p.pop("protected")
            token = dpapi(base64.b64decode(protected), binding(p), decrypt=True).decode() if protected else ""
            channel, _ = course_api.discover()
            require(not channel or token != channel.key, "请切换到课程预置连接。")
            return Connection(p, token)
