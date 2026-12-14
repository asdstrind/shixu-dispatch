"""Independent checks for manual branches. No scheduler, queue builder or model imports.

Physical feasibility is separate from a formal strategy's locality/optimality rules.
When given an edit, also prove its semantics by enumerating possible left endpoints
and comparing pairs in the pre-edit queue, independently of the editing algorithm.
"""

from __future__ import annotations

from copy import deepcopy
from itertools import combinations

from . import validator
from .base import KINDS, STATES, Problem, clock, require, sha, span

CHECKS = {
    key: validator.CHECKS[key]
    for key in (
        "scope",
        "protected",
        "duration",
        "eligibility",
        "release",
        "calendar",
        "overlap",
        "precedence",
    )
} | {
    "policy": ("换机权限", "D04"),
    "frozen": ("已推进的执行时段保持不变", "D09"),
    "edit": ("指定时刻、空档或联动范围与请求一致", "D19"),
}
MAX_MINUTE = 10**8  # Same range as validator.validate.


def check_move(s, move):
    require(
        type(move) is dict
        and set(move) == {"task", "machine", "start", "at", "method"}
        and type(move["task"]) is str
        and move["task"] in s["tasks"]
        and type(move["machine"]) is str
        and move["machine"]
        and type(move["method"]) is str
        and move["method"] in ("exact", "gap", "flow"),
        "请指定本场景中的一项任务、目标设备、开工时刻、推演时刻和调整方式。",
    )
    require(
        type(move["start"]) is type(move["at"]) is int
        and 0 <= move["start"] <= MAX_MINUTE
        and s["as_of"] <= move["at"] <= MAX_MINUTE,
        "开工与推演时刻须为整数分钟，推演时刻不得早于课程快照。",
    )


def _formed(s, plan):
    return (
        type(plan) is dict
        and plan.keys() == s["tasks"].keys()
        and all(
            type(p) is dict
            and set(p) == {"machine", "start", "end"}
            and type(p["machine"]) is str
            and type(p["start"]) is type(p["end"]) is int
            and 0 <= p["start"] < p["end"] <= MAX_MINUTE
            for p in plan.values()
        )
    )


def _verify_edit(s, events, plan, previous, move, flag):
    """Given a physically feasible plan, was it the move that the user requested?"""
    target, machine, at, start = (move[k] for k in ("task", "machine", "at", "start"))
    method = move["method"]
    incoming = previous[target]["machine"] != machine
    if plan[target]["machine"] != machine:
        flag("edit", target, f"{target} 未使用指定设备 {machine}。")

    def earlier(j, i):
        if incoming and target in (i, j):
            # Started residents cannot be displaced. On a tie the arrival precedes an unstarted resident.
            resident = j if i == target else i
            p = previous[resident]
            first = (
                s["tasks"][resident]["protected"]
                or (at > s["as_of"] and p["start"] <= at)
                or p["start"] < start
            )
            return first if i == target else not first
        return previous[j]["start"] < previous[i]["start"]

    for i, p in plan.items():
        t, old = s["tasks"][i], previous[i]
        if i != target and (method != "flow" or p["machine"] != old["machine"]):
            if p != old:
                flag("edit", i, f"{i} 的设备或时段在指定调整范围之外。")
            continue
        if method == "exact":
            if p["start"] != start:
                flag("edit", i, f"{i} 未按指定时刻 {clock(start)} 开工。")
            continue
        if t["protected"] or (at > s["as_of"] and old["start"] <= at):
            continue
        m = p["machine"]
        peers = [j for j, row in plan.items() if j != i and row["machine"] == m]
        blocks = [(e["start"], e["end"]) for e in events if e["kind"] != "material" and e["target"] == m]
        parents = list(t["after"])
        if method == "gap":
            blocks.extend((previous[j]["start"], previous[j]["end"]) for j in peers)
        else:
            parents.extend(j for j in peers if earlier(j, i))
        floor = max(
            [start if i == target else old["start"], at, t["release"], s["machines"][m]["available"]]
            + [plan[j]["end"] for j in parents]
            + [e["end"] for e in events if e["kind"] == "material" and e["target"] == i]
        )
        # A first feasible interval starts at the floor or immediately after a reservation.
        points = {floor} | {b for _, b in blocks if b >= floor}
        first = min(x for x in points if all(x >= b or x + t["duration"] <= a for a, b in blocks))
        if p["start"] != first:
            flag("edit", i, f"{i} 不符合所选调整方式，复核开工时刻应为 {clock(first)}。")


def validate(s, events, plan, *, allow=True, blocked=None, previous=None, at=None, move=None):
    """Recheck a complete sandbox plan and, optionally, its transition from an earlier branch."""
    if move is not None:
        check_move(s, move)
        require(previous is not None, "核对一次手动调整需要上一步计划。")
        if at is None:
            at = move["at"]
        require(at == move["at"], "调整与复核的推演时刻不一致。")
    at = s["as_of"] if at is None else at
    require(type(at) is int and s["as_of"] <= at <= MAX_MINUTE, "请核对推演时刻。")
    require(previous is not None or at == s["as_of"], "核对已执行时段需要上一步计划。")
    errors = []
    target = move["task"] if move else None

    def flag(key, task, message):
        errors.append(dict(check=key, task=task, message=message))

    blocked = {} if blocked is None else blocked
    try:
        validator.check_policy(s, allow, blocked)
    except Problem as exc:
        flag("policy", None, str(exc))
    try:
        validator.check_events(s, events)
    except Problem as exc:
        flag("calendar", None, str(exc))
    if not _formed(s, plan):
        flag("scope", None, "计划须完整覆盖本场景任务，设备和整数时段格式须与原计划一致。")
    if previous is not None and not errors:
        # A forged previous plan could otherwise move its own freeze boundary.
        # The previous step need only be physically sound; policy applies to the new one.
        prior = validate(s, events, previous)
        if not prior["valid"]:
            flag("scope", None, "上一步计划无法通过独立复核。" + prior["violations"][0]["message"])
    if not errors:
        for i, t in s["tasks"].items():
            p, original = plan[i], s["before"][i]
            m, a, b = p["machine"], p["start"], p["end"]
            machine = s["machines"].get(m)
            if t["protected"]:
                if p != original or target == i:
                    flag(
                        "protected",
                        i,
                        f"{i} 在快照中{STATES[t['state']]}，须保留 {original['machine']} {span(original)}。",
                    )
            elif at > s["as_of"] and previous[i]["start"] <= at:
                old = previous[i]
                if p != old or target == i:
                    status = "已完成" if old["end"] <= at else "加工中"
                    flag("frozen", i, f"推演到 {clock(at)} 时 {i} {status}，须保留 {old['machine']} {span(old)}。")
            elif a < at:
                key = "frozen" if at > s["as_of"] else "release"
                flag(key, i, f"{i} 的开工 {clock(a)} 早于调度时刻 {clock(at)}。")
            if b - a != t["duration"]:
                flag("duration", i, f"{i} 须连续加工 {t['duration']} 分钟，目前为 {b - a} 分钟。")
            if (
                not machine
                or m not in t["eligible"]
                or t["method"] not in machine["skills"]
                or (not t["protected"] and machine["status"] != "available")
            ):
                flag("eligibility", i, f"{m} 无资格或不可用，{i} 的课程候选为 {'、'.join(t['eligible'])}。")
            if m != original["machine"] and (not allow or m in blocked.get(i, ())):
                flag("policy", i, f"当前换机限制禁止将 {i} 从 {original['machine']} 改派到 {m}。")
            if a < t["release"]:
                flag("release", i, f"{i} 在 {clock(t['release'])} 才释放。")
            if machine and a < machine["available"]:
                flag("release", i, f"{m} 从 {clock(machine['available'])} 起可用。")
            for e in events:
                if e["kind"] == "material":
                    if i == e["target"] and a < e["end"]:
                        flag("calendar", i, f"{i} 待料至 {clock(e['end'])}，不能在 {clock(a)} 开工。")
                elif m == e["target"] and a < e["end"] and b > e["start"]:
                    flag("calendar", i, f"{i} {span(p)} 与 {m} 的{KINDS[e['kind']]} {span(e)} 冲突。")
            for j in t["after"]:
                if a < plan[j]["end"]:
                    flag("precedence", i, f"{i} 拟于 {clock(a)} 开工，前序 {j} 要到 {clock(plan[j]['end'])} 才完工。")
        for i, j in combinations(sorted(plan), 2):
            a, b = plan[i], plan[j]
            lo, hi = max(a["start"], b["start"]), min(a["end"], b["end"])
            if a["machine"] == b["machine"] and lo < hi:
                flag(
                    "overlap",
                    j if j == target else i,
                    f"{i} 与 {j} 在 {a['machine']} 的 {clock(lo)}–{clock(hi)} 重叠 {hi - lo} 分钟。",
                )
        if move is not None and not errors:
            _verify_edit(s, events, plan, previous, move, flag)

    result = dict(
        valid=not errors,
        violations=errors,
        checks=[key for key in CHECKS if key != "edit" or move is not None] if not errors else [],
        snapshot=s["digest"],
        calendar=sha(events),
        policy_sha256=sha([allow, blocked]),
        plan_sha256=sha(plan),
        plan=deepcopy(plan),
        at=at,
    )
    if previous is not None:
        result["previous_sha256"] = sha(previous)
    if move is not None:
        result["move_sha256"] = sha(move)
    if not errors:
        result.update(deepcopy(validator.assessment(s, plan)))
    return result
