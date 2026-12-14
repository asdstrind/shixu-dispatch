"""Local single-user service. Each job keeps a fixed profile, a parent context and its own cancellation token."""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from . import answers, course, followup, language, recovery, solver
from .agent import Agent, recheck
from .base import DATA, ROOT, Cancelled, Clarify, Problem, normalized, now, parse, require, sensitive, sha
from .history import History, validate_export
from .knowledge import Library
from .profiles import Profiles
from .semantic import Index

SAMPLES = ROOT / "acceptance" / "live"
ARCHIVES = {
    "course50": (SAMPLES.parent / "v5", "course", "5.0.0"),
    "course421": (SAMPLES.parent / "v421", "course", "4.2.1"),
    "course42": (SAMPLES.parent / "v42", "course", "4.2.0"),
    "course41": (SAMPLES.parent / "v41", "course", "4.1.0"),
    "course": (SAMPLES.parent / "course", "course", "4.0.0"),
    "go": (SAMPLES, "go", "4.0.0"),
}
ID = re.compile(r"[0-9a-f]{32}")


def archive_catalog():
    return {
        channel: [
            path.stem
            for path in sorted(directory.glob("*.json"))
            if re.fullmatch(r"S[123]|E0[1-5]", path.stem)
        ]
        for channel, (directory, _, _) in ARCHIVES.items()
        if directory.is_dir()
    }


def sample(ref, channel="go"):
    require(type(ref) is str and re.fullmatch(r"S[123]|E0[1-5]", ref), "场景存档编号无效。")
    require(type(channel) is str and channel in ARCHIVES, "实测通道不在存档范围内。")
    directory, provider, version = ARCHIVES[channel]
    path = directory / (ref + ".json")
    require(path.is_file(), "此场景没有随附的模型实测存档。", 404)
    run = validate_export(parse(path.read_bytes()))
    require(
        run["ref"] == ref
        and run["mode"] == "live"
        and run["status"] == "done"
        and not run["parent"]
        and run["profile"]["id"] == provider
        and run["result"]["version"] == version
        and any(e["type"] == "request" for e in run["events"])
        and any(e["type"] == "decision" for e in run["events"]),
        "模型存档身份无效。",
    )
    recheck(run["result"])
    return run


class Jobs:
    def __init__(self, root=DATA):
        self.history = History(root)
        self.profiles = Profiles(root)
        self.library = Library()
        self.index = Index(self.history.root, self.library)
        self.catalog = course.catalog()
        self.lock = threading.RLock()
        self.running = {}
        self.errors = set()
        self.stopping = False
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="dispatch")
        self.recovered = self.history.recover()

    def close(self):
        with self.lock:
            self.stopping = True
            for flag in self.running.values():
                flag.set()
        self.pool.shutdown(wait=True)
        self.library.close()

    def _inputs(self, ref, text, parent):
        require(
            type(text) is str
            and 0 < len(text.strip()) <= 600
            and not sensitive(text)
            and all(c.isprintable() or c in "\r\n\t" for c in text),
            "请填写 1–600 字的现场问题。不要输入凭证或控制字符。",
        )
        s = course.load(ref)
        prev = self.get(parent) if parent is not None else None
        require(
            not prev or (prev["status"] != "running" and prev["ref"] == ref),
            "请在相同快照的已结束记录上继续。",
            409,
        )
        context = prev["context"] if prev else dict(snapshot=s["digest"], events=s["events"], allow=True)
        return s, text.strip(), prev, context

    def preview(self, body, *, incident_only=True):
        """Check the same literal facts a submission would use, without beginning a job or contacting a model."""
        require(type(body) is dict and set(body) <= {"text", "ref", "parent"}, "填报字段无效。")
        s, text, prev, context = self._inputs(body.get("ref", "BASE"), body.get("text"), body.get("parent"))
        frame = followup.interpret(s, text, context, prev)
        if incident_only:
            require(
                frame["action"] == "schedule" and frame["changes"] and not frame["remove"],
                "请填写要核对的异常和时段。",
            )
        impact = solver.impact(s, frame["events"])
        allow, blocked = frame["allow"], frame.get("blocked", {})
        study = recovery.asked_event(s, frame) if frame["action"] == "query" else None
        if study:
            allow, blocked = recovery.permissions(frame)
        summary = dict(
            changes=frame["changes"],
            allow=allow,
            blocked=blocked,
            direct=list(impact["direct"]),
        )
        if incident_only:
            return summary
        return dict(
            **summary,
            action=frame["action"],
            topic=frame["topic"],
            hypothetical=bool(frame.get("hypothetical")),
            study=study,
            **({"headroom": frame["headroom"]} if frame.get("headroom") else {}),
            subjects=frame["subjects"],
            events=frame["events"],
            remove=frame["remove"],
            possible=impact["possible"],
            protected=impact["protected"],
        )

    def submit(self, body):
        require(
            type(body) is dict
            and set(body)
            <= {
                "text",
                "request_id",
                "ref",
                "mode",
                "parent",
                "force",
                "profile",
                "revision",
                "sample",
                "replay",
                "channel",
            },
            "分析请求字段不正确。",
        )
        request_id = body.get("request_id", "")
        require(type(request_id) is str and re.fullmatch(r"[0-9a-f-]{32,36}", request_id), "请求编号无效。")
        key_hash = sha(body)
        with self.lock:
            require(not self.stopping, "服务正在停止。", 503)
            old = self.history.request(request_id, key_hash)
            if old:
                return dict(id=old, duplicate=True)
            mode = body.get("mode", "offline")
            require(mode in ("offline", "live", "replay"), "运行方式无效。")
            parent = body.get("parent") or None
            ref, text = body.get("ref", "BASE"), body.get("text")
            recorded, profile, connection, archived = None, None, None, None
            if mode == "replay":
                archived = (
                    sample(body["sample"], body.get("channel", "go"))
                    if body.get("sample")
                    else self.get(body.get("replay"))
                )
                require(
                    archived["mode"] == "live" and archived["status"] == "done", "仅能重算已完成的实测记录。"
                )
                recorded = [e for e in archived["events"] if e["type"] in ("decision", "semantic")]
                require(any(e["type"] == "decision" for e in recorded), "存档没有可用模型决策。")
                ref, text, parent = archived["ref"], archived["text"], archived["parent"]
                profile = archived["profile"]
            s, text, prev, context = self._inputs(ref, text, parent)
            if mode == "live":
                connection = self.profiles.resolve(body.get("profile"), revision=body.get("revision"))
                require(not connection.secret or connection.secret not in text, "不要在对话中输入密钥。")
                profile = connection.identity()
            key = uuid4().hex
            replay_of = archived["id"] if archived else None
            fingerprint = sha([s["digest"], parent, normalized(text), mode, profile, replay_of])
            info = dict(
                id=key,
                parent=parent,
                session=prev["session"] if prev else key,
                ref=ref,
                mode=mode,
                text=text,
                created=now(),
                profile=profile,
                fingerprint=fingerprint,
                replay_of=replay_of,
            )
            key, duplicate = self.history.begin(
                request_id, key_hash, info, context, body.get("force") is True
            )
            if not duplicate:
                flag = self.running[key] = threading.Event()
                self.pool.submit(self._work, info, context, flag, connection, recorded, archived, prev)
            return dict(id=key, duplicate=duplicate)

    def _work(self, info, context, flag, connection, recorded, archived, prev):
        key = info["id"]
        result, message, status = None, "", "done"

        def log(kind, **data):
            if flag.is_set():
                raise Cancelled
            self.history.append(key, dict(type=kind, at=now(), **data))

        try:
            last = self.get(context["last"]) if context.get("last") else None
            if last:
                recheck(last["result"])
            agent = Agent(
                self.library,
                info["mode"],
                info["session"],
                log,
                flag,
                connection=connection,
                recorded=recorded,
                index=self.index,
            )
            result = agent.run(info["ref"], info["text"], context, last, prev)
            if archived:
                # Actor labels for live/replay may differ. Business content must match exactly.
                require(archived["result"] == result, "重新执行的计划或知识依据与原存档不一致。")
            if result["kind"] == "schedule":
                recheck(result)
            next_context = result["context"].copy()
            if result["intent"].get("hypothetical"):
                # Keep the full verified result for inspection but do not promote it to a confirmed turn.
                next_context = context.copy()
            elif result["kind"] == "schedule":
                next_context["last"] = key
        except Clarify as exc:
            status, message = "clarify", str(exc)
            next_context = dict(context, pending=exc.pending)
        except Cancelled:
            status = "cancelled"
        except Problem as exc:
            status, message = "failed", str(exc)
        except Exception as exc:
            status, message = "failed", "分析未完成，已停止推荐。请检查运行库和课程文件。"
            try:
                log("fault", category=type(exc).__name__)
            except Exception:
                pass
        finally:
            with self.lock:
                if flag.is_set() or status == "cancelled":
                    status = "interrupted" if self.stopping else "cancelled"
                    message = (
                        "停止服务前已中断任务，可重新分析。" if self.stopping else "已取消分析，未发布推荐。"
                    )
                try:
                    self.history.finish(
                        key,
                        status,
                        message,
                        result if status == "done" else None,
                        next_context if status in ("done", "clarify") else context,
                    )
                except Exception:
                    self.errors.add(key)
                self.running.pop(key, None)

    def get(self, key):
        require(type(key) is str and ID.fullmatch(key), "记录编号格式错误。")
        require(key not in self.errors, "分析未能落盘，请检查磁盘后重启。未发布结果。", 503)
        return self.history.get(key)

    def _review_unanswered(self, run):
        # A previously misrouted question can now be explained locally. Keep
        # the saved status, answer and audit trail byte-for-byte intact.
        context = run["context"]
        if run["status"] not in ("clarify", "failed") or context.get("pending"):
            return None
        try:
            s = course.load(run["ref"])
            frame = language.interpret(s, run["text"], context)
            if (
                run["status"] == "clarify"
                and frame.get("delivery") == "repair"
                and "请区分现场查询和要求试算的指令" in run["message"]
                and s["digest"] == context.get("snapshot")
                and frame["events"] == context.get("events")
                and frame["allow"] == context.get("allow", True)
                and frame.get("blocked", {}) == context.get("blocked", {})
                and not frame.get("hypothetical")
            ):
                events = self.get(run["id"])["events"]
                if not any(
                    e["type"] == "rejected"
                    and e.get("tool") == "interpret_report"
                    and e.get("submitted", {}).get("action") == "query"
                    for e in events
                ):
                    return None
                windows = solver.windows(s, frame["events"], frame["allow"], frame.get("blocked", {}))
                bounds = solver.lower_bounds(s, windows, frame["events"])
                reply = answers.delivery_check(s, frame, bounds)
                return dict(
                    reply,
                    title="上次只识别了查询，未执行调整",
                    preset=not run.get("parent") and run["text"] == s["description"] + s["instruction"],
                )
            if not context.get("last") or not frame.get("strategy_review"):
                return None
            last = self.get(context["last"])
            if last["session"] != run["session"] or last["ref"] != run["ref"] or last["status"] != "done":
                return None
            recheck(last["result"])
            return answers.strategy_review(last)
        except Problem:
            return None

    def trail(self, key):
        nodes = []
        for run in self.history.lineage(key):
            supplement = self._review_unanswered(run) if run["id"] == key else None
            result = run.get("result") or {}
            reply = result.get("answer", {}).get("lines", [])
            if result.get("kind") == "schedule":
                ex = result["explanation"]
                reply = [ex["headline"] + "。" + ex["summary"], *ex["reasons"], *ex["risks"]]
            nodes.append(
                {
                    k: run[k]
                    for k in ("id", "parent", "status", "text", "created", "message", "mode", "display")
                }
                | dict(
                    **({"supplement": supplement} if supplement else {}),
                    reference=result.get("intent", {}).get("followup"),
                    pending=bool(run["context"].get("pending")),
                    reply=reply,
                    title=result.get("answer", {}).get("title"),
                    kind=result.get("kind"),
                    hypothetical=bool(result.get("intent", {}).get("hypothetical")),
                )
            )
        return nodes[::-1]

    def cancel(self, key):
        with self.lock:
            if key in self.running:
                self.running[key].set()
                return dict(id=key, requested=True)
            return dict(id=key, requested=False, status=self.get(key)["status"])

    def wait(self, key, timeout=180):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if key not in self.running:
                    return self.get(key)
            time.sleep(0.05)
        raise Problem("等待本次分析超时，任务状态可从记录核实。", 408)
