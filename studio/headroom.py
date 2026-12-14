"""Start-time sensitivity of a verified plan, with its assignments and sequence held fixed.

A delay is a lower bound on one start, not a new incident, production order or strategy.
A backward pass solves the latest-start problem. Forward propagation checks both sides
of each boundary. No task can start earlier than its slot in the plan being examined.
"""

from __future__ import annotations

from . import solver, validator
from .base import STRATEGIES, clock, require, sha


class Sequence:
    def __init__(self, s, events, candidate):
        self.s = s
        self.events = events
        self.plan = candidate["plan"]
        self.orders = candidate["orders"]
        self.sequence = sorted(self.plan, key=lambda i: (self.plan[i]["start"], i))
        self.parents = {}
        self.next = {i: set() for i in self.sequence}
        self.blocks = solver.calendar(s, events)
        tail = {}
        for i in self.sequence:
            machine = self.plan[i]["machine"]
            parents = {j: "dependency" for j in s["tasks"][i]["after"]}
            if machine in tail:
                parents.setdefault(tail[machine], "queue")
            for j in parents:
                self.next[j].add(i)
            self.parents[i] = parents
            tail[machine] = i

    def project(self, task, minutes):
        require(type(task) is str and task in self.plan, "请选择当前方案中的任务。")
        require(not self.s["tasks"][task]["protected"], "已完成或在制任务不能推迟开工。")
        require(type(minutes) is int and 0 <= minutes <= 30 * 1440, "请输入 0 至 43200 的整数分钟数。")
        projected, moves = {}, {}
        for i in self.sequence:
            row = self.plan[i]
            t = self.s["tasks"][i]
            floor = row["start"] + (minutes if task == i else 0)
            parents = self.parents[i]
            earliest = max([floor] + [projected[p]["end"] for p in parents])
            if earliest == row["start"]:
                projected[i] = row.copy()
                continue
            slot = solver.gap(self.blocks[row["machine"]], earliest, t["duration"])
            projected[i] = dict(machine=row["machine"], start=slot["start"], end=slot["end"])
            moves[i] = dict(
                start=slot["start"],
                end=slot["end"],
                shift=slot["start"] - row["start"],
                parents={j: via for j, via in parents.items() if projected[j]["end"] == earliest},
                waits=[b["id"] for b in slot["blockers"]],
            )
        validator.check_projection(self.s, self.events, self.plan, projected, task, minutes)
        jobs = validator.assessment(self.s, projected)["orders"]
        changes = {
            j: dict(end=o["end"], delay=o["delay"], extra=o["delay"] - self.orders[j]["delay"])
            for j, o in jobs.items()
            if o["end"] > self.orders[j]["end"]
        }
        return dict(
            task=task,
            minutes=minutes,
            moves=moves,
            orders=changes,
            extra=sum(v["extra"] for v in changes.values()),
            plan_sha256=sha(self.plan),
            projection_sha256=sha(projected),
        )

    def limits(self):
        # Finish each job by max(due, verified finish), including jobs already late.
        # Skipping a calendar block backwards can leave a large unused gap.
        limits = {}
        for i in reversed(self.sequence):
            row, task = self.plan[i], self.s["tasks"][i]
            if task["protected"]:
                continue
            order = self.orders[task["order"]]
            end = min([max(order["due"], order["end"])] + [limits[j]["latest"] for j in self.next[i]])
            for a, b, _ in sorted(self.blocks[row["machine"]], reverse=True):
                if end > a and end - task["duration"] < b:
                    end = a
            latest = end - task["duration"]
            slack = latest - row["start"]
            safe = self.project(i, slack)
            breach = self.project(i, slack + 1)
            require(not safe["extra"] and breach["extra"] > 0, "开工余量边界复查未通过。")
            limits[i] = dict(
                latest=latest,
                minutes=slack,
                limiting=sorted(j for j, o in breach["orders"].items() if o["extra"]),
                safe_sha256=safe["projection_sha256"],
                breach_sha256=breach["projection_sha256"],
            )
        return dict(tasks=limits, plan_sha256=sha(self.plan), checked=2 * len(limits))


def measure(s, events, candidates):
    return {key: Sequence(s, events, c).limits() for key, c in candidates.items() if c["valid"]}


def inspect(result, strategy, task, minutes):
    """The caller first rechecks the source record against the course snapshot."""
    require(type(strategy) is str and strategy in STRATEGIES, "方案类型无效。")
    c = result["candidates"][strategy]
    require(c["valid"], "只能推演已通过验证的方案。")
    seq = Sequence(result["snapshot"], result["intent"]["events"], c)
    packet = seq.project(task, minutes)
    limits = result.get("headroom", {}).get(strategy) or seq.limits()
    return dict(packet, strategy=strategy, limit=limits["tasks"][task])


def explain(last, spec):
    result = last["result"]
    strategy = spec["strategy"] or result["recommended"]
    c = result["candidates"][strategy]
    name = STRATEGIES[strategy]
    require(c["valid"], name + "在上轮没有通过验证的候选，请先查看方案比较。")
    s = result["snapshot"]
    report = result.get("headroom", {}).get(strategy)
    if not report:
        report = Sequence(s, result["intent"]["events"], c).limits()
    tasks = report["tasks"]
    i = spec["task"]
    title = f"{name} · 开工余量"
    lines = []
    extra = {}
    if i:
        require(i in tasks, "该任务已完成或正在加工，开工时间不可调整。")
        limit = tasks[i]
        lines.append(
            f"{i} 安排在 {c['plan'][i]['machine']}，计划 {clock(c['plan'][i]['start'])} 开工。"
            f"最迟 {clock(limit['latest'])} 开工，余量 {limit['minutes']} 分钟。"
        )
        minutes = spec["minutes"] if spec["minutes"] is not None else limit["minutes"] + 1
        trial = inspect(result, strategy, i, minutes)
        extra["projection"] = trial
        moved = sorted(trial["moves"], key=lambda k: trial["moves"][k]["start"])
        if moved:
            starts = "、".join(f"{k} {clock(trial['moves'][k]['start'])}" for k in moved)
            lines.append(f"若 {i} 至少晚开工 {minutes} 分钟，开工时刻变为 {starts}。")
        for j, o in trial["orders"].items():
            change = f"多延期 {o['extra']} 分钟" if o["extra"] else "延期不增加"
            lines.append(f"{j} 将于 {clock(o['end'])} 完工，{change}。")
        if not trial["orders"]:
            lines.append("各订单的完工时间保持不变。")
    else:
        targets = set(spec["orders"])
        for k in sorted(tasks, key=lambda k: (tasks[k]["minutes"], c["plan"][k]["start"], k)):
            limit = tasks[k]
            if spec.get("zero_only") and limit["minutes"]:
                continue
            owner = s["tasks"][k]["order"]
            if targets and owner not in targets and targets.isdisjoint(limit["limiting"]):
                continue
            jobs = "、".join(limit["limiting"])
            prefix = f"同机或前序任务 {k}" if targets and owner not in targets else k
            lines.append(
                f"{prefix} 余量 {limit['minutes']} 分钟，最迟 {clock(limit['latest'])} 开工，超过会增加 {jobs} 延期。"
            )
        if not lines:
            lines.append("范围内没有零余量任务。" if spec.get("zero_only") else "范围内没有未开工任务。")
    lines.append("固定所选方案的设备和队列，各任务分别试算。余量以不增加任何订单的延期为限。")
    return dict(title=title, lines=lines, based_on=last["id"], strategy=strategy, **extra)
