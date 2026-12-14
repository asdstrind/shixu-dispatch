"""Transactional run journal with request idempotency, immutable events and recoverable snapshots."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from . import shelf
from .base import BACKUPS, DATA, Problem, dump, local, now, parse, require, sha
from .course import MANIFEST

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
 id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, created REAL NOT NULL,
 info TEXT NOT NULL, status TEXT NOT NULL, state TEXT NOT NULL,
 count INTEGER NOT NULL, head TEXT NOT NULL, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests(
 id TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), key_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events(
 run TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL, entry TEXT NOT NULL,
 digest TEXT NOT NULL, PRIMARY KEY(run,seq)
);
CREATE INDEX IF NOT EXISTS dedup ON runs(fingerprint,created DESC);
CREATE INDEX IF NOT EXISTS recent ON runs(created DESC);
PRAGMA user_version=1;
"""
# A live-mode clarification may finish before any call. Keep the original run
# intact and project what actually happened for the history filters and trail.
DISPLAY_MODE = """CASE WHEN json_extract(info,'$.mode')='live' AND status!='running'
    AND NOT EXISTS (SELECT 1 FROM events WHERE run=runs.id AND json_extract(entry,'$.type')='request')
    THEN 'local' ELSE json_extract(info,'$.mode') END"""
TERMINAL = {"done", "failed", "clarify", "cancelled", "interrupted"}


def signature(info, state, count, head):
    return sha([info, state, count, head])


def unpack(row):
    require(row is not None, "找不到这条历史记录。", 404)
    info, state = parse(row["info"]), parse(row["state"])
    require(
        info["id"] == row["id"]
        and row["status"] == state["status"]
        and info["fingerprint"] == row["fingerprint"]
        and signature(info, state, row["count"], row["head"]) == row["digest"],
        "运行记录完整性校验失败，请从备份恢复。",
        409,
    )
    return info, state


def report(db, key, include_events=True):
    row = db.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
    info, state = unpack(row)
    run = dict(**info, **state, digest=row["digest"], count=row["count"], head=row["head"])
    if include_events:
        entries, prev = [], sha(info)
        for item in db.execute("SELECT * FROM events WHERE run=? ORDER BY seq", (key,)):
            entry = parse(item["entry"])
            seq = len(entries) + 1
            prev = sha([prev, seq, entry])
            require(item["seq"] == seq and item["digest"] == prev, "工具记录校验失败。", 409)
            entries.append(entry)
        require(prev == row["head"] and len(entries) == row["count"], "运行轨迹不完整。", 409)
        run["events"] = entries
    return run


def summary(run):
    result = run.get("result") or {}
    strategy = result.get("recommended")
    metrics = result["candidates"][strategy]["metrics"] if strategy else None
    return {
        k: run.get(k)
        for k in (
            "id",
            "parent",
            "session",
            "ref",
            "mode",
            "text",
            "created",
            "finished",
            "status",
            "message",
            "profile",
            "count",
        )
    } | dict(
        strategy=strategy,
        metrics=metrics,
        kind=result.get("kind"),
        hypothetical=bool(result.get("intent", {}).get("hypothetical")),
    )


def validate_export(run):
    require(
        type(run) is dict and isinstance(run.get("events"), list) and isinstance(run.get("result"), dict),
        "存档不是完整运行记录。",
    )
    fields = {
        "id",
        "parent",
        "session",
        "ref",
        "mode",
        "text",
        "created",
        "profile",
        "fingerprint",
        "replay_of",
        "status",
        "message",
        "finished",
        "context",
        "result",
        "head",
        "count",
        "digest",
        "events",
    }
    require(set(run) == fields, "存档字段缺失或多余。")
    info = {
        k: run[k]
        for k in (
            "id",
            "parent",
            "session",
            "ref",
            "mode",
            "text",
            "created",
            "profile",
            "fingerprint",
            "replay_of",
        )
    }
    state = {k: run[k] for k in ("status", "message", "finished", "context", "result")}
    head = sha(info)
    for n, event in enumerate(run["events"], 1):
        head = sha([head, n, event])
    require(
        head == run["head"]
        and len(run["events"]) == run["count"]
        and signature(info, state, run["count"], head) == run["digest"],
        "存档摘要与事件链不匹配。",
    )
    return run


class History:
    def __init__(self, root=DATA, *, initialize=True):
        self.root = local(root)
        self.path = local(self.root / "history.sqlite3")
        if initialize:
            self.root.mkdir(parents=True, exist_ok=True)
            with self.connect() as db:
                require(db.execute("PRAGMA user_version").fetchone()[0] in (0, 1), "历史库版本不兼容。")
                db.executescript(SCHEMA)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=8)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    def submitted(self, request_id):
        """Resolve a browser's interrupted submission without issuing a second operation."""
        with self.connect() as db:
            row = db.execute("SELECT run FROM requests WHERE id=?", (request_id,)).fetchone()
            return row["run"] if row else None

    def request(self, request_id, key_hash):
        with self.connect() as db:
            r = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if r:
                require(r["key_hash"] == key_hash, "该请求编号已用于不同输入。", 409)
                return r["run"]

    def begin(self, request_id, key_hash, info, context, force=False):
        created = time.time()
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row:
                require(row["key_hash"] == key_hash, "请求编号重复且内容不同。", 409)
                return row["run"], True
            old = db.execute(
                "SELECT * FROM runs WHERE fingerprint=? ORDER BY created DESC LIMIT 1", (info["fingerprint"],)
            ).fetchone()
            if old and (
                old["status"] == "running"
                or (not force and old["status"] in ("done", "clarify") and 0 <= created - old["created"] < 30)
            ):
                unpack(old)
                key, duplicate = old["id"], True
            else:
                require(
                    db.execute("SELECT count(*) FROM runs WHERE status='running'").fetchone()[0] < 3,
                    "已有三条分析正在运行，请稍后再试。",
                    409,
                )
                key, duplicate = info["id"], False
                state = dict(status="running", finished=None, context=context, result=None, message="")
                head = sha(info)
                db.execute(
                    "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        info["fingerprint"],
                        created,
                        dump(info),
                        "running",
                        dump(state),
                        0,
                        head,
                        signature(info, state, 0, head),
                    ),
                )
            db.execute("INSERT INTO requests VALUES(?,?,?)", (request_id, key, key_hash))
            return key, duplicate

    def append(self, key, event):
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
            info, state = unpack(row)
            require(state["status"] == "running", "该分析已结束。", 409)
            n = row["count"] + 1
            digest = sha([row["head"], n, event])
            db.execute("INSERT INTO events VALUES(?,?,?,?)", (key, n, dump(event), digest))
            db.execute(
                "UPDATE runs SET count=?,head=?,digest=? WHERE id=?",
                (n, digest, signature(info, state, n, digest), key),
            )

    def finish(self, key, status, message="", result=None, context=None):
        require(status in TERMINAL and (status == "done") == (result is not None), "结束状态无效。")
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
            info, old = unpack(row)
            require(old["status"] == "running", "已结束的任务不能重复提交结果。", 409)
            report(db, key)
            state = dict(
                status=status,
                finished=now(),
                message=message,
                result=result,
                context=old["context"] if context is None else context,
            )
            db.execute(
                "UPDATE runs SET status=?,state=?,digest=? WHERE id=?",
                (status, dump(state), signature(info, state, row["count"], row["head"]), key),
            )

    def recover(self):
        with self.connect() as db:
            keys = [row[0] for row in db.execute("SELECT id FROM runs WHERE status='running'")]
        for key in keys:
            self.finish(key, "interrupted", "服务在分析中退出，已保留过程。请重新分析以获得有效推荐。")
        return len(keys)

    def get(self, key, full=True):
        with self.connect() as db:
            return report(db, key, full)

    def lineage(self, key, limit=60):
        """Read a continuous page of parent turns in one SQLite snapshot."""
        seen = set()
        with self.connect() as db:
            session = None
            while key and len(seen) < limit:
                require(key not in seen, "历史父子链异常。", 409)
                seen.add(key)
                row = db.execute(
                    "SELECT *, " + DISPLAY_MODE + " AS display FROM runs WHERE id=?", (key,)
                ).fetchone()
                info, state = unpack(row)
                session = session or info["session"]
                require(info["session"] == session, "对话归属校验失败。", 409)
                yield info | state | dict(display=row["display"])
                key = info["parent"]

    def list(self, limit=60, before=0, ref="", status="", term="", mode="", session=""):
        require(1 <= limit <= 200 and 0 <= before <= 1_000_000, "分页参数无效。")
        filters, args = [], []
        for column, value in [
            ("status", status),
            ("json_extract(info,'$.ref')", ref),
            (DISPLAY_MODE, mode),
            ("json_extract(info,'$.session')", session),
        ]:
            if value:
                filters.append(column + "=?")
                args.append(value)
        if term:
            filters.append("(instr(lower(json_extract(info,'$.text')),lower(?)) OR instr(id,lower(?)))")
            args.extend([term, term])
        where = " WHERE " + " AND ".join(filters) if filters else ""
        with self.connect() as db:
            rows = db.execute(
                "SELECT *, "
                + DISPLAY_MODE
                + " AS display FROM runs"
                + where
                + " ORDER BY created DESC, id DESC LIMIT ? OFFSET ?",
                (*args, limit, before),
            )
            items = []
            for row in rows:
                info, state = unpack(row)
                items.append(summary(info | state | dict(count=row["count"])) | dict(display=row["display"]))
            total = db.execute("SELECT count(*) FROM runs" + where, args).fetchone()[0]
            return dict(items=items, total=total)

    def updates(self, key, after):
        with self.connect() as db:
            row = db.execute("SELECT status,count FROM runs WHERE id=?", (key,)).fetchone()
            require(row, "历史记录不存在。", 404)
            require(0 <= after <= row["count"], "运行进度位置无效。")
            events = []
            for item in db.execute("SELECT * FROM events WHERE run=? AND seq>? ORDER BY seq", (key, after)):
                entry = parse(item["entry"])
                events.append(
                    {
                        k: entry[k]
                        for k in (
                            "type",
                            "at",
                            "label",
                            "name",
                            "tool",
                            "count",
                            "reason",
                            "call",
                            "attempt",
                            "total",
                            "end",
                            "message",
                            "actor",
                        )
                        if k in entry
                    }
                )
            return dict(events=events, status=row["status"], count=row["count"])

    @staticmethod
    def verify_db(db):
        objects = set(
            map(tuple, db.execute("SELECT type,name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"))
        )
        require(
            objects
            == {
                ("table", "runs"),
                ("table", "requests"),
                ("table", "events"),
                ("index", "dedup"),
                ("index", "recent"),
            }
            and db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and db.execute("PRAGMA user_version").fetchone()[0] == 1
            and not db.execute("PRAGMA foreign_key_check").fetchall(),
            "记录库完整性异常。",
        )
        # Parent and inherited recommendation must be in the same earlier branch.
        # Rows are appended and only updated in place. IDs are public, not secrets.
        branches = {}
        events = 0
        for row in db.execute("SELECT id FROM runs ORDER BY rowid"):
            key = row[0]
            run = report(db, key)
            parent = run["parent"]
            prev = branches.get(parent)
            session, ref = run["session"], run["ref"]
            require(
                (not parent and key == session) or (prev and prev[0:2] == (session, ref)),
                "历史父记录缺失或快照不一致。",
            )
            status, result = run["status"], run["result"]
            require(
                status in TERMINAL | {"running"} and (status == "done") == (result is not None),
                "历史任务状态异常。",
            )
            confirmed = result and result["kind"] == "schedule" and not result["intent"].get("hypothetical")
            target = key if confirmed else prev[2] if prev else None
            require(run["context"].get("last") == target, "会话引用了不属于该分支的调度方案。")
            branches[key] = (session, ref, target)
            events += run["count"]
        requests = set()
        for req in db.execute("SELECT * FROM requests"):
            require(
                re.fullmatch(r"[0-9a-f-]{32,36}", req["id"])
                and re.fullmatch(r"[a-f0-9]{64}", req["key_hash"]),
                "历史请求标识异常。",
            )
            requests.add(req["run"])
        require(requests == branches.keys(), "请求与历史记录不一致。")
        return dict(runs=len(branches), events=events, integrity="ok")

    def _snapshot(self, db):
        stats = self.verify_db(db)
        branches = shelf.scan(self.root, lambda key: report(db, key))
        entries = branches["items"]
        stats.update(branches=len(entries), branch_errors=branches["unreadable"])
        return stats, entries

    def verify(self):
        require(self.path.is_file(), "尚未建立记录库。")
        with self.connect() as db:
            return self._snapshot(db)[0]

    def backup(self, folder=BACKUPS, *, details=False):
        """Keep the original v1 wire format when there are no verified branches."""
        folder = local(folder)
        folder.mkdir(parents=True, exist_ok=True)
        name = "dispatch-" + now()[:19].replace(":", "").replace("-", "") + "-" + uuid4().hex[:8] + ".zip"
        path = folder / name
        with self.connect() as db:
            require(
                not db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone(),
                "正在分析，请等任务完成后再备份。",
                409,
            )
            stats, entries = self._snapshot(db)
            blob = db.serialize()
        manifest = dict(version=1, at=now(), source=sha(MANIFEST), history=sha(blob))
        if entries:
            payload = dump(entries).encode()
            require(len(payload) <= shelf.ARCHIVE_BYTES, "沙盘分支合计超出备份容量。")
            manifest.update(version=2, branches=sha(payload), branch_count=len(entries))
        with TemporaryDirectory(dir=folder, prefix="packing-") as staging:
            stage = local(staging) / name
            with ZipFile(stage, "x", ZIP_DEFLATED) as z:
                z.writestr("manifest.json", dump(manifest))
                z.writestr("history.sqlite3", blob)
                if entries:
                    z.writestr("branches.json", payload)
            self.inspect_backup(stage)
            stage.rename(path)
        return (path, stats) if details else path

    @staticmethod
    def _archive(path):
        """Read a strict member list in memory. No member names are used as output paths."""
        try:
            with ZipFile(local(path)) as z:
                v1 = ["history.sqlite3", "manifest.json"]
                names = sorted(z.namelist())
                require(
                    names in (v1, ["branches.json", *v1])
                    and z.getinfo("manifest.json").file_size <= 4096
                    and z.getinfo("history.sqlite3").file_size <= 1_073_741_824,
                    "备份内容或大小无效。",
                )
                manifest = parse(z.read("manifest.json"))
                version = 1 if names == v1 else 2
                fields = {"version", "source", "history", "at"}
                if version == 2:
                    fields.update(("branches", "branch_count"))
                data = z.read("history.sqlite3")
                require(
                    type(manifest) is dict
                    and manifest.keys() == fields
                    and type(manifest["version"]) is int
                    and manifest["version"] == version
                    and manifest["source"] == sha(MANIFEST)
                    and manifest["history"] == sha(data),
                    "备份版本或摘要不匹配。",
                )
                rows = []
                if version == 2:
                    require(
                        z.getinfo("branches.json").file_size <= shelf.ARCHIVE_BYTES,
                        "沙盘分支备份过大。",
                    )
                    payload = z.read("branches.json")
                    require(manifest["branches"] == sha(payload), "沙盘分支备份摘要不符。")
                    rows = parse(payload)
                    require(
                        type(rows) is list
                        and rows
                        and type(manifest["branch_count"]) is int
                        and manifest["branch_count"] == len(rows),
                        "沙盘分支备份数量不符。",
                    )
                return data, rows
        except Problem:
            raise
        except Exception as exc:
            raise Problem("无法读取备份文件。") from exc

    @classmethod
    def _validate_package(cls, db, rows):
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            stats = cls.verify_db(db)
            require(
                not db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone(),
                "备份包含未结束任务。",
            )
            verified = shelf.validate_archive(rows, lambda key: report(db, key))
            return dict(**stats, branches=len(verified), branch_errors=0), verified
        except Problem:
            raise
        except Exception as exc:
            raise Problem("备份中的历史或沙盘分支无法复核。") from exc

    @classmethod
    def inspect_backup(cls, path):
        """Validate a portable backup without reading the active instance."""
        data, rows = cls._archive(path)
        if rows:
            with closing(sqlite3.connect(":memory:")) as db:
                try:
                    db.deserialize(data)
                except sqlite3.Error as exc:
                    raise Problem("备份中的历史记录库无法读取。") from exc
                cls._validate_package(db, rows)
        return data

    def _preserve(self, folder, prefix):
        if not self.path.exists():
            return None
        try:
            return self.backup(folder)
        except (Problem, sqlite3.Error, KeyError, TypeError, ValueError):
            # Preserve exact damaged bytes, never label them as a valid archive.
            previous = local(self.root / (prefix + ".sqlite3"))
            with previous.open("xb") as f:
                f.write(self.path.read_bytes())
                f.flush()
                os.fsync(f.fileno())
            return previous

    def restore(self, path, folder=BACKUPS):
        """The caller holds the service lock. Stage both parts before replacing either.

        A v1 archive intentionally activates an empty shelf. The old shelf, including
        any unreadable files excluded from the portable backup, stays recoverable
        under the instance root. The atomic database replace is the last operation.
        """
        data, rows = self._archive(path)
        self.root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.root, prefix="restore-", ignore_cleanup_errors=True) as stage:
            test = History(stage, initialize=False)
            with test.path.open("xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            with test.connect() as db:
                stats, verified = self._validate_package(db, rows)
            shelf.stage(test.root, verified)
            incoming = shelf.directory(test.root)
            prefix = "pre-restore-" + uuid4().hex
            displaced = []

            def displace(source, destination):
                os.replace(source, destination)
                displaced.append((source, destination))

            with shelf.LOCK:
                active = shelf.directory(self.root)
                previous = self._preserve(folder, prefix)
                parked = local(self.root / (prefix + "-sandbox")) if active.exists() else None
                try:
                    for suffix in ("-journal", "-wal", "-shm"):
                        side = self.root / (self.path.name + suffix)
                        require(local(side) == side, "历史辅助文件路径异常。")
                        if side.is_file():
                            displace(side, local(self.root / (prefix + suffix)))
                    if parked:
                        displace(active, parked)
                    if verified:
                        displace(incoming, active)
                    os.replace(test.path, self.path)
                except BaseException:
                    # Undo a partial swap in reverse order, including SQLite sidecars.
                    failed = []
                    for original, saved in reversed(displaced):
                        try:
                            os.replace(saved, original)
                        except OSError:
                            failed.append(saved.name)
                    if failed:
                        raise Problem("恢复未完成，请先检查实例目录中的原件 " + "、".join(failed)) from None
                    raise
            return dict(
                **stats,
                previous=previous.name if previous else None,
                previous_branches=parked.name if parked else None,
            )
