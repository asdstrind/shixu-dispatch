"""Counterfactual repair times on one fixed course snapshot. No new orders or machine data."""

from __future__ import annotations

from copy import deepcopy

from . import language, solver, transfers, validator
from .base import STRATEGIES, Clarify, clock, require


def asked_event(s, intent):
    text = intent["text"]
    if not language.asks_recovery(text):
        return None
    subjects = set(intent["subjects"]) & s["machines"].keys()
    if "study_blocked" in intent:
        subjects &= {e["target"] for e in intent["events"] if e["kind"] == "fault"}
    possible = [
        e for e in intent["events"] if e["kind"] == "fault" and (not subjects or e["target"] in subjects)
    ]
    if len(possible) != 1:
        raise Clarify("请指定当前恰有一段故障的设备，或在已验证方案的恢复推演中选择故障。")
    return possible[0]["id"]


def permissions(intent):
    """A hypothetical policy never modifies the next turn's permissions."""
    if "study_blocked" in intent:
        return intent["study_allow"], intent["study_blocked"]
    allow = intent["allow"]
    if language.DENY.search(intent["text"]):
        allow = False
    elif language.PERMIT.search(intent["text"]):
        allow = True
    return allow, intent.get("blocked", {})


def _best(s, events, allow, stats, policy):
    """Recompute each proposal and discard failed checks before making any comparison."""
    candidates = {}
    for key in STRATEGIES:
        if key == "substitute" and not allow:
            continue
        trials = solver.propose(deepcopy(s), deepcopy(events), key, **deepcopy(policy))
        best_score = None
        for trial in trials:
            report = validator.validate(s, events, trial["plan"], key, allow, **policy)
            stats["checked"] += 1
            if not report["valid"]:
                stats["rejected"] += 1
                continue
            score = (validator.score(report), sorted(trial["moves"].items()))
            if best_score is None or score < best_score:
                candidates[key] = report
                best_score = score
    chosen = validator.compare(candidates)["strategy"]
    return chosen, candidates


def _ranges(points, predicate):
    rows = []
    for p in points:
        kind = predicate(p)
        if kind is None:
            continue
        if rows and rows[-1]["value"] == kind and rows[-1]["last"] + 1 == p["minute"]:
            rows[-1]["last"] = p["minute"]
        else:
            rows.append(dict(first=p["minute"], last=p["minute"], value=kind))
    return rows


def measure(s, events, allow, event_id, *, checkpoint=None, detail=False, blocked=None):
    blocked = {} if blocked is None else blocked
    validator.check_policy(s, allow, blocked)
    policy = {"blocked": blocked} if blocked else {}
    validator.check_events(s, events)
    original = next((e for e in events if e["kind"] == "fault" and e["id"] == event_id), None)
    require(original, "请选择当前方案中的设备故障。")
    start = original["start"] + 1
    stop = max(o["due"] for o in s["orders"].values())
    for e in events:
        if e["kind"] == "fault" and e["target"] == original["target"] and e["start"] > original["start"]:
            stop = min(stop, e["start"])
    require(start <= stop, "故障开始时间不早于最后交期，当前快照没有需要推演的恢复区间。")
    require(stop - start < 1440, "恢复推演仅支持课程生产日内的交期范围。")
    stats = dict(checked=0, rejected=0)
    points = []
    ontime = {order: [] for order in s["orders"]}
    for minute in range(start, stop + 1):
        if checkpoint:
            checkpoint()
        trial = [dict(e, end=minute) if e["id"] == event_id else dict(e) for e in events]
        validator.check_events(s, trial)
        key, plans = _best(s, trial, allow, stats, policy)
        metrics = {k: c["metrics"] for k, c in plans.items()}
        for order, row in plans[key]["orders"].items():
            if row["delay"] == 0:
                ontime[order].append(minute)
        points.append(dict(minute=minute, strategy=key, metrics=metrics))

    def all_ok(p):
        return p["metrics"][p["strategy"]]["late_orders"] == 0

    def urgent_ok(p):
        return p["metrics"][p["strategy"]]["urgent_delay"] == 0

    packet = dict(
        **policy,
        event=original,
        allow=allow,
        first=start,
        last=stop,
        count=len(points),
        **stats,
        all_on_time=_ranges(points, lambda p: True if all_ok(p) else None),
        urgent_on_time=_ranges(points, lambda p: True if urgent_ok(p) else None),
        strategies=_ranges(points, lambda p: p["strategy"]),
        risk=_ranges(points, lambda p: "safe" if all_ok(p) else "late" if urgent_ok(p) else "urgent"),
        orders={order: intervals[-1] if intervals else None for order, intervals in ontime.items()},
    )
    if detail:
        packet["points"] = points
    return packet


def explain(s, intent, study, last):
    def text(intervals):
        if not intervals:
            return "区间内没有满足条件的恢复时刻"
        limit = intervals[-1]["last"]
        if limit == study["last"]:
            return f"至测算上界 {clock(limit)} 仍能按期"
        return f"最迟可在 {clock(limit)} 恢复"

    event = study["event"]
    chosen = {i for i in intent["subjects"] if i in s["orders"]}
    chosen.update(s["tasks"][i]["order"] for i in intent["subjects"] if i in s["tasks"])
    lines = []
    for i in sorted(chosen):
        t = study["orders"][i]
        lines.append(
            f"{i} 在优先级比较后的方案中，" + (text([dict(last=t)]) if t else "区间内没有按期方案") + "。"
        )
    lines.append("所有订单按期，" + text(study["all_on_time"]) + "。")
    if any(o["priority"] == 1 for o in s["orders"].values()):
        lines.append("仅看急单，" + text(study["urgent_on_time"]) + "。")
    intervals = study["strategies"]
    if len(intervals) <= 5:
        lines.append(
            "，".join(f"{clock(p['first'])}–{clock(p['last'])} {STRATEGIES[p['value']]}" for p in intervals)
            + "。区间含两端的恢复时刻。"
        )
    lines.append(
        f"其余条件固定，{'允许' if study['allow'] else '禁止'}换机。已逐分钟测算 {study['count']} 个恢复时刻，检查 {study['checked']} 个局部方案，剔除 {study['rejected']} 个。"
    )
    if study.get("blocked"):
        lines.append("推演保留单项限制，" + transfers.summary(study["blocked"]) + "。")
    lines.append(
        f"这是本地条件推演，仅覆盖 {clock(study['first'])} 至 {clock(study['last'])}。当前恢复预测仍为 {clock(event['end'])}。"
    )
    return dict(title=event["target"] + " 恢复时间推演", lines=lines, based_on=last["id"] if last else None)
