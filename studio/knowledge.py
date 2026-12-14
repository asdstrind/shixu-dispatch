"""Small, deterministic Chinese BM25 index. Public explanations of topic 3 rules and simulated cases."""

from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import closing

from .base import HOME, normalized, require, sha
from .course import clone

REFERENCE = re.compile(r"(?<![A-Z0-9-])(?:HC-)?D\d{2}(?![A-Z0-9])")
# Query expansion bridges colloquial wording. The excerpts retain public rule identifiers.
SYNONYMS = [
    ("换机|改派|转机|别的机器|换设备|换台|转到|替代设备", "设备替代 候选设备 连续空闲窗口"),
    ("停机|宕机|坏了|报修", "故障"),
    ("挪后|顺延|往后推|等修好", "任务右移"),
    ("在制|正在加工|干到一半|做到一半|已开工", "正在执行 保持原设备"),
    ("空档|空挡|空闲|够不够|插空|能否放下", "连续可用窗口"),
    ("急单|急件|优先级", "紧急任务 交期"),
    ("迟交|超期|晚交|交不上|拖期", "延期 交期"),
    ("最早|至少晚|必然|一定晚|来不及", "交期下界"),
    ("推迟修好|维修延长|恢复时间变化|改到", "恢复时间 不确定性 预计修复时间再次变化"),
    ("前置|先后关系|后一道|后续", "工序依赖 前序 后序"),
    ("撞车|冲突|重合|同时加工|首尾相接", "区间冲突 重叠"),
    ("变化大小|偏了|偏移", "开始时间总偏移量"),
    ("哪台能做|候选|有资格", "候选设备 加工能力"),
    ("时长|整批|乘数量", "整批工时"),
]


def terms(text):
    for token in re.findall(r"[A-Z0-9]+|[\u3400-\u9fff]+", normalized(text).upper()):
        if token.isascii():
            yield token
        else:
            for n in (2, 3):
                yield from (token[i : i + n] for i in range(len(token) - n + 1))


def documents():
    with closing(clone()) as db:
        cases = {r["case_id"]: dict(r) for r in db.execute("SELECT * FROM historical_dispatching_cases")}
    docs = {}
    raw = (HOME / "rules.tsv").read_bytes()
    digest = sha(raw)
    require(digest == "3a60b53724744dac4cd5d466446048412cc11c939dc4538b184ec7b5972e972e", "公开版规则索引不完整。")
    for line, row in enumerate(raw.decode("utf-8").splitlines(), 1):
        code, title, body = row.split("\t")
        case = cases.get(code)
        require(code not in docs and title and body, "公开版规则条目不完整。")
        require(not case or case["title"] == title, "案例与模拟数据库不符。")
        docs[code] = dict(
            id=code,
            title=title,
            kind="case" if case else "rule",
            topic=COURSE_NAME,
            body=body,
            file="studio/rules.tsv",
            line=line,
            file_sha256=digest,
            sha256=sha([code, title, body]),
            scope="第三题规则释义。案例只解释调度方法，数值以所选快照为准。",
            anchor=case["anchor"] if case else code,
            dataset=case["dataset_id"] if case else None,
        )
    require(set(docs) == {f"D{i:02d}" for i in range(1, 33)} | cases.keys(), "调度规则或案例缺失。")
    return dict(sorted(docs.items()))


COURSE_NAME = "03_车间动态调度"


class Library:
    def __init__(self):
        self.docs = documents()
        self.digest = sha(self.docs)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("CREATE VIRTUAL TABLE idx USING fts5(code UNINDEXED,title,body)")
        self.db.executemany(
            "INSERT INTO idx VALUES(?,?,?)",
            ((i, " ".join(terms(d["title"])), " ".join(terms(d["body"]))) for i, d in self.docs.items()),
        )
        self.db.commit()

    def close(self):
        self.db.close()

    def get(self, ids):
        require(all(i in self.docs for i in ids), "未找到引用的课程规则，暂停推荐。")
        return [self.docs[i] for i in dict.fromkeys(ids)]

    def search(self, text, kind="rule", limit=5):
        require(
            kind in ("rule", "case", "all") and type(limit) is int and 1 <= limit <= 40,
            "知识检索范围不正确。",
        )
        require(isinstance(text, str) and len(text) <= 600, "检索词过长。")
        text = normalized(text).upper()
        allowed = {i for i, doc in self.docs.items() if kind in ("all", doc["kind"])}
        exact = list(dict.fromkeys(REFERENCE.findall(text)))
        if not text or exact:
            ids = [i for i in (exact or self.docs) if i in allowed]
            return [dict(self.docs[i], matched=[i] if text else [], score=None) for i in ids[:limit]]
        additions = " ".join(expansion for pattern, expansion in SYNONYMS if re.search(pattern, text))
        words = sorted(
            set(terms(text + " " + additions))
            - {
                "什么",
                "怎么",
                "如何",
                "请问",
                "为什么",
                "我的",
                "可以",
                "如果",
                "是否",
                "进行",
                "应该",
                "能否",
                "为何",
                "不能",
                "需要",
                "哪些",
                "什么时候",
                "时刻为",
                "为什",
                "么办",
                "办法",
                "问题",
            },
            key=lambda w: (-len(w), w),
        )[:180]
        if not words:
            return []
        expression = " OR ".join(f'"{word}"' for word in words)
        with self.lock:
            rows = self.db.execute(
                "SELECT code, title, body, bm25(idx,0,5,1) FROM idx WHERE idx MATCH ? ORDER BY 4,code",
                (expression,),
            ).fetchall()
        hits = []
        for code, title, body, rank in rows:
            if code not in allowed:
                continue
            matched = sorted(
                set(words).intersection((title + " " + body).split()), key=lambda w: (-len(w), w)
            )
            if (
                len(matched) == 1
                and matched[0] in {"设备", "任务", "时间", "计划", "状态", "调度", "生产"}
                and len(text) > 4
            ):
                continue
            hits.append(dict(self.docs[code], score=round(-rank, 6), matched=matched[:12]))
        return hits[:limit]
