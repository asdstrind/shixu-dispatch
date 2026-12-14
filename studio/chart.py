"""Self-contained vector comparison of the checked plan and its source snapshot."""

from __future__ import annotations

from math import ceil
from xml.etree.ElementTree import Element, SubElement, tostring

from .agent import recheck
from .base import KINDS, METHODS, STATES, STRATEGIES, clock, span

INK = "#143638"
MUTED = "#516970"
LINE = "#dbe6e6"
GREEN = "#08796a"
ORANGE = "#ad4a1e"
MODES = dict(live="真实模型", offline="离线试算", replay="历史回放")
SWATCH = {
    "original": ("#f6f8f9", "#5b727b", "#94aab1"),
    "completed": ("#e4eaed", "#405964", "#d6e2e6"),
    "running": ("#127e73", "#ffffff", "#127e73"),
    "pending": ("#e1edff", "#1a55a1", "#d1e0f9"),
    "changed": ("#d3f4e5", "#086354", "#1b9881"),
    "fault": ("#ffe5dd", "#ab3519", "#f5bbab"),
    "busy": ("#f1e9ff", "#64419b", "#cdbced"),
    "maintenance": ("#fff1d2", "#924b06", "#edce8a"),
    "material": ("#fff1d2", "#924b06", "#edce8a"),
}


def add(root, tag, **attrs):
    return SubElement(
        root,
        tag,
        {k.replace("_", "-"): str(round(v, 2) if type(v) is float else v) for k, v in attrs.items()},
    )


def svg_plan(run):
    result = run.get("result") or {}
    recheck(result)
    s, old, events = result["snapshot"], result["before"], result["intent"]["events"]
    selected = result["candidates"][result["recommended"]]
    plan, changes = selected["plan"], selected["changes"]
    W, L, R = 1440, 244, 1370
    end = max(p["end"] for p in list(old.values()) + list(plan.values()) + events)
    end = max(end, max(o["due"] for o in s["orders"].values()))
    start = s["start"] // 60 * 60
    step = next(
        u
        for u in (60, 120, 180, 240, 360, 720, 1440, 2880, 5760, 11520)
        if (end - start) <= u * (13 if end < 1440 else 9)
    )
    finish = start + ceil((end - start) / step) * step

    def x(t):
        return L + (t - start) / (finish - start) * (R - L)

    # Group events into non-overlapping lanes. Long horizons retain exact intervals in the text below.
    rows = []
    y = 220
    for key in s["machines"]:
        lanes = []
        for e in sorted((e for e in events if e["target"] == key), key=lambda e: e["start"]):
            for lane in lanes:
                if lane[-1]["end"] <= e["start"]:
                    lane.append(e)
                    break
            else:
                lanes.append([e])
        h = 95 + len(lanes) * 25
        rows.append((key, y, h, lanes))
        y += h
    table_y = y + 54 + ceil(len(events) / 3) * 26
    height = table_y + 87 + len(plan) * 36 + 51
    root = Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=str(W),
        height=str(height),
        viewBox=f"0 0 {W} {height}",
        role="img",
    )
    add(root, "title").text = f"时序 · {s['ref']} · {STRATEGIES[selected['strategy']]} · 计划对照"
    add(root, "desc").text = result["explanation"]["summary"]
    scene = add(root, "g", font_family="Segoe UI, Microsoft YaHei, PingFang SC, sans-serif")

    def box(left, top, w, h, fill, radius=0, **attrs):
        return add(scene, "rect", x=left, y=top, width=w, height=h, rx=radius, fill=fill, **attrs)

    def label(left, top, content, size=15, color=INK, weight=400, anchor="start"):
        add(
            scene, "text", x=left, y=top, font_size=size, fill=color, font_weight=weight, text_anchor=anchor
        ).text = str(content)

    def line(x1, y1, x2, y2, color=LINE, **attrs):
        add(scene, "line", x1=x1, y1=y1, x2=x2, y2=y2, stroke=color, **attrs)

    box(0, 0, W, height, "#ffffff")
    box(0, 0, W, 111, "#073c39")
    box(49, 31, 5, 49, "#60dcbb", 2)
    label(73, 53, f"时序   /   {s['ref']}   {s['title'] or s['name']}", 26, "white", 650)
    label(
        73,
        81,
        f"{MODES[run['mode']]}    ·    {clock(s['as_of'])} 快照    ·    {len(s['machines'])} 台设备    ·    {len(plan)} 项任务",
        15,
        "#c4e5df",
    )
    designation = "假设试算   " if result["intent"].get("hypothetical") else "推荐   "
    label(1389, 51, designation + STRATEGIES[selected["strategy"]], 24, "white", 650, "end")
    label(1389, 81, result["explanation"]["summary"], 16, "#c4e5df", 400, "end")
    label(50, 154, "计划对照", 21, INK, 650)
    for i, (k, name) in enumerate(
        [
            ("original", "原计划"),
            ("completed", "已完成"),
            ("running", "执行中"),
            ("pending", "未开始"),
            ("changed", "已调整"),
            ("fault", "故障"),
            ("busy", "占用"),
        ]
    ):
        cx = 665 + 106 * i
        fill, _, stroke = SWATCH[k]
        box(cx, 141, 15, 13, fill, 3, stroke=stroke, stroke_dasharray="3 2" if k == "original" else "none")
        label(cx + 22, 153, name, 14, MUTED)
    box(46, 178, 1348, 42, "#f0f5f5", 6)
    label(64, 205, "设备与工序", 14, MUTED, 550)
    for n in range((finish - start) // step + 1):
        t = start + n * step
        label(x(t), 205, clock(t), 14, MUTED, 500, "end" if t == finish else "middle")
        line(x(t), 220, x(t), y, "#dde7e8", stroke_dasharray="3 4")
    now = x(s["as_of"])
    line(now, 220, now, y, GREEN, stroke_width=1.3)
    for key, top, h, lanes in rows:
        line(46, top + h, 1394, top + h)
        mid = top + h / 2
        label(64, mid - 1, key, 18, INK, 650)
        label(64, mid + 21, s["machines"][key]["name"], 14, MUTED)
        offset = top + 25 * len(lanes)
        label(210, offset + 32, "原", 14, MUTED, 500, "middle")
        label(210, offset + 70, "新", 14, GREEN, 600, "middle")

        def block(i, p, kind, baseline, bar_height, metadata, key=key):
            left = x(p["start"])
            width = max(1.0, x(p["end"]) - left - 2)
            fill, color, stroke = SWATCH[kind]
            rect = box(
                left + 1,
                baseline,
                width,
                bar_height,
                fill,
                min(5, width / 2),
                stroke=stroke,
                stroke_dasharray="4 3" if kind == "original" else "none",
                **metadata,
            )
            add(rect, "title").text = f"{key}  {i}  {span(p)}"
            full = f"{i}   {span(p)}"
            name = full if width > len(full) * 8.5 + 24 else i
            if width >= len(name) * (14 if kind in KINDS else 8) + 8:
                label(
                    left + 1 + width / 2,
                    baseline + bar_height / 2 + 4.8,
                    name,
                    13 if bar_height < 27 else 14,
                    color,
                    500 if kind == "original" else 600,
                    "middle",
                )

        for idx, lane in enumerate(lanes):
            for ev in lane:
                block(KINDS[ev["kind"]], ev, ev["kind"], top + 9 + idx * 25, 20, dict(data_event=ev["id"]))
        for i, p in old.items():
            if p["machine"] == key:
                block(i, p, "original", offset + 14, 25, dict(data_before=i))
        for i, p in plan.items():
            if p["machine"] == key:
                block(
                    i,
                    p,
                    "changed" if i in changes else s["tasks"][i]["state"],
                    offset + 47,
                    36,
                    dict(data_after=i),
                )
    for n, ev in enumerate(events):
        cx = 64 + n % 3 * 441
        label(
            cx,
            y + 31 + n // 3 * 26,
            f"{ev['target']}   {KINDS[ev['kind']]}   {span(ev)}",
            15,
            SWATCH[ev["kind"]][1],
            550,
        )
    label(50, table_y, "任务与交付", 21, INK, 650)
    label(
        1390,
        table_y,
        f"换机 {selected['metrics']['machine_changes']} 项     ·     总偏移 {selected['metrics']['total_shift']} 分钟",
        15,
        MUTED,
        500,
        "end",
    )
    box(46, table_y + 20, 1348, 37, "#f0f5f5", 6)
    columns = [64, 175, 282, 401, 722, 1049, 1211]
    for at, title in zip(
        columns,
        ("任务", "订单", "工序", "原设备与时段", "推荐设备与时段", "开工偏移", "订单交期 / 延期"),
        strict=True,
    ):
        label(at, table_y + 45, title, 14, MUTED, 550)
    for n, i in enumerate(sorted(old, key=lambda i: (old[i]["start"], i))):
        p, b, t = plan[i], old[i], s["tasks"][i]
        o = selected["orders"][t["order"]]
        delta = p["start"] - b["start"]
        values = (
            i,
            t["order"] + ("  急" if o["urgent"] else ""),
            METHODS[t["method"]],
            b["machine"] + "    " + span(b),
            p["machine"] + "    " + span(p),
            f"{delta:+d} 分" if delta else STATES[t["state"]] if t["protected"] else "无",
            clock(o["due"]) + ("   +" + str(o["delay"]) + " 分" if o["delay"] else "   按期"),
        )
        yy = table_y + 57 + n * 36
        if i in changes:
            box(46, yy, 1348, 36, "#f0fbf7")
        for j, (at, value) in enumerate(zip(columns, values, strict=True)):
            emphasize = j in (0, 4) and i in changes
            color = ORANGE if j == 6 and o["delay"] or j == 1 and o["urgent"] else GREEN if emphasize else INK
            label(at, yy + 24, value, 15, color, 600 if emphasize else 400)
        line(46, yy + 36, 1394, yy + 36)
    label(50, height - 30, "车间动态调度智能体   /   独立复核通过   ·   仅供调度评估", 14, MUTED)
    label(
        1392,
        height - 30,
        f"记录 {run['id'][:12]}    /    计划 SHA-256  {selected['plan_sha256'][:16]}…",
        14,
        MUTED,
        400,
        "end",
    )
    return tostring(root, encoding="utf-8", xml_declaration=True)
