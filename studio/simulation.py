"""Minute-accurate, deterministic discrete events over an immutable course snapshot.

The agenda contains calendar transitions and wake-ups, never a precomputed list of
job completion times. Starting a whole batch is what schedules its completion.
A frame describes the state after all events at one minute, valid until the next.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from heapq import heapify, heappop, heappush

from . import validator
from .base import KINDS, clock, require, sha


def _check(s, plan, mode):
    require(mode in ("nominal", "disrupted", "verified"), "未知的执行推演模式。")
    require(type(plan) is dict and plan.keys() == s["tasks"].keys(), "执行计划未覆盖当前快照的全部任务。")
    for i, p in plan.items():
        t = s["tasks"][i]
        require(
            type(p) is dict
            and p.keys() == {"machine", "start", "end"}
            and type(p["machine"]) is str
            and type(p["start"]) is type(p["end"]) is int
            and p["end"] - p["start"] == t["duration"] > 0
            and p["end"] <= 10**8,
            f"{i} 的时段或整批工时不正确。",
        )
        resource = s["machines"].get(p["machine"])
        require(
            resource
            and p["machine"] in t["eligible"]
            and t["method"] in resource["skills"]
            and (t["protected"] or resource["status"] == "available"),
            f"{i} 的设备无资格或不可用。",
        )
        require(not t["protected"] or p == s["before"][i], f"不能移动已完成或在制任务 {i}。")
        floor = s["start"] if t["protected"] else s["as_of"]
        require(p["start"] >= max(floor, t["release"], resource["available"]), f"{i} 的开工时刻过早。")
    require(mode == "verified" or plan == s["before"], "原计划推演须从课程原始时段与设备开始。")


def _transition(e, entering):
    target, label = e["target"], KINDS[e["kind"]]
    fields = {"task": target} if e["kind"] == "material" else {"machine": target}
    if entering:
        action = {"fault": "恢复", "material": "到料"}.get(e["kind"], "结束")
        text = f"{target} {label}，预计 {clock(e['end'])} {action}。"
    elif e["kind"] == "material":
        text = f"{target} 到料。"
    else:
        # Another overlapping event may still keep this machine unavailable.
        text = f"{target} {label}时段结束。"
    return dict(kind="event_start" if entering else "event_end", event=e["id"], text=text, **fields)


class _Execution:
    def __init__(self, s, events, plan, mode):
        self.s, self.events, self.request, self.mode = s, events, plan, mode
        self.actual, self.done = {}, set()
        self.waits = {i: [] for i in plan}
        self.lines = {m: [] for m in s["machines"]}
        self.ahead = {}
        # Assignment order governs access to a machine. Task IDs break ties
        # when recording simultaneous transitions across independent machines.
        self.sequence = sorted(plan)
        times = {s["start"], s["as_of"]}
        times.update(o["due"] for o in s["orders"].values())
        times.update(p["available"] for p in s["machines"].values())
        for e in events:
            times.update((e["start"], e["end"]))
        for i in sorted(plan, key=lambda i: (plan[i]["start"], i)):
            m, start = plan[i]["machine"], plan[i]["start"]
            old = s["before"][i]["start"]
            self.ahead[i] = tuple(self.lines[m])
            self.lines[m].append(i)
            times.update((old, start))
            # A deliberately deferred operation may lose its last continuous
            # slot *before* the next outage begins. Integer minutes, [a,b).
            for e in events:
                boundary = e["start"] - s["tasks"][i]["duration"] + 1
                if e["target"] == m and old < boundary < start:
                    times.add(boundary)
        self.known = {t for t in times if t >= s["start"]}
        self.agenda = list(self.known)
        heapify(self.agenda)

    def _wait(self, i, at):
        """Return current constraints, not predicted delay copied from plan rows."""
        p, t = self.request[i], self.s["tasks"][i]
        m = p["machine"]
        reasons, by, rules = [], [], []

        def cause(reason, rule, *ids):
            reasons.append(reason)
            by.extend(ids)
            rules.append(rule)

        parents = [j for j in t["after"] if j not in self.done]
        if parents:
            cause(f"等待前序 {'、'.join(parents)} 完工", "D06", *parents)
        ahead = [j for j in self.ahead[i] if j not in self.done and j not in parents]
        if ahead:
            cause(f"{m} 须先完成同机任务 {'、'.join(ahead)}", "D16", *ahead)
        available = self.s["machines"][m]["available"]
        if at < available:
            cause(f"{m} 从 {clock(available)} 起可用", "D20")
        for e in self.events:
            if e["target"] in (i, m) and e["start"] <= at < e["end"]:
                if e["kind"] == "material":
                    cause(f"预计 {clock(e['end'])} 到料", "D20", e["id"])
                else:
                    cause(f"{m} {KINDS[e['kind']]}至 {clock(e['end'])}", "D05", e["id"])
        if not reasons:
            duration = t["duration"]
            for e in self.events:
                if e["target"] == m and at < e["start"] < at + duration:
                    cause(
                        f"{m} 自 {clock(e['start'])} 起{KINDS[e['kind']]}，此前已不足连续 {duration} 分钟",
                        "D19",
                        e["id"],
                    )
                    break
        if reasons:
            return dict(state="blocked", reason="，".join(reasons) + "。", by=by, rules=sorted(set(rules)))
        if at < p["start"]:
            return dict(state="pending", reason=f"方案安排在 {clock(p['start'])} 开工。", by=[], rules=[])
        return None

    def _task_event(self, i, kind, text, **extra):
        return dict(
            kind=kind,
            task=i,
            machine=self.request[i]["machine"],
            order=self.s["tasks"][i]["order"],
            text=text,
            **extra,
        )

    def _complete(self, at, changes):
        orders = set()
        for i in self.sequence:
            if i in self.actual and self.actual[i]["end"] == at:
                self.done.add(i)
                orders.add(self.s["tasks"][i]["order"])
                m = self.actual[i]["machine"]
                changes.append(self._task_event(i, "complete", f"{i} 在 {m} 完工。"))
        for j in sorted(orders):
            if self._order_done(j):
                delay = max(0, at - self.s["orders"][j]["due"])
                result = f"延期 {delay} 分钟" if delay else "按期"
                changes.append(dict(kind="deliver", order=j, text=f"{j} 全部完工，{result}。", delay=delay))

    def _order_done(self, j):
        return all(i in self.done for i, t in self.s["tasks"].items() if t["order"] == j)

    def _dispatch(self, at, changes, previous):
        tasks, waiting = {}, []
        for i in self.sequence:
            p = self.request[i]
            if i in self.done:
                row = dict(state="completed")
            elif i in self.actual:
                row = dict(state="running")
            elif at < min(self.s["before"][i]["start"], p["start"]):
                row = dict(state="pending")
            else:
                row = self._wait(i, at)
                if row:
                    if at >= p["start"]:
                        require(self.mode == "disrupted", f"{i} 在 {clock(at)} 无法执行。{row['reason']}")
                else:
                    end, m = at + self.s["tasks"][i]["duration"], p["machine"]
                    self.actual[i] = dict(machine=m, start=at, end=end)
                    if end not in self.known:
                        self.known.add(end)
                        heappush(self.agenda, end)
                    changes.append(self._task_event(i, "start", f"{i} 在 {m} 开工，预计 {clock(end)} 完工。"))
                    row = dict(state="running")
            tasks[i] = row
            old = previous.get(i, {})
            if old != row:
                if "reason" in old:
                    self.waits[i][-1]["end"] = at
                if "reason" in row:
                    self.waits[i].append(dict(row, start=at, end=None))
                    kind = "blocked" if row["state"] == "blocked" else "waiting"
                    prefix = "受阻，" if kind == "blocked" else "待开工，"
                    text = f"{i} {prefix}{row['reason']}"
                    waiting.append(self._task_event(i, kind, text, by=row["by"], rules=row["rules"]))
        changes.extend(waiting)
        return tasks

    def _machines(self, at, tasks):
        machines = {}
        for m, line in self.lines.items():
            resource = self.s["machines"][m]
            running = [i for i in line if tasks[i]["state"] == "running"]
            queue = [i for i in line if i not in self.actual]
            events = [e for e in self.events if e["target"] == m and e["start"] <= at < e["end"]]
            active = {e["kind"] for e in events}
            require(len(running) <= 1 and not (running and events), f"{m} 在 {clock(at)} 出现重复占用。")
            if running:
                state = "running"
            elif events:
                state = next(k for k in ("fault", "maintenance", "busy") if k in active)
            elif resource["status"] != "available" or resource["available"] > at:
                state = "unavailable"
            elif queue and tasks[queue[0]]["state"] == "blocked":
                state = "waiting"
            else:
                state = "idle"
            machines[m] = dict(
                state=state,
                task=running[0] if running else None,
                queue=queue,
                active=[e["id"] for e in events],
            )
        return machines

    def run(self):
        frames = []
        while self.agenda:
            at, changes = heappop(self.agenda), []
            self._complete(at, changes)
            for field in ("end", "start"):
                for e in self.events:
                    if e[field] == at:
                        changes.append(_transition(e, field == "start"))
            if at == self.s["as_of"]:
                text = (
                    "原计划对照时点，未施加异常。"
                    if self.mode == "nominal"
                    else "到达调度快照，保护已完成和在制任务。"
                )
                changes.append(dict(kind="snapshot", text=text))
            tasks = self._dispatch(at, changes, frames[-1]["tasks"] if frames else {})
            machines = self._machines(at, tasks)
            states = Counter(t["state"] for t in tasks.values())
            counts = {k: states[k] for k in ("pending", "blocked", "running", "completed")}
            counts.update(delivered=0, overdue=0)
            for j, order in sorted(self.s["orders"].items()):
                done = self._order_done(j)
                counts["delivered"] += done
                counts["overdue"] += not done and order["due"] <= at
                if at == order["due"]:
                    status = "已完工" if done else "尚未完工"
                    changes.append(dict(kind="due", order=j, met=done, text=f"{j} 到达交期，{status}。"))
            if changes or not frames or machines != frames[-1]["machines"]:
                frames.append(dict(at=at, changes=changes, tasks=tasks, machines=machines, counts=counts))
        require(self.done == self.s["tasks"].keys(), "执行未完成，请检查同机顺序和工序依赖。")
        return frames


def simulate(s, events, plan, *, mode="verified"):
    """Run one branch. Validation of strategy/transfer policy belongs to the caller.

    nominal: original reservations, including the database's fixed external work.
    disrupted: try those reservations under the actual calendar, wait in order.
    verified: execute validated official or manual reservations exactly or fail.
    """
    _check(s, plan, mode)
    if mode == "nominal":
        events = [e for e in s["events"] if e["kind"] == "busy" and e["origin"] == "database"]
    else:
        validator.check_events(s, events)
    engine = _Execution(s, sorted(events, key=lambda e: (e["start"], e["id"])), plan, mode)
    frames = engine.run()
    actual = engine.actual
    if mode == "disrupted":
        result = validator.validate(s, events, actual, "right_shift")
        require(result["valid"], "原机保序的执行结果未通过右移独立复核。")
    else:
        require(actual == plan, "实际执行与指定时段或设备不一致。")
        result = validator.assessment(s, actual)
    return dict(
        mode=mode,
        start=s["start"],
        end=frames[-1]["at"],
        finish=max(p["end"] for p in actual.values()),
        snapshot=s["digest"],
        calendar=sha(events),
        events=deepcopy(events),
        plan=actual,
        plan_sha256=sha(actual),
        metrics=result["metrics"],
        orders=result["orders"],
        frames=frames,
        waits=engine.waits,
    )


def occupation(track, machine, at, horizon):
    """Integrate the right-continuous DES on [start, at), extending an earlier finish as idle.

    Only one machine state can contribute at each minute. Simultaneous calendar
    entries remain visible, but are counted once using the engine's precedence.
    """
    frames = track["frames"]
    start = track["start"]
    require(type(machine) is str and machine in frames[0]["machines"], "设备不属于当前快照。")
    require(
        type(at) is int and type(horizon) is int and start <= at <= horizon and track["end"] <= horizon,
        "请选择同一仿真时域。",
    )
    totals = dict.fromkeys(("running", "waiting", "idle", "fault", "maintenance", "busy", "unavailable"), 0)
    segments = []
    for frame, following in zip(frames, [*frames[1:], {"at": horizon}], strict=True):
        left, right = frame["at"], following["at"]
        if left >= right:
            continue
        station = frame["machines"][machine]
        state = station["state"]
        totals[state] += max(0, min(at, right) - left)
        waiting = station["queue"][0] if state == "waiting" else None
        info = dict(
            state=state,
            task=station["task"],
            active=station["active"],
            waiting=waiting,
            reason=frame["tasks"][waiting]["reason"] if waiting else "",
        )
        if segments and all(segments[-1][k] == v for k, v in info.items()):
            segments[-1]["end"] = right
        else:
            segments.append(dict(start=left, end=right, **info))
    elapsed = at - start
    actual = sum(
        max(0, min(p["end"], at) - p["start"]) for p in track["plan"].values() if p["machine"] == machine
    )
    require(sum(totals.values()) == elapsed and totals["running"] == actual, "设备运行分钟与加工计划不一致。")
    restricted = sum(totals[k] for k in ("fault", "maintenance", "busy", "unavailable"))
    return dict(
        machine=machine,
        start=start,
        at=at,
        horizon=horizon,
        elapsed=elapsed,
        totals=totals,
        restricted=restricted,
        percent=round(100 * actual / elapsed, 1) if elapsed else None,
        segments=segments,
    )
