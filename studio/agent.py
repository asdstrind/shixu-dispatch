"""Topic 3 controller. The persistence and HTTP layers are optional callers."""

from __future__ import annotations

import sqlite3
import time
from copy import deepcopy

from . import (
    answers,
    course,
    decisions,
    followup,
    headroom,
    language,
    recovery,
    semantic,
    solver,
    transfers,
    validator,
)
from .base import STRATEGIES, Cancelled, Problem, now, require, sha

REQUIRED = [f"D{n:02d}" for n in range(1, 9)]


class Agent:
    def __init__(self, library, mode, session, log, cancel, *, connection=None, recorded=None, index=None):
        self.library, self.log, self.cancel = library, log, cancel
        self.decide = decisions.Decisions(
            mode, log, session, connection=connection, cancel=cancel, recorded=recorded
        )
        self.calls = 0
        self.evidence = {}
        self.index = index
        self.ranks = {}
        self.head = None
        self.s = None

    def checkpoint(self):
        if self.cancel.is_set():
            raise Cancelled

    def stage(self, name, label):
        self.checkpoint()
        self.log("stage", name=name, label=label)

    def tool(self, name, function, args, actor="workflow", *, read=False):
        for attempt in range(1, 3 if read else 2):
            self.checkpoint()
            self.calls += 1
            call = self.calls
            started = time.perf_counter()
            try:
                result = function()
                self.checkpoint()
            except Cancelled:
                raise
            except Exception as exc:
                transient = isinstance(exc, TimeoutError | sqlite3.OperationalError | ConnectionError)
                self.log(
                    "tool_error",
                    call=call,
                    name=name,
                    actor=actor,
                    args=args,
                    attempt=attempt,
                    error=type(exc).__name__,
                    retry=read and attempt == 1 and transient,
                )
                if read and transient and attempt == 1:
                    continue
                if isinstance(exc, Problem):
                    raise
                raise Problem(f"工具 {name} 执行失败，已暂停推荐。可重新分析。", 503) from exc
            self.log(
                "tool",
                call=call,
                name=name,
                actor=actor,
                args=args,
                result=result,
                snapshot=self.head,
                elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return result, call

    def prepare_search(self, queries, common):
        dec = self.decide
        queries = list(dict.fromkeys(queries))
        if dec.mode == "replay" and dec.rankings:
            packet = {k: v for k, v in dec.rankings.pop(0).items() if k not in ("at", "type")}
            self.log("semantic_replay", model=packet["model"], status=packet["status"])
        elif dec.mode == "live" and self.index and dec.connection.profile.get("embedding"):
            try:
                packet = self.index.retrieve(dec.connection, queries, self.cancel, self.log)
            except (Problem, OSError, sqlite3.Error) as exc:
                packet = dict(
                    status="fallback",
                    model=dec.connection.profile["embedding"],
                    rankings=[],
                    input_sha256=sha([self.library.digest, queries]),
                    code=getattr(exc, "code", type(exc).__name__),
                    message="向量检索暂时不可用，本轮仅使用课程本地关键词检索。",
                )
            self.log("semantic", **packet)
        else:
            return
        self.ranks = semantic.checked_ranks(self.library, queries, packet)
        common["retrieval"] = {
            k: packet[k]
            for k in ("model", "dimension", "rules", "input_sha256", "status", "message")
            if k in packet
        }

    def retrieve(self, query, actor, ids=None, kind="rule", limit=5):
        args = {"ids": ids} if ids else {"query": query, "kind": kind, "limit": limit}

        def lookup():
            if ids:
                return self.library.get(ids)
            if query in self.ranks and kind == "rule":
                return semantic.fuse(self.library, query, self.ranks[query], limit)
            return self.library.search(query, kind, limit)

        hits, call = self.tool(
            "search_knowledge",
            lookup,
            args,
            actor,
            read=True,
        )
        for doc in hits:
            self.evidence.setdefault(doc["id"], dict(doc, call=call, source_query=query, actor=actor))
        return hits

    def run(self, ref, text, context=None, last=None, previous=None):
        context = context or {}
        self.stage("understand", "核对异常与调度目标")
        s = course.load(ref)
        self.s, self.head = s, s["digest"]
        require(not context or context["snapshot"] == self.head, "会话快照与当前数据不一致，请新建调度。")
        frame = followup.interpret(s, text, context, previous, version=self.decide.producer)
        if frame.get("followup"):
            self.log("followup", **frame["followup"])
        intent = decisions.read_report(self.decide, s, text, context, frame)
        events = intent["events"]
        blocked = intent.get("blocked", {})
        validator.check_policy(s, intent["allow"], blocked)
        policy = {"blocked": blocked} if blocked else {}

        def available_windows():
            if self.decide.producer == "4.0.0":
                return solver.windows(s, events)
            return solver.windows(s, events, intent["allow"], blocked)

        def timing():
            windows, _ = self.tool(
                "resource_windows",
                available_windows,
                dict(events=events, allow=intent["allow"], **policy),
                read=True,
            )
            bounds, _ = self.tool(
                "delivery_bounds",
                lambda: solver.lower_bounds(s, windows, events),
                dict(relax="pending_competition"),
                read=True,
            )
            return windows, bounds

        self.stage("snapshot", "读取原计划、设备状态和资源日历")
        fresh, source_call = self.tool("read_snapshot", lambda: course.load(ref), dict(ref=ref), read=True)
        require(fresh == s, "课程快照在分析中发生变化。")
        validator.check_events(s, events)
        state, _ = self.tool(
            "equipment_state", lambda: solver.states(s, events), dict(events=events), read=True
        )
        ctx = dict(
            **policy,
            snapshot=self.head,
            events=events,
            allow=intent["allow"],
            goals=intent["goals"],
            subjects=intent["subjects"],
            last=context.get("last"),
        )
        if (
            intent.get("strategy_review")
            or intent.get("headroom")
            or intent.get("delivery") == "check"
            or intent.get("review")
            or intent.get("locked_task")
            or self.decide.packet_version >= 4
            and context.get("pending")
            and intent["action"] == "query"
        ) and context.get("snapshot"):
            # Reading a recommendation never replaces the confirmed plan, a
            # pending report, or the subjects and goals of the current branch.
            ctx = dict(context, last=context.get("last"))
        elif self.decide.packet_version >= 4 and intent["action"] == "query" and context.get("snapshot"):
            ctx = dict(context, subjects=intent["subjects"], last=context.get("last"))
        common = dict(
            version=self.decide.producer,
            snapshot=s,
            source_call=source_call,
            state=state,
            intent=intent,
            context=ctx,
            knowledge_version=self.library.digest,
        )
        if intent["action"] == "query":
            self.stage("lookup", "查阅当前快照与已验证的上轮结果")
            docs = []
            if intent.get("strategy_review"):
                self.retrieve("已验证方案的取舍依据", "coverage", ids=["D07"])
            if intent.get("review"):
                self.retrieve("已验证方案与交付差异", "coverage", ids=["D07", "D08"])
            if intent.get("locked_task"):
                self.retrieve("保护已完成和正在执行的任务", "coverage", ids=["D01"])
            if intent["topic"] == "rules":
                kind = "case" if "案例" in text or "HC-" in text.upper() else "rule"
                if kind == "rule" and not semantic.REFERENCE.search(text.upper()):
                    self.prepare_search([text], common)
                docs = self.retrieve(text, "user", kind=kind)
                if not docs and self.decide.mode != "offline" and not language.RULE.search(text):
                    docs = self.retrieve(intent["queries"][0], "model", kind=kind)
            if last is not None:
                require(
                    last["id"] == ctx["last"] and last["result"]["snapshot"]["digest"] == self.head,
                    "上轮推荐无法与当前快照核对。",
                )
            event_id = recovery.asked_event(s, intent)
            if spec := intent.get("headroom"):
                require(last is not None, "请先完成一次调度，再查看开工余量。")
                self.stage("headroom", "固定上轮设备和队列，核对开工余量与交付影响")
                self.retrieve(
                    "工序与设备约束、交期和连续窗口",
                    "coverage",
                    ids=["D01", "D05", "D06", "D07", "D13", "D23"],
                )
                reply, _ = self.tool(
                    "project_start",
                    lambda: headroom.explain(last, spec),
                    dict(previous=last["id"], **spec),
                    "user",
                    read=True,
                )
            elif event_id:
                self.stage("recovery", "逐分钟核验按期所需的恢复时刻")
                self.retrieve("恢复预测与交付优先级", "coverage", ids=["D03", "D04", "D07", "D31"])
                allow, study_blocked = recovery.permissions(intent)
                measure_policy = {"blocked": study_blocked} if study_blocked else {}
                study, _ = self.tool(
                    "measure_recovery",
                    lambda: recovery.measure(
                        s, events, allow, event_id, checkpoint=self.checkpoint, **measure_policy
                    ),
                    dict(event=event_id, allow=allow, **measure_policy),
                    "user",
                    read=True,
                )
                reply = recovery.explain(s, intent, study, last)
                common["recovery"] = study
            elif intent.get("delivery") == "check":
                self.retrieve(
                    "交期与连续加工窗口", "coverage", ids=["D05", "D06", "D07", "D08", "D19", "D30"]
                )
                common["windows"], common["bounds"] = timing()
                reply, _ = self.tool(
                    "lookup",
                    lambda: answers.delivery_check(
                        s, intent, common["bounds"], last, windows=common["windows"]
                    ),
                    dict(topic="orders", subjects=intent["subjects"], previous=ctx["last"]),
                    "user",
                    read=True,
                )
            else:
                reply, _ = self.tool(
                    "lookup",
                    lambda: answers.inquiry(
                        s,
                        intent,
                        state,
                        solver.impact(s, events),
                        available_windows(),
                        last,
                        docs,
                        legacy=self.decide.producer == "4.0.0",
                    ),
                    dict(topic=intent["topic"], subjects=intent["subjects"], previous=ctx["last"]),
                    "user",
                    read=True,
                )
            self.decide.finish()
            if intent.get("followup"):
                reply["reference"] = intent["followup"]
            return dict(common, kind="query", answer=reply, evidence=self.evidence)
        self.stage("retrieve", "检索适用规则和调度依据")
        self.prepare_search(intent["queries"], common)
        for q in dict.fromkeys(intent["queries"]):
            self.retrieve(q, self.decide.mode if self.decide.mode == "offline" else "model")
        need = REQUIRED + ["D14", "D15", "D16", "D19", "D25", "D30"]
        if context and context.get("events") != events:
            need.append("D31")
        missing = [i for i in need if i not in self.evidence]
        if missing:
            self.retrieve("按编号补全调度依据", "coverage", ids=missing)
        require(set(need) <= self.evidence.keys(), "课程知识证据不完整，暂停推荐。")
        self.stage("impact", "沿设备队列与工序依赖分析影响")
        impact, _ = self.tool(
            "analyze_impact", lambda: solver.impact(s, events), dict(events=events), read=True
        )
        windows, bounds = timing()
        exposed = list(impact["direct"]) + impact["possible"]
        alternatives = [
            i for i in exposed if set(solver.eligible(s, i, blocked)) - {s["before"][i]["machine"]}
        ]
        can_change = intent["allow"] and bool(alternatives)
        self.stage("choose", "根据影响范围选择首试策略")
        principles = {k: self.evidence[k]["body"] for k in REQUIRED}
        shown = {i: windows[i] for i in alternatives}
        for turn in range(2):
            optional = [i for i in exposed if i not in shown] if not turn else []
            facts = dict(
                text=text,
                goals=intent["goals"],
                substitution_permitted=can_change,
                events=events,
                impact=impact,
                windows=deepcopy(shown),
                optional_inspect=optional,
                principles=principles,
                tasks={i: s["tasks"][i] | s["before"][i] for i in exposed},
                orders=s["orders"],
            )
            if policy:
                facts["blocked_transfers"] = blocked
            if self.ranks:
                extra = [k for k, d in self.evidence.items() if k not in principles and d.get("rank")]
                facts["retrieved_rules"] = {k: self.evidence[k]["body"] for k in extra[:4]}
            first = decisions.choose(self.decide, facts, can_change, optional)
            if first["strategy"] != "inspect":
                break
            i = first["task"]
            shown[i], _ = self.tool(
                "task_window", lambda i=i: available_windows()[i], dict(task=i), "model", read=True
            )
        order = [first["strategy"]]
        if can_change:
            order.extend(k for k in STRATEGIES if k not in order)
        pool, trials = {}, []
        for step, strategy in enumerate(order):
            actor = "feedback" if step else "model" if self.decide.mode != "offline" else "offline"
            self.stage("repair", f"试算{STRATEGIES[strategy]}并独立验证")
            proposals, generated = self.tool(
                strategy,
                lambda strategy=strategy: solver.propose(
                    deepcopy(s), deepcopy(events), strategy, **deepcopy(policy)
                ),
                dict(events=events, allow=intent["allow"], **policy),
                actor,
            )
            options = []
            for p in proposals:
                require(
                    type(p) is dict and set(p) == {"plan", "reasons", "moves"}, "算法返回的候选结构异常。"
                )
                receipt, check = self.tool(
                    "validate_plan",
                    lambda p=p, strategy=strategy: validator.validate(
                        s, events, p["plan"], strategy, intent["allow"], **policy
                    ),
                    dict(strategy=strategy, plan=p["plan"], generated=generated),
                )
                trials.append(
                    dict(
                        strategy=strategy,
                        generated=generated,
                        validation=check,
                        valid=receipt["valid"],
                        plan_sha256=receipt["plan_sha256"],
                        metrics=receipt.get("metrics"),
                    )
                )
                if receipt["valid"]:
                    require(
                        receipt["snapshot"] == self.head
                        and receipt["calendar"] == sha(events)
                        and receipt["plan_sha256"] == sha(p["plan"]),
                        "校验凭据与当前候选不一致。",
                    )
                    validator.check_metadata(s, p)
                    options.append(dict(receipt, **p, validation=check, generated=generated))
                else:
                    self.log("invalid", strategy=strategy, call=check, errors=receipt["violations"])
            if options:
                pool[strategy] = dict(
                    min(options, key=lambda row: (validator.score(row), sorted(row["moves"].items()))),
                    evaluated=len(proposals),
                )
            else:
                cause = (
                    "没有可改派的受阻任务或连续窗口。"
                    if strategy == "substitute"
                    else "原设备不可用，无法保持原机加工。"
                )
                pool[strategy] = dict(
                    strategy=strategy,
                    valid=False,
                    evaluated=len(proposals),
                    reason="所有候选均未通过独立复核。" if proposals else cause,
                )
            if step == 0 and len(order) > 1:
                risk = not options or not pool[strategy]["on_time"]
                self.log(
                    "feedback",
                    previous=strategy,
                    next=order[1],
                    risk=risk,
                    reason="存在交付风险或无效计划，重新核对空档并试算另一策略。"
                    if risk
                    else "首案按期，再比较换机数量和计划偏移。",
                )
                self.retrieve(
                    "交期风险和设备窗口" if risk else "按期后的计划稳定性",
                    "feedback",
                    ids=["D04", "D08", "D19", "D30"] if risk else ["D02", "D07", "D29"],
                )
                if risk:
                    reviewed, _ = self.tool(
                        "recheck_windows",
                        available_windows,
                        dict(after=strategy, tasks=alternatives),
                        "feedback",
                        read=True,
                    )
                    require(reviewed == windows, "资源日历在对照中发生变化。")
        if "substitute" not in pool:
            reason = (
                "本轮禁止换机，保留原设备。" if not intent["allow"] else "受影响任务没有其他可用候选设备。"
            )
            if blocked and intent["allow"] and any(i in blocked for i in exposed):
                reason = f"已按要求限制换机，{transfers.summary(blocked)}。没有其他可改派的受影响任务。"
            pool["substitute"] = dict(valid=False, strategy="substitute", reason=reason, evaluated=0)
        self.stage("compare", "按急单、交期与计划稳定性比较")
        expected, comparison = self.tool(
            "compare",
            lambda: validator.compare(pool),
            dict(validations=[v["validation"] for v in pool.values() if v["valid"]]),
        )
        winner = pool[expected["strategy"]]
        facts = dict(
            priority=list(validator.PRIORITY),
            labels=validator.LABELS,
            candidates={k: v["metrics"] for k, v in pool.items() if v["valid"]},
            principles={k: principles[k] for k in ("D07", "D08")},
        )
        final = decisions.select(self.decide, facts, expected, self.evidence, winner)
        self.decide.finish()
        self.stage("publish", "复核推荐凭据并生成计划对照")
        current = course.load(ref)
        require(
            current == fresh and current == s and sha(events) == winner["calendar"],
            "分析期间快照发生变化，已阻止推荐。",
        )
        checked, publish = self.tool(
            "verify_recommendation",
            lambda: validator.validate(
                current, events, winner["plan"], final["strategy"], intent["allow"], **policy
            ),
            dict(check=winner["validation"], plan_sha256=winner["plan_sha256"]),
        )
        require(
            checked["valid"] and all(winner[k] == v for k, v in checked.items()),
            "推荐方案的复核结果与初次验证不一致。",
        )
        if self.decide.producer not in ("4.0.0", "4.1.0", "4.1.1"):
            self.stage("headroom", "反推开工余量，逐项核对边界与下一分钟")
            common["headroom"], _ = self.tool(
                "start_limits",
                lambda: headroom.measure(s, events, pool),
                dict(validations=[p["validation"] for p in pool.values() if p["valid"]]),
                read=True,
            )
        explanation = answers.describe(s, pool, expected, impact, bounds)
        revision = answers.revision(last, winner) if last else None
        return dict(
            common,
            kind="schedule",
            before=s["before"],
            impact=impact,
            windows=windows,
            bounds=bounds,
            first=first,
            trials=trials,
            candidates=pool,
            comparison=comparison,
            decision=final,
            recommended=final["strategy"],
            explanation=explanation,
            revision=revision,
            evidence=self.evidence,
            verified=publish,
            priority=list(validator.PRIORITY),
        )


def recheck(result):
    require(result.get("kind") == "schedule", "请选择完整调度记录。")
    s = course.load(result["snapshot"]["ref"])
    require(s == result["snapshot"] and s["before"] == result["before"], "当前原件与历史快照不一致。")
    events = result["intent"]["events"]
    blocked = result["intent"].get("blocked", {})
    allow = result["intent"]["allow"]
    validator.check_policy(s, allow, blocked)
    require(
        result["context"]["snapshot"] == s["digest"]
        and result["context"].get("blocked", {}) == blocked
        and result["context"]["allow"] == allow
        and result["context"]["events"] == events,
        "调度上下文与本次异常或换机限制不一致。",
    )
    require(set(result["candidates"]) == set(STRATEGIES), "缺少完整的策略比较记录。")
    reports = {}
    for key, trial in result["candidates"].items():
        if trial["valid"]:
            report = validator.validate(s, events, trial["plan"], key, allow, blocked=blocked)
            require(
                report["valid"] and sha(report) == sha({k: trial.get(k) for k in report}),
                "候选计划与校验凭据不符。",
            )
            validator.check_metadata(s, trial)
            reports[key] = report
    validator.check_trials(result)
    ranked = validator.compare(reports)
    require(
        ranked["strategy"] == result["recommended"] == result["decision"]["strategy"]
        and ranked["criterion"] == result["decision"]["criterion"]
        and ranked["priority"] == result["priority"],
        "推荐与课程评价顺序不一致。",
    )
    # Cross-check the information shown to operators after independent constraint validation.
    if result.get("version") != "4.0.0":
        impact = solver.impact(s, events)
        windows = solver.windows(s, events, allow, blocked)
        bounds = solver.lower_bounds(s, windows, events)
        require(
            impact == result.get("impact")
            and windows == result.get("windows")
            and bounds == result.get("bounds")
            and result.get("state") == solver.states(s, events)
            and answers.describe(s, result["candidates"], ranked, impact, bounds)
            == result.get("explanation"),
            "设备日历、影响分析或交付说明与复核结果不一致。",
        )
    if "headroom" in result or result.get("version") not in ("4.0.0", "4.1.0", "4.1.1"):
        require(
            sha(headroom.measure(s, events, result["candidates"])) == sha(result.get("headroom")),
            "开工余量或边界凭据与复核结果不一致。",
        )
    return dict(valid=True, checked=now(), reports=reports, recommended=result["recommended"])
