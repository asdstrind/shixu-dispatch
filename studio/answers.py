"""User-facing statements are derived from receipts, never model-estimated timestamps."""

from __future__ import annotations

import re

from . import language, solver, transfers
from .base import KINDS, METHODS, STATES, STRATEGIES, clock, require, span
from .validator import LABELS

STATUS = dict(running="加工中", idle="空闲", unavailable="不可用", **KINDS)


def revision(last, winner):
    result = last["result"]
    old = result["candidates"][result["recommended"]]
    return dict(
        previous=last["id"],
        before=old["strategy"],
        after=winner["strategy"],
        metrics={
            k: dict(before=v, after=winner["metrics"][k], delta=winner["metrics"][k] - v)
            for k, v in old["metrics"].items()
        },
        changes={
            i: dict(before=p, after=winner["plan"][i])
            for i, p in old["plan"].items()
            if p != winner["plan"][i]
        },
    )


def describe(s, candidates, choice, impact, bounds):
    selected = candidates[choice["strategy"]]
    name = STRATEGIES[selected["strategy"]]
    metrics = selected["metrics"]
    changes = selected["changes"]
    reasons = []
    if not changes:
        headline = "原计划可继续执行"
    else:
        headline = f"建议采用{name}"
    if choice["criterion"] in LABELS:
        other = next(c for k, c in candidates.items() if k != selected["strategy"] and c["valid"])
        key = choice["criterion"]
        unit = (
            " 分钟"
            if key in ("urgent_delay", "total_delay", "total_shift")
            else " 单"
            if key == "late_orders"
            else " 项"
        )
        alt = STRATEGIES[other["strategy"]]
        if key == "machine_changes" and selected["on_time"] and other["on_time"]:
            reasons.append(f"两案均按期。按 D07 优先减少换机，{alt}需改派 {other['metrics'][key]} 项。")
        else:
            reasons.append(
                f"按 D07 比较{LABELS[key]}，{name}为 {metrics[key]}{unit}，{alt}为 {other['metrics'][key]}{unit}。"
            )
        for j, o in selected["orders"].items():
            a = other["orders"][j]["delay"]
            if a > o["delay"] and key != "urgent_delay":
                reasons.append(f"与{alt}相比，{j} 减少了 {a - o['delay']} 分钟延期。")
    elif choice["criterion"] == "only":
        reasons.extend(c["reason"] for c in candidates.values() if not c["valid"])
    else:
        reasons.append("评价指标相同，保留原设备顺序。")
    transfers = [
        f"{i} 调至 {r['after']['machine']}（{span(r['after'])}）"
        for i, r in changes.items()
        if r["reassigned"]
    ]
    if transfers:
        reasons.insert(0, "，".join(transfers) + "。")
    elif changes:
        reasons.insert(0, "保留原设备和队列顺序，顺延 " + "、".join(changes) + "。")
    else:
        reasons.insert(0, "没有异常与原定加工区间相交。")
    risk, proof = [], []
    for j, delivery in selected["orders"].items():
        if not delivery["delay"]:
            continue
        last = "、".join(delivery["last"])
        risk.append(
            f"{j}（{last}）于 {clock(delivery['end'])} 完工，交期 {clock(delivery['due'])}，"
            f"延期 {delivery['delay']} 分钟。"
        )
        if bounds[j]["delay"]:
            proof.append(bounds[j]["explanation"])
        else:
            proof.append(f"{j} 在本次局部调整中延期，当前下界不能证明所有方案都会延期。")
    if risk:
        summary = f"计划可执行，{metrics['late_orders']} 单延期，合计 {metrics['total_delay']} 分钟。"
    else:
        summary = f"{len(s['orders'])} 个订单全部按期，调整 {metrics['task_changes']} 项任务。"
    direct = list(impact["direct"])
    propagation = [i for i in changes if i not in direct]
    return dict(
        headline=headline,
        summary=summary,
        reasons=reasons,
        risks=risk,
        proof=proof,
        affected=direct,
        propagated=propagation,
        unchanged=[i for i in s["tasks"] if i not in changes],
        scope="仅在原计划上局部调整，未证明全局最优。",
    )


def _reservations(intent, plan, machine, skip=None):
    return sorted(
        [(p["start"], p["end"], i) for i, p in plan.items() if p["machine"] == machine and i != skip]
        + [(e["start"], e["end"], KINDS[e["kind"]]) for e in intent["events"] if e["target"] == machine]
    )


def _busy(calendar, a, b):
    return [f"{label} {clock(start)}–{clock(end)}" for start, end, label in calendar if a < end and start < b]


def _calendar_question(s, intent, plan, m, stamps):
    if not stamps or len(stamps) > 2:
        return []
    a = stamps[0]
    b = stamps[1] if len(stamps) == 2 else a + 1
    if b <= a:
        return ["区间终点应晚于起点，跨日时请标出次日。"]
    when = clock(a) if len(stamps) == 1 else f"{clock(a)}–{clock(b)}"
    reserved = _busy(_reservations(intent, plan, m), a, b)
    machine = s["machines"][m]
    if machine["status"] != "available" or machine["available"] > a:
        reserved.append("设备尚不可用")
    if reserved:
        return [f"{m} 在 {when} 受以下时段限制，" + "、".join(reserved) + "。"]
    return [f"{m} 在 {when} 没有已知占用。"]


def _idle_query(s, intent, plan, subjects, stamps, version):
    start = stamps[0] if stamps else s["as_of"]
    end = stamps[1] if len(stamps) == 2 else None
    data = solver.availability(s, intent["events"], plan, start, end)
    lengths = language.times(intent["text"])[1]
    if len(lengths) > 1 or len(stamps) > 2:
        return ["请指定一个时间段和一个所需的连续时长。"]
    if data["start"] >= data["end"]:
        return ["查询时段应在快照之后且结束晚于起点。超出最晚交期时请写明查询终点。"]
    duration = lengths[0] if lengths else 0
    if duration and re.search(r"(?<!不)(?:超过|大于|多于|长于)\s*\d", intent["text"]):
        duration += 1
    lines = [f"保留{version}队列与设备异常，统计 {span(data)} 的连续空档。"]
    for m in [i for i in subjects if i in s["machines"]] or s["machines"]:
        item = data["machines"][m]
        windows = [p for p in item["windows"] if p["end"] - p["start"] >= duration]
        if not windows:
            requirement = f"连续 {duration} 分钟的" if duration else ""
            lines.append(f"{m} 无{requirement}空档，最长可用 {item['longest']} 分钟。")
        else:
            ranges = "、".join(f"{span(p)}（{p['end'] - p['start']} 分钟）" for p in windows)
            note = f"可容纳连续 {duration} 分钟的时段" if duration else "空档"
            lines.append(f"{m} {note}为 {ranges}，最长 {item['longest']} 分钟。")
    lines.append("设备空档仅表示队列和日历未占用，改派还需检查工艺、物料与工序依赖。")
    return lines


def _task_question(s, intent, plan, i, windows, impact, stamps):
    """Explain one proposed start against a fixed reference queue. Never publish it as a candidate."""
    text = intent["text"]
    if not stamps or len(stamps) > 2 or re.search("交付|完工|做完|结束|完成|之前|以前|截至|最晚", text):
        return []
    if not (language.WINDOW_ASK.search(text) or re.search("能否|是否|可以|行吗|可否|呢", text)):
        return []
    task = s["tasks"][i]
    a = stamps[0]
    b = a + task["duration"]
    answers = []
    for m in [k for k in intent["subjects"] if k in s["machines"]] or [plan[i]["machine"]]:
        if task["protected"]:
            return [f"{i} 已完成或在制，锁定在 {plan[i]['machine']} 的原时段。"]
        if m not in solver.eligible(s, i):
            answers.append(f"{m} 不是 {i} 的可用候选设备。")
            continue
        reasons = []
        if len(stamps) == 2 and stamps[1] < b:
            reasons.append(f"所问时段不足连续 {task['duration']} 分钟")
        if m != s["before"][i]["machine"] and not intent["allow"]:
            reasons.append("本轮禁止换机")
        if m in intent.get("blocked", {}).get(i, []):
            reasons.append(f"本轮禁止 {i} 改派至 {m}")
        if (
            i not in impact["direct"]
            and i not in impact["possible"]
            and (m, a) != (plan[i]["machine"], plan[i]["start"])
        ):
            reasons.append("任务不在当前异常影响范围内")
        if m == s["before"][i]["machine"] and a < s["before"][i]["start"]:
            reasons.append("留在原设备的任务不能提前")
        ready = max(solver.release(s, intent["events"], i), s["machines"][m]["available"])
        if ready > a:
            reasons.append(f"释放或设备可用时间为 {clock(ready)}")
        for j in task["after"]:
            if plan[j]["end"] > a:
                reasons.append(f"前序 {j} 到 {clock(plan[j]['end'])} 才完成")
        for j, other in s["tasks"].items():
            if i in other["after"] and b > plan[j]["start"]:
                reasons.append(f"需要顺延后序 {j}")
        reasons.extend(_busy(_reservations(intent, plan, m, i), a, b))
        if not windows[i]["options"] or windows[i]["ready"] > a:
            reasons.append("考虑上游异常后，无法保证前序及时完工")
        interval = f"{i} 在 {m} 从 {clock(a)} 开工，需连续加工至 {clock(b)}。"
        if reasons:
            answers.append(interval + "保留其余时段时不可行，" + "、".join(reasons) + "。")
        else:
            answers.append(interval + "该时段未发现直接冲突，完整方案仍需经过调度验证。")
    return answers


def strategy_review(last):
    """Explain the deciding criterion and the trade-off from the checked pair."""
    if not last:
        return dict(
            title="右移和换机怎么选",
            lines=[
                "右移保留原设备和队列顺序。换机把符合条件的受影响任务改派到其他设备。",
                "按 D07，先保急单和交期，再少换机、少偏移。当前对话还没有推荐计划，可以先比较当前异常下的两种策略。",
            ],
            based_on=None,
        )
    result = last["result"]
    plans = result["candidates"]
    selected = result["recommended"]
    key = result["decision"]["criterion"]
    best = plans[selected]
    other = next(p for method, p in plans.items() if method != selected)
    terms = {"right_shift": "右移", "substitute": "换机"}
    winner, alternative = terms[selected], terms[other["strategy"]]

    def reply(title, lines):
        return dict(title=title, lines=lines, based_on=last["id"])

    if not other["valid"]:
        return reply(f"只有{winner}方案通过验证", [other["reason"], result["explanation"]["summary"]])
    if key == "tie":
        return reply("两种方案的指标相同", ["两种方案均通过验证。各项指标相同，保留原设备和原机队列顺序。"])

    a, b = best["metrics"], other["metrics"]
    gap = b[key] - a[key]
    if key == "machine_changes":
        title = (
            ("同样按期，右移不用换机" if best["on_time"] else "延期相同，右移不用换机")
            if not a[key]
            else f"{winner}少换机 {gap} 项"
        )
        delivery = (
            f"两种方案都能让 {len(best['orders'])} 个订单按期交付。"
            if best["on_time"]
            else f"两种方案的急单延期相同，均有 {a['late_orders']} 单延期，合计 {a['total_delay']} 分钟。"
        )
        lines = [delivery + "按 D07，交付表现相同时，先比较换机数量，再比较开工偏移。"]
    elif key in ("urgent_delay", "late_orders", "total_delay"):
        title = {
            "urgent_delay": f"{winner}让急单少延期 {gap} 分钟",
            "late_orders": f"{winner}能少 {gap} 单延期",
            "total_delay": f"{winner}让总延期减少 {gap} 分钟",
        }[key]
        unit = "单" if key == "late_orders" else "分钟"
        lines = [
            f"按 D07，急单和交期优先于减少换机。{LABELS[key]}方面，{winner}为 {a[key]} {unit}，{alternative}为 {b[key]} {unit}。"
        ]
        for job, o in best["orders"].items():
            alt = other["orders"][job]
            if o["delay"] != alt["delay"]:
                lines.append(
                    f"{job} 交期 {clock(o['due'])}。{winner}在 {clock(o['end'])} 完工，{alternative}在 {clock(alt['end'])} 完工。"
                )
    else:
        unit = "分钟" if key == "total_shift" else "项"
        title = f"{winner}的{LABELS[key]}少 {gap} {unit}"
        lines = [
            f"按 D07 逐项比较，前面的指标相同。{LABELS[key]}分别是{winner} {a[key]} {unit}、{alternative} {b[key]} {unit}。"
        ]

    shift, swap = plans["right_shift"], plans["substitute"]
    for task in sorted(swap["moves"]):
        stay, move = shift["plan"][task], swap["plan"][task]
        lines.append(
            f"{task} 右移后留在 {stay['machine']}，{clock(stay['start'])} 开工。换机后转到 {move['machine']}，{clock(move['start'])} 开工。"
        )

    def cost(name, p):
        metrics = p["metrics"]
        return f"{name}调整 {metrics['task_changes']} 项任务，开工总偏移 {metrics['total_shift']} 分钟"

    lines.append(cost("右移", shift) + "。" + cost("换机", swap) + "。")
    return reply(title, lines)


def delivery_check(s, intent, bounds, last=None, *, windows=None):
    """A lower bound can prove lateness. It cannot promise a feasible on-time schedule."""
    targets = set(intent["subjects"]) & s["orders"].keys()
    targets.update(s["tasks"][i]["order"] for i in intent["subjects"] if i in s["tasks"])
    if not targets and "急" in intent["text"]:
        targets = {j for j, o in s["orders"].items() if o["priority"] == 1}
    result = last["result"] if last else None
    winner = result["candidates"][result["recommended"]] if result else None
    lines, proof = [], []
    for j in sorted(targets or s["orders"], key=lambda k: (s["orders"][k]["priority"], k)):
        due, bound = s["orders"][j]["due"], bounds[j]
        if bound["delay"]:
            if windows and intent.get("obstacle"):
                affected = next(
                    (i for i in bound["chain"] if windows[i]["end"] > due and windows[i].get("options")), None
                )
                if affected:
                    t = s["tasks"][affected]
                    starts = "、".join(
                        f"{m} 最早 {clock(g['start'])}" for m, g in windows[affected]["options"].items()
                    )
                    lines.append(
                        f"{j} 的 {affected} 需连续{METHODS[t['method']]} {t['duration']} 分钟。{starts} 可开工，这道工序最早 {clock(windows[affected]['end'])} 完成，已经超过交期。"
                    )
            lines.append(
                f"{j} 无法按期。交期 {clock(due)}，即使忽略待加工任务之间的竞争，"
                f"也不早于 {clock(bound['end'])} 完工，至少晚 {bound['delay']} 分钟。"
            )
            proof.append(bound["explanation"])
        if winner:
            item = winner["orders"][j]
            if bound["delay"] and item["end"] == bound["end"]:
                lines.append(f"上轮推荐已达到 {j} 的完工下界。")
                continue
            status = f"延期 {item['delay']} 分钟" if item["delay"] else "按期"
            lines.append(f"上轮推荐中 {j} 于 {clock(item['end'])} 完工，交期 {clock(due)}，{status}。")
        elif bound["end"] is None:
            lines.append(f"{j} 交期 {clock(due)}，当前没有可核实的完工下界。")
        elif not bound["delay"]:
            lines.append(f"{j} 交期 {clock(due)}，完工下界 {clock(bound['end'])}。仅凭下界无法确认按期。")
    if not winner:
        lines.append("本次只核对交期。要落实各工序的设备和时段，请比较调整方案。")
    if not intent["allow"]:
        lines.append("按当前要求，禁止换机。")
    if intent.get("blocked"):
        lines.append("保留单项限制，" + transfers.summary(intent["blocked"]) + "。")
    return dict(
        title="交期受阻原因" if intent.get("obstacle") and proof else "交期核对",
        lines=lines,
        proof=proof,
        based_on=last["id"] if last else None,
        delivery_check=True,
    )


def _difference(delta):
    if not delta:
        return "完工时间不变"
    return ("晚" if delta > 0 else "早") + f" {abs(delta)} 分钟"


def plan_review(s, intent, last):
    """Compare actual checked rows. The competing strategy and earlier revision are distinct."""
    require(last, "请先完成调度，再比较已验证的计划。")
    result = last["result"]
    plans = result["candidates"]
    selected = plans[result["recommended"]]
    subjects = intent["subjects"]
    jobs = set(subjects) & s["orders"].keys()
    jobs.update(s["tasks"][i]["order"] for i in subjects if i in s["tasks"])
    if not jobs and "急" in intent["text"]:
        jobs = {k for k, v in selected["orders"].items() if v["urgent"]}
    lines = []
    reply = dict(based_on=last["id"], lines=lines, review=intent["review"])
    if intent["review"] == "delay_total":
        late = [(i, v) for i, v in selected["orders"].items() if v["delay"] and (not jobs or i in jobs)]
        for i, o in sorted(late):
            lines.append(
                f"{i} 交期 {clock(o['due'])}，推荐方案 {clock(o['end'])} 完工，晚 {o['delay']} 分钟。"
            )
        if not lines:
            lines.append("所查订单均可按期完成。")
        return dict(reply, title=f"{len(late)} 单延期，合计 {sum(o['delay'] for _, o in late)} 分钟")
    if intent["review"] == "alternatives":
        invalid = [v for v in plans.values() if not v["valid"]]
        if invalid:
            lines.append(invalid[0]["reason"])
            return dict(reply, title="当前仅一套方案通过验证，无法计算两案差值")
        for i in sorted(jobs or selected["orders"]):
            shift, swap = (plans[k]["orders"][i] for k in ("right_shift", "substitute"))
            delta = swap["end"] - shift["end"]
            comparison = "换机与右移同一时刻完工" if not delta else "换机比右移" + _difference(delta)
            lines.append(
                f"{i} 右移 {clock(shift['end'])} 完工，换机 {clock(swap['end'])} 完工。{comparison}。"
            )
        lines.append("当前推荐" + STRATEGIES[selected["strategy"]] + "，本轮只比较已验证结果。")
        return dict(reply, title="两案交付对比")
    change = result.get("revision")
    if not change:
        lines.append("当前分支尚未形成第二版已确认方案。假设试算不更新正式版本。")
        return dict(reply, title="没有可比较的上一版")
    before = selected["plan"].copy()
    tasks = set(subjects) & s["tasks"].keys()
    for i, pair in sorted(change["changes"].items()):
        require(pair["after"] == selected["plan"][i], "变更明细与已验证计划不符。")
        before[i] = pair["before"]
        if (tasks and i not in tasks) or (jobs and s["tasks"][i]["order"] not in jobs):
            continue
        a, b = pair["before"], pair["after"]
        lines.append(f"{i} 从 {a['machine']} {span(a)} 改为 {b['machine']} {span(b)}。")
    orders = []
    for j in sorted(jobs or selected["orders"]):
        old = max(before[i]["end"] for i, t in s["tasks"].items() if t["order"] == j)
        end = selected["orders"][j]["end"]
        if end != old or jobs:
            orders.append(f"{j} 上一版 {clock(old)} 完工，当前 {clock(end)} 完工，{_difference(end - old)}。")
    if not lines:
        lines.append("所查范围内的加工设备和时段保持不变。")
    if not orders:
        orders.append("所有订单完工时间均未改变。")
    return dict(reply, title="与上一版已确认方案对比", previous=change["previous"], lines=orders + lines)


def inquiry(s, intent, state, impact, windows, last=None, docs=None, *, legacy=False):
    if intent.get("review"):
        return plan_review(s, intent, last)
    if intent.get("locked_task"):
        i = intent["locked_task"]
        p = s["before"][i]
        return dict(
            title=f"{i} 不能改派",
            lines=[
                f"按 D01，{i} {STATES[s['tasks'][i]['state']]}，锁定在 {p['machine']} 的 {span(p)}，原设备和时段必须保留。"
            ],
            based_on=last["id"] if last else None,
        )
    if intent.get("strategy_review"):
        return strategy_review(last)
    topic = intent["topic"]
    subjects = intent["subjects"]
    result = last["result"] if last else None
    original = any(k in intent["text"] for k in ("原计划", "调整前", "原先", "原来"))
    if not legacy and re.search(r"(?:原来|原先|之前|上次|上轮|上一轮)(?:的)?(?:推荐|建议)", intent["text"]):
        original = False
    selected = result["candidates"][result["recommended"]] if result and not original else None
    plan = selected["plan"] if selected else s["before"]
    version = "上轮推荐" if selected else "原计划"
    prefix, lines = "", []
    stamps = [x[2] for x in language.times(intent["text"])[0]]
    if topic == "why":
        if not result:
            lines = ["这条对话里还没有推荐计划。可先要求比较当前异常的两种策略。"]
        else:
            e = result["explanation"]
            lines = [e["headline"] + "。" + e["summary"], *e["reasons"], *e["risks"], *e["proof"]]
            prefix = "上轮推荐依据"
    elif topic == "rules":
        prefix = "调度知识"
        for doc in (docs or [])[:3]:
            body = doc["body"]
            rule = next(
                (line.split("规则内容：", 1)[-1] for line in body.splitlines() if "规则内容：" in line),
                next((line.replace("*", "") for line in body.splitlines() if "策略选择原因" in line), ""),
            )
            lines.append(f"{doc['id']} · {doc['title']}。{rule}")
        if not lines:
            lines.append("第三题知识库中没有找到足够依据。可以换一个调度问题或按规则编号检索。")
    elif topic == "impact":
        prefix = "影响范围"
        lines.append(
            "直接冲突任务为 " + "、".join(impact["direct"]) + "。" if impact["direct"] else "未发现直接冲突。"
        )
        if impact["possible"]:
            lines.append("需要核对的后续任务有 " + "、".join(impact["possible"]) + "，实际变更以试算为准。")
        if selected:
            lines.append("上轮推荐实际变更 " + ("、".join(selected["changes"]) or "无") + "。")
    elif (
        not legacy
        and topic == "machines"
        and language.IDLE_ASK.search(intent["text"])
        and (
            len(stamps) != 1
            or re.search("多久|多长|分钟|小时|之后|以后|起|连续|空档|空挡|空窗|空余", intent["text"])
        )
    ):
        prefix = version + "设备空档"
        if len(stamps) == 2:
            for m in [k for k in subjects if k in s["machines"]]:
                lines.extend(_calendar_question(s, intent, plan, m, stamps))
        lines.extend(_idle_query(s, intent, plan, subjects, stamps, version))
    elif topic == "machines":
        prefix = "设备与队列" if legacy else version + "设备与队列"
        for m in [i for i in subjects if i in s["machines"]] or s["machines"]:
            machine = state[m]
            lines.extend(_calendar_question(s, intent, plan, m, stamps))
            queue = sorted((i for i, p in plan.items() if p["machine"] == m), key=lambda i: plan[i]["start"])
            label = STATUS[machine["status"]]
            if machine["running"]:
                i = machine["running"]
                label += f"，{i} 执行至 {clock(plan[i]['end'])}"
            lines.append(f"{m} {s['machines'][m]['name']} 在 {clock(s['as_of'])} {label}。")
            events = [KINDS[e["kind"]] + " " + span(e) for e in intent["events"] if e["target"] == m]
            if events:
                lines.append("，".join(events) + "。")
            lines.append(
                version + "队列为 " + (" → ".join(f"{i} {span(plan[i])}" for i in queue) or "空") + "。"
            )
            horizon = max(s["as_of"], s["machines"][m]["available"])
            for a, b in sorted(
                [(plan[i]["start"], plan[i]["end"]) for i in queue]
                + [(e["start"], e["end"]) for e in intent["events"] if e["target"] == m]
            ):
                if a <= horizon:
                    horizon = max(horizon, b)
            lines.append(f"按该队列，{clock(horizon)} 起有空档。")
    elif topic == "orders":
        dates = intent.get("delivery") == "date"
        prefix = "订单交期" if dates else version + "交付"
        orders = {s["tasks"][i]["order"] for i in subjects if i in s["tasks"]}
        orders |= set(subjects) & s["orders"].keys()
        if not orders and "急" in intent["text"]:
            orders = {i for i, o in s["orders"].items() if o["priority"] == 1}
        for j in sorted(orders or s["orders"]):
            o = s["orders"][j]
            if dates:
                lines.append(f"{j} {o['name']}，交期 {clock(o['due'])}。")
                continue
            tasks = sorted(
                (i for i, t in s["tasks"].items() if t["order"] == j), key=lambda i: plan[i]["start"]
            )
            end = max(plan[i]["end"] for i in tasks)
            status = f"延期 {end - o['due']} 分钟" if end > o["due"] else "按期"
            lines.append(
                f"{j} {o['name']}（{' → '.join(tasks)}）预计 {clock(end)} 完工，"
                f"交期 {clock(o['due'])}，{status}。"
            )
        if not selected and not dates:
            lines.append("以上是异常前的原计划，需试算才能确定异常后的交付风险。")
    else:
        prefix = version + "任务"
        chosen = [i for i in subjects if i in s["tasks"]]
        if language.CHANGE_ASK.search(intent["text"]):
            chosen = chosen or list(impact["direct"])
            if not intent["allow"]:
                lines.append("当前要求禁止换机。如需恢复比较，请明确允许换机。")
            else:
                lines.append("可用候选要能容纳完整工时。是否值得换机，还需对比两种策略的交付和改动。")
        if not chosen and "急" in intent["text"]:
            chosen = [i for i, t in s["tasks"].items() if s["orders"][t["order"]]["priority"] == 1]
        if not chosen and set(subjects) & s["machines"].keys():
            chosen = [i for i, p in plan.items() if p["machine"] in subjects]
        for i in chosen or s["tasks"]:
            t, p = s["tasks"][i], plan[i]
            if i in subjects:
                lines.extend(_task_question(s, intent, plan, i, windows, impact, stamps))
            lines.append(
                f"{i} · {t['order']} {METHODS[t['method']]}，{p['machine']} {span(p)}，{STATES[t['state']]}。"
            )
            if i in chosen:
                lines.append(
                    f"整批 {t['duration']} 分钟，前序 {'、'.join(t['after']) or '无'}，候选 {'、'.join(t['eligible'])}。"
                )
                if not legacy and re.search("后序|后续|后继|下道|下一|之后|依赖|工序链|前后", intent["text"]):
                    following = [j for j, row in s["tasks"].items() if i in row["after"]]
                    lines.append(f"{i} 的直接后序为 " + ("、".join(following) or "无") + "。")
                if not windows[i]["fixed"]:
                    lines.append(
                        (
                            "保留其他原时段可用的首个窗口为 "
                            + "，".join(m + " " + span(w) for m, w in windows[i]["reserved"].items())
                            + "。"
                        )
                        if windows[i]["reserved"]
                        else "候选设备或前序不可用，暂时无法给出加工窗口。"
                    )
                    if windows[i]["end"] is not None:
                        lines.append(f"放宽待加工任务竞争，完工不早于 {clock(windows[i]['end'])}。")
    if intent.get("blocked") and topic != "rules":
        lines.append("本轮保留单项限制，" + transfers.summary(intent["blocked"]) + "。")
    return dict(title=prefix or "推荐依据", lines=lines, based_on=last["id"] if result else None)
