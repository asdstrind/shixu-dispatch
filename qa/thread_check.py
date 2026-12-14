"""Recheck the 99 original operator turns without loading third-party histories."""

import re

from qa.dialogue_cases import THREADS
from studio import VERSION
from studio.agent import recheck
from studio.base import require


def prompt(s, case):
    return case[0] or s["description"] + s["instruction"]


def operation(run):
    if run["status"] != "done":
        return run["status"]
    r = run["result"]
    if r["kind"] == "query":
        return "query"
    return ("if_" if r["intent"].get("hypothetical") else "") + r["recommended"]


def assert_turn(s, n, run, prior, previous, confirmed, *, version=VERSION):
    ref = s["ref"]
    case = THREADS[ref][n - 1]
    _, expected, *values = case
    require(run["text"] == prompt(s, case) and run["ref"] == ref, "问题或快照不匹配。")
    require(
        run["parent"] == (previous["id"] if previous else None)
        and run["session"] == (previous["session"] if previous else run["id"]),
        "父子链断开。",
    )
    require(operation(run) == expected, f"预期 {expected}，实际 {operation(run)}。")
    ctx = run["context"]
    if expected == "clarify":
        require(not run["result"] and all(k in run["message"] for k in values), "待确认原因不符。")
        require(
            {k: v for k, v in ctx.items() if k != "pending"}
            == {k: v for k, v in prior.items() if k != "pending"},
            "待确认改变了原有计划。",
        )
        return
    r = run["result"]
    require(r["snapshot"] == s, "对话中途更换了快照。")
    require(r["version"] == version, "不是正在验收的版本。")
    if expected == "query":
        answer = r["answer"]
        rendered = " ".join([answer["title"], *answer["lines"], *answer.get("proof", [])])
        missing = [
            k
            for k in values
            if not re.search((r"(?<!\d)" if k[0].isdigit() else "") + re.escape(k), rendered)
        ]
        require(not missing, "回答未覆盖 " + "、".join(missing))
        fields = ("snapshot", "events", "allow", "blocked", "goals", "last", "pending")
        require(all(ctx.get(k) == prior.get(k) for k in fields), "只读追问改写了调度条件。")
        require(answer.get("based_on") == prior.get("last"), "追问引用了错误的版本。")
        if answer.get("previous"):
            require(answer["previous"] == confirmed["result"]["revision"]["previous"], "跨版本引用不符。")
        if r["intent"].get("followup"):
            require(r["intent"]["followup"]["parent"] == run["parent"], "指代未引用直接上轮。")
        if (ref, n) in {("E01", 6), ("E05", 8), ("S1", 4)}:
            p = answer["projection"]
            require(
                (p["task"], p["minutes"])
                == {("E01", 6): ("A01T2", 16), ("E05", 8): ("C02T2", 10), ("S1", 4): ("T06", 10)}[ref, n],
                "工序或累计推迟时长不符。",
            )
        if ref == "E05" and n == 5:
            require("JC01" not in rendered and "JC03" not in rendered, "追问混入无关订单。")
        if ref == "E03" and n == 6:
            require(bool(ctx.get("pending")), "插入查询丢失了待补充的恢复时间。")
        return
    check = recheck(r)
    require(check["valid"] and check["recommended"] == r["recommended"], "调度独立验证不一致。")
    winner = r["candidates"][r["recommended"]]
    metrics = [
        winner["metrics"][k] for k in ("urgent_delay", "late_orders", "total_delay", "machine_changes")
    ]
    require(metrics == values, f"已验证指标 {metrics} 与 {values} 不符。")
    require(all(len(p["checks"]) == 11 for p in r["candidates"].values() if p["valid"]), "约束检查不完整。")
    if expected.startswith("if_"):
        require(ctx == prior and ctx.get("last") == confirmed["id"], "假设污染已确认版本。")
        if ref in ("S2", "E02", "E04"):
            require(not r["intent"]["allow"] and prior["allow"], "临时禁用换机没有隔离。")
    else:
        require(ctx["last"] == run["id"] and not ctx.get("pending"), "确认版本没有更新或仍有未决输入。")
    if confirmed:
        require(r["revision"]["previous"] == confirmed["id"], "比较基准不是上一版已确认计划。")
    if (ref, n) in {("S2", 6), ("E02", 4)}:
        require(
            ctx.get("blocked") == ({"T02": ["M02"]} if ref == "S2" else {"A02T1": ["M02"]}),
            "单项换机限制的范围不正确。",
        )
    if (ref, n) in {("S2", 8), ("E02", 9)}:
        require(not ctx.get("blocked") and ctx["allow"], "单项换机限制未解除。")
    if ref == "E03" and n >= 7:
        require(
            any(e["target"] == "M04" and e["end"] == 780 for e in ctx["events"]), "故障补全未关联原设备。"
        )
        require(
            any(e["target"] == "M05" and e["origin"] == "user" for e in ctx["events"]) == (n == 9),
            "外占追加与撤回不符。",
        )


def initial(s):
    return dict(snapshot=s["digest"], events=s["events"], allow=True)
