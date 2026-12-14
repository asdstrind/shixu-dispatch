"""Read-only course channel. Never mix course credentials with user-editable endpoints."""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .base import COURSE, ROOT, Problem, parse, require, sha

CHAT = "qwen3.7-flash"
EMBED = "text-embedding-v4"
PRESET = dict(
    id="course",
    name="课程 · 阿里云百炼",
    protocol="openai",
    model=CHAT,
    output="auto",
    stream=True,
    timeout=60,
    retries=1,
)
ALLOWLIST = "允许访问的模型.txt"
LOCATION = ROOT / "course-source.local.json"


def course_directory():
    """Optional machine-local pointer to the original course connection, never a data override."""
    default = COURSE.parent
    if not LOCATION.is_file() or (default / ALLOWLIST).exists() or any(default.glob("*-apiKey-*.csv")):
        return default
    require(LOCATION.stat().st_size <= 4096, "课程连接目录配置过大。")
    data = parse(LOCATION.read_text(encoding="utf-8-sig"))
    require(
        type(data) is dict and set(data) == {"directory"} and type(data["directory"]) is str,
        "请核对课程连接目录配置。",
    )
    source = Path(data["directory"])
    require(
        source.is_absolute() and not source.drive.startswith("\\\\") and source.name == default.name,
        "课程连接目录应指向本机课程配套资料原目录。",
    )
    database = source / COURSE.name / "dynamic_dispatching.db"
    current = COURSE / database.name
    require(
        database.is_file()
        and database.stat().st_size == current.stat().st_size
        and sha(database.read_bytes()) == sha(current.read_bytes()),
        "课程连接目录与当前第三题资料不一致，已停用该连接。",
    )
    return source


@dataclass(frozen=True)
class CourseChannel:
    endpoint: str = field(repr=False)
    key: str = field(repr=False)
    embedding: str = ""


def read_course(directory: Path | None = None):
    if os.getenv("DISPATCH_OFFLINE") == "1":
        return None
    folder = (directory or course_directory()).resolve()
    keys = sorted(folder.glob("*-apiKey-*.csv"))
    policy = folder / ALLOWLIST
    if not keys and not policy.exists():
        return None
    require(len(keys) == 1 and policy.is_file(), "课程连接需要一份原始 API Key CSV 和允许访问的模型清单。")
    file = keys[0]
    for p in (file, policy):
        require(
            p.is_file() and p.resolve().parent == folder and p.stat().st_size <= 65536,
            "课程连接文件路径或大小无效。",
        )
    rows = {}
    for row in csv.reader(io.StringIO(file.read_text(encoding="utf-8-sig")), strict=True):
        if not row:
            continue
        require(len(row) == 2 and row[0].strip() not in rows, "课程连接 CSV 列格式不正确。")
        rows[row[0].strip()] = row[1].strip()
    space = rows.get("workspaceId", "")
    host = space + ".cn-beijing.maas.aliyuncs.com"
    endpoint = "https://" + host + "/compatible-mode/v1"
    require(
        re.fullmatch(r"llm-[a-z0-9]{5,50}", space)
        and rows.get("apiHost") == host
        and rows.get("openAiCompatible", "").rstrip("/") == endpoint
        and rows.get("dashScope", "").rstrip("/") == "https://" + host + "/api/v1",
        "课程连接专属域名与工作空间不一致，已停用。",
    )
    token = rows.get("apiKey", "")
    require(re.fullmatch(r"sk-[A-Za-z0-9._=-]{16,2000}", token), "课程密钥格式无效。")
    allowed = {line.strip() for line in policy.read_text(encoding="utf-8-sig").splitlines()}
    require(CHAT in allowed, "授权清单未包含课程对话模型，已停用该连接。")
    return CourseChannel(endpoint, token, EMBED if EMBED in allowed else "")


def discover():
    """Public builds never discover or automatically activate course accounts."""
    return None, ""
