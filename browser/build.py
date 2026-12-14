"""Build a static, self-contained WebAssembly distribution from an explicit file list.

No API key, configuration file, history database, local runtime or shell variable
is read into the site. The only third-party runtime is the locked Pyodide build.
Run npm ci --prefix browser --ignore-scripts, then python browser/build.py.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from studio import course  # noqa: E402
from studio.base import COURSE, HOME, WEB, sha  # noqa: E402
from studio.lab import Lab  # noqa: E402

# pyodide@314.0.8. Verify local copies independently of npm's archive integrity check.
PYODIDE = {
    "pyodide.mjs": "1bb8cc14f9405aaa7cd4e00c12edd0a8539de9cc026618d6ee5a9663f367dc70",
    "pyodide.asm.mjs": "22514b8be6980e28a02c8b1d6387ce8dfe666fc4edf8d547cff5dce29ff4d972",
    "pyodide.asm.wasm": "e14d49ceca9b4a0e274ea918f3a898de2d3880b6e5573a6cfe1a2267ecc70329",
    "python_stdlib.zip": "2bd3394a145bfbbe5bbc9d9d6ab9136abbb986c6fef6c142b3a2962227aa5c28",
    "pyodide-lock.json": "5dc2fc119108bc148c7457dc86e7675b5c87e1cafd420b9c34c1eaef7b36c010",
}

# The engine is synchronous on desktop. Only the call paths reaching the model
# need to yield to fetch() on the web. Enumerate and verify every link instead
# of blocking with synchronous XHR, using a credentials proxy or requiring JSPI.
ASYNC_LINKS = {
    "transport": {"request": ["send"], "complete": ["request"], "probe": ["complete", "embed"]},
    "decisions": {
        "ask": ["transport.complete"],
        "read_report": ["decisions.ask"],
        "choose": ["decisions.ask"],
        "select": ["decisions.ask"],
    },
    "semantic": {"embed": ["send"], "batch": ["embed"], "retrieve": ["batch", "batch"]},
    "agent": {
        "prepare_search": ["self.index.retrieve"],
        "run": [
            "decisions.read_report",
            "self.prepare_search",
            "self.prepare_search",
            "decisions.choose",
            "decisions.select",
        ],
    },
    "jobs": {"_work": ["agent.run"]},
    "coach": {"_select": ["engine.ask"], "ask": ["_select"]},
    "lab": {"handle": ["coach.ask"]},
    "guide": {"replay": ["coach.ask"]},
    "server": {
        "get_api": ["replay"],
        "question": ["lab.handle"],
        "post_api": ["self.question", "lab.handle", "probe"],
    },
}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Source changed, review browser binding for {old[:45]}")
    return text.replace(old, new)


def for_browser(name, text):
    if name not in ASYNC_LINKS:
        return text
    if name == "transport":
        start = text.index("def send(")
        text = (
            text[:start]
            + "from web_transport import send, retry_pause\n\n\n"
            + text[text.index("def complete(") :]
        )
    if name == "semantic":
        text = replace_once(text, "import threading", "import asyncio\nfrom web_transport import retry_pause")
        text = replace_once(text, "threading.Lock()", "asyncio.Lock()")
        text = replace_once(
            text,
            "while not self.lock.acquire(timeout=0.1):\n            if cancel.is_set():\n                raise Cancelled",
            "await self.lock.acquire()",
        )
        text = replace_once(
            text,
            "        try:\n            vectors = self.read",
            "        try:\n            if cancel.is_set():\n                raise Cancelled\n            vectors = self.read",
        )
    if name in ("semantic", "transport"):
        text = replace_once(text, "if cancel.wait(", "if await retry_pause(cancel, ")
    # AST offsets are UTF-8 byte offsets. Preserve original comments and line numbers.
    tree = ast.parse(text)
    lines = text.encode().splitlines(keepends=True)
    marks = []
    found = {}
    links = ASYNC_LINKS[name]
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef) or fn.name not in links:
            continue
        marks.append((fn.lineno, fn.col_offset, b"async "))
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            symbol = ast.unparse(node.func)
            if symbol in links[fn.name]:
                found.setdefault(fn.name, []).append(symbol)
                marks.append((node.lineno, node.col_offset, b"await "))
    if {k: sorted(v) for k, v in found.items()} != {k: sorted(v) for k, v in links.items()}:
        raise ValueError(f"Unexpected asynchronous edges in {name}: {found}")
    for line, col, insertion in sorted(marks, reverse=True):
        buf = lines[line - 1]
        lines[line - 1] = buf[:col] + insertion + buf[col:]
    code = b"".join(lines).decode()
    compile(code, name + ".py", "exec")
    return code


def normalized(path):
    return path.read_text("utf8").encode()


def engine():
    inputs = {}
    for file in sorted(HOME.glob("*.py")):
        if not re.fullmatch(r"[a-z_]+\.py", file.name):
            raise ValueError(file.name)
        inputs["studio/" + file.name] = for_browser(file.stem, file.read_text("utf8")).encode()
    for name in ("course.sha256.json", "rules.tsv"):
        inputs["studio/" + name] = normalized(HOME / name)
    if len(course.MANIFEST) != 9:
        raise ValueError("The web edition uses the database and eight scenario files only")
    for name in course.MANIFEST:
        if not re.fullmatch(
            r"dynamic_dispatching\.db|scenarios/(required/S[123]|extended/E0[1-5])\.json", name
        ):
            raise ValueError(name)
        inputs[(COURSE / name).relative_to(ROOT).as_posix()] = course.source(name)
    guide = "acceptance/v5/walkthrough.json"
    inputs[guide] = normalized(ROOT / guide)
    for name in ("web_runtime.py", "web_transport.py"):
        inputs[name] = normalized(HERE / name)
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        for name, data in sorted(inputs.items()):
            entry = ZipInfo(name)
            # Do not let the builder OS change the central directory or app cache key.
            entry.create_system = 3
            z.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=8)
    return out.getvalue()


def preview():
    """Use the very same two verified plans for the uncredentialed setup preview."""
    sim = Lab(None, "S2")
    plans = sim.replan(dict(allow=True, blocked={}, recoveries={}))["tracks"]
    from studio.guide import ARCHIVE

    expected = json.loads(ARCHIVE.read_bytes())["verified"]
    for method, t in plans.items():
        if sha([t["plan"], t["metrics"]]) != expected[method]:
            raise ValueError("S2 preview is out of date")
    return dict(
        fault=sim.s["events"][0],
        machines={
            key: dict(skills=value["skills"], name=value["name"]) for key, value in sim.s["machines"].items()
        },
        tracks={k: {field: t[field] for field in ("plan", "orders", "metrics")} for k, t in plans.items()},
    )


def build():
    content = {}
    for f, checksum in PYODIDE.items():
        payload = (HERE / "node_modules" / "pyodide" / f).read_bytes()
        if hashlib.sha256(payload).hexdigest() != checksum:
            raise ValueError(f"Unexpected runtime: {f}. Use npm ci --prefix browser --ignore-scripts")
        content["py/" + f] = payload
    for f in sorted(WEB.iterdir()):
        if re.fullmatch(r"[a-z-]+\.(?:js|css|svg)", f.name):
            content[f.name] = normalized(f)
    for f in ("platform.js", "start.js", "worker.js", "vault.js", "access.css", "providers.js"):
        content[f] = normalized(HERE / f)
    content["engine.zip"] = engine()
    content["preview.js"] = ("export default " + json.dumps(preview(), ensure_ascii=False) + "\n").encode()
    content["worker.js"] = replace_once(
        content["worker.js"].decode(), "__ENGINE_HASH__", sha(content["engine.zip"])
    ).encode()
    # Fingerprinted app code for consistent upgrades. Keep the large, pinned runtime cache stable.
    build_id = sha({k: sha(b) for k, b in sorted(content.items())})[:16]
    prefix = "app-" + build_id + "/"
    html = (WEB / "index.html").read_text("utf8")
    html = replace_once(html, 'content="__DISPATCH_TOKEN__"', 'content="local-worker"')
    html = replace_once(
        html,
        '<meta charset="utf-8" />',
        """<meta charset="utf-8" />
    <meta name="referrer" content="no-referrer" />
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; object-src 'none'; script-src 'self'; connect-src 'self'; worker-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; form-action 'none'" />""",
    )
    html = replace_once(
        html,
        '<script type="module" src="./app.js"></script>',
        """<link rel="stylesheet" href="./access.css" />
    <script type="module" src="./start.js"></script>""",
    )
    html = html.replace('href="./', 'href="./' + prefix).replace('src="./', 'src="./' + prefix)
    html = replace_once(
        html,
        "<body>",
        """<body class="entering">
    <div id="access"><div class="access-loading" role="status">时序 · 正在准备浏览器工作台…</div></div>""",
    )
    html = replace_once(
        html, "请启用 JavaScript 以使用调度工作台。", "请启用 JavaScript 和 WebAssembly 以使用调度工作台。"
    )
    site = ROOT / "site"
    result = {
        ("runtime-314.0.8/" + k[3:] if k.startswith("py/") else prefix + k): v for k, v in content.items()
    }
    result.update(
        {
            "index.html": html.encode(),
            ".nojekyll": b"",
            "mark.svg": content["mark.svg"],
            "NOTICE.txt": normalized(HERE / "NOTICE.txt"),
        }
    )
    for label in ("CPython", "Pyodide"):
        name = "LICENSE-" + label + ".txt"
        result[name] = (HERE / name).read_bytes()
    # Clean only prior generated outputs listed in the local build manifest.
    previous = ROOT / "tmp" / "web-files.json"
    if site.is_symlink() or site.resolve().parent != ROOT:
        raise ValueError("Unexpected site directory")
    if previous.is_file():
        for name, digest in json.loads(previous.read_bytes()).items():
            path = site / name
            if (
                path.is_file()
                and name not in result
                and path.resolve().is_relative_to(site)
                and sha(path.read_bytes()) == digest
            ):
                path.unlink()
    for name, data in result.items():
        path = site / name
        if not path.resolve().is_relative_to(site):
            raise ValueError(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
    if {p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()} != result.keys():
        raise ValueError("Unexpected files in site, use a fresh checkout")
    previous.parent.mkdir(exist_ok=True)
    previous.write_text(json.dumps({n: sha(b) for n, b in result.items()}, indent=2), encoding="utf8")
    print(f"site/ {build_id} · {len(result)} files · {sum(map(len, result.values())):,} bytes")


if __name__ == "__main__":
    build()
