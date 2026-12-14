"""Task-specific restrictions are subtractive, scoped to one conversation branch."""

from __future__ import annotations

import re
from copy import deepcopy

from .base import Clarify
from .validator import check_policy

_TASK = r"(?:[ABC]\d{2}T\d+|T\d+)"
_DEVICE = r"M\d+"
_PROHIBIT = r"(?:严禁|禁止|不允许|不能|不准|不许|不得|不要|别|不可(?:以)?|不再|不)"
_RELEASE = r"(?:允许|同意|准许|恢复|解除|取消|放开)"
_MOVE = r"(?:再)?(?:换机|换设备|换台|转机|转移|改派|转派|调度|分配|安排|移交|交|换|调|派|转|使用|用|上|去|在)(?:设备)?(?:至|到|给|成|去|在)?"
_ACTION = rf"(?:{_PROHIBIT}|{_RELEASE})"
_SCOPE = re.compile(
    rf"(?:(?P<a>{_ACTION})(?:将|把|让)?(?:任务)?(?P<t>{_TASK})(?:的)?|"
    rf"(?<![A-Z0-9])(?P<task>{_TASK})(?:请|也|先|暂时)?(?P<action>{_ACTION}))"
    rf"{_MOVE}(?P<m>{_DEVICE})?(?:限制)?"
)
_REVERSE = re.compile(
    rf"(?P<m>{_DEVICE})(?:今后|暂时)?(?:不允许|不得|不许|不能|禁止|不准|不要|不)"
    rf"(?:接收|接受|承接|接|加工|处理)(?:任务)?(?P<t>{_TASK})"
)
_STAY = re.compile(
    rf"(?P<t>{_TASK})(?:只|仅|必须|务必|保持)(?:能|允许|可)?(?:留在|用|使用|在|保留)?(?:原(?:机|设备)|(?P<source>{_DEVICE}))"
)
_AMBIGUOUS = re.compile(
    rf"(?:{_PROHIBIT})(?:再)?(?:把|将)?(?:任务)?(?:{_TASK})?.{{0,5}}(?:换|转|改派|调到|调至|派给|使用){_DEVICE}"
    rf"|(?:{_DEVICE}).{{0,3}}(?:不许|禁止|不能|不再|不要)(?:接收|接单|接活|接任务|接新)"
    rf"|(?:必须|强制|务必|指定|只能)(?:把|将)?(?:任务)?(?:{_TASK})?.{{0,4}}(?:换|转|改派|调到|调至|派给|在|用).{{0,2}}{_DEVICE}"
)
_CLEAR = re.compile(r"(?:取消|清除|解除|重置)(?:全部|所有)(?:任务)?换机限制")


def extract(s, raw, context, *, conditional=False):
    """Strip recognized directives before global permission matching; preserve event subjects."""
    existing = context.get("blocked", {})
    check_policy(s, context.get("allow", True), existing)
    blocked = deepcopy(existing)
    touched = {}
    reset = False
    output = []
    for part in re.split(r"([,;。!])", raw):
        if not part:
            continue
        compact = re.sub(r"\s+", "", part)
        if not re.search(
            r"换|派|调到|调至|转|原机|原设备|接|交给|使用|用M|在M|上M|去M|分配|加工|代替", compact
        ):
            output.append(part)
            continue
        if (
            re.search(r"为什么|为何|要不要|能不能|可不可以|是否|可以吗|怎么办|[吗呢?]", compact)
            and not conditional
        ):
            output.append(part)
            continue
        if re.search(r"(?:不要|不许|禁止|不得|不能|别|不)(?:再)?(?:解除|取消|放开|清除|重置)", compact):
            raise Clarify("请直接说明哪些任务禁止换机，或明确要解除的限制。")
        if re.search(r"不要允许|不能允许|禁止允许", compact):
            compact = re.sub(r"不要允许|不能允许|禁止允许", "禁止", compact)
            part = compact
        clearing = bool(_CLEAR.search(compact))
        if clearing:
            reset = True
            blocked.clear()
            compact = _CLEAR.sub("", compact)

        def apply(match):
            entry = match.groupdict()
            task = entry.get("task") or entry["t"]
            if task not in s["tasks"]:
                raise Clarify(f"任务 {task} 不属于当前快照。")
            if s["tasks"][task]["protected"]:
                raise Clarify(f"{task} 已完成或在制，原设备和时段必须保留。")
            source = s["before"][task]["machine"]
            if entry.get("source") and entry["source"] != source:
                raise Clarify(f"{task} 原机为 {source}。只能排除备选设备，不能强制指定未经验证的换机。")
            choices = set(s["tasks"][task]["eligible"]) - {source}
            device = entry.get("m")
            if not choices:
                raise Clarify(f"{task} 只有原机 {source}，没有可设置的替代设备。")
            if (
                match.re is _SCOPE
                and not device
                and re.search("在|去|用|交给|派到|派至|调至|调到|给|换到", match.group())
            ):
                raise Clarify(f"请明确 {task} 的替代设备编号。")
            if device and device not in choices:
                raise Clarify(f"{task} 原机为 {source}，换机限制可指定 {'、'.join(sorted(choices))}。")
            permitted = bool(re.fullmatch(_RELEASE, entry.get("a") or entry.get("action") or ""))
            current = set(blocked.get(task, []))
            for m in [device] if device else sorted(choices):
                if touched.setdefault((task, m), permitted) != permitted:
                    raise Clarify(f"{task} 改派到 {m} 的要求冲突，请只保留一项。")
                if permitted:
                    current.discard(m)
                else:
                    current.add(m)
            if current:
                blocked[task] = sorted(current)
            else:
                blocked.pop(task, None)
            return " "

        cleaned = _STAY.sub(apply, _SCOPE.sub(apply, _REVERSE.sub(apply, compact)))
        if re.search(
            r"(?:禁止|不许|不要|不能|不允许|不得|别)(?:拿|让|用|使用)?M\d+(?:代替|替代|换机|加工|接单|接活)",
            cleaned,
        ):
            raise Clarify("请写出要限制的任务和备选设备，或说明设备不可用的起止时间。")
        if cleaned != compact and re.search(_TASK, cleaned) and re.search(r"换|改派|转|派到|用M", cleaned):
            raise Clarify("多个任务的换机要求请逐条说明，每条写明允许或禁止。")
        if _AMBIGUOUS.search(cleaned) or (
            re.search(r"禁止|不许|不得|不能|不允许|不要|只允许", cleaned)
            and re.search(_TASK, cleaned)
            and re.search(r"换机|换到|换至|改派|转机|转到|转至", cleaned)
        ):
            raise Clarify("请逐项说明换机限制，例如“禁止将 T02 改派至 M02”。不能强制指定未验证的改派。")
        if cleaned != compact and re.search(r"\d[:点时]|故障|占用|检修|待料", cleaned):
            raise Clarify("换机要求与现场异常请用逗号或换行分隔，避免将设备与时段配错。")
        output.append(cleaned if cleaned != compact or clearing else part)
    return "".join(output), blocked, bool(touched or reset)


def summary(blocked):
    return "、".join(f"{i} 不改派至 {'、'.join(machines)}" for i, machines in sorted(blocked.items()))
