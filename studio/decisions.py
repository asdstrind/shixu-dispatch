"""Bounded language decisions. The model can request tools, never submit schedule rows."""

from __future__ import annotations

import re
import threading

from . import VERSION, transport
from .base import Cancelled, Clarify, Problem, clock, require, sha
from .validator import PRIORITY


def string(*values):
    return {"type": "string", **({"enum": list(values)} if values else {})}


def array(items):
    return {"type": "array", "items": items}


def record(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def function(name, description, **fields):
    return dict(name=name, description=description, parameters=record(**fields))


READ = function(
    "interpret_report",
    "理解本轮中文异常、查询或补充说明。基于当前快照和上轮日历解析，以午夜起算的整数分钟为单位。"
    "action=schedule 表示调整或比较计划、补足异常、修改恢复时间或换机要求；query 表示只查事实、追问上次原因或规则；"
    "新报故障缺时间等用 clarify。仅使用现有场景的调度请求无需重报时刻。"
    "changes 只列本轮报告的故障 fault、外部占用 busy、维护 maintenance 或任务待料 material。"
    "恢复预测更正继承原起点，待料从快照时刻开始。禁止把交期或候选设备当作异常。"
    "allow 默认继承，仅明确禁止换机时 false。subjects 只列用户提及的编号，goals 列调度目标。"
    "针对当前任务拟定 1 至 3 条简短、具体的中文调度知识检索问题。",
    action=string("schedule", "query", "clarify"),
    topic=string("plan", "orders", "machines", "tasks", "rules", "why", "impact"),
    subjects=array(string()),
    changes=array(
        record(
            target=string(),
            kind=string("fault", "busy", "maintenance", "material"),
            start=dict(type="integer"),
            end=dict(type="integer"),
        )
    ),
    goals=array(string("urgent", "due", "stability")),
    allow=dict(type="boolean"),
    queries=array(string()),
)
CHOOSE = function(
    "choose_repair",
    "结合检索到的证据、任务冲突、工序、空档和用户目标决定先调用哪种局部修复。"
    "right_shift 用 D03，substitute 用 D04。若需补查，可先用 inspect 和 D06 指定一个可补查任务，最多一次。"
    "如果用户要求先右移，应先右移。无需补查时 task 为空字符串。不得自行排时间。",
    strategy=string("right_shift", "substitute", "inspect"),
    rule=string("D03", "D04", "D06"),
    task=string(),
)
SELECT = function(
    "recommend_plan",
    "仅比较已通过独立验证的计划。按 priority 从左到右逐项最小化，找到第一个不相等的指标作为 criterion，选该项较小的方案。"
    "完全相同用 tie 并选 right_shift。references 至少包含 D07，推荐仍有延期须包含 D08。不得依赖候选顺序或首试策略。",
    strategy=string("right_shift", "substitute"),
    criterion=string(*PRIORITY, "tie"),
    references=array(string()),
)


class ActionMismatch(Problem):
    """A routing disagreement is not evidence that the operator omitted a time."""


class Decisions:
    def __init__(self, mode, log, session, *, connection=None, cancel=None, recorded=None):
        self.mode, self.log, self.session = mode, log, session
        self.connection = connection
        self.cancel = cancel or threading.Event()
        recorded = list(recorded or [])
        # A replay reconstructs the original result, including the producer version.
        # The current engine still recomputes every tool result and checks every decision.
        editions = {e.get("producer", "4.0.0") for e in recorded if e["type"] != "semantic"}
        require(
            len(editions) <= 1 and editions <= {"4.0.0", "4.1.0", "4.1.1", "4.2.0", "4.2.1", "4.2.2", VERSION},
            "存档的决策版本不兼容。",
        )
        self.producer = next(iter(editions)) if mode == "replay" and editions else VERSION
        formats = {e.get("packet_version", 0) for e in recorded if e["type"] != "semantic"}
        require(len(formats) <= 1 and formats <= {0, 1, 2, 3, 4}, "存档的工具输入格式不兼容。")
        self.packet_version = next(iter(formats)) if mode == "replay" and formats else 4
        self.recorded = iter(e for e in recorded if e["type"] != "semantic")
        self.rankings = [e for e in recorded if e["type"] == "semantic"]
        require(mode in ("offline", "live", "replay"), "运行方式无效。")
        require(mode != "live" or connection is not None, "未选择模型连接。")

    def ask(self, spec, facts, local, validate, review=None):
        name = spec["name"]
        # Sorting JSON object keys scrambles the course's lexicographic priority.
        # Present numeric pairs as an ordered array, leaving the choice to the model.
        packet = (
            comparison_table(facts, self.packet_version)
            if self.packet_version and name == SELECT["name"]
            else facts
        )
        digest = sha([spec, packet])
        if self.mode == "offline":
            approved = validate(local())
            self.log(
                "local",
                tool=name,
                args=approved,
                producer=self.producer,
                packet_version=self.packet_version,
                input_sha256=digest,
            )
            return approved
        if self.mode == "replay":
            row = next(self.recorded, None)
            require(
                row and row["tool"] == name and row["input_sha256"] == digest, "回放输入或阶段与存档不符。"
            )
            transport.check_shape(row["args"], spec["parameters"])
            approved = validate(row["args"])
            self.log("replay", tool=name, args=approved, input_sha256=digest)
            return approved
        for attempt in (1, 2):
            if self.cancel.is_set():
                raise Cancelled
            args, meta = transport.complete(
                self.connection, spec, packet, self.session, self.cancel, self.log
            )
            try:
                approved = validate(args)
            except Problem as exc:
                fields = ("strategy", "criterion", "rule", "action", "topic", "allow")
                self.log(
                    "rejected",
                    tool=name,
                    attempt=attempt,
                    reason=str(exc),
                    submitted={k: args[k] for k in fields if k in args},
                    **meta,
                )
                if attempt == 2:
                    if name == READ["name"] and facts.get("strategy_review"):
                        raise Problem(
                            "模型未通过方案追问核对。调度条件没有改变，可查看方案差异或重试。", 502
                        ) from exc
                    if isinstance(exc, ActionMismatch):
                        raise Problem(
                            "模型两次未通过操作类型核对，未执行调度。可按原文重试，或切换到离线分析。", 502
                        ) from exc
                    if name == READ["name"] and (facts.get("request_scope") or facts.get("turn_check")):
                        raise Problem(
                            f"模型返回的内容与已核对的输入不一致，未执行调度。{exc} 可按原文重试。", 502
                        ) from exc
                    if name == READ["name"]:
                        raise Clarify(f"模型未能核实异常，请明确设备、类型和时段。{exc}") from exc
                    raise Problem("模型两次未通过决策核对，已停止推荐。" + str(exc), 502) from exc
                packet = {**facts, "correction": str(exc) + " 请根据原始事实修正后重新提交。"}
                if review:
                    feedback = review(args)
                    self.log("decision_feedback", tool=name, comparison=feedback)
                    packet.update(feedback)
                if name == SELECT["name"]:
                    packet = compare_retry(facts, args, str(exc))
                    self.log("decision_feedback", tool=name, comparison=packet["comparison_receipt"])
                continue
            self.log(
                "decision",
                tool=name,
                args=approved,
                producer=self.producer,
                packet_version=self.packet_version,
                attempt=attempt,
                input_sha256=digest,
                **meta,
            )
            return approved

    def finish(self):
        if self.mode == "replay":
            require(next(self.recorded, None) is None and not self.rankings, "回放还剩未使用的决策。")


def read_report(decisions, s, text, context, frame):
    old = context.get("events", s["events"])
    facts = dict(
        text=text,
        as_of=s["as_of"],
        previous_pending=context.get("pending"),
        active_events=[{k: e[k] for k in ("target", "kind", "start", "end")} for e in old],
        machines=list(s["machines"]),
        tasks=list(s["tasks"]),
        orders=list(s["orders"]),
        previous_allow=context.get("allow", True),
        goals=context.get("goals", []),
        selected_instruction=s["instruction"],
    )
    if decisions.packet_version:
        facts["time_check"] = {
            "unit": "生产日零点起算的整数分钟。逐条核对报告和时钟换算，返回 changes 时只用 target、kind、start、end。",
            "readings": [
                dict(edit, start_clock=clock(edit["start"]), end_clock=clock(edit["end"]))
                for edit in frame["changes"]
            ],
            "note": "当报告只是查阅或试算已有条件时不要增添新异常。上轮时段可能正被本轮更正。",
        }
    if frame.get("headroom"):
        facts["headroom"] = "查询已验证方案的开工余量或推迟影响。action=query，topic=tasks，不新增异常。"
    if frame.get("strategy_review"):
        facts["strategy_review"] = {
            "previous_verified_plan": bool(context.get("last")),
            "scope": "本轮询问方案取舍。区分询问换机的理由与实际修改换机要求。只解释依据时 action=query，topic=why，changes 为空，不要重复执行场景指令。",
        }
    if frame.get("hypothetical"):
        facts["scenario"] = (
            "本轮是假设条件下的独立调度试算，action 为 schedule。按明示的时段与权限比较方案，不覆盖对话原计划。"
        )
    if frame.get("blocked") or context.get("blocked"):
        facts["task_policy"] = {
            "blocked_transfers": frame.get("blocked", {}),
            "instruction": "单项限制仅禁止指定任务改派到列出的设备。allow 表示全局权限，单项限制并不等同于全局禁止。若本轮只更新换机要求，action 为 schedule，changes 为空。",
            "global_permission": frame["allow"],
        }
    if context.get("pending"):
        facts["combined"] = frame["text"]

    # Keep earlier packet hashes reproducible. In new calls, separate the current request
    # from the selected scenario's example, especially for a read-only follow-up.
    repair = decisions.packet_version >= 3 and frame.get("delivery") == "repair"
    if decisions.packet_version >= 3:
        preset = text.strip() in (s["description"] + s["instruction"], s["instruction"])
        if not preset:
            facts["selected_instruction"] = ""
        if repair:
            facts["request_scope"] = {
                "action": "schedule",
                "reason": "用户要求核对交期并给出可执行调整。即使以问句开头，或只在不能按期时要求调整，也须试算才能回答。"
                "已有异常无需重复新增，交期不属于异常。请保留交期核对和调整两部分检索需求。",
            }
        elif frame.get("delivery") == "check":
            facts["request_scope"] = {"action": "query", "reason": "仅查询交付可行性，未要求生成新计划。"}
        elif frame.get("delivery") == "date":
            facts["request_scope"] = {
                "action": "query",
                "reason": "只查快照中已有的交期，不修改交期，不安排新计划。",
            }
        elif preset and frame["action"] == "schedule":
            facts["request_scope"] = {
                "action": "schedule",
                "reason": "本轮明确请求执行所选场景的调度任务。已有时段可以直接使用。",
            }

    repeat = limited_trial = False
    if decisions.packet_version >= 4 and (
        context.get("last") or context.get("pending") or frame.get("followup")
    ):
        compact = re.sub(r"\s+", "", text)
        unchanged = (
            bool(context.get("last"))
            and frame["action"] == "schedule"
            and frame["events"] == old
            and not (frame["changes"] or frame["remove"] or context.get("pending"))
            and frame.get("blocked", {}) == context.get("blocked", {})
        )
        repeat = (
            unchanged
            and not frame.get("hypothetical")
            and frame["allow"] == context.get("allow", True)
            and bool(
                re.search(r"重新(?:比较|试算|计算|调度|生成)|再(?:来一次|比较|算|试算|排)|重算|重排", compact)
            )
            and not re.search("不要|别|不必|不用|无需|不能|要不要|是否|吗|能否|[?]", compact)
        )
        # A question may mean "evaluate it with transfers disabled". This is
        # a non-committing, strictly more restrictive study, never a permission grant.
        limited_trial = (
            unchanged
            and frame.get("hypothetical")
            and not frame["allow"]
            and context.get("allow", True)
            and not repair
        )
        if frame["action"] == "query":
            policy = "只读追问。查阅已验证结果、比较版本、查询队列或推演开工余量均使用 query。不要改变任何时段、设备和权限。"
        elif frame.get("hypothetical"):
            policy = "本轮询问假设条件下的新结果，必须以 schedule 执行独立试算。allow 取试算权限，原方案和权限在试算后保持不变。"
        elif repeat:
            policy = "用户明确要求用已确认的日历重新计算，两案要再次求解。请用 schedule，changes 为空，沿用当前换机权限。"
        else:
            policy = "本轮要求计算计划，补全或更正条件后使用 schedule。核对本轮时刻和换机权限。单项限制不改变全局权限。"
        facts["turn_check"] = {
            "requested_action": frame["action"],
            "verified_plan_available": bool(context.get("last")),
            "subjects": frame["subjects"],
            "resolved_reference": frame.get("followup", {}).get("reason", ""),
            "scope": frame.get("review") or frame["topic"],
            "allow": frame["allow"],
            "policy": policy,
            "time_policy": "仅按 time_check.readings 列出本轮时段。若更正恢复预测，必须包含新的结束分钟。若只查阅或改权限，changes 为空。不要添加上轮未改变的时段。",
            "search_policy": "每轮均须填写 queries，写 1 至 3 条与本轮相关的非空短问题，各不超过 100 字。",
        }
        if frame.get("headroom"):
            facts["turn_check"]["projection"] = frame["headroom"]

    # A query can describe the first part of a compound instruction only when
    # the complete calendar and both levels of transfer permission are unchanged.
    same_conditions = (
        (repair or repeat)
        and frame["action"] == "schedule"
        and frame["events"] == old
        and frame["allow"] == context.get("allow", True)
        and frame.get("blocked", {}) == context.get("blocked", {})
        and not (frame["remove"] or context.get("pending") or frame.get("hypothetical"))
    )

    def matching_times(changes):
        fields = ("target", "kind", "start", "end")

        def stamps(rows):
            return {tuple(e[k] for k in fields) for e in rows}

        existing, observed = stamps(old), stamps(changes)
        return len(observed) == len(changes) and observed - existing == stamps(frame["changes"]) - existing

    def valid_queries(queries):
        return 1 <= len(queries) <= 3 and all(0 < len(q.strip()) <= 100 for q in queries)

    def validate(d):
        if d["action"] != frame["action"] and not (
            (same_conditions or limited_trial) and d["action"] == "query"
        ):
            raise ActionMismatch("操作类型不符。请核对当前要求，按 action=" + frame["action"] + " 重新解析。")
        require(
            matching_times(d["changes"]),
            "请重新核对每个设备和时段，中文时间换成整数分钟，新报事件必须完整，不能自行新增。",
        )
        if frame["action"] == "schedule":
            require(d["allow"] == frame["allow"], "换机权限与用户原文不一致，尽量少改仍允许必要换机。")
        require(
            valid_queries(d["queries"]),
            "请拟定一至三条 100 字以内的知识检索问题。",
        )
        require(
            set(d["subjects"]) <= (s["tasks"].keys() | s["orders"].keys() | s["machines"].keys()),
            "仅可使用快照内的设备、任务和订单编号。",
        )
        return d

    def local():
        return {k: frame[k] for k in ("action", "topic", "changes", "goals", "allow", "subjects", "queries")}

    def review(args):
        if args["action"] != frame["action"]:
            return dict(
                submitted_action=args["action"],
                expected_action=frame["action"],
                expected_allow=frame["allow"],
                policy=facts.get("turn_check", {}).get(
                    "policy",
                    "对照本轮原话核对操作类型。请求可执行调整必须用 schedule，单纯询问用 query。不要增添异常或变更权限。",
                ),
            )
        resources = s["tasks"].keys() | s["machines"].keys()
        literal = [
            dict(change, start_clock=clock(change["start"]), end_clock=clock(change["end"]))
            for change in frame["changes"]
        ]
        submitted = [
            dict(item, target=item["target"] if item["target"] in resources else "范围外")
            for item in args["changes"]
        ]
        if not valid_queries(args["queries"]):
            if matching_times(submitted) and args["allow"] == frame["allow"]:
                return dict(
                    checked_action=frame["action"],
                    checked_allow=frame["allow"],
                    checked_changes=submitted,
                    query_count=len(args["queries"]),
                    policy="动作、换机权限和设备时段已经核对通过。保留 checked_action、checked_allow、checked_changes 的值。只修正 queries，填入一条简短的中文知识检索问题，重新完整提交。",
                )
        return dict(
            literal_times=literal,
            previous_changes=submitted,
            policy="逐条对照用户原话和 literal_times。后者从原文时刻与已知的异常起点换算而来，单位是分钟。"
            "若一致，在 changes 中完整提交本轮全部时段，每项仅含 target、kind、start、end。"
            "逐条核对动作和换机权限，禁止更改原文事实。如仍不明确，使用 clarify。",
        )

    answer = decisions.ask(READ, facts, local, validate, review)
    if answer["action"] != frame["action"]:
        resolution = dict(
            model_action=answer["action"],
            workflow_action=frame["action"],
            reason=(
                "模型识别为查询，且确认不允许换机。只按这一限制做独立假设试算，原有权限和计划不变。"
                if limited_trial
                else "模型识别为计划查询。本轮明确要求重新计算，日历和权限已核对，按确认条件重新试算。"
                if repeat
                else "模型识别了交期查询。原文还要求给出可执行调整，设备日历和换机权限与已确认条件一致，继续试算并验证。"
            ),
        )
        decisions.log("intent_resolution", **resolution)
        frame = dict(frame, resolution=resolution)
    # Preserve the literal resource set even if a model omits an entity from its route.
    if frame.get("strategy_review") or frame.get("headroom"):
        return dict(frame, queries=answer["queries"], goals=context.get("goals") or frame["goals"])
    resolved = dict(frame, queries=answer["queries"], goals=answer["goals"] or frame["goals"])
    if frame["action"] == "query" and frame["topic"] == "plan" and answer["topic"] != "why":
        resolved["topic"] = answer["topic"]
    return resolved


def choose(decisions, facts, allow, inspectable):
    first_shift = bool(
        re.search(r"先(?:分析|尝试|考虑|用|试|做|进行|评估|算|试算)?(?:任务)?右移", facts["text"])
    )
    first_swap = bool(
        re.search(r"先(?:分析|尝试|考虑|用|试|做|进行|评估|算|试算)?(?:设备替代|换机|改派)", facts["text"])
    )

    def validate(d):
        strategy = d["strategy"]
        if strategy == "inspect":
            require(d["task"] in inspectable and d["rule"] == "D06", "只能补查列表中的任务一次，依据 D06。")
        else:
            require(strategy == "right_shift" or allow, "当前没有允许的换机机会，请使用任务右移。")
            if first_shift:
                require(strategy == "right_shift", "本轮明确要求先分析任务右移。")
            elif first_swap and allow:
                require(strategy == "substitute", "本轮明确要求先分析设备替代。")
            require(
                d["rule"] == ("D03" if strategy == "right_shift" else "D04"), "首试策略必须引用对应规则。"
            )
        return d

    def local():
        # Prefer the alternative first if it can already avert a direct due-date miss.
        if allow and not first_shift:
            for tid, calendar in facts["windows"].items():
                task = facts["tasks"][tid]
                end = calendar["reserved"].get(task["machine"], {}).get("end")
                due = facts["orders"][task["order"]]["due"]
                if (
                    first_swap
                    or end is None
                    or end > due
                    and any(w["end"] < end for w in calendar["reserved"].values())
                ):
                    return dict(strategy="substitute", task="", rule="D04")
        return dict(strategy="right_shift", task="", rule="D03")

    return decisions.ask(CHOOSE, facts, local, validate)


def select(decisions, facts, expected, evidence, winner):
    def validate(d):
        require(
            d["strategy"] == expected["strategy"] and d["criterion"] == expected["criterion"],
            "方案或首个决定指标不符合 D07。请从急单延期开始，依次比较各项数值。",
        )
        ids = set(d["references"])
        require(
            "D07" in ids and ids <= evidence.keys() and (winner["on_time"] or "D08" in ids),
            "请引用已检索的 D07，延期时补充 D08。",
        )
        return d

    def local():
        return dict(
            strategy=expected["strategy"],
            criterion=expected["criterion"],
            references=["D07"] if winner["on_time"] else ["D07", "D08"],
        )

    if expected["criterion"] == "only":
        decisions.log("sole_choice", strategy=expected["strategy"], reason="仅一项策略有获准且已验证的方案。")
        return local()
    return decisions.ask(SELECT, facts, local, validate)


def comparison_table(facts, version):
    """The two alternatives use the same unit and time horizon for every row."""
    rows = []
    for i, metric in enumerate(facts["priority"], 1):
        a, b = (facts["candidates"][k][metric] for k in ("right_shift", "substitute"))
        rows.append(
            dict(
                rank=i,
                criterion=metric,
                label=facts["labels"][metric],
                right_shift=a,
                substitute=b,
                equal=a == b,
            )
        )
    references = {k: ["D07", "D08"] if v["late_orders"] else ["D07"] for k, v in facts["candidates"].items()}
    return dict(
        **({"required_references_by_strategy": references} if version >= 2 else {}),
        ordered_comparison=rows,
        principles=facts["principles"],
        instruction="按 rank 从 1 开始，跳过 equal=true 的行。在第一行 equal=false 时停止。"
        "criterion 使用这一行的字段名，strategy 为此行数值更小的列名。后面的行不再影响选择。"
        "全部相等使用 tie 并保留原设备。references 必须含 D07，获选列的 late_orders 大于 0 时还须含 D08。",
    )


def compare_retry(facts, previous, message):
    """Return the signed numerical comparison to the model when its original choice is inconsistent."""
    pairs = []
    for n, metric in enumerate(facts["priority"], 1):
        a, b = (facts["candidates"][k][metric] for k in ("right_shift", "substitute"))
        pairs.append(
            dict(
                rank=n,
                criterion=metric,
                meaning=facts["labels"][metric],
                right_shift=a,
                substitute=b,
                instruction="相等，进入下一行" if a == b else "数值不同，在此行停止，选择较小值对应的方案",
            )
        )
        if a != b:
            break
    low, high = sorted(("right_shift", "substitute"), key=lambda strategy: pairs[-1][strategy])
    value, other = pairs[-1][low], pairs[-1][high]
    tied = value == other
    receipt = dict(
        criterion="tie" if tied else pairs[-1]["criterion"],
        minimum=value,
        maximum=other,
        smaller_strategy=low if not tied else None,
        gap=other - value,
        prior_excess=pairs[-1][previous["strategy"]] - value,
    )
    review = (
        "各项均相等，按规则选 right_shift，criterion 为 tie。"
        if tied
        else f"比较工具复核的第一处差异是 {pairs[-1]['meaning']} ({receipt['criterion']})。"
        f"{low} 的值 {value} 严格小于 {high} 的值 {other}。"
        f"最小化只能选择 {low}，选择 {high} 将多出 {other - value}。"
    )
    return dict(
        correction=message,
        ordered_comparison=pairs,
        comparison_receipt=receipt,
        explanation=review,
        delay_by_plan={k: v["total_delay"] for k, v in facts["candidates"].items()},
        task="请按独立比较工具的复核结果修正上次提交。按顺序最小化，第一处差异已决定取舍。"
        "请核对后调用 recommend_plan，references 包含 D07，获选方案仍有延期时还需 D08。",
    )
