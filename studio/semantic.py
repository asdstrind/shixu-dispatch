"""Optional dense retrieval for rule documents only. Store no credentials or user queries in the index."""

from __future__ import annotations

import math
import os
import threading
import time
from uuid import uuid4

from . import VERSION
from .base import Cancelled, Problem, dump, local, parse, require, sha
from .knowledge import REFERENCE
from .transport import LIMIT, ProviderError, send

BATCH = 8
DIMENSIONS = 1024
TOP = 12


def unit(data):
    require(
        type(data) is list
        and 2 <= len(data) <= 8192
        and all(type(x) in (int, float) and math.isfinite(x) and abs(x) < 1e9 for x in data),
        "向量服务返回了无效数值。",
    )
    norm = math.hypot(*data)
    require(norm > 1e-12, "向量服务返回了空向量。")
    return [x / norm for x in data]


def embed(connection, texts, cancel):
    p = connection.profile
    model = p.get("embedding")
    require(
        p["protocol"] == "openai"
        and model
        and 1 <= len(texts) <= BATCH
        and all(isinstance(t, str) and t.strip() for t in texts),
        "请核对向量服务配置。",
    )
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": f"Dispatch-Studio/{VERSION}",
    }
    body = dict(model=model, input=list(texts), encoding_format="float")
    if p["id"] == "course":
        body["dimensions"] = DIMENSIONS

    def reader(response, _notify):
        raw = response.read(LIMIT + 1)
        require(len(raw) <= LIMIT, "向量响应过大。")
        content = parse(raw)
        data = content["data"]
        require(type(data) is list and len(data) == len(texts), "向量结果数与请求不一致。")
        result = [None] * len(texts)
        for item in data:
            index = item["index"]
            require(
                type(index) is int and 0 <= index < len(texts) and result[index] is None, "向量索引无效。"
            )
            result[index] = unit(item["embedding"])
        dim = len(result[0])
        require(
            all(len(v) == dim for v in result) and (p["id"] != "course" or dim == DIMENSIONS),
            "向量长度不一致。",
        )
        count = (content.get("usage") or {}).get("total_tokens", 0)
        return result, count if type(count) is int and 0 <= count <= 100000000 else 0

    for attempt in range(1 + min(1, p["retries"])):
        try:
            return send(
                connection,
                p["url"] + "/embeddings",
                headers.copy(),
                body,
                cancel,
                reader,
                lambda _: None,
                timeout=min(15, p["timeout"]),
            )
        except ProviderError as exc:
            if not exc.retry or attempt >= min(1, p["retries"]):
                raise
            if cancel.wait(0.4):
                raise Cancelled from exc


def corpus(library):
    return {k: d["title"] + "\n" + d["body"] for k, d in library.docs.items() if d["kind"] == "rule"}


def checked_ranks(library, queries, packet):
    """Only replay approved ranked rule IDs. The referenced text is always retrieved again locally."""
    require(
        packet["input_sha256"] == sha([library.digest, queries])
        and packet["status"] in ("hybrid", "fallback"),
        "回放检索条件与本次课程知识不一致。",
    )
    rows = packet["rankings"]
    if packet["status"] == "fallback":
        require(not rows, "回放降级记录不一致。")
        return {}
    require(len(rows) == len(queries), "向量证据条数错误。")
    allowed = set(corpus(library))
    for row in rows:
        require(
            len(row) == min(TOP, len(allowed))
            and len({hit["id"] for hit in row}) == len(row)
            and all(
                hit["id"] in allowed and type(hit["score"]) in (int, float) and -1 <= hit["score"] <= 1
                for hit in row
            )
            and row == sorted(row, key=lambda hit: (-hit["score"], hit["id"])),
            "向量排序与规则范围不一致。",
        )
    return dict(zip(queries, rows, strict=True))


def fuse(library, query, ranking, limit=5):
    """Reciprocal rank fusion. Exact rule references are never silently expanded into other IDs."""
    if REFERENCE.search(query.upper()) or not ranking:
        return library.search(query, "rule", limit)
    lexical = library.search(query, "rule", TOP)
    by_code = {d["id"]: d for d in lexical}
    sparse = {d["id"]: i for i, d in enumerate(lexical, 1)}
    dense = {d["id"]: (i, d["score"]) for i, d in enumerate(ranking, 1)}
    fused = []
    for code in sorted(sparse.keys() | dense.keys()):
        doc = by_code.get(code) or dict(library.docs[code], score=None, matched=[])
        r1 = sparse.get(code)
        r2, sim = dense.get(code, (None, None))
        score = sum(1 / (25 + i) for i in [r1, r2] if i is not None)
        fused.append(dict(doc, rank=dict(bm25=r1, vector=r2, cosine=sim, fusion=round(score, 8))))
    return sorted(fused, key=lambda doc: (-doc["rank"]["fusion"], doc["id"]))[:limit]


class Index:
    def __init__(self, root, library):
        self.root = local(root / "indexes")
        self.library = library
        self.texts = corpus(library)
        self.lock = threading.Lock()

    def read(self, path, signature):
        if not path.is_file() or path.stat().st_size > 12_000_000:
            return None
        try:
            data = parse(path.read_bytes())
            vectors = data["vectors"]
            if (
                data["index_sha256"] != signature
                or data["checksum"] != sha(vectors)
                or set(vectors) != set(self.texts)
            ):
                return None
            dims = set()
            for vector in vectors.values():
                unit(vector)
                if abs(math.hypot(*vector) - 1) > 1e-8:
                    return None
                dims.add(len(vector))
            if len(dims) != 1:
                return None
            return vectors
        except (Problem, ValueError, TypeError, KeyError, OSError):
            return None

    def retrieve(self, connection, queries, cancel, log):
        profile = connection.profile
        model = profile["embedding"]
        signature = sha([profile["url"], profile["id"], model, DIMENSIONS, sha(self.texts)])
        path = local(self.root / (signature + ".json"))
        requests = tokens = 0
        started = time.monotonic()

        def batch(texts):
            nonlocal requests, tokens
            if cancel.is_set():
                raise Cancelled
            requests += 1
            vectors, count = embed(connection, texts, cancel)
            tokens += count
            return vectors

        while not self.lock.acquire(timeout=0.1):
            if cancel.is_set():
                raise Cancelled
        try:
            vectors = self.read(path, signature)
            cached = vectors is not None
            if not cached:
                ids = list(self.texts)
                vectors = {}
                for n in range(0, len(ids), BATCH):
                    keys = ids[n : n + BATCH]
                    log("indexing", model=model, start=n + 1, end=n + len(keys), total=len(ids))
                    values = batch([self.texts[k] for k in keys])
                    vectors.update(zip(keys, values, strict=True))
                require(len({len(v) for v in vectors.values()}) == 1, "文档索引向量维度发生变化。")
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = local(path.with_suffix("." + uuid4().hex + ".tmp"))
                try:
                    temp.write_bytes(
                        dump(dict(index_sha256=signature, vectors=vectors, checksum=sha(vectors))).encode()
                    )
                    os.replace(temp, path)
                finally:
                    temp.unlink(missing_ok=True)
        finally:
            self.lock.release()
        data = batch(queries)
        rows = []
        for q in data:
            require(
                len(q) == len(next(iter(vectors.values()))), "向量模型维度发生变化，请清理相应索引后重试。"
            )
            scores = [
                dict(
                    id=code,
                    score=round(max(-1.0, min(1.0, math.fsum(a * b for a, b in zip(q, v, strict=True)))), 7),
                )
                for code, v in vectors.items()
            ]
            rows.append(sorted(scores, key=lambda d: (-d["score"], d["id"]))[:TOP])
        return dict(
            status="hybrid",
            rankings=rows,
            model=model,
            input_sha256=sha([self.library.digest, queries]),
            dimension=len(data[0]),
            rules=len(vectors),
            cached=cached,
            batches=requests,
            elapsed_ms=round((time.monotonic() - started) * 1000),
            usage={"total_tokens": tokens},
        )
