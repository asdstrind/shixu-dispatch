"""Independent whole-plan checks. No import from the solver or model adapters."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from .base import KINDS, STRATEGIES, Problem, require, sha

CHECKS = {
    "scope": ("任务完整且唯一", "D18"),
    "protected": ("已完成与在制任务保持原样", "D01"),
    "duration": ("整批工时连续且不变", "D23"),
    "eligibility": ("设备范围、候选映射与能力", "D21"),
    "release": ("快照、释放和设备可用时刻", "D20"),
    "calendar": ("故障、占用与到料限制", "D05"),
    "overlap": ("同设备任务互斥", "D13"),
    "precedence": ("全部前序完成后开工", "D06"),
    "locality": ("保护未受影响的任务和原机顺序", "D02"),
    "earliest": ("按保序与整批约束复查最早连续窗口", "D19"),
    "strategy": ("策略和换机授权一致", "D04"),
}
PRIORITY = ("urgent_delay", "late_orders", "total_delay", "machine_changes", "total_shift", "task_changes")
LABELS = dict(
    urgent_delay="急单延期",
    late_orders="延期订单",
    total_delay="总延期",
    machine_changes="换机任务",
    total_shift="开工总偏移",
    task_changes="变更任务",
)


def check_events(s, events):
    require(type(events) is list and len(events) <= 24, "请核对异常数量和格式。")
    seen = {}
    fixed = {item["id"] for item in s["events"]}
    for ev in events:
        require(
            isinstance(ev, dict)
            and type(ev.get("id")) is str
            and ev["id"] not in seen
            and type(ev.get("kind")) is str
            and ev["kind"] in KINDS,
            "事件重复或类型错误。",
        )
        seen[ev["id"]] = ev
        a, b, k = ev.get("start"), ev.get("end"), ev.get("target")
        require(type(k) is str and type(a) is type(b) is int and 0 <= a < b <= 31 * 1440, "事件时间窗无效。")
        require(ev["id"] in fixed or a >= s["as_of"], "新增异常早于当前调度快照。")
        require(
            not any(
                e is not ev
                and e["target"] == k
                and e["kind"] == ev["kind"]
                and e["start"] < b
                and a < e["end"]
                for e in seen.values()
            ),
            "同一设备或任务有重叠的同类异常。",
        )
        if ev["kind"] == "material":
            require(
                k in s["tasks"] and not s["tasks"][k]["protected"] and a == s["as_of"],
                "到料约束只能用于未开始任务。",
            )
        else:
            require(k in s["machines"], "异常设备超出当前快照范围。")
            for i, p in s["before"].items():
                if s["tasks"][i]["protected"] and p["machine"] == k and a < p["end"] and p["start"] < b:
                    raise Problem(f"{k} 的异常与受保护任务 {i} 重叠。课程不处理在制中断，请先核实执行状态。")
    for old in s["events"]:
        ev = seen.get(old["id"])
        require(
            ev
            and all(ev[k] == old[k] for k in ("target", "kind", "start"))
            and (old["kind"] == "fault" or old["end"] == ev["end"]),
            "课程日历缺项或固定占用被改动。",
        )


def assessment(s, plan):
    """Urgency is per order. A delayed chain must never be counted once per operation."""
    orders, changes = {}, {}
    for job, order in s["orders"].items():
        items = [i for i, t in s["tasks"].items() if t["order"] == job]
        end = max(plan[i]["end"] for i in items)
        orders[job] = dict(
            due=order["due"],
            end=end,
            delay=max(0, end - order["due"]),
            urgent=order["priority"] == 1,
            last=[i for i in items if plan[i]["end"] == end],
        )
    for i, old in s["before"].items():
        new = plan[i]
        if new != old:
            changes[i] = dict(
                before=old,
                after=new,
                shift=new["start"] - old["start"],
                reassigned=new["machine"] != old["machine"],
            )
    metrics = dict(
        urgent_delay=sum(o["delay"] for o in orders.values() if o["urgent"]),
        late_orders=sum(o["delay"] > 0 for o in orders.values()),
        total_delay=sum(o["delay"] for o in orders.values()),
        machine_changes=sum(x["reassigned"] for x in changes.values()),
        total_shift=sum(abs(x["shift"]) for x in changes.values()),
        task_changes=len(changes),
    )
    return dict(orders=orders, changes=changes, metrics=metrics, on_time=not metrics["late_orders"])


def check_projection(s, events, base, plan, task, minutes):
    """Verify a delay experiment against an already validated base, not as a new repair.

    The assignment is unchanged. Rebuild the immediately preceding reservation from
    the base time intervals and test possible left endpoints independently of gap().
    """
    require(set(plan) == set(base) == set(s["tasks"]), "推演任务范围不符。")
    for i, row in plan.items():
        t, old = s["tasks"][i], base[i]
        m = old["machine"]
        require(
            row["machine"] == m
            and row["end"] - row["start"] == t["duration"]
            and (not t["protected"] or old == row),
            "推演更改了任务设备、工时或受保护时段。",
        )
        prior = [j for j, p in base.items() if p["machine"] == m and p["end"] <= old["start"]]
        first = max(
            [old["start"] + (minutes if i == task else 0)] + [plan[j]["end"] for j in prior + t["after"]]
        )
        busy = [e for e in events if e["target"] == m]
        options = {first} | {e["end"] for e in busy if e["end"] >= first}
        expected = min(
            a for a in options if all(a + t["duration"] <= e["start"] or a >= e["end"] for e in busy)
        )
        require(row["start"] == expected, "推演时段与队列、工序或连续窗口不一致。")


def check_policy(s, allow, blocked):
    """A user can remove eligible alternate assignments, never add capabilities or ban a source."""
    require(type(allow) is bool and type(blocked) is dict, "换机权限格式无效。")
    for i, machines in blocked.items():
        require(i in s["tasks"] and not s["tasks"][i]["protected"], "换机限制引用了受保护或范围外任务。")
        require(
            type(machines) is list
            and machines
            and all(type(m) is str for m in machines)
            and machines == sorted(set(machines))
            and set(machines) <= set(s["tasks"][i]["eligible"]) - {s["before"][i]["machine"]},
            "换机限制只能指定该任务实际获准的替代设备。",
        )


def _displaced(s, events):
    """Independent original-machine bound, ignoring proposed transfers and solver traces."""
    finished, last, delayed = {}, {}, set()
    for i in sorted(s["tasks"], key=lambda x: (s["before"][x]["start"], x)):
        old, task = s["before"][i], s["tasks"][i]
        m = old["machine"]
        if task["protected"]:
            end = old["end"]
        elif s["machines"][m]["status"] != "available":
            # No finite source-only schedule is possible. A direct outage is sufficient.
            return None
        else:
            lower = max(
                [old["start"], last.get(m, 0), task["release"], s["as_of"], s["machines"][m]["available"]]
                + [finished[k] for k in task["after"]]
                + [e["end"] for e in events if e["target"] == i and e["kind"] == "material"]
            )
            blocks = [e for e in events if e["target"] == m]
            starts = {lower} | {e["end"] for e in blocks if e["end"] >= lower}
            end = min(
                start + task["duration"]
                for start in starts
                if all(start >= e["end"] or start + task["duration"] <= e["start"] for e in blocks)
            )
            if end > old["end"]:
                delayed.add(i)
        last[m] = finished[i] = end
    return delayed


def validate(s, events, plan, strategy, allow=True, *, blocked=None):
    tasks, before = s["tasks"], s["before"]
    errors, queues = [], defaultdict(list)

    def flag(key, task, reason):
        errors.append(dict(check=key, task=task, message=reason))

    try:
        check_events(s, events)
    except Problem as exc:
        flag("calendar", None, str(exc))
    blocked = {} if blocked is None else blocked
    try:
        check_policy(s, allow, blocked)
    except Problem as exc:
        flag("strategy", None, str(exc))
    if not isinstance(plan, dict) or set(plan) != set(tasks):
        flag("scope", None, "任务编号与当前快照不一致。")
    if strategy not in STRATEGIES or (strategy == "substitute" and not allow):
        flag("strategy", None, "未知或未经允许的策略。")
    if not errors:
        for i, row in plan.items():
            if not (
                type(row) is dict
                and set(row) == {"machine", "start", "end"}
                and type(row["machine"]) is str
                and type(row["start"]) is type(row["end"]) is int
                and 0 <= row["start"] < row["end"] <= 10**8
            ):
                flag("scope", i, "设备或整数时段格式不正确。")
    if not errors:
        moved, exposed = set(), set()
        last, residents = {}, {}
        for i in sorted(tasks, key=lambda x: (before[x]["start"], x)):
            t, p, old = tasks[i], plan[i], before[i]
            m, a, b = p["machine"], p["start"], p["end"]
            machine = s["machines"].get(m)
            origin = old["machine"]
            queues[m].append(i)
            if m in blocked.get(i, []):
                flag("strategy", i, f"本轮禁止将 {i} 改派至 {m}。")
            if t["protected"] and p != old:
                flag("protected", i, "已完成或在制任务被移动。")
            if b - a != t["duration"]:
                flag("duration", i, "工时与课程库不符。")
            if (
                not machine
                or m not in t["eligible"]
                or t["method"] not in machine["skills"]
                or (not t["protected"] and machine["status"] != "available")
            ):
                flag("eligibility", i, f"{m} 无资格或不可用。")
            if (
                a < t["release"]
                or (machine and a < machine["available"])
                or (not t["protected"] and a < s["as_of"])
            ):
                flag("release", i, "开工早于允许时刻。")
            direct = s["machines"][origin]["status"] != "available" and not t["protected"]
            for ev in events:
                if ev["kind"] == "material":
                    hit = i == ev["target"] and a < ev["end"]
                    original_hit = i == ev["target"] and old["start"] < ev["end"]
                else:
                    hit = m == ev["target"] and a < ev["end"] and b > ev["start"]
                    original_hit = (
                        origin == ev["target"] and old["start"] < ev["end"] and old["end"] > ev["start"]
                    )
                if hit:
                    flag("calendar", i, f"与 {ev['id']} 冲突。")
                direct |= original_hit
            for pre in t["after"]:
                if a < plan[pre]["end"]:
                    flag("precedence", i, f"未等待 {pre} 完工。")
            # Rebuild the propagation graph independently. A spare recipient's own
            # orders cannot be pushed out to make room for a transferred task.
            if direct or last.get(origin) in exposed or exposed.intersection(t["after"]):
                exposed.add(i)
            last[origin] = i
            if i not in exposed and p != old:
                flag("locality", i, "无关任务发生变化。")
            prior = residents.get(m)
            if m != origin:
                moved.add(i)
            else:
                prev = residents.get(m)
                if (prev and a < plan[prev]["end"]) or a < old["start"]:
                    flag("locality", i, "留在原设备的任务提前或相互逆序。")
                residents[m] = i
                if (
                    a > old["start"]
                    and not direct
                    and not (
                        (prev and plan[prev]["end"] > old["start"])
                        or any(plan[j]["end"] > old["start"] for j in t["after"])
                    )
                ):
                    flag("locality", i, "原时段仍可用，不应无故推迟。")
            if not t["protected"] and machine:
                lower = max(
                    [t["release"], s["as_of"], machine["available"]]
                    + [plan[pre]["end"] for pre in t["after"]]
                    + [e["end"] for e in events if e["target"] == i and e["kind"] == "material"]
                )
                busy = [(e["start"], e["end"]) for e in events if e["target"] == m]
                if m == origin:
                    lower = max(lower, old["start"], plan[prior]["end"] if prior else 0)
                else:
                    busy.extend(
                        (p2["start"], p2["end"]) for k, p2 in plan.items() if k != i and p2["machine"] == m
                    )
                # Exhaustively check the only possible left endpoints. Unlike
                # the repair algorithm, do not advance a cursor along the queue.
                points = {lower} | {v for _, v in busy if lower <= v < a}
                if any(
                    start < a and all(start >= v or start + t["duration"] <= u for u, v in busy)
                    for start in points
                ):
                    flag("earliest", i, "存在更早的完整加工窗口，当前偏移没有约束依据。")
        for m, ids in queues.items():
            for x, y in combinations(ids, 2):
                if max(plan[x]["start"], plan[y]["start"]) < min(plan[x]["end"], plan[y]["end"]):
                    flag("overlap", x, f"与 {y} 在 {m} 上重叠。")
        if moved:
            displaced = _displaced(s, events)
            if displaced is not None:
                for i in sorted(moved - displaced):
                    flag("locality", i, "原机保序试算未挤占该任务，不能仅因位于下游而换机。")
        if bool(moved) != (strategy == "substitute"):
            flag("strategy", None, "右移不得换机，设备替代必须有实际改派。")
    result = dict(
        valid=not errors,
        violations=errors,
        checks=list(CHECKS) if not errors else [],
        snapshot=s["digest"],
        calendar=sha(events),
        plan_sha256=sha(plan),
        strategy=strategy,
    )
    if not errors:
        if blocked:
            result["policy_sha256"] = sha([allow, blocked])
        result.update(assessment(s, plan))
    return result


def check_metadata(s, proposal):
    """Explanatory fields are separate from the schedule the validator inspected."""
    expected = {
        i: row["machine"]
        for i, row in proposal["plan"].items()
        if row["machine"] != s["before"][i]["machine"]
    }
    require(proposal.get("moves") == expected, "换机清单与实际设备安排不一致。")
    reasons = proposal.get("reasons")
    require(
        type(reasons) is dict
        and set(reasons) == set(s["tasks"])
        and all(
            type(v) is list and v and all(type(t) is str and t.strip() for t in v) for v in reasons.values()
        ),
        "工序调整依据不完整。",
    )


def check_trials(result):
    """Every compared plan must refer to a real, top-ranked successful validation."""
    trials = result.get("trials")
    require(type(trials) is list and trials, "缺少方案试算记录。")
    seen = set()
    for item in trials:
        require(
            type(item) is dict
            and item.get("strategy") in STRATEGIES
            and type(item.get("valid")) is bool
            and type(item.get("validation")) is int
            and type(item.get("generated")) is int
            and item["validation"] not in seen
            and 0 < item["generated"] < item["validation"] < result["comparison"] < result["verified"],
            "试算与校验编号不一致。",
        )
        seen.add(item["validation"])
    for key, candidate in result["candidates"].items():
        group = [t for t in trials if t["strategy"] == key]
        valid = [t for t in group if t["valid"]]
        require(
            candidate.get("evaluated") == len(group)
            and candidate.get("valid") is bool(valid)
            and key == candidate.get("strategy"),
            "候选数量或状态与试算记录不一致。",
        )
        if not valid:
            continue
        fields = ("generated", "validation", "plan_sha256", "metrics")
        require(
            any(all(t.get(k) == candidate.get(k) for k in fields) for t in valid)
            and score(candidate) == min(score(t) for t in valid),
            "候选与该策略最佳有效试算不一致。",
        )


def score(checked):
    require(checked.get("valid") is True, "未经验证的候选不得参与比较。")
    return tuple(checked["metrics"][k] for k in PRIORITY)


def compare(candidates):
    valid = [v for v in candidates.values() if v.get("valid") is True]
    require(valid, "没有经过验证的合法计划。请检查资源条件和异常时间。")
    ranked = sorted(valid, key=lambda v: (score(v), v["strategy"] != "right_shift"))
    key = "only"
    if len(ranked) > 1:
        key = next((k for k in PRIORITY if ranked[0]["metrics"][k] != ranked[1]["metrics"][k]), "tie")
    return dict(strategy=ranked[0]["strategy"], criterion=key, priority=list(PRIORITY))
