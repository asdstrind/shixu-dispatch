"""Validated replay instructions, physically separate from the run journal and model settings.

A saved branch is a small set of commands and their receipt. Merely having a
matching file digest does not authorize a plan. Both a restore and a normal read
rebuild its source, enforce the command schema and re-run the branch locally.
"""

from __future__ import annotations

import os
import re
import sqlite3
import stat
import threading
from datetime import datetime
from functools import lru_cache
from types import SimpleNamespace
from uuid import uuid4

from . import VERSION
from .base import SHANGHAI, Problem, dump, local, now, parse, require, sensitive, sha

# A submitted command list already fits the application's 32 KiB request envelope.
ENTRY_BYTES = 64 * 1024
ARCHIVE_BYTES = 64 * 1024 * 1024
ID = re.compile("[a-f0-9]{64}")
FIELDS = {
    "id",
    "name",
    "ref",
    "run",
    "version",
    "source",
    "recipe",
    "created",
    "receipt",
    "metrics",
    "finish",
    "hypothetical",
}
LOCK = threading.RLock()


def directory(root):
    """Never follow a link/junction into another instance or the user's own files."""
    path = local(root) / "sandbox"
    require(
        not path.is_symlink() and path == local(path) and (not path.exists() or path.is_dir()),
        "沙盘分支目录不是当前实例的独立目录，请先检查路径。",
    )
    return path


def _record(context, track, name, created):
    require(
        type(name) is str and 0 < len(name.strip()) <= 36 and name.isprintable() and not sensitive(name),
        "分支名请用 1–36 字的简短说明，不含凭证。",
    )
    require(track["origin"] == "scenario" or track["manual"], "请先调整工序或改变条件再保存。")
    record = dict(
        source=context.key,
        run=context.run,
        ref=context.s["ref"],
        version=VERSION,
        name=name.strip(),
        recipe=track["recipe"],
        receipt=track["receipt"],
        created=created,
        metrics=track["metrics"],
        finish=track["finish"],
        hypothetical=context.hypothetical,
    )
    return dict(record, id=sha(record))


def _check(row, filename_id=None):
    require(
        type(row) is dict
        and row.keys() == FIELDS
        and type(row["ref"]) is str
        and re.fullmatch("[A-Z0-9_]{1,16}", row["ref"])
        and (row["run"] is None or type(row["run"]) is str and re.fullmatch("[a-f0-9]{32}", row["run"]))
        and all(type(row[k]) is str and ID.fullmatch(row[k]) for k in ("id", "source", "receipt"))
        and (filename_id is None or row["id"] == filename_id)
        and row["version"] == VERSION
        and type(row["created"]) is str
        and type(row["recipe"]) is dict
        and type(row["hypothetical"]) is bool
        and type(row["finish"]) is int
        and type(row["metrics"]) is dict
        and len(dump(row).encode()) <= ENTRY_BYTES
        and sha({k: v for k, v in row.items() if k != "id"}) == row["id"],
        "分支版本、字段或摘要不符。",
    )
    try:
        created = datetime.fromisoformat(row["created"])
    except ValueError as exc:
        raise Problem("分支保存时间无效。") from exc
    require(
        created.tzinfo == SHANGHAI and created.isoformat(timespec="milliseconds") == row["created"],
        "分支保存时间无效。",
    )


def _replayer(get):
    from .lab import Lab

    # A history restore supplies a reader over the staged database only. No live
    # jobs, profiles, conversation context or model adapters are initialized here.
    reader = SimpleNamespace(get=get)

    @lru_cache(maxsize=8)
    def source(ref, run):
        return Lab(reader, ref, run)

    def replay(row):
        context = source(row["ref"], row["run"])
        require(context.key == row["source"], "分支与所属调度记录不匹配。")
        try:
            track = context.evaluate(row["recipe"])
            rebuilt = _record(context, track, row["name"], row["created"])
            # The digest also distinguishes JSON booleans or floats from integers.
            require(rebuilt["id"] == row["id"], "分支的执行凭据、工时或指标无法复算。")
            return rebuilt
        finally:
            context.cache.clear()
            context.solutions.clear()

    return replay


def _read(path):
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        and info.st_nlink == 1
        and info.st_size <= ENTRY_BYTES
        and local(path) == path,
        "分支路径或大小异常。",
    )
    with path.open("rb") as f:
        row = parse(f.read(ENTRY_BYTES + 1))
    _check(row, path.stem)
    return row


def scan(root, get, source=None):
    """A bad local branch is reported and omitted. It never prevents a history backup."""
    replay = _replayer(get)
    valid, unreadable = [], 0
    with LOCK:
        try:
            paths = list(directory(root).glob("*.json"))
        except (OSError, Problem, RuntimeError):
            return dict(items=[], unreadable=1)
        for path in paths:
            if not ID.fullmatch(path.stem) or path.suffix != ".json":
                continue
            try:
                row = _read(path)
                if source is None or row["source"] == source:
                    valid.append(replay(row))
            except (
                Problem,
                OSError,
                sqlite3.Error,
                KeyError,
                TypeError,
                ValueError,
                OverflowError,
                RecursionError,
            ):
                unreadable += 1
    valid.sort(key=lambda row: (row["created"], row["id"]), reverse=True)
    return dict(items=valid, unreadable=unreadable)


def validate_archive(rows, get):
    """A defective *archive* must be rejected before any files are displaced."""
    replay = _replayer(get)
    verified = []
    seen = set()
    for row in rows:
        _check(row)
        require(row["id"] not in seen, "备份包含重复的沙盘分支。")
        seen.add(row["id"])
        verified.append(replay(row))
    return verified


def _write(folder, row):
    target = folder / (row["id"] + ".json")
    if not target.exists():
        temporary = folder / (uuid4().hex + ".tmp")
        with temporary.open("xb") as f:
            f.write(dump(row).encode())
            f.flush()
            os.fsync(f.fileno())
        try:
            temporary.rename(target)
        except FileExistsError:
            temporary.unlink()
    require(_read(target) == row, "分支复读失败。")


def save(context, track, name):
    row = _record(context, track, name, now())
    _check(row)
    with LOCK:
        verified = _replayer(lambda key: context.jobs.get(key))(row)
        folder = directory(context.jobs.history.root)
        folder.mkdir(parents=True, exist_ok=True)
        _write(folder, verified)
    return verified


def stage(root, rows):
    """Create only pre-verified entries in a newly allocated restore directory."""
    if rows:
        folder = directory(root)
        folder.mkdir()
        for row in rows:
            _write(folder, row)
