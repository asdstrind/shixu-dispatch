"""One reversible what-if edit of a previously verified branch. No history writes."""

from __future__ import annotations

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from . import manual_checks, solver
from .base import KINDS, clock, require, span

METHODS = {"exact": "指定开工", "gap": "寻找空档", "flow": "联动顺延"}


def _queue_parents(plan, move, locked):
    """Retain each lane's sequence. Only an incoming task gets an insertion point."""
    target, machine = move["task"], move["machine"]
    changing = plan[target]["machine"] != machine
    rows = defaultdict(list)
    for i, p in plan.items():
        arriving = changing and i == target
        lane = machine if arriving else p["machine"]
        time = move["start"] if arriving else p["start"]
        rows[lane].append((i not in locked, time, not arriving, i))
    previous = {}
    for row in rows.values():
        tasks = [x[-1] for x in sorted(row)]
        previous.update(zip(tasks[1:], tasks[:-1], strict=True))
    return previous


def _place(s, events, plan, candidate, move, i, former):
    """Schedule one ready task at its first contiguous slot and record the binding constraints."""
    t, old = s["tasks"][i], plan[i]
    selected = i == move["task"]
    machine = move["machine"] if selected else old["machine"]
    request = move["start"] if selected else old["start"]
    constraints = [
        (move["at"], "推演时刻"),
        (t["release"], f"{i} 释放"),
        (s["machines"][machine]["available"], f"{machine} 可用"),
    ]
    constraints.extend((candidate[j]["end"], f"前序 {j} 完工") for j in t["after"])
    if former and former not in t["after"]:
        constraints.append((candidate[former]["end"], f"同机 {former} 完工"))
    reservations, labels = [], {}
    for e in events:
        if e["kind"] == "material":
            if e["target"] == i:
                constraints.append((e["end"], f"{i} 到料"))
        elif e["target"] == machine:
            token = ("calendar", e["id"])
            reservations.append((e["start"], e["end"], token))
            labels[token] = KINDS[e["kind"]]
    if move["method"] == "gap":
        for j, p in plan.items():
            if j != i and p["machine"] == machine:
                token = ("task", j)
                reservations.append((p["start"], p["end"], token))
                labels[token] = j
    earliest = max([request] + [value for value, _ in constraints])
    slot = solver.gap(reservations, earliest, t["duration"])
    candidate[i] = dict(machine=machine, start=slot["start"], end=slot["end"])
    reasons = []
    if selected:
        reasons.append(f"{METHODS[move['method']]}，要求 {machine} 不早于 {clock(request)} 开工。")
    if earliest > request:
        limits = "、".join(label for value, label in constraints if value == earliest)
        reasons.append(f"受{limits}限制，须等到 {clock(earliest)}。")
    for block in slot["blockers"]:
        if block["free"]:
            reasons.append(f"仅空闲 {block['free']} 分钟，整批需连续 {t['duration']} 分钟。")
        reasons.append(f"{machine} 需避开 {labels[block['id']]} {span(block)}。")
    return reasons


def edit(s, events, plan, move, *, allow=True, blocked=None):
    """Construct a candidate; return metrics only after independent physical and edit checks.

    exact changes one slot literally. gap reserves all other slots. flow recomputes
    the merged operation/machine DAG, never pulling unselected tasks to the left.
    """
    manual_checks.check_move(s, move)
    # Rights may have narrowed since the previous step. Check those on the new plan;
    # this lets a user move a transferred task back to its original machine.
    source = manual_checks.validate(s, events, plan)
    require(source["valid"], "请在有效的分支上调整。" + " ".join(v["message"] for v in source["violations"]))
    target, machine, start, at, method = (move[key] for key in ("task", "machine", "start", "at", "method"))
    locked = {
        i
        for i, p in plan.items()
        if s["tasks"][i]["protected"] or (at > s["as_of"] and p["start"] <= at)
    }
    candidate, steps, explanation = source["plan"], {}, []
    cycle = None
    if method == "exact" or target in locked or machine not in s["machines"]:
        candidate[target] = dict(machine=machine, start=start, end=start + s["tasks"][target]["duration"])
        explanation = [f"指定 {target} 在 {machine} 于 {clock(start)} 开工，其余任务不动。"]
        if candidate[target] != plan[target]:
            steps[target] = explanation
    elif method == "gap":
        explanation = _place(s, events, plan, candidate, move, target, None)
        if candidate[target] != plan[target]:
            steps[target] = explanation
    else:
        former = _queue_parents(plan, move, locked)
        parents = {
            i: sorted(set(t["after"]) | ({former[i]} if i in former else set()))
            for i, t in sorted(s["tasks"].items())
        }
        try:
            order = list(TopologicalSorter(parents).static_order())
        except CycleError as exc:
            cycle = "同机顺序与工序依赖形成循环，无法顺延。" + " → ".join(exc.args[1])
        else:
            for i in order:
                if i in locked:
                    continue
                why = _place(s, events, plan, candidate, move, i, former.get(i))
                if i == target:
                    explanation = why
                if candidate[i] != plan[i]:
                    steps[i] = why

    checked = manual_checks.validate(
        s, events, candidate, allow=allow, blocked=blocked, previous=plan, at=at, move=move
    )
    if cycle:
        # A cyclic graph has no valid output timestamps. Never return the input's KPIs as its result.
        checked["violations"].insert(0, dict(check="precedence", task=target, message=cycle))
        checked.update(valid=False, checks=[])
        for key in ("orders", "metrics", "on_time", "changes"):
            checked.pop(key, None)
    if checked["valid"]:
        checked["steps"] = steps
        checked["explanation"] = list(explanation)
    return checked
