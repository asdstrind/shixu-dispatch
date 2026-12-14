"""Resolve a short follow-up against its own branch. An inspection never commits a plan."""

from __future__ import annotations

import re

from . import VERSION, language
from .base import Clarify

HISTORICAL = {"4.0.0", "4.1.0", "4.1.1", "4.2.0", "4.2.1"}
_RELEASE = re.compile(r"(?:解除|取消|放开|清除)(?:这|该|刚才的|上面那)(?:一?项|个|条)?(?:换机)?限制")
_SHIFT = re.compile(
    r"(?:再|再多|额外)(?:晚|推迟|延迟|延后)(?:开工|开始)?(\d+)(?:分钟?|个?小时)(?:呢|会怎样|会怎么样|有什么影响|行吗)?[?。!]*$"
)
_FOLLOW_START = re.compile(
    r"开工余量|开工裕量|最迟.{0,9}(?:开工|开始)|最晚.{0,9}(?:开工|开始)|(?:晚|推迟|延后|延迟)(?:开工|开始)|开工.{0,3}(?:晚|推迟|延后)"
)
_MOVE = re.compile(r"改派|换到|换机|挪动|挪到|调至|调到|转到|移到|转移")
_PLAN_EDIT = re.compile(
    r"重排|重算|重新|再算|再排|再比较|调整到|更正|修改|撤销|撤回|解除|取消|延长到|提前到|推迟到|改为|改到|生成|试算|推演|新增"
)
_POLICY = re.compile(r"禁止|不许|不准|不允许|不让|只允许|只用原|不要换|仅允许|只在原|不能换机")


def _anchor(previous, context, s):
    """Only a completed, read-only direct parent can supply an omitted projection task."""
    if not previous or previous["status"] != "done" or previous["ref"] != s["ref"]:
        return {}
    r = previous["result"]
    if (
        r["kind"] != "query"
        or r["snapshot"]["digest"] != s["digest"]
        or r["answer"].get("based_on") != context.get("last")
    ):
        return {}
    f = r["intent"]
    return dict(parent=previous["id"], subjects=f["subjects"], spec=f.get("headroom") or {})


def _unbind(context):
    blocked = context.get("blocked", {})
    targets = [(task, m) for task in blocked for m in blocked[task]]
    global_ban = not context.get("allow", True)
    if len(targets) + int(global_ban) != 1:
        raise Clarify("没有唯一可解除的换机限制。请明确任务和备选设备，或说明要恢复全局换机权限。")
    if global_ban:
        return "允许换机"
    task, machine = targets[0]
    return f"解除{task}改派至{machine}限制"


def _project(s, raw, q, ids, anchor):
    """Retain the named task, choice and explicitly entered duration, never the UI's boundary example."""
    spec = anchor.get("spec", {})
    prior_tasks = [i for i in anchor.get("subjects", []) if i in s["tasks"]]
    prior = spec.get("task") or (prior_tasks[0] if len(prior_tasks) == 1 else None)
    explicit = [i for i in ids if i in s["tasks"]]
    # A previous duration is added only when the user explicitly says "再晚".
    more = _SHIFT.fullmatch(q)
    if more:
        if not prior or spec.get("minutes") is None:
            raise Clarify("请明确要推演的任务和累计晚开工的分钟数。")
        _, durations = language.times(re.sub(r"(?<=\d)分(?!钟)", "分钟", q))
        if len(durations) != 1:
            raise Clarify("请明确追加的分钟数。")
        total = spec["minutes"] + durations[0]
        if total > 30 * 1440:
            raise Clarify("累计推迟时长超出 30 天，请检查分钟数。")
        return (
            f"{prior} 晚开工 {total} 分钟会怎样？",
            f"沿用 {prior}，上次 {spec['minutes']} 分钟加本轮 {durations[0]} 分钟，共 {total} 分钟。",
        )
    if not _FOLLOW_START.search(q) or explicit or language.TIME.search(q) or set(ids) & s["machines"].keys():
        return raw, ""
    if (
        language.kind_of(q)
        or language.RESUME.search(q)
        or _POLICY.search(q)
        or language.PERMIT.search(q)
        or _PLAN_EDIT.search(q)
        or re.search("所有|哪些|全部|哪几|哪一|各项|各道|全车间", q)
    ):
        return raw, ""
    if not re.search(r"它|该任务|这个任务|这道|这项|那(?:晚|再|推迟|延后)|^晚开工", q):
        return raw, ""
    if not prior:
        raise Clarify("上一轮没有唯一的工序。请写出要查开工余量或推迟影响的任务编号。")
    if set(ids) & s["orders"].keys() and s["tasks"][prior]["order"] not in ids:
        raise Clarify("所问订单与上一道工序不一致，请明确任务编号。")
    return prior + " " + raw, f"沿用上一轮工序 {prior}。"


def _review(q, ids, s, context):
    """Classify questions that read completed comparisons, without masking a calendar edit."""
    if not context.get("last") or _PLAN_EDIT.search(q) or language.TIME.search(q) or _POLICY.search(q):
        return None
    if (
        language.kind_of(q)
        or language.DURATION.search(q)
        or re.search(r"恢复|禁止|新报|发生|解除|改成|允许|撤回", q)
    ):
        return None
    if re.search(r"上一版|上个版本|上版|上一次推荐|上一份计划", q) and re.search(
        r"差|变|提前|推迟|不同|改了|对比|相比|晚|早|比较", q
    ):
        return "revision"
    if (
        re.search(r"合计|一共|加起来|总共|总延期|累计", q)
        and re.search(r"晚|延[误期]|迟交", q)
        and re.search(r"多少|多久|几分|几小时|[?]", q)
        and not re.search("两案|两种|右移|换机", q)
    ):
        return "delay_total"
    if (
        re.search(r"换机|改派|右移|替代|备选|另一套", q)
        and re.search(
            r"(?:早|晚|快|慢|差|提前|推迟)(?:了)?(?:多[久少]|几分|几小时)|相差|分别几点|各自几点", q
        )
        and (set(ids) & s["orders"].keys() or "急单" in q)
    ):
        return "alternatives"
    if re.search(r"为什么|为何|为啥|怎么不", q) and re.search(r"不(?:换到|换至|用M|调到|调至|转到)", q):
        return "strategy"
    return None


def interpret(s, text, context, previous=None, *, version=VERSION):
    if version in HISTORICAL:
        return language.interpret(s, text, context, version=version)
    raw = language.normalize(text, s)
    # "几点检验" asks for an inspection time. It does not report a maintenance event.
    raw = re.sub(r"几点(?=检验)", "什么时候", raw)
    q = re.sub(r"\s+", "", raw)
    ids = language.refs(raw, s)
    anchor = _anchor(previous, context, s)
    note = ""
    if _RELEASE.search(q) and not re.search(r"不要|不能|不许|别|没有|禁止|是否|能否|可否|可以|[吗呢?]", q):
        resolved = _unbind(context)
        raw = _RELEASE.sub(resolved, q)
        note = "根据本分支唯一的换机限制解析为“" + resolved + "”。"
    tasks = [i for i in ids if i in s["tasks"]]
    locked = [i for i in tasks if s["tasks"][i]["protected"]]
    if _MOVE.search(q) and locked and not language.ASK.search(q) and not language.WHY.search(q):
        for i in locked:
            if re.search(
                rf"(?<![A-Z0-9]){i}(?:的任务)?(?:请|必须|直接|立即)?(?:改派|换到|挪到|调至|调到|转到|移到|转移|换机)",
                q,
            ):
                raise Clarify(f"{i} 已完成或在制，按 D01 锁定在 {s['before'][i]['machine']}，不能改派。")
    inspect = _review(q, ids, s, context)
    if inspect:
        frame = dict(
            text=raw,
            subjects=ids,
            queries=[text[:100]],
            topic="orders" if inspect in ("delay_total", "alternatives") else "why",
            action="query",
            events=context.get("events", s["events"]),
            changes=[],
            remove=False,
            goals=context.get("goals", []),
            allow=context.get("allow", True),
            **({"blocked": context["blocked"]} if context.get("blocked") else {}),
        )
        if inspect == "strategy":
            frame["strategy_review"] = True
        else:
            frame["review"] = inspect
        return frame
    candidate, projection_note = _project(s, raw, q, ids, anchor)
    frame = language.interpret(s, candidate, context, version=version)
    if frame.get("delivery") == "check" and re.search("卡住|卡在|瓶颈|哪道|哪一道|哪项工序", q):
        if not (set(ids) & (s["orders"].keys() | s["tasks"].keys())) and re.search(
            "它|这单|该订单|这个订单", q
        ):
            prior = set(anchor.get("subjects", [])) & s["orders"].keys()
            prior.update(s["tasks"][i]["order"] for i in anchor.get("subjects", []) if i in s["tasks"])
            if len(prior) != 1:
                raise Clarify("请明确要核对交期受阻原因的订单编号。")
            order = prior.pop()
            frame["subjects"] = [order]
            note = f"沿用上一轮订单 {order}。"
        frame["obstacle"] = True
    if projection_note:
        if not frame.get("headroom"):
            raise Clarify("请写明要推演的工序编号和晚开工时长。")
        if not frame["headroom"]["strategy"]:
            frame["headroom"]["strategy"] = anchor["spec"].get("strategy")
        frame["text"] = raw
        frame["queries"] = [text[:100]]
        note = projection_note
    if frame["action"] == "query" and len(locked) == 1 and _MOVE.search(q) and not language.TIME.search(q):
        frame["locked_task"] = locked[0]
    if note:
        frame["followup"] = dict(reason=note, parent=previous["id"] if previous else None)
    return frame
