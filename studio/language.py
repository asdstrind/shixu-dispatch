"""Literal checks for Chinese reports. Time and resource facts must come from the current turn or snapshot."""

from __future__ import annotations

import re
from copy import deepcopy

from . import VERSION, transfers
from .base import Clarify, Problem, clock, normalized
from .validator import check_events

CN = "零一二三四五六七八九"
DENY = re.compile(
    r"(?:严禁|不许|禁止|不准|不能|不可(?:以)?|不允许|不需要|不考虑|不得|不要|别|(?<!尽量)不)"
    r"(?:再|进行|考虑|采用|使用|做|允许|接受|同意)?(?:设备替代|替代|换机|换设备|换台|更换|改派|转机|转移|换到|用其他)"
    r"|(?:只|仅)(?:允许|能|准|考虑|用|做|限|在)?(?:原机|原设备|右移|任务右移)|(?:保持|坚持|必须用)原(?:机|设备)"
    r"|(?:原设备|设备|机器)(?:不变|不能改)"
)
PERMIT = re.compile(
    r"(?:可以|恢复|允许|同意|接受|准许)(?:使用|进行|考虑|重新)?(?:设备替代|替代|换机|换设备|更换|改派|转机|转移)"
)
CONDITION = re.compile(r"如果|假如|假设|假定|倘若|要是|若(?!干)|只做试算|仅做试算|仅作假设")
CHANGE = re.compile(
    r"再停|多停|更正|改为|改到|改成|调整到|修正|更新|改期|变为|延长|延至|延后|推迟|提前|再延|晚了|延迟|顺延"
)
RESUME = re.compile(
    r"恢复|修好|修复|复机|开机|可用|结束|释放|修完|复产|解占|能用|修妥|可开|开起来|重启|恢复生产"
)
FAULT = re.compile(
    r"故障|坏|停(?:机|工|了|到|至|用|修|摆|产|止|下|车|运转|\d)|报修|报警|出问题|趴窝|宕机|不可用|不能用|无法使用|异常|罢工|抛锚|瘫痪|断电|掉线|停$|停,|停\s*\d"
)
BUSY = re.compile(r"占用|占了|占到|外占|另有.*占|借用|借走|外借|预留|预约|预订|被占|被借|封锁|占线|锁定")
MAINTAIN = re.compile(r"检修|维护|维修|保养|点检")
SUPPLY = re.compile(r"物料|到料|来料|料到|原料|缺料|齐套|齐料|等料|供料|到货|毛坯|材料")
ASK = re.compile(
    r"吗|呢|么|何时|什么|几时|几点|多少|哪个|哪些|怎样|如何|能否|可否|是否|有没有|要不要|能不能|可不可以|是不是|还有|好久|[?？]|查|看看|列出|告诉我|介绍"
)
IDLE_ASK = re.compile(r"空闲|空档|空挡|空窗|有空|可用时段|空余|闲置|空出来|腾出")
WINDOW_ASK = re.compile(
    r"提前到|能用|开工|加工|执行|开做|开始|排到|有空|空闲|空档|空窗|窗口|放在|能在|可以在|可在|改派|换到"
)
CHANGE_ASK = re.compile(r"(?:要不要|能不能|需不需要|是否需要|能否)(?:考虑)?(?:换机|设备替代|改派)")
PLAN = re.compile(
    r"调度|重算|重新计算|方案|右移|替代|排一下|调整|给出|处理|比较|对比|试算|推演|分析|执行场景|再算|再来一次|优化|生成|重排|重新安排|重新规划|重规划|排一排|再排"
)
WHY = re.compile(r"为什么|为何|理由|原因|为啥|依据是什么|解释(?:下|一下)?(?:上次|推荐|方案|结果)|怎么选的")
RULE = re.compile(
    r"规则|原则|知识|历史案例|[D]\d\d|依据|怎么计算|如何计算|如何判断|什么条件|适用|允许.*吗|能不能.*中断"
)
SUBJECT = re.compile(r"(?<![A-Z0-9])(?:[ABC]\d{2}T\d+|J[ABC]?\d+|[MT]\d+)(?![A-Z0-9])")
DURATION = re.compile(
    r"(?<![\d:])(?:(\d+(?:\.\d+)?)个?(半)?小时(半|(?:零|又)?\d+分(?:钟)?)?|半个?小时|(\d+)分钟|(\d+)刻钟|一刻钟|(\d+)天)"
)
DAY = r"明天|明日|次日|翌日|后天|\+\d{1,2}天"
TIME = re.compile(
    rf"(?<![A-Z0-9:])(?P<day>{DAY})?(?P<period>早上|上午|中午|下午|午后|傍晚|晚上|凌晨)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2})|[点时](?P<s>半|[一三]刻|\d{1,2})?分?)(?!\d)"
)


def asks_recovery(raw):
    return bool(
        re.search(r"恢复|修好|修复|复机|停机|停多久", raw)
        and re.search(r"最迟|最晚|临界|极限|截止到几点|还能停多久|最多(?:可以|能)?停|恢复时限|恢复截止", raw)
    )


DEFAULT_QUERIES = [
    "原计划保护 执行状态 直接影响 后序工序",
    "设备故障 任务右移 设备替代 连续空闲窗口",
    "紧急任务 交期 延期 变更 偏移",
]


def decimal(m):
    x = m.group().replace("两", "二").replace("〇", "零")
    if "十" in x:
        if not re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", x):
            raise Clarify("请用数字标注时刻，例如 10:30。")
        a, b = x.split("十")
        return str((CN.index(a) if a else 1) * 10 + (CN.index(b) if b else 0))
    return "".join(str(CN.index(ch)) for ch in x)


def normalize(text, s):
    raw = re.sub(r"[\r\n]+", ";", normalized(text).upper())
    raw = re.sub(r"\s+", " ", raw)
    raw = re.sub(r"(?<![A-Z0-9])([MTJ])\s+(?=\d)", r"\1", raw)
    raw = re.sub(r"((?<![A-Z0-9])(?:[MT]\d{1,2}|[ABC]\d{2}T\d))\s*:\s*(?=\d)", r"\1 ", raw)
    raw = re.sub(r"(?<!\d):\s*(?=\d)", " ", raw)
    raw = re.sub(r"(?<=\d)\s+(?=[点时分个]|小时|刻钟)", "", raw)
    raw = re.sub(r"(?<=点)\s+(?=半|\d)", "", raw)
    raw = re.sub(r"(?<=\d)\s*:\s*(?=\d)", ":", raw)
    raw = re.sub(r"[零一二两三四五六七八九十〇]+(?=点|时|号|分|个?半?小时|刻钟|天)", decimal, raw)
    raw = re.sub(r"(?:第)?(\d+)号(?:数控)?(机床|机器|机|铣床|钻床|车床)", lambda m: machine_alias(m, s), raw)
    raw = re.sub(r"(?<![A-Z0-9])([MT])0?([1-9])(?!\d)", r"\g<1>0\2", raw)
    raw = re.sub(r"(?<![A-Z0-9])J([1-9])(?!\d)", r"J0\1", raw)
    # Commas in a list of bare equipment numbers do not separate event clauses.
    raw = re.sub(r"(?<![A-Z0-9])(M\d\d)\s*,\s*(?=M\d\d)", r"\1、", raw)
    raw = re.sub(r"(M\d\d)\s*,\s*(?=于|从|在?\d{1,2}[点时:]|发生|出现|故障|被占用|停机)", r"\1 ", raw)
    raw = re.sub(r"(?<![A-Z0-9])([MT]\d{2})(?=\d{1,2}[点时:])", r"\1 ", raw)
    raw = re.sub(r"(?<=[0-9])(?=午后|上午|中午|下午|晚上|凌晨|明天|次日|早上|现在)", " ", raw)
    raw = re.sub(r"(?<![\d:])(\d{1,2})(?=\s*[-到至~—–]\s*\d{1,2}[点时:])", r"\1点", raw)
    raw = re.sub(r"中午(?!\s*\d)", "12点", raw)
    raw = re.sub(
        r"(?:从|自)?现在(?:起|开始)?(?=(?:发生|突然|直接)?(?:停|故障|坏|占用|检修|维修|维护))",
        clock(s["as_of"]),
        raw,
    )
    raw = re.sub(rf"({DAY})\s+(?=上午|下午|早上|午后|中午|傍晚|晚上|凌晨|\d)", r"\1", raw)
    raw = re.sub(rf"(?<=\d)(?={DAY})", " ", raw)
    raw = re.sub(r"(" + DAY + r")(\d{1,2}(?:点半?|时|:\d\d)\s*[-到至~—–]\s*)(?=\d)", r"\1\2\1", raw)
    raw = re.sub(r"(下午|午后|晚上)(\d{1,2}(?:点半?|时|:\d\d)\s*[-到至~—–]\s*)(?=\d)", r"\1\2\1", raw)
    raw = re.sub(r"(下午|上午|晚上|明天|次日|中午)\s+(?=\d)", r"\1", raw)
    raw = re.sub(r"(?:今天)?(?:现在|此刻|当前时刻)(?=起|开始|停机|故障|坏|就|到|至)", clock(s["as_of"]), raw)
    if not re.search(r"\bM\d|M\d{2}", raw):
        # A type is an identifier only if the selected snapshot contains exactly one.
        for name in ("铣床", "钻床", "车床", "检验台", "精加工设备", "钻削设备"):
            machines = [key for key, m in s["machines"].items() if name in m["name"]]
            if len(machines) == 1:
                raw = re.sub(r"(?:数控|多孔|尺寸)?" + name, machines[0] + " ", raw)
    return raw.strip()


def machine_alias(m, s):
    key = "M" + m[1].zfill(2)
    if m[2] in ("铣床", "钻床", "车床") and m[2] not in s["machines"].get(key, {}).get("name", ""):
        raise Clarify("设备编号与机型不符，请核对设备号。")
    return key


def times(raw):
    items = []
    for m in TIME.finditer(raw):
        hr = int(m["h"])
        suffix = m["s"]
        minute = {"半": 30, "一刻": 15, "三刻": 45}.get(suffix)
        if minute is None:
            minute = int(m["m"] or suffix or 0)
        if minute > 59 or hr > 24 or hr == 24 and minute or hr == 24 and m["period"]:
            raise Clarify("请核对时刻，分钟数应在 00 到 59 之间。")
        if m["period"] in ("中午", "下午", "午后", "傍晚", "晚上") and hr < 12:
            hr += 12
        if m["period"] == "凌晨" and hr == 12:
            hr = 0
        token = m["day"] or ""
        day = int(token[1:-1]) if token.startswith("+") else 2 if token == "后天" else int(bool(token))
        if day * 1440 + hr * 60 + minute > 31 * 1440:
            raise Clarify("请把时间写在当前快照至 +31天 00:00 之间。")
        items.append((m.start(), m.end(), day * 1440 + hr * 60 + minute))
    masked = TIME.sub(" ", raw)
    if "大后天" in raw or re.search(r"前天|第\d+天|\d+天后|[+-]\s*\d+天", masked):
        raise Clarify("请明确写出相对生产日的时刻，例如 +3天 10:00，或直接写出持续时长。")
    if re.search(r"(?<![A-Z0-9])\d{1,3}[:点时]\d", masked):
        raise Clarify("请用 HH:MM 或中文时刻写出完整时间。")
    durations = []
    for m in DURATION.finditer(masked):
        if m[1]:
            rest = m[3] or ""
            n = float(m[1]) * 60 + (30 if m[2] or rest == "半" else int(re.sub(r"\D", "", rest) or 0))
        elif m[4]:
            n = int(m[4])
        elif m[6]:
            n = int(m[6]) * 1440
        elif m[5] or "刻" in m[0]:
            n = int(m[5] or 1) * 15
        else:
            n = 30
        if not 0 < n <= 30 * 1440 or int(n) != n:
            raise Clarify("请给出正整数分钟的时长。")
        durations.append(int(n))
    return items, durations


def kind_of(text):
    text = re.sub(
        r"(?:维修|检修|维护|保养)(?=人员|师傅|工程师|技术员|班组|团队|部门|同事|工人|反馈|通知)", "", text
    )
    text = re.sub(r"(?:等待|等)(?:原机|设备)?(?:维修|检修|维护|保养)(?:完成|完毕|结束)?", "", text)
    if SUPPLY.search(text):
        return "material"
    if BUSY.search(text):
        return "busy"
    if MAINTAIN.search(text) and not re.search("故障|损坏|报警|坏了", text):
        return "maintenance"
    if FAULT.search(text):
        return "fault"
    return None


def refs(raw, s):
    available = set(s["machines"]) | set(s["tasks"]) | set(s["orders"])
    ids = list(dict.fromkeys(SUBJECT.findall(raw)))
    unknown = re.search(r"(?<![A-Z0-9-])(?!(?:[DMSJTE]\d|[ABC]\d\dT))[A-Z]\d{2}(?![A-Z0-9])", raw)
    if unknown:
        raise Clarify("编号不在当前快照内，请核对设备、任务或订单号。")
    for key in ids:
        if key not in available:
            raise Clarify(f"{key} 不在 {s['dataset']} 中，请核对编号或切换快照。")
    return ids


def topic(raw, s, ids):
    if RULE.search(raw) and (not WHY.search(raw) or re.search(r"规则|知识|历史|D\d\d", raw)):
        return "rules"
    if WHY.search(raw):
        return "why"
    if re.search("影响|波及|牵连|传播", raw):
        return "impact"
    if "按时恢复" in raw and set(ids) & s["machines"].keys() and not re.search("交[期付货]|订单", raw):
        return "machines"
    if (
        re.search("延期|迟交|晚交|交货|交付|交期|超期|到期|订单|急单|按时|按期", raw)
        or set(ids) & s["orders"].keys()
    ):
        return "orders"
    if set(ids) & s["tasks"].keys() or re.search("工序|任务|候选|急件|紧急件|替代设备", raw):
        return "tasks"
    if set(ids) & s["machines"].keys() or re.search("设备|机器|机床|占用", raw):
        return "machines"
    return "plan"


def clauses(raw, s):
    """Keep '故障，预计…恢复' together, split at a new event subject or a second report."""
    groups = []
    for piece in re.split(r"[,;。！!\n]+|(?:同时|另外|以及|还有|并且|而且|然后|并)(?=\s*[MTA-C]\d)", raw):
        piece = piece.strip()
        if not piece:
            continue
        # Direct conjunction between two complete reports, without punctuation.
        parts = re.split(r"(?<=[复好障用闭了时点分])(?:且|和|与|及|、|再|另)?(?=[MTA-C]\d+)", piece)
        for part in parts:
            if not part:
                continue
            ids = refs(part, s)
            t, d = times(part)
            if (
                groups
                and not ids
                and (t or d or kind_of(part) or RESUME.search(part))
                and not (
                    re.search(r"交期|交付|截止|保证|交货|完工|之前完成", part) and not RESUME.search(part)
                )
            ):
                if len(times(groups[-1])[0]) < 2 or (not t and not d):
                    groups[-1] += "," + part
                    continue
            if not (t or d or kind_of(part) or ids or RESUME.search(part)):
                continue
            groups.append(part)
    return groups


def update_one(target, kind, fragment, prior, s, whole):
    times_found, durations = times(fragment)
    vals = [item[2] for item in times_found]
    matches = [e for e in prior if e["target"] == target and (kind is None or e["kind"] == kind)]
    if kind is None and RESUME.search(fragment) and len(matches) > 1:
        matches = [e for e in matches if e["kind"] == "fault"]
    old = matches[0] if len(matches) == 1 else None
    if not kind and old:
        kind = old["kind"]
    if not kind:
        raise Clarify(
            f"请说明 {target} 是故障、维护还是被占用。", dict(text=whole, fragment=fragment, target=target)
        )
    if len(vals) > 2 or len(durations) > 1:
        raise Clarify(f"{target} 出现多组时间，请分开写明每次异常的起止时刻。")
    if re.search(r"交付|交期|截止|交货|出货|完工|必须完成", fragment) and not RESUME.search(fragment):
        raise Clarify("请单独说明预计恢复时刻，交付目标不能作为恢复时间。")
    if len(vals) == 2 and vals[1] < vals[0]:
        between = fragment[times_found[0][1] : times_found[1][0]]
        if RESUME.search(between) and re.search(r"开始|发生|起始", fragment[times_found[0][1] :]):
            vals.reverse()
    correction = bool(
        CHANGE.search(fragment)
        or RESUME.search(fragment)
        or re.search(r"(?:停|故障|坏|占用)(?:只|预计|持续)?(?:到|至)", fragment)
    )
    if len(vals) == 2:
        a, b = vals
        if old and a == old["end"] and CHANGE.search(fragment) and not re.search("开始|发生|起始", fragment):
            a = old["start"]
    elif old and len(vals) == 1 and durations and CHANGE.search(fragment) and RESUME.search(fragment):
        a, b = old["start"], vals[0]
        if b - old["end"] != (-1 if "提前" in fragment else 1) * durations[0]:
            raise Clarify("新的恢复时刻与所报延长或提前量不一致，请确认。")
        durations = []
    elif len(vals) == 1 and durations:
        a, b = vals[0], vals[0] + durations[0]
    elif len(vals) == 1 and kind == "material":
        a, b = s["as_of"], vals[0]
    elif old and len(vals) == 1 and correction and not re.search(r"发生|起始|开始", fragment):
        a, b = old["start"], vals[0]
    elif old and not vals and durations and CHANGE.search(fragment):
        a = old["start"]
        b = old["end"] + (-1 if "提前" in fragment else 1) * durations[0]
    else:
        if len(matches) > 1:
            raise Clarify(f"{target} 有多段异常，请同时写明起点和新的结束时刻。")
        missing = ("开始" if RESUME.search(fragment) else "预计恢复或结束") if vals else "开始和预计结束"
        raise Clarify(
            f"请补充 {target} 的{missing}时刻。", dict(text=whole, fragment=fragment, target=target)
        )
    if durations and vals and b - a != durations[0]:
        raise Clarify("起止时刻与所报时长不一致，请确认其中一组。")
    if a < s["as_of"] or b <= a or b > 31 * 1440:
        raise Clarify(
            f"调度快照为 {clock(s['as_of'])}，请核对 {target} 的起止时间。若跨日请明确写出次日时刻。"
        )
    return dict(target=target, kind=kind, start=a, end=b)


def merge(s, prior, edits, remove=False):
    events = deepcopy(prior)
    seen = set()
    for edit in edits:
        identity = tuple(edit[k] for k in ("target", "kind", "start"))
        if identity in seen:
            raise Clarify("同一异常有多份描述，请只保留一组确认过的时间。")
        seen.add(identity)
        found = next((e for e in events if (e["target"], e["kind"], e["start"]) == identity), None)
        if remove:
            if not found or found["origin"] != "user" or any(e["id"] == found["id"] for e in s["events"]):
                raise Clarify("只能撤销本对话追加的异常。课程中的故障可更正恢复时刻，固定外占须保留。")
            events.remove(found)
        elif found:
            if found["end"] != edit["end"]:
                if found["kind"] == "busy" and any(e["id"] == found["id"] for e in s["events"]):
                    raise Clarify("课程固定外占不可改动，请检查设备编号与时段。")
                found.update(end=edit["end"], origin="user", note="本轮修订，原始快照仍保留。")
        else:
            number = 1
            while any(e["id"] == f"U{number:02d}" for e in events):
                number += 1
            events.append(dict(edit, id=f"U{number:02d}", origin="user", note="对话追加的异常。"))
    for index, e in enumerate(events):
        for other in events[:index]:
            if (
                e["target"] == other["target"]
                and e["kind"] == other["kind"]
                and e["start"] < other["end"]
                and other["start"] < e["end"]
            ):
                raise Clarify(f"{e['target']} 同类时段重叠，请核实起点或明确更正结束时间。")
    try:
        check_events(s, events)
    except Problem as exc:
        raise Clarify(str(exc)) from exc
    return events


def complete_pending(raw, pending, s):
    """Fill in a missing subject, duration or interval without merging an unrelated report."""
    if not pending or re.search("重新描述|重新开始|取消上次|忽略上次", raw):
        return raw
    slot = pending if isinstance(pending, dict) else {}
    prev = re.sub(
        r"(?:还|尚|暂|仍)?(?:未定|待定|不确定|不清楚|未知|没定|说不准)",
        "",
        normalize(slot.get("text", pending), s),
    ).rstrip(",。 ")
    old_ids = set(refs(prev, s))
    cur_ids = set(refs(raw, s))
    stamps, dur = times(raw)
    if slot and slot["fragment"] in prev and (not cur_ids or cur_ids == {slot["target"]}):
        fragment = slot["fragment"]
        if stamps or dur or not kind_of(fragment) and kind_of(raw):
            original = fragment
            if len(stamps) == 2:
                fragment = DURATION.sub("", TIME.sub("", fragment))
            return prev.replace(original, fragment + " " + SUBJECT.sub("", raw), 1)
    if not stamps and not dur:
        if not old_ids and cur_ids and not ASK.search(raw):
            return raw + " " + prev
        return raw
    if len(stamps) >= 2 and (cur_ids or not old_ids and kind_of(raw)):
        return raw
    if cur_ids and not old_ids:
        return raw + " " + prev
    if not cur_ids or cur_ids <= old_ids:
        if len(stamps) == 2:
            parts = clauses(prev, s)
            if parts and len(times(parts[-1])[0]) == 1:
                parts[-1] = TIME.sub("", parts[-1])
                prev = ",".join(parts)
        return prev + "," + SUBJECT.sub("", raw)
    return raw


# A strategy name can be either the object of a question or an instruction.
# Punctuation is optional in chat. Inspect the subject and the question together.
_STRATEGY = re.compile(
    r"右移|原机|原设备|顺延|换机|换设备|设备替代|替代设备|改派|转机|方案|策略|两案|推荐|两种|两者|另一套|另一个"
)
_TRADEOFF = re.compile(
    r"好在|强在|优在|好哪|强哪|优势|劣势|优缺点|好处|坏处|利弊|优劣|优点|缺点|得失|代价|取舍|划算|"
    r"区别|差别|差异|不同之处|不同点|差在|差哪|(?:差|好|快|慢|强)多少|(?:相?比|相比之下)(?:呢|如何|怎样)|有(?:何|什么|啥)不同|"
    r"好还是|还是.{0,10}(?:更?好|合适|更优)|(?:哪[个种项套]|谁).{0,10}(?:少|多|快|慢|早|晚|小|大)|"
    r"(?:多|少)(?:几|多少)|(?:不是|不也).{0,10}(?:按时|按期|交付|更|少|只|吗)|"
    r"(?:更|比较|哪[个种项套]|谁)(?:更)?(?:好|合适|适合|合理|优|省|划算|稳|有利|符合)|"
    r"选哪|哪个好|凭什么|为啥|为什么|为何|怎么选|怎么得出|依据|理由|原因|解释|"
    r"(?:只|少|多)(?:动|改|影响|调整|变更).{0,9}(?:吗|呢|多少|几|[?])"
)
_NEW_RUN = re.compile(
    r"重算|再算|重排|重做|重新|再来一次|再比较|再对比|再排|(?:请|帮我|现在)(?:先)?(?:调度|调整|处理|安排|执行)|"
    r"生成|给出(?:完整|新的?|一[份个套])?(?:计划|方案|调整|调度)|试算|推演|重规划|取消|撤销|撤回|解除|放开|"
    r"改为|改到|改成|更正|延长|提前到|修正|调整到|发生|新增|新报|突然|出现"
)


_EXPLICIT_REPLAN = re.compile(
    r"(?:重新|再)(?:算|排|规划|安排|调度|对比|比较|评估|调整|计算|生成)|"
    r"(?:请|要求|现在)(?:只|仅|严)?(?:禁止|允许|不要|不允许|取消限制|解除限制)(?:换机|设备替代|改派)"
)


def delivery_scope(raw):
    """Recognize a delivery check, possibly followed by a request for an actionable repair."""
    text = re.sub(r"\s+", "", raw)
    if not re.search(r"交期|交付|交货|按期|按时(?!恢复)|延期|迟交|准时|超期|会晚|如期|赶得上", text):
        return None
    if asks_recovery(text) or re.search(r"原计划|调整前|原先|上次|上轮|上一轮|之前的|为什么推荐", text):
        return None
    # Never turn a negated instruction or a request for an explanation into permission to schedule.
    view_only = re.search(
        r"(?:只|仅)(?:需|要|想)?(?:查|看|问|核对|判断|了解|告诉|说明|解释)|"
        r"(?:不要|不用|无需|不必|不需要|不要求|禁止|别|暂不|不想|先不|不许|不做|不提供|不生成|不给出)"
        r"[^,;。!?]{0,16}(?:调整|方案|计划|调度|试算|重排|重算)|"
        r"(?:为什么|为何|怎么会|为啥)(?:要|会|能|需要|建议)?(?:给出|制定|生成|安排|提供|调整)|"
        r"(?:调整|方案)(?:的)?(?:依据|原因|理由|必要性)",
        text,
    )
    if not view_only and re.search(
        r"(?:给出|给我|提供|制定|生成|列出|做出|提出|帮我做|请做|请给|请作|请进行|请安排)"
        r"[^,;。!?]{0,22}(?:局部调整|可执行的?(?:调整|方案)|调整方案|调度方案|修复方案|新计划|重排方案)",
        text,
    ):
        return "repair"
    if re.search(
        r"交期(?:是|为)?(?:什么时间|几点|何时|多少|哪天)|(?:给出|列出|告诉我|查阅|查询)[^,;。!?]{0,14}交期(?:时间)?[。!?]?$",
        text,
    ) and not (PLAN.search(text.replace("给出", "")) or re.search(r"能否|是否|能不能", text)):
        return "date"
    if re.search(r"能否|能不能|可否|是否|可不可以|来得及|能赶上|会不会|判断|核实|[吗么呢?]", text):
        # "给出原因" and "给出局部调整" have different effects on a conversation.
        explains = re.search(r"(?:给出|提供|列出|说明)[^,;。!?]{0,12}(?:原因|证据|依据|理由)", text)
        if view_only or explains and not re.search(r"试算|重算|重排|比较|请调整|重新", text):
            return "check"
        if not re.search(
            r"交期(?:是|为)?(?:什么时间|几点|何时|多少|哪天)|(?:什么时间|几点|何时)交[付货]", text
        ):
            return "question"
    return None


def check_stated_due(s, raw):
    """A deadline quoted as a premise is read-only and must match the selected order."""
    for match in re.finditer(r"(?<![A-Z0-9])(J[ABC]?\d+)\s*的?\s*交期\s*(?:为|是|在|:)?\s*", raw):
        job = match[1]
        stamp = TIME.match(raw, match.end())
        if not stamp or job not in s["orders"]:
            continue
        supplied = times(stamp[0])[0][0][2]
        due = s["orders"][job]["due"]
        if supplied != due:
            raise Clarify(
                f"{job} 在当前快照中的交期是 {clock(due)}，与输入的 {clock(supplied)} 不一致。请核对订单编号和快照，交期保持不变。"
            )


def asks_strategy_review(raw, context):
    compact = re.sub(r"\s+", "", raw)
    if (
        _NEW_RUN.search(compact)
        or CONDITION.search(compact)
        or asks_recovery(compact)
        or TIME.search(compact)
        or (DURATION.search(compact) and (kind_of(compact) or CHANGE.search(compact)))
    ):
        return False
    # Do not swallow an explicit policy change in a separate clause.
    for clause in re.split(r"[,;。!]", compact):
        if (DENY.search(clause) or PERMIT.search(clause)) and not (
            _TRADEOFF.search(clause) or ASK.search(clause)
        ):
            return False
    if not _TRADEOFF.search(compact):
        return False
    if _STRATEGY.search(compact):
        if re.search(r"适用规则|适用条件|历史案例|什么规则|规则是什么|怎么规定|如何计算", compact):
            return False
        return not (RULE.search(compact) and not re.search(r"右移|换机|替代|改派|推荐|两案", compact))
    return bool(
        context.get("last")
        and not SUBJECT.search(compact)
        and not RULE.search(compact)
        and re.search(
            r"好在|强在|好哪|优缺点|好处|利弊|优劣|取舍|优势|劣势|区别|差别|选哪|哪[个种套]好|更好|更优|更合适|^为啥[?。!]*$",
            compact,
        )
    )


def _headroom_question(s, raw, ids, context):
    """Only a stand-alone question may inspect the fixed sequence of a saved plan."""
    q = re.sub(r"\s+", "", raw)
    slack = re.search(
        r"开工余量|开工裕量|开工缓冲|(?:最晚|最迟).{0,10}(?:开工|开始)|"
        r"(?:任务|工序|开工).{0,8}(?:没有余量|零余量|余量为0)|"
        r"(?:能|可以).{0,5}(?:晚|推迟|延后).{0,5}(?:开工|多久|多少)",
        q,
    )
    slip = re.search(
        r"(?:晚|推迟|延迟|延后|迟|顺延)(?:了)?(?:开工|开始)?(?:[+\-负]?\d+(?:\.\d+)?|半)(?:个?小时|分|刻钟|秒)|"
        r"(?:晚|推迟|延迟|延后|迟|顺延)(?:了)?(?:开工|开始)(?:约|大约)?\d|"
        r"(?:开工|开始).{0,4}(?:推迟|延后|晚|延迟)",
        q,
    )
    if not slack and not slip:
        return None
    if (
        kind_of(q)
        or RESUME.search(q)
        or RULE.search(q)
        or TIME.search(q)
        or DENY.search(q)
        or PERMIT.search(q)
        or _EXPLICIT_REPLAN.search(q)
        or re.search("换机限制|禁止|改派至|撤回|撤销|取消|重排|新增|更改|调整计划|交期改", q)
        or set(ids) & s["machines"].keys()
    ):
        return None
    if not slack and not (re.search("开工|开始", q) and re.search("如果|假设|影响|波及|推演|[?？]", q)):
        return None
    if not context.get("last"):
        raise Clarify("请先比较调整方案，再查询开工余量或推迟开工的影响。")
    tasks = [i for i in ids if i in s["tasks"]]
    orders = [i for i in ids if i in s["orders"]]
    # Never silently turn an ambiguous duration into the illustrative boundary + 1.
    if re.search(r"\d[.．]\d|[+-]\s*\d|[负正]\s*\d|秒|半分|\d+到\d+分|\d+至\d+分", q):
        raise Clarify("请只给出一个正整数分钟数，例如“晚开工 10 分钟”。")
    duration_text = re.sub(r"(?<=\d)分(?!钟)", "分钟", raw)
    _, durations = times(duration_text)
    if slip and not durations and (not slack or re.search(r"\d", SUBJECT.sub("", raw))):
        raise Clarify("请说明晚开工的时长，例如“晚开工 10 分钟”。")
    if len(tasks) > 1 or len(durations) > 1 or (durations and not tasks):
        raise Clarify("一次只推演一项未开工任务，请明确任务编号和一个推迟时长。")
    if tasks and s["tasks"][tasks[0]]["protected"]:
        raise Clarify("已完成或正在加工的任务保持原时段，请选未开工任务。")
    if re.search("右移", q) and re.search("替代|换机", q):
        raise Clarify("请指定右移或替代中的一个方案，分别查看开工余量。")
    strategy = "right_shift" if "右移" in q else "substitute" if re.search("替代|换机方案", q) else None
    return dict(
        task=tasks[0] if tasks else None,
        orders=orders,
        minutes=durations[0] if durations else None,
        strategy=strategy,
        zero_only=bool(re.search(r"(?:无|没有|零)(?:开工)?(?:余量|缓冲)|余量(?:是|为)?[零0]", q)),
    )


def interpret(s, text, context=None, *, version=VERSION):
    """Extract non-negotiable facts, including unresolved reports and fixed external reservations."""
    legacy = version == "4.0.0"
    context = context or {}
    prior = context.get("events", s["events"])
    raw = normalize(text, s)
    raw = complete_pending(raw, context.get("pending"), s)
    ids = refs(raw, s)
    field = topic(raw, s, ids)
    if re.search(r"昨天|昨日|上周|[\d]+月\d+日|周[一二三四五六日]|明早|今晚|明晚", raw):
        raise Clarify("请以本次生产日为基准，跨日时写出“次日 01:00”这样的明确时刻。")
    if re.search(
        r"(?:交期|交付|截止)(?:时间)?(?:改|延|提前|推迟|调整)|(?:修改|调整|推迟|提前|更改)(?:订单)?交期", raw
    ):
        raise Clarify("当前只调整生产计划，不能改写课程订单交期。")
    if re.search(
        r"未定|待定|不确定|不清楚|未知|没定|说不准|(?:点|时|分|半|\d)\s*(?:或(?:者)?|还是|/)\s*(?:下午|上午)?\d",
        raw,
    ):
        raise Clarify(
            "恢复预测尚不明确，请补充一个确认的结束时间。", raw if len(times(raw)[0]) <= 1 else None
        )
    if re.search(
        r"(?:没(?:有)?|未|并非|不是|无|不用)(?:出现|发生|出|再|了)?(?:故障|异常|停|坏|宕|占用|检修|维护|保养|缺料|延误)|(?:不是|排除)(?:[MT]\d|\d+[:点时])",
        re.sub("有没有|是不是", "", raw),
    ) or re.search(
        r"(?:不能|无法|尚未|还没|没法|无法按时|恢复不了|来不及)(?:在|于)?[^，,。;]{0,14}(?:恢复|修好|复机|复产)|(?:点|时|半|分|\d)\s*(?:还没|不能|无法|未能|仍未|尚未)恢复",
        raw,
    ):
        raise Clarify("报告包含否定或更正，请只描述已确认的异常和时间。")
    if re.search(r"(?:插单|新增订单|更改工时|修改工时|删除订单|取消订单|工艺路线|工艺规划|从零排程)", raw):
        raise Clarify("当前只处理已有生产计划上的异常调整。请提供故障、占用或待料信息。")
    if version not in ("4.0.0", "4.1.0", "4.1.1") and not context.get("pending"):
        study = _headroom_question(s, raw, ids, context)
        if study:
            return dict(
                headroom=study,
                action="query",
                topic="tasks",
                subjects=ids,
                events=prior,
                changes=[],
                remove=False,
                goals=context.get("goals", []),
                allow=context.get("allow", True),
                **({"blocked": context["blocked"]} if context.get("blocked") else {}),
                queries=[text[:100]],
                text=raw,
            )
    current = version not in ("4.0.0", "4.1.0")
    check_delivery = version not in ("4.0.0", "4.1.0", "4.1.1", "4.2.0")
    delivery = delivery_scope(raw) if check_delivery else None
    if (
        check_delivery
        and version != "4.2.1"
        and "交期" in raw
        and re.search(r"(?:只|仅)(?:需|想)?(?:核对|查看|查询|查|看|问|告诉|确认)", raw)
        and not re.search(r"能否|是否|按期|可否|满足|延期|能不能|重算|重新", raw)
    ):
        delivery = "date"
    # A conditional instruction about the outcome does not hypothesize a new calendar.
    conditions = (
        re.sub(
            r"(?:如果|若|假如|要是)(?=(?:实在|仍然|仍)?(?:不能|无法|不行|不满足|不能够|做不到|来不及|会延期|不可以))",
            "",
            raw,
        )
        if delivery
        else raw
    )
    conditional = not legacy and bool(CONDITION.search(conditions))
    explicit_run = delivery == "repair" or current and bool(_EXPLICIT_REPLAN.search(re.sub(r"\s+", "", raw)))
    review = current and not explicit_run and asks_strategy_review(raw, context)
    report, blocked, policy_edit = transfers.extract(s, raw, context, conditional=conditional)
    deny = bool(DENY.search(re.sub(r"要不要|是不是|能不能|可不可以", "", report)))
    permit = bool(PERMIT.search(DENY.sub("", report))) and (
        conditional or not re.search("能否|是否|可否|吗|[?？]", report)
    )
    if deny and PERMIT.search(DENY.sub("", report)):
        raise Clarify("是否允许换机的描述不一致，请只保留一项要求。")
    allow = False if deny else True if permit else context.get("allow", True)
    goals = [
        k
        for pattern, k in (
            ("急|优先级", "urgent"),
            ("交|延误|按期|延期", "due"),
            ("变更|稳定|少改|偏移|少动", "stability"),
        )
        if re.search(pattern, raw)
    ]
    goals = goals or context.get("goals") or ["urgent", "due", "stability"]
    edits = []
    remove = bool(re.search("撤回|撤销|取消|解除|去掉", report) and kind_of(report))
    review = review and not policy_edit
    questions = review or bool(ASK.search(raw))
    schedule = bool(PLAN.search(raw) or deny or permit or policy_edit or explicit_run)
    query_only = (
        review
        or not explicit_run
        and bool(
            (questions or WHY.search(raw) or RULE.search(raw))
            and not re.search("比较|试算|请分析|请调度|给出|请调整|重算|再算|请处理|请用|重新规划|重排", raw)
        )
    )
    check_report = (
        current
        and query_only
        and (delivery in ("check", "question") or _STRATEGY.search(raw) and _TRADEOFF.search(raw))
    )
    if query_only and remove:
        remove = False
    if remove:
        kind = kind_of(report)
        stamps, durations = times(report)
        targets = refs(report, s)
        selected = [e for e in prior if e["kind"] == kind and (not targets or e["target"] in targets)]
        if len(stamps) == 2 and len(targets) == 1 and not durations:
            selected = [e for e in selected if (e["start"], e["end"]) == (stamps[0][2], stamps[1][2])]
        elif stamps or durations:
            raise Clarify("撤销时请给出与已知记录完全一致的起止时刻。")
        if len(selected) != 1 or len(targets) > 1:
            raise Clarify("请明确要撤销的单条追加异常。存在多段时请写明设备、类型及完整起止时刻。")
        edits = [{k: selected[0][k] for k in ("target", "kind", "start", "end")}]
    else:
        for part in clauses(report, s):
            kind = kind_of(part)
            stamps, durations = times(part)
            part_ids = refs(part, s)
            keys = [i for i in part_ids if i in (s["tasks"] if kind == "material" else s["machines"])]
            has_time = bool(stamps or durations)
            if kind and len(stamps) == 1 and not durations and re.search("何时|什么时候|几点|多久", part):
                if re.search(
                    r"(?:坏了|故障|报警|停机|开始|维护|占用).*(?:何时|什么时候|几点|多久).*(?:恢复|修好|结束|释放|修复|可用)",
                    part,
                ):
                    fact = re.split(r"(?:何时|什么时候|几点|多久)", part, maxsplit=1)[0].rstrip(" ,")
                    raise Clarify("请补充已确认的预计恢复或结束时间。", raw.replace(part, fact, 1))
            # Do not lose an incident merely because a question about the two
            # strategies follows it. A known event can also be referred to by name.
            reported = False
            if (
                check_report
                and kind
                and keys
                and not re.search("坏处|查询|查看|是否|有没有|故障吗|占用吗", part)
            ):
                new_event = any(not any(e["target"] == k and e["kind"] == kind for e in prior) for k in keys)
                reported = bool(
                    has_time or new_event or re.search("刚刚|刚坏|新报|发生|出现|突然|坏了|又有", part)
                )
            # Verifying an interval is read-only, even when it differs from the last known event.
            # A report followed by a separate question on delivery still carries its literal facts.
            if (
                query_only
                and not reported
                and has_time
                and not (conditional and (kind or RESUME.search(part) or CHANGE.search(part)))
                and (
                    (ASK.search(part) or WHY.search(part) or WINDOW_ASK.search(part))
                    and not re.search("怎么排|如何排|怎么调|如何调|怎么办|会影响|能否按期|如何处理", part)
                    or re.match(r"(?:请)?(?:查询|查看|核实|确认一下|查一下|查下|查查|看看|帮我查)", raw)
                )
            ):
                continue
            if not has_time:
                if not kind or (query_only and not reported):
                    continue
                describes_existing = (
                    schedule
                    and re.search(r"当前|已有|这次|本次|现有|原先|原有|快照|场景|该故障|上述|短时|初始", raw)
                    and not re.search(r"新报|发生|出现|突然|刚刚|坏了|又有", part)
                )
                if keys:
                    for key in keys:
                        known = any(e["target"] == key and e["kind"] == kind for e in prior + edits)
                        if not (known and describes_existing):
                            update_one(key, kind, part, prior, s, raw)
                elif (
                    re.search(
                        r"发生|出现|坏了|宕机|停机|报修|报警|被占|外借|检修|另有|借走|缺料|另[一有]|新故障",
                        part,
                    )
                    or not schedule
                ):
                    raise Clarify("请补充异常对象的设备号或任务号。", raw)
                continue
            if not kind and not (RESUME.search(part) or CHANGE.search(part) or len(stamps) == 2):
                if (
                    not questions
                    and (keys or re.search("时间|改|到|推|补充", part))
                    and not re.search(r"交付|交期|截止|保证|完工|交货|开工|加工", part)
                ):
                    raise Clarify("请说明这段时间对应的异常类型、设备和起止时刻。", raw)
                continue
            if re.search(r"交付|交期|截止|保证|完工|交货", part) and not kind and not RESUME.search(part):
                continue
            if (
                not keys
                and not part_ids
                and (RESUME.search(part) or CHANGE.search(part))
                and len(stamps) <= 1
            ):
                relevant = [e for e in prior if e["kind"] == (kind or "fault")]
                if len(relevant) == 1:
                    keys = [relevant[0]["target"]]
            if not keys:
                raise Clarify("请明确异常对应的设备号或待料任务号，并分别写出起止时间。", raw)
            if len(keys) > 1 and not re.search(r"同时|均|都|一起|共同|一同", part):
                raise Clarify("多台设备是否同时受影响无法确认，请分别说明时段。")
            for key in keys:
                edits.append(update_one(key, kind, part, prior, s, raw))
    if (
        not ids
        and query_only
        and context.get("subjects")
        and TIME.search(raw)
        and not kind_of(raw)
        and not edits
    ):
        ids = context["subjects"]
        field = topic(raw, s, ids)
    if (
        not edits
        and not schedule
        and not ids
        and not re.search(
            r"机床|车床|设备|订单|任务|工序|计划|交期|掉线|故障|延期|交付|急件|急单|时间窗|规则|知识|案例|影响|替代|换机|恢复|修好|复机|停多久|[D]\d\d",
            raw,
        )
        and not WHY.search(raw)
        and not review
        and not IDLE_ASK.search(raw)
    ):
        raise Clarify("可查询订单、任务、设备和调度规则，或报告异常并比较调整方案。")
    if not edits and asks_recovery(raw):
        query_only = True
        questions = True
    action = (
        "schedule"
        if edits or (schedule and not query_only) or (deny or permit) and not questions
        else "query"
    )
    simulate = conditional and not asks_recovery(raw) and bool(edits or policy_edit or deny or permit)
    if simulate:
        action = "schedule"
    events = merge(s, prior, edits, remove)
    if delivery == "check" and (
        events != prior or remove or policy_edit or allow != context.get("allow", True)
    ):
        raise Clarify(
            "本轮只查询交期，但时段或换机要求与已确认条件不同。可直接询问当前交期，或明确要求按新条件试算。"
        )
    if (
        delivery in ("check", "question", "date")
        and not review
        and not remove
        and not policy_edit
        and not deny
        and not permit
        and not context.get("pending")
        and events == prior
        and field not in ("rules", "impact")
        and (delivery in ("check", "date") or query_only)
    ):
        # Restating the confirmed calendar does not, by itself, request a new plan.
        action, field, simulate = "query", "orders", False
        edits = []
    if check_delivery and action == "schedule":
        check_stated_due(s, raw)
    if (
        not legacy
        and action == "query"
        and field not in ("rules", "why", "impact", "tasks")
        and IDLE_ASK.search(raw)
        and not set(ids) & s["orders"].keys()
    ):
        field = "machines"
    if (
        action == "query"
        and not ids
        and field == "machines"
        and IDLE_ASK.search(raw)
        and not re.search("哪些|所有|每台|各台|全部", raw)
    ):
        ids = [i for i in context.get("subjects", []) if i in s["machines"]]
    if review and action == "query":
        field = "why"
    if action == "query" and not ids and field == "plan" and context.get("subjects"):
        ids = context["subjects"]
    if action == "query":
        allow = context.get("allow", True)
        if TIME.search(raw) and WINDOW_ASK.search(raw) and set(ids) & s["tasks"].keys() and field != "rules":
            field = "tasks"
        if CHANGE_ASK.search(raw) and field not in ("rules", "why", "orders", "impact"):
            field = "why" if context.get("last") else "tasks"
    hypothetical = {}
    if action == "query":
        if asks_recovery(raw) and policy_edit:
            hypothetical = {
                "study_blocked": blocked,
                "study_allow": False if deny else True if permit else allow,
            }
        blocked = context.get("blocked", {})
    return dict(
        **hypothetical,
        **({"delivery": "date"} if delivery == "date" and action == "query" and field == "orders" else {}),
        **(
            {"delivery": "check"}
            if delivery in ("check", "question") and action == "query" and field == "orders"
            else {}
        ),
        **({"delivery": "repair"} if delivery == "repair" and action == "schedule" else {}),
        **({"strategy_review": True} if review and action == "query" and field == "why" else {}),
        **({"hypothetical": True} if simulate else {}),
        **({"blocked": blocked} if blocked else {}),
        action=action,
        topic=field,
        subjects=ids,
        events=events,
        changes=edits,
        remove=remove,
        goals=goals,
        allow=allow,
        queries=DEFAULT_QUERIES if action == "schedule" else [text[:100]],
        text=raw,
    )
