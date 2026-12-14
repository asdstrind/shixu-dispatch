"""Local repairs only. Produce complete proposals, never a recommendation."""

from __future__ import annotations

from collections import defaultdict
from itertools import permutations, product

from .base import KINDS, Problem, clock, require, span


def order(s):
    # Positive batch durations in a checked baseline give a topological order.
    return sorted(s["tasks"], key=lambda i: (s["before"][i]["start"], i))


def conflicts(s, events, i):
    p = s["before"][i]
    hits = [
        e["id"]
        for e in events
        if (
            e["target"] == i and e["end"] > p["start"]
            if e["kind"] == "material"
            else e["target"] == p["machine"] and max(p["start"], e["start"]) < min(p["end"], e["end"])
        )
    ]
    if s["machines"][p["machine"]]["status"] != "available" and not s["tasks"][i]["protected"]:
        hits.append("unavailable")
    return hits


def impact(s, events):
    direct, risk, links, last = {}, set(), [], {}
    for i in order(s):
        p, t = s["before"][i], s["tasks"][i]
        ids = conflicts(s, events, i)
        if ids:
            direct[i] = ids
            risk.add(i)
        for via, sources in (("dependency", t["after"]), ("queue", [last.get(p["machine"])])):
            for j in sources:
                if j in risk:
                    risk.add(i)
                    links.append({"from": j, "to": i, "via": via})
        last[p["machine"]] = i
    return dict(
        direct=direct,
        possible=sorted(risk - direct.keys()),
        links=links,
        protected=sorted(i for i, t in s["tasks"].items() if t["protected"]),
    )


def states(s, events):
    out, at = {}, s["as_of"]
    for m, machine in s["machines"].items():
        queue = [i for i in order(s) if s["before"][i]["machine"] == m]
        running = next((i for i in queue if s["tasks"][i]["state"] == "running"), None)
        active = [e for e in events if e["target"] == m and e["start"] <= at < e["end"]]
        status = (
            "unavailable"
            if machine["status"] != "available" or machine["available"] > at
            else active[0]["kind"]
            if active
            else "running"
            if running
            else "idle"
        )
        out[m] = dict(status=status, queue=queue, running=running, active=active)
    return out


def calendar(s, events, keep_all=False, skip=None):
    blocks = defaultdict(list)
    for e in events:
        if e["kind"] != "material":
            blocks[e["target"]].append((e["start"], e["end"], e["id"]))
    for i, p in s["before"].items():
        if i != skip and (s["tasks"][i]["protected"] or keep_all):
            blocks[p["machine"]].append((p["start"], p["end"], i))
    return blocks


def availability(s, events, plan, start=None, end=None):
    """Complement of machine reservations within a stated interval, no extra shifts assumed."""
    first = s["as_of"] if start is None else max(start, s["as_of"])
    last = end if end is not None else max(order["due"] for order in s["orders"].values())
    blocked = defaultdict(list)
    for row in plan.values():
        blocked[row["machine"]].append((row["start"], row["end"]))
    for e in events:
        if e["kind"] != "material":
            blocked[e["target"]].append((e["start"], e["end"]))
    calendar = {}
    for m, machine in s["machines"].items():
        windows = []
        if machine["status"] == "available":
            cursor = max(first, machine["available"])
            for a, b in sorted(blocked[m]):
                if cursor >= last:
                    break
                if a > cursor:
                    windows.append(dict(start=cursor, end=min(last, a)))
                cursor = max(cursor, b)
            if cursor < last:
                windows.append(dict(start=cursor, end=last))
        lengths = [w["end"] - w["start"] for w in windows]
        calendar[m] = dict(windows=windows, minutes=sum(lengths), longest=max(lengths, default=0))
    return dict(start=first, end=last, machines=calendar)


def gap(blocks, start, duration):
    """Find one continuous interval. Overlapping and nested blocks need no artificial padding."""
    waited = []
    for a, b, label in sorted(blocks):
        if start + duration <= a:
            break
        if b > start:
            waited.append({"id": label, "start": a, "end": b, "free": max(0, a - start)})
            start = b
    return dict(start=start, end=start + duration, blockers=waited)


def release(s, events, i):
    return max(
        [s["as_of"], s["tasks"][i]["release"]]
        + [e["end"] for e in events if e["target"] == i and e["kind"] == "material"]
    )


def eligible(s, i, blocked=None):
    t = s["tasks"][i]
    return [
        m
        for m in t["eligible"]
        if s["machines"][m]["status"] == "available"
        and t["method"] in s["machines"][m]["skills"]
        and m not in (blocked or {}).get(i, ())
    ]


def windows(s, events, allow=True, blocked=None):
    """Two distinct questions: optimistic lower bound and gap amidst existing reservations."""
    fixed, result = calendar(s, events), {}
    for i in order(s):
        t = s["tasks"][i]
        if t["protected"]:
            result[i] = dict(fixed=True, end=s["before"][i]["end"])
            continue
        full = calendar(s, events, True, i)
        prior = [result[j]["end"] for j in t["after"]]
        machines = [m for m in eligible(s, i, blocked) if allow or m == s["before"][i]["machine"]]
        if None in prior or not machines:
            result[i] = dict(fixed=False, end=None, options={}, reserved={}, reason="候选设备或前序不可用。")
            continue
        ready = release(s, events, i)
        earliest = max([ready, *prior])
        existing = max([earliest] + [s["before"][j]["end"] for j in t["after"]])

        def choices(blocks, earliest_start, t=t, machines=machines):
            return {
                m: gap(blocks[m], max(earliest_start, s["machines"][m]["available"]), t["duration"])
                for m in machines
            }

        options = choices(fixed, earliest)
        end = min(g["end"] for g in options.values())
        result[i] = dict(
            fixed=False,
            end=end,
            options=options,
            reserved=choices(full, existing),
            after=t["after"],
            ready=earliest,
            delay=max(0, end - s["orders"][t["order"]]["due"]),
        )
    return result


def lower_bounds(s, search, events=None):
    labels = (
        {e["id"]: KINDS[e["kind"]] for e in events if e["kind"] != "material"}
        if events is not None
        else {e["id"]: KINDS[e["kind"]] for e in s["events"]}
    )
    orders = {}
    for j, job in s["orders"].items():
        ids = [i for i, t in s["tasks"].items() if t["order"] == j]
        if any(search[i]["end"] is None for i in ids):
            orders[j] = {"end": None, "delay": None, "explanation": "无法确定可用设备或前序。"}
            continue
        i = max(ids, key=lambda k: search[k]["end"])
        end = search[i]["end"]
        chain, node = [], i
        while True:
            chain.append(node)
            parents = s["tasks"][node]["after"]
            if not parents:
                break
            node = max(parents, key=lambda k: search[k]["end"])
        steps = []
        for k in reversed(chain):
            opts = search[k].get("options", {})
            choices = []
            for m, g in opts.items():
                waits = []
                for b in g["blockers"]:
                    prefix = f"空档仅 {b['free']} 分钟，" if b["free"] else ""
                    subject = labels.get(b["id"])
                    block = subject + "至" if subject else b["id"] + " 加工至"
                    waits.append(f"{prefix}{block} {clock(b['end'])}")
                reason = "（" + "，".join(waits) + "）" if waits else ""
                choices.append(f"{m}{reason} 最早 {clock(g['end'])} 完工")
            if choices:
                steps.append(f"{k} 需连续 {s['tasks'][k]['duration']} 分钟，" + "，".join(choices))
        delay = max(0, end - job["due"])
        explanation = "。".join(steps)
        if delay:
            explanation += f"。忽略待加工任务间的竞争，{j} 仍至少晚 {delay} 分钟。"
        orders[j] = dict(end=end, delay=delay, chain=chain[::-1], explanation=explanation)
    return orders


def build(s, events, moves, incoming, reference=None):
    """Keep the original order on each source machine. Insert incoming work only in gaps."""
    before, tasks = s["before"], s["tasks"]
    blocks = calendar(s, events)
    plan = {i: dict(p) for i, p in before.items() if tasks[i]["protected"]}
    reasons, previous, queue = {}, {}, {}
    for i in order(s):
        m = before[i]["machine"]
        if i not in moves:
            if m in previous:
                queue[i] = previous[m]
            previous[m] = i
        if tasks[i]["protected"]:
            reasons[i] = ["已完成或执行中，锁定原时段。"]
    pending = [i for i in order(s) if i not in plan]
    transfer_order = list(incoming)
    by_id = {e["id"]: e for e in events}
    while pending:
        ready = [
            i
            for i in pending
            if all(j in plan for j in tasks[i]["after"]) and (i not in queue or queue[i] in plan)
        ]
        if not ready:
            raise Problem("设备保序与工序依赖出现循环。")
        # Place all currently schedulable residents before looking for gaps.
        residents = [i for i in ready if i not in moves]
        i = residents[0] if residents else next(k for k in transfer_order if k in ready)
        pending.remove(i)
        t, old = tasks[i], before[i]
        m = moves.get(i, old["machine"])
        if m not in eligible(s, i):
            return None
        why = []
        for event_id in conflicts(s, events, i):
            e = by_id.get(event_id)
            why.append(f"{e['target']} {span(e)} {KINDS[e['kind']]}。" if e else "原设备不可用。")
        a = max(release(s, events, i), s["machines"][m]["available"])
        for j in t["after"]:
            a = max(a, plan[j]["end"])
            if plan[j]["end"] > old["start"]:
                why.append(f"等待前序 {j} 于 {clock(plan[j]['end'])} 完工。")
        if i in moves:
            if not why and reference and i in reference["reasons"]:
                why += reference["reasons"][i]
            why.append(f"从 {old['machine']} 改派至获准的 {m}，保留接收设备已有安排。")
        else:
            a = max(a, old["start"])
            if i in queue:
                j = queue[i]
                if plan[j]["end"] > a:
                    a = plan[j]["end"]
                    why.append(f"原机保序，须等 {j} 于 {clock(a)} 结束。")
        reserved = [
            (before[j]["start"], before[j]["end"], j)
            for j in pending
            if i in moves and j not in moves and before[j]["machine"] == m
        ]
        window = gap(blocks[m] + reserved, a, t["duration"])
        for block in window["blockers"]:
            if block["id"] not in conflicts(s, events, i):
                why.append(f"{m} 需避开 {block['id']}（{span(block)}）。")
        p = dict(machine=m, start=window["start"], end=window["end"])
        plan[i] = p
        blocks[m].append((p["start"], p["end"], i))
        reasons[i] = why if p != old else ["原时段仍可用，维持不变。"]
    return dict(plan={i: plan[i] for i in sorted(plan)}, reasons=reasons, moves=dict(moves))


def propose(s, events, strategy, *, blocked=None):
    require(strategy in ("right_shift", "substitute"), "未知局部调整策略。")
    if strategy == "right_shift":
        trial = build(s, events, {}, [])
        return [trial] if trial else []
    # Only directly blocked tasks and actually displaced successors may be moved.
    reference = build(s, events, {}, [])
    affected = impact(s, events)
    exposed = set(affected["direct"]) | {
        i for i in affected["possible"] if reference and reference["plan"][i] != s["before"][i]
    }
    options = {}
    for i in sorted(exposed):
        options[i] = [m for m in eligible(s, i, blocked) if m != s["before"][i]["machine"]]
    ids = [i for i in options if options[i]]
    plans, seen = [], set()
    # The supplied scopes have at most two flexible operations. Explore every
    # nonempty subset, assignment and insertion order, including mixed repairs.
    require(len(ids) <= 6, "改派组合超出本课程快照的搜索范围。")
    for combo in product(*[[None, *options[i]] for i in ids]):
        moves = {i: m for i, m in zip(ids, combo, strict=True) if m}
        if not moves:
            continue
        for incoming in permutations(moves):
            proposal = build(s, events, moves, incoming, reference)
            if proposal:
                sig = tuple((p["machine"], p["start"]) for p in proposal["plan"].values())
                if sig not in seen:
                    seen.add(sig)
                    plans.append(proposal)
    return plans
