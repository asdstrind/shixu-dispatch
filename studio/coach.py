"""An execution-aware read-only agent. Models choose tools, never times, metrics or plans."""

from __future__ import annotations

import re
from uuid import uuid4

from . import decisions, headroom, language, simulation, validator
from .base import KINDS, STRATEGIES, Problem, clock, require, sensitive, span
from .lab import check_at

ACTIONS = {
    "cause": "查看工序与受阻原因",
    "status": "查看当前执行",
    "delivery": "核对订单交付",
    "compare": "比较调整前后",
    "improve": "保留人工指定再比较",
    "move": "预览开工与改派",
    "recovery": "按假设条件重新排程",
    "headroom": "核对分支开工余量",
}
QUESTION = decisions.function(
    "inspect_execution",
    "根据本轮问题选择且只选择一个只读工具。cause 查任务和等待原因，status 看当前工位，"
    "delivery 核对交期，compare 比较分支，improve 固定人工安排再求解，"
    "move 预览工序移动，recovery 按指定的恢复时间或换机限制重算，headroom 查开工余量。"
    "query 为查找课程规则的简短中文检索词。不得指示执行、保存或下发操作。",
    action=decisions.string(*ACTIONS),
    query=decisions.string(),
)
LEVEL = {"completed": "已完工", "running": "加工中", "pending": "待开工", "blocked": "受阻"}
STATION = {**KINDS, "running": "加工中", "waiting": "等待", "idle": "空闲", "unavailable": "不可用"}


def _policy(s, raw, track):
    """Use the dispatcher's subtractive transfer grammar. Never turn a veto into a move."""
    allow = track["allow"]
    compact = re.sub(r"\s+", "", raw)
    if not re.search(
        r"禁|不许|不准|不得|不允许|不再|不要|不能|不可|别|只|仅|必须|原机|原设备|换机|改派|转派|允许|取消|解除|替代|不换|不转|放开",
        compact,
    ):
        return None
    if re.search(r"为什么|为啥|为何|怎么会|能不能|是否可以|能否|要不要|可不可以", compact) and not (
        language.CONDITION.search(compact) or re.search("重排|重算|重新算|再算|按.*计算|试算", compact)
    ):
        return None
    rest, bans, specific = language.transfers.extract(s, raw, track, conditional=True)
    clean = re.sub(r"\s+", "", rest)
    clean = re.sub("要不要|是不是|能不能|可不可以", "", clean)
    deny = bool(language.DENY.search(clean))
    permit = bool(language.PERMIT.search(language.DENY.sub("", clean)))
    if (
        re.search(r"可以(?:改派|转机|换到|换机|替代)|允许(?:改派|换机).*吗", clean)
        and (re.search(r"吗|呢|[?？]", clean) or language.SUBJECT.search(clean))
        and not specific
        and not deny
        and not language.CONDITION.search(raw)
    ):
        return None
    require(not (deny and permit), "是否允许换机的要求冲突，请明确一种条件。")
    if not (specific or deny or permit):
        require(
            not re.search(
                r"(?:禁止|不得|严禁|不能|别|不可|不准|不许|不要|不允许|禁用).{0,15}(?:改派|换|替代|用M|挪到|移到|调到|放到|M\d+)",
                compact,
            ),
            "未能唯一确定限制，请逐项说明，如“禁止将 T02 改派至 M02”，或使用推演条件。",
        )
        return None
    # Scoped commands have been removed so only an actual fault target may remain.
    return dict(allow=False if deny else True if permit else allow, blocked=bans, rest=rest)


def _parse(s, query, track):
    text = query["text"]
    require(
        type(text) is str
        and 0 < len(text.strip()) <= 360
        and not sensitive(text)
        and all(c.isprintable() or c in "\n\t\r" for c in text),
        "请用 1–360 字提问，不要输入密钥或凭证。",
    )
    raw = language.normalize(text, s)
    ids = list(dict.fromkeys(language.SUBJECT.findall(raw)))
    require(
        set(ids) <= (s["tasks"].keys() | s["orders"].keys() | s["machines"].keys()), "编号不在当前快照内。"
    )
    tasks = [i for i in ids if i in s["tasks"]]
    machines = [m for m in ids if m in s["machines"]]
    orders = [j for j in ids if j in s["orders"]]
    times, delays = language.times(re.sub(r"(?<![\d:.])(\d+)分(?!钟|\d|秒)", r"\1分钟", raw))
    if re.search(r"下发|写入|保存|覆盖|批准|实际派工", raw):
        raise Problem("推演助手只能查看和预览。保留分支请用保存按钮，工作台没有生产下发接口。")
    action = None
    compact = not (machines or tasks or orders or times or delays) and bool(
        re.search(
            r"(整理|压缩|利用|检查|消除|缩短|回收|收紧).{0,6}(空档|空隙|间隙|空余时间)|能提前的工序|哪些工序可以提前",
            raw,
        )
    )
    policy = _policy(s, raw, track)
    utilization = not tasks and bool(
        re.search(
            "加工占比|设备利用|利用率|设备负荷|开动率|加工时长|累计加工|加工了.*分钟|已加工多久|等工.*分钟|故障.*多久|累计空闲|设备用时|开机占比",
            raw,
        )
    )
    if policy:
        action = "recovery"
    elif compact:
        action = "improve"
    elif utilization:
        action = "status"
    elif re.search("开工余量|最[晚迟].*(开工|开始|加工)|能.*[推迟晚挪].*多久|还.*多少余量", raw):
        action = "headroom"
    elif re.search("恢复|修好|修复|复机|修妥|修完|复产", raw) and times:
        action = "recovery"
    elif (
        (times or delays or machines)
        and not re.search("为何|为什么|为啥|原因|比.*晚|比.*早|晚了多少|晚了几|早了几", raw)
        and re.search(
            "改派|挪|移动|延后|推迟|提前|晚|改到|换到|调到|开工|安排在|改为|延迟|放到|放在|再推|再往后", raw
        )
        and (not orders or tasks)
    ):
        action = "move"
    elif re.search(
        "优化|重新求解|重新算|改进|建议|更好|改善|重排|重算|再算|重新比较|如何调整|怎么办|怎么调整|再比较|减[少轻]|能否挽回",
        raw,
    ):
        action = "improve"
    elif re.search("为什么|为何|为啥|原因|受阻|卡住|前序|后序|等待|依赖", raw):
        action = "cause"
    elif re.search(
        "对比|比较|相比|差异|变动|变了|变更|变化|调整后|人工|比.*早|比.*晚|影响哪些|区别|影响了", raw
    ):
        action = "compare"
    elif re.search("卡|不能|改派|资格|能否移|阻塞|能动|挪动", raw):
        action = "cause"
    elif orders or re.search("交期|交付|压线|迟交|急单|延期|逾期|晚了|风险|按期|延误|准时|订单|几单", raw):
        action = "delivery"
    elif tasks and not re.search("哪些设备|其他设备|哪些工位", raw):
        action = "cause"
    elif machines or re.search("设备|工位|加工中|执行|现场|状态|进度|下一步|接下来|现在|此刻|发生", raw):
        action = "status"
    elif re.search("工序|任务|它|这项|换机|开工|完工", raw):
        action = "cause"
    return dict(
        action=action,
        raw=raw,
        policy=policy,
        utilization=utilization,
        compact=compact,
        tasks=tasks,
        machines=machines,
        orders=orders,
        times=[m[2] for m in times],
        delays=delays,
    )


def _select(lab, track, query, intent, frame, cancel):
    action = intent["action"]
    mode = query["mode"]
    require(mode in ("live", "offline"), "请选择本地或模型分析。")
    if mode == "offline":
        require(action, "可询问当前执行、等待原因、订单交付、分支差异、指定开工和如何改进。")
        return action, query["text"], {"mode": mode, "requests": 0}
    profile = query.get("profile")
    require(type(profile) is str and profile, "请先选择模型连接。")
    channel = lab.jobs.profiles.resolve(profile, revision=query.get("revision"))
    require(not channel.secret or channel.secret not in query["text"], "不要在对话中输入密钥。")
    events = []

    def log(kind, **fields):
        if kind in ("request", "decision", "rejected", "model_error"):
            events.append(dict(kind=kind, **fields))

    engine = decisions.Decisions("live", log, uuid4().hex, connection=channel, cancel=cancel)

    def check(args):
        if action in ("move", "recovery", "improve") or args["action"] in ("move", "recovery", "improve"):
            require(
                action == args["action"],
                "应选择" + (ACTIONS.get(action) or "只读查询") + "，不要发起未要求的试算。",
            )
        require(bool(args["query"].strip()), "请提供课程知识检索词。")
        return args

    facts = dict(
        question=query["text"],
        time=clock(query["at"]),
        selected=query["focus"],
        states={i: row["state"] for i, row in frame["tasks"].items()},
        orders=list(lab.s["orders"]),
        metrics=track["metrics"],
        last_edit=track["log"][-1]["move"] if track["log"] else None,
        seed=track["recipe"]["seed"],
        tools=ACTIONS,
        validated_request=ACTIONS.get(action) if action in ("move", "recovery", "improve") else None,
    )
    result = engine.ask(QUESTION, facts, lambda: None, check)
    # Direct operator scope takes precedence over a generic read-only classification.
    picked = action or result["action"]
    return (
        picked,
        result["query"],
        dict(
            mode=mode,
            model=channel.profile["model"],
            requests=sum(e["kind"] == "request" for e in events),
            submitted=result["action"],
            corrected=picked != result["action"],
            input_sha256=events[-1]["input_sha256"],
            usage=events[-1].get("usage", {}),
            elapsed_ms=events[-1].get("elapsed_ms"),
        ),
    )


def _delivery(job, row):
    a = row["due"] - row["end"]
    status = f"预计晚 {-a} 分钟" if a < 0 else f"提前 {a} 分钟" if a else "压线按期"
    return f"{job}{'（急单）' if row['urgent'] else ' '}交期 {clock(row['due'])}，{clock(row['end'])} 完工，{status}。"


def _explain(s, track, frame, task, at):
    row, t = track["plan"][task], s["tasks"][task]
    state = frame["tasks"][task]
    label = LEVEL[state["state"]]
    if (
        state["state"] == "blocked"
        and state["by"]
        and all(i in s["tasks"] and i not in t["after"] for i in state["by"])
    ):
        label = "同机排队"
    steps = [f"{task} {label}。{row['machine']} 安排在 {span(row)}，整批需 {t['duration']} 分钟。"]
    rules = ["D06", "D19"]
    if state.get("reason"):
        steps.append(state["reason"])
        rules.extend(state["rules"])
    elif state["state"] == "running":
        steps.append(f"已加工 {at - row['start']} 分钟，剩余 {row['end'] - at} 分钟。")
    if t["protected"] or (at > s["as_of"] and at >= row["start"]):
        steps.append(
            "课程快照锁定此任务，不能调整。" if t["protected"] else "仿真时钟已越过开工，不能调整此任务。"
        )
        rules.append("D01")
    if t["after"]:
        upstream = "、".join(f"{i} {clock(track['plan'][i]['end'])} 完工" for i in t["after"])
        steps.append("前序为 " + upstream + "。")
    following = [i for i, item in s["tasks"].items() if task in item["after"]]
    if following:
        steps.append("后续工序为 " + "、".join(following) + "。")
    for wait in track["waits"].get(task, []):
        if wait["state"] == "blocked" and not wait["start"] <= at < wait["end"]:
            steps.append(f"{span(wait)} {wait['reason']}")
            rules.extend(wait["rules"])
    # Follow the observed wait edges only. Machine order is a different
    # constraint from a routing predecessor, even when both block dispatch.
    visited = {task}
    queue = [task]
    while queue:
        target = queue.pop(0)
        for wait in track["waits"].get(target, []):
            if wait["state"] != "blocked":
                continue
            for parent in wait["by"]:
                if parent not in s["tasks"] or parent in visited:
                    continue
                visited.add(parent)
                queue.append(parent)
                for hold in track["waits"].get(parent, []):
                    if hold["state"] == "blocked" and hold["start"] < wait["end"]:
                        steps.append(f"{parent} 在 {span(hold)} {hold['reason']}")
                        rules.extend(hold["rules"])
    candidates = [
        m
        for m in t["eligible"]
        if m not in track["blocked"].get(task, []) and (track["allow"] or s["before"][task]["machine"] == m)
    ]
    if not t["protected"]:
        steps.append("具备资格且本分支允许的设备为 " + "、".join(candidates) + "，仍须避开占用。")
    steps.extend(track["reasons"].get(task, []))
    steps.append(_delivery(t["order"], track["orders"][t["order"]]))
    return steps, rules


def _preview(lab, track, intent, task, at):
    times, delays = intent["times"], intent["delays"]
    require(
        len(intent["tasks"]) <= 1
        and len(intent["machines"]) <= 1
        and (not intent["orders"] or intent["tasks"]),
        "每次预览一项任务和一台设备，请指定任务编号。",
    )
    require(
        len(times) + len(delays) <= 1 and not re.search(r"\d+\.\d+分|[-负]\s*\d+分", intent["raw"]),
        "一次只指定一个开工时刻或整数分钟。",
    )
    original = track["plan"][task]
    machine = next(iter(intent["machines"]), original["machine"])
    require(times or delays or machine != original["machine"], "请告诉我目标设备、开工时刻或推迟分钟数。")
    offset = sum(delays) * (-1 if "提前" in intent["raw"] else 1)
    start = times[0] if times else original["start"] + offset
    if prior := intent.get("previous"):
        machine = next(iter(intent["machines"]), prior["machine"])
        start = times[0] if times else prior["start"] + offset
    require(start >= 0, "开工时刻不能早于生产日零点。")
    cmd = dict(task=task, machine=machine, start=start, at=max(lab.s["as_of"], at))
    checks = lab.preview(track, cmd)["choices"]
    lines = [f"按 {task} 在 {machine} {clock(start)} 开工核对，当前分支保持不变。"]
    for key, label in (("exact", "仅移动"), ("gap", "找空档"), ("flow", "联动顺延")):
        row = checks[key]
        if not row["valid"]:
            lines.append(label + "不通过。" + " ".join(v["message"] for v in row["violations"][:2]))
        elif not row["delta"]:
            lines.append(label + "后时段没有变化。")
        else:
            ids = "、".join(row["delta"])
            metrics = row["metrics"]
            lines.append(
                f"{label}可行。{task} 在 {span(row['slot'])} 加工，涉及 {ids}。"
                f"{metrics['late_orders']} 单延期，共 {metrics['total_delay']} 分钟。"
            )
            for job, o in row["orders"].items():
                if job in intent["orders"] or o["delay"] != track["orders"][job]["delay"]:
                    lines.append(_delivery(job, o))
    return lines, cmd


def _compare(track, other, *, include_last=True):
    lines = []
    for i, p in track["plan"].items():
        old = other["plan"][i]
        if p != old:
            lines.append(f"{i} 从 {old['machine']} {span(old)} 改为 {p['machine']} {span(p)}。")
    if not lines:
        lines.append("两条轨迹的任务设备和时间完全相同。")
    for j, row in track["orders"].items():
        change = row["end"] - other["orders"][j]["end"]
        if change:
            shift = "推迟" if change > 0 else "提前"
            lines.append(f"比对照{shift} {abs(change)} 分钟。" + _delivery(j, row))
    if track["calendar"] != other["calendar"]:
        lines.append("两边的事件日历不同，差异也包含异常条件的影响。")
    if include_last and track["log"]:
        last = track["log"][-1]
        target = last["move"]["task"]
        delta = "、".join(last["delta"])
        note = "这一步实际改动 " + delta if delta else "起点已满足指定条件"
        lines.append(f"最后一次指定 {target}，{note}。")
    return lines


def _compact(lab, track, at, companion):
    result = lab.compact(track, at, companion=companion)
    text = ["保持设备、同机队列和此前的指定时段，不早于课程原计划。只检查完整连续空档。"]
    if not result["better"]:
        text.append("这些条件下没有可以提前的工序。还可另开分支比较换机策略或改变指定时段。")
        return text, result
    winner = lab.evaluate(result["recipe"])
    for cmd in result["explicit"]:
        i = cmd["task"]
        p = track["plan"][i]
        q = winner["plan"][i]
        text.append(f"{i} 在 {p['machine']} 由 {span(p)} 提前至 {span(q)}。")
    for j, rec in winner["orders"].items():
        if rec["end"] < track["orders"][j]["end"]:
            text.append(_delivery(j, rec))
    text.extend(
        [
            f"总延期从 {track['metrics']['total_delay']} 分钟变为 {winner['metrics']['total_delay']} 分钟。"
            f"总偏移从 {track['metrics']['total_shift']} 分钟变为 {winner['metrics']['total_shift']} 分钟。",
            f"试用后，上述 {len(result['explicit'])} 项将作为明确指定保留。可以撤销，原推荐不变。",
        ]
    )
    return text, result


def _advice(lab, track, at, companion=None):
    result = lab.alternative(track, at, companion=companion)
    lines = []
    if result["pinned"]:
        lines.append("保留 " + "、".join(result["pinned"]) + " 的人工指定设备和时段。")
    if at > lab.s["as_of"]:
        lines.append(f"冻结 {clock(at)} 及之前已开工的任务。")
    lines.append(f"重新生成 {result['generated']} 个方案，{len(result['compared'])} 种策略符合当前约束。")
    for key, reason in result["excluded"].items():
        lines.append(f"{STRATEGIES[key]}未采用。{reason}")
    if result["better"]:
        metric = result["criterion"]
        unit = " 单" if metric == "late_orders" else " 项" if metric.endswith("changes") else " 分钟"
        new = result["metrics"]
        lines.append(
            f"建议从{STRATEGIES[result['recipe']['seed']]}起步。按 D07，首先改善的是"
            f"{validator.LABELS[metric]}，从 {track['metrics'][metric]} 降到 {new[metric]}{unit}。"
        )
        winner = lab.evaluate(result["recipe"])

        def delivery(row):
            if row["delay"]:
                return f"晚 {row['delay']} 分"
            return "压线按期" if row["end"] == row["due"] else "按期"

        for j, row in winner["orders"].items():
            old = track["orders"][j]
            if row["delay"] != old["delay"]:
                lines.append(
                    f"{'急单 ' if row['urgent'] else ''}{j} 从{delivery(old)}变为{delivery(row)}"
                    f"（{clock(old['end'])} → {clock(row['end'])}）。"
                )
        if winner["metrics"]["total_delay"] != track["metrics"]["total_delay"]:
            lines.append(
                f"总延期从 {track['metrics']['total_delay']} 分钟变为 {winner['metrics']['total_delay']} 分钟。"
            )
        result["details"] = _compare(winner, track, include_last=False)
        lines.append("该结果只供预览，原分支和调度记录均保留。")
    else:
        lines.append("这两种局部策略中，没有找到满足保留条件且按 D07 排序更优的方案。")
        if track["log"]:
            lines.append("如能放宽人工指定，可以撤销最近一步或从调度快照另开分支。")
    return lines, result


def ask(lab, track, query, *, cancel=None):
    require(
        type(query) is dict
        and {"mode", "text", "focus", "at", "compare"} <= query.keys()
        and set(query)
        <= {"mode", "text", "focus", "at", "compare", "profile", "revision", "prior", "synchronized"},
        "请携带当前时刻、所选任务和对照方案。",
    )
    at, s = query["at"], lab.s
    require(type(query["focus"]) is str and query["focus"] in s["tasks"], "请先选择当前场景的一项任务。")
    other = lab.evaluate(query["compare"])
    companion = other if query.get("synchronized") is True else None
    check_at(s, track, at, companion)
    intent = _parse(s, query, track)
    task = next(iter(intent["tasks"]), query["focus"])
    if not intent["tasks"] and intent["orders"]:
        task = track["orders"][intent["orders"][0]]["last"][0]
    previous = query.get("prior")
    if previous is not None and re.search(r"^(那|它|再|继续|还|这(项|个|道)|如果再|要是再)", intent["raw"]):
        require(
            type(previous) is dict
            and previous.keys() == {"task", "at", "receipt", "move"}
            and previous["receipt"] == track["receipt"]
            and type(previous["at"]) is int
            and previous["at"] == at
            and type(previous["task"]) is str
            and previous["task"] in s["tasks"],
            "前一次提问不属于当前时刻和分支，请重新指定任务。",
        )
        if not intent["tasks"] and not intent["orders"]:
            task = previous["task"]
        prior = previous["move"]
        if (
            task == previous["task"]
            and prior
            and (intent["times"] or intent["delays"])
            and not intent["orders"]
            and (
                intent["action"] == "move"
                or (
                    intent["action"] is None
                    and not intent["machines"]
                    and re.fullmatch(
                        r"(?:那|再|继续|改成|试试|如果再|要是再)[ ，,]*(?:提前|延后|晚|再|推迟)?[ ]*(?:\d+[:点时分]\d*[^，。?]*|半小时)(?:呢|吗|如何|怎么样|会怎样)?[?。]?",
                        intent["raw"],
                    )
                )
            )
        ):
            require(
                type(prior) is dict
                and set(prior) == {"task", "at", "machine", "start"}
                and prior["task"] == task
                and type(prior["at"]) is int
                and prior["at"] == max(s["as_of"], at)
                and type(prior["machine"]) is str
                and prior["machine"] in s["machines"]
                and type(prior["start"]) is int
                and 0 <= prior["start"] <= 10**8,
                "前次开工预览不完整，请重新指定任务和时刻。",
            )
            if not re.search("恢复|修好|修复|为什么|原因|何时|状态|进度", intent["raw"]):
                intent["action"] = "move"
                if intent["times"] or "再" in intent["raw"] or "继续" in intent["raw"]:
                    intent["previous"] = prior
    if intent["action"] in ("cause", "status") and intent["times"]:
        require(len(intent["times"]) == 1 and not intent["delays"], "一次只能查看一个仿真时刻。")
        at = intent["times"][0]
        check_at(s, track, at, companion)
    frame = next(f for f in reversed(track["frames"]) if f["at"] <= at)
    if not intent["tasks"] and not intent["orders"] and intent["machines"] and intent["action"] == "cause":
        machine = intent["machines"][0]
        station = frame["machines"][machine]
        task = station["task"] or next(iter(station["queue"]), None)
        if not task:
            intent["action"], task = "status", query["focus"]
    query = dict(query, at=at, focus=task)
    action, search, model = _select(lab, track, query, intent, frame, cancel)
    payload = {}
    if action == "move":
        lines, payload["move"] = _preview(lab, track, intent, task, at)
        rules = ["D01", "D05", "D06", "D13", "D19"]
    elif action == "recovery":
        conditions = intent["policy"] or {
            "allow": track["allow"],
            "blocked": track["blocked"],
            "rest": intent["raw"],
        }
        rest = conditions["rest"]
        ids = language.SUBJECT.findall(rest)
        targets = [m for m in ids if m in s["machines"]]
        recoveries = dict(track["recipe"].get("scenario", {}).get("recoveries", {}))
        statements = []
        if intent["times"]:
            require(
                len(intent["times"]) == 1
                and not intent["delays"]
                and len(targets) <= 1
                and re.search("恢复|修好|修复|复机|修妥|修完|复产", rest),
                "条件重排只接受一台故障设备和一个恢复时刻，开工调整请分开进行。",
            )
            events = [
                e for e in lab.events if e["kind"] == "fault" and (not targets or e["target"] in targets)
            ]
            require(len(events) == 1, "需要对应当前快照中唯一一段故障。")
            event, end = events[0], intent["times"][0]
            recoveries[event["id"]] = end
            statements.append(f"假设 {event['target']} 在 {clock(end)} 恢复")
        else:
            require(
                intent["policy"] and not intent["delays"] and not targets,
                "请在推演条件中确认恢复时刻和换机限制。",
            )
        allow, blocked = conditions["allow"], conditions["blocked"]
        statements.append("允许设备替代" if allow else "禁止换机，仅用原设备")
        if blocked:
            statements.append("保留以下单项限制。" + language.transfers.summary(blocked))
        result = lab.replan(dict(allow=allow, blocked=blocked, recoveries=recoveries))
        winner = result["decision"]["strategy"]
        pick = result["tracks"][winner]
        lines = [
            "从课程快照另算，" + "，".join(statements) + "。",
            f"不沿用手动时段。按 D07 选{STRATEGIES[winner]}。",
        ]
        lines.extend(_delivery(j, o) for j, o in pick["orders"].items())
        payload["suggestion"] = dict(better=None, recipe=pick["recipe"], receipt=pick["receipt"])
        rules = ["D31", "D05", "D07"]
    elif action == "improve" and intent["compact"]:
        lines, payload["suggestion"] = _compact(lab, track, at, companion)
        rules = ["D01", "D05", "D07", "D13", "D20", "D29"]
    elif action == "improve":
        lines, payload["suggestion"] = _advice(lab, track, at, companion)
        rules = ["D01", "D03", "D04", "D07"]
    elif action == "headroom":
        require(
            not s["tasks"][task]["protected"]
            and not (at > s["as_of"] and track["plan"][task]["start"] <= at),
            "该任务在课程快照中受保护或仿真中已开工，不再推迟。",
        )
        seq = headroom.Sequence(s, track["events"], track)
        limit = seq.limits()["tasks"][task]
        lines = [
            f"{task} 计划 {clock(track['plan'][task]['start'])} 开工，最迟 {clock(limit['latest'])}。"
            f"可推迟 {limit['minutes']} 分钟而不增加任何订单的延期。",
            "固定当前设备和队列，越过边界 1 分钟会增加 " + "、".join(limit["limiting"]) + " 的延期。",
        ]
        payload["limit"] = limit
        rules = ["D06", "D16", "D19", "D25"]
    elif action == "compare":
        lines, rules = _compare(track, other), ["D07", "D25", "D29"]
    elif action == "delivery":
        restrict = set(intent["orders"]) | {s["tasks"][i]["order"] for i in intent["tasks"]}
        rows = sorted(
            track["orders"].items(), key=lambda row: (-row[1]["delay"], not row[1]["urgent"], row[0])
        )
        lines = [_delivery(j, o) for j, o in rows if not restrict or j in restrict]
        if track["metrics"]["late_orders"]:
            lines.append("当前分支有延期。是否有更优安排，可以继续问“保留手动调整再比较”。")
        rules = ["D07", "D25", "D26"]
    elif action == "status":
        lines = []
        for m in intent["machines"] or frame["machines"]:
            station = frame["machines"][m]
            i = station["task"]
            state = STATION[station["state"]]
            if i:
                state += f"，{i} 还需 {track['plan'][i]['end'] - at} 分钟"
            if station["active"]:
                state = "、".join(
                    KINDS[e["kind"]] + "至 " + clock(e["end"])
                    for e in track["events"]
                    if e["id"] in station["active"]
                )
            if station["queue"]:
                state += "。待加工 " + " → ".join(station["queue"])
            lines.append(f"{m} {state}。")
            if intent["utilization"]:
                row = simulation.occupation(track, m, at, max(track["end"], other["end"]))
                base = simulation.occupation(other, m, at, row["horizon"])
                v = row["totals"]
                elapsed = row["elapsed"]
                delta = v["running"] - base["totals"]["running"]
                ratio = f"加工占比 {row['percent']:g}%" if elapsed else "刚开班，暂无占比"
                diff = "与对照相同" if not delta else f"比对照{'多' if delta > 0 else '少'} {abs(delta)} 分钟"
                lines.append(
                    f"{m} 从 {clock(row['start'])} 到 {clock(at)} 共 {elapsed} 分钟。"
                    f"加工 {v['running']} 分钟，{diff}，{ratio}。"
                    f"日历受限 {row['restricted']} 分钟（其中故障 {v['fault']} 分钟），"
                    f"等工 {v['waiting']} 分钟，空闲 {v['idle']} 分钟。"
                )
        next_frame = next((f for f in track["frames"] if f["at"] > at), None)
        if next_frame:
            lines.append(
                f"下一时点 {clock(next_frame['at'])}。" + " ".join(e["text"] for e in next_frame["changes"])
            )
        rules = ["D09", "D13", "D20"]
    else:
        lines, rules = _explain(s, track, frame, task, at)
        if intent["orders"]:
            for j in intent["orders"]:
                for i in sorted(s["tasks"], key=lambda i: track["plan"][i]["start"]):
                    if i != task and s["tasks"][i]["order"] == j:
                        for wait in track["waits"].get(i, []):
                            if wait["state"] == "blocked":
                                lines.append(f"{i} 在 {span(wait)} {wait['reason']}")
                                rules.extend(wait["rules"])
    hits = lab.jobs.library.search(search, "rule", 2)
    docs = lab.jobs.library.get([*rules, *(doc["id"] for doc in hits)])
    return dict(
        title="核对可提前的连续空档" if intent["compact"] and action == "improve" else ACTIONS[action],
        action=action,
        lines=list(dict.fromkeys(lines)),
        at=at,
        task=task,
        receipt=track["receipt"],
        reference=other["receipt"],
        model=model,
        evidence=docs,
        **payload,
    )
