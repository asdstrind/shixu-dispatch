"""A local, verified shift handover. Excludes prompts, endpoints and connection details."""

from . import headroom
from .agent import recheck
from .base import KINDS, STRATEGIES, clock, require, span


def build(record, strategy):
    r = record.get("result") or {}
    recheck(r)
    require(strategy in STRATEGIES and r["candidates"][strategy]["valid"], "请选择有效的调度方案。")
    s = r["snapshot"]
    c = r["candidates"][strategy]
    plan = c["plan"]
    m = c["metrics"]
    intent = r["intent"]
    rec = r["recommended"]
    selected = "推荐方案" if strategy == rec else "备选预览"
    mode = {"live": "真实模型", "offline": "离线试算", "replay": "实测回放"}[record["mode"]]
    kind = "假设试算" if intent.get("hypothetical") else "调度建议"
    limits = r.get("headroom", {}).get(strategy)
    if limits is None:
        limits = headroom.Sequence(s, intent["events"], c).limits()
    lines = [
        f"时序  /  {s['ref']} · {s['title']}  /  {clock(s['as_of'])} 快照",
        f"{kind} · {mode} · 仅供核对，未下发",
        f"{selected}　{STRATEGIES[strategy]}　｜　系统推荐　{STRATEGIES[rec]}",
        f"急单延期 {m['urgent_delay']} 分钟，延期 {m['late_orders']} 单，合计 {m['total_delay']} 分钟",
        f"变更 {m['task_changes']} 项，换机 {m['machine_changes']} 项，开工总偏移 {m['total_shift']} 分钟",
        "",
        "■ 现场条件",
    ]
    for event in sorted(intent["events"], key=lambda e: e["start"]):
        lines.append(f"{event['target']}  {KINDS[event['kind']]}  {span(event)}")
    if not intent["events"]:
        lines.append("没有登记的异常时段。")
    lines.append("换机范围　" + ("允许候选设备" if intent["allow"] else "仅用原设备"))
    for i, blocked in intent.get("blocked", {}).items():
        lines.append(f"{i} 排除 {'、'.join(blocked)}")
    lines.append("保持原状　" + "、".join(r["impact"]["protected"]))
    lines.extend(["", "■ 任务变更 · 按新开工顺序"])
    for i in sorted(c["changes"], key=lambda k: (plan[k]["start"], k)):
        old, new = s["before"][i], plan[i]
        lines.append(
            f"{i} / {s['tasks'][i]['order']}　{old['machine']} {span(old)} → {new['machine']} {span(new)}"
        )
    if not c["changes"]:
        lines.append("无变更。")
    lines.extend(["", "■ 开工关注 · 固定设备与队列，单项推迟不得增加任何订单延期"])
    for i, limit in sorted(limits["tasks"].items(), key=lambda p: (p[1]["minutes"], plan[p[0]]["start"])):
        lines.append(
            f"{i}  {plan[i]['machine']}　最迟 {clock(limit['latest'])}　余量 {limit['minutes']} 分钟"
            f"　越界影响 {'、'.join(limit['limiting'])}"
        )
    lines.extend(["", "■ 订单交付"])
    for j, row in sorted(c["orders"].items(), key=lambda p: (not p[1]["urgent"], -p[1]["delay"], p[0])):
        left = row["due"] - row["end"]
        state = f"延期 {-left} 分钟" if left < 0 else f"提前 {left} 分钟" if left else "压线按期"
        lines.append(
            f"{j}{' 急' if row['urgent'] else ''}　{clock(row['end'])} 完工 / {clock(row['due'])} 交期　{state}"
        )
    lines.extend(
        [
            "",
            "■ 核对依据",
            f"当前方案校验 #{c['validation']} · {len(c['checks'])} 项通过　推荐依据 {'、'.join(r['decision']['references'])}",
            f"原记录 {record['id']}",
            f"计划 SHA-256 {c['plan_sha256']}",
        ]
    )
    return dict(text="\r\n".join(lines) + "\r\n", strategy=strategy, plan_sha256=c["plan_sha256"])
