"""Shared wire primitives. No rules, credentials or production records live here."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "studio"
COURSE = ROOT / "doc" / "车间制造执行智能体_课程配套资料" / "03_车间动态调度"
WEB = HOME / "web"
DATA = ROOT / "runtime" / "dispatch"
BACKUPS = ROOT / "backups" / "dispatch"
SHANGHAI = timezone(timedelta(hours=8))
STRATEGIES = {"right_shift": "任务右移", "substitute": "设备替代"}
KINDS = {"fault": "故障", "busy": "外部占用", "maintenance": "维护", "material": "待料"}
METHODS = {
    "milling": "铣削",
    "turning": "车削",
    "drilling": "钻孔",
    "finishing": "精加工",
    "inspection": "检验",
}
STATES = {"completed": "已完成", "running": "执行中", "pending": "未开始"}


class Problem(Exception):
    """A message that contains no raw provider or exception details and may be shown to users."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Clarify(Problem):
    def __init__(self, message, pending=None):
        super().__init__(message)
        self.pending = pending


class Cancelled(Exception):
    pass


def require(test, message, status=400):
    if not test:
        raise Problem(message, status)


def now():
    return datetime.now(SHANGHAI).isoformat(timespec="milliseconds")


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False, sort_keys=True)


def unique(pairs):
    data = {}
    for k, value in pairs:
        require(k not in data, "JSON 含重复字段。")
        data[k] = value
    return data


def parse(raw):
    def bad(_):
        raise Problem("JSON 含无效数字。")

    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=bad)
        dump(value).encode("utf8")
        return value
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise Problem("请检查 JSON 格式与 UTF-8 编码。") from exc


def sha(obj):
    return hashlib.sha256(obj if isinstance(obj, bytes) else dump(obj).encode()).hexdigest()


def clock(minute):
    if minute is None:
        return "未确定"
    days, rest = divmod(minute, 1440)
    prefix = "" if not days else "次日 " if days == 1 else f"+{days}天 "
    return prefix + f"{rest // 60:02d}:{rest % 60:02d}"


def span(row):
    return clock(row["start"]) + "–" + clock(row["end"])


def local(path):
    path = Path(path).resolve()
    require(path.is_relative_to(ROOT) and path != ROOT, "文件路径超出项目目录。")
    return path


def normalized(text):
    return unicodedata.normalize("NFKC", text).strip()


def sensitive(text, *, identifier=False):
    return (
        re.search(
            r"(?i)bearer\s+\S|(?:api[-_ ]?key|access[-_ ]?token|password|密钥|令牌)\s*[:=：]|"
            r"(?:sk|ak|key|oc|ghp|gsk)[-_][A-Za-z0-9._-]{8,}|"
            + (r"[A-Za-z0-9]{36,}" if identifier else r"[A-Za-z0-9_./+-]{36,}"),
            normalized(text),
        )
        is not None
    )
