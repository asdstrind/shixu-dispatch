"""Standalone entry point. Invoke with python -I -B -S -X utf8 dispatch.py open."""

from __future__ import annotations

import argparse
import errno
import http.client
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from studio import VERSION, course  # noqa: E402
from studio.base import BACKUPS, DATA, ROOT, Problem, dump, local, parse, require, sha  # noqa: E402
from studio.history import History  # noqa: E402
from studio.jobs import archive_catalog, sample  # noqa: E402
from studio.knowledge import Library  # noqa: E402
from studio.server import Server  # noqa: E402

PORT = 38450


@contextmanager
def service_lock(root):
    handle = local(root / "dispatch.lock").open("a+b")
    try:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Problem("此运行库正在使用，请先停止对应的工作台。") from exc
        yield
    finally:
        handle.close()


def api(port, control=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        if control:
            conn.request("POST", "/api/stop", headers={"X-Control": control})
        else:
            conn.request("GET", "/api/health")
        r = conn.getresponse()
        require(r.status == 200, "端口已被其他服务占用或控制标识不匹配。")
        reply = parse(r.read(4096))
        require(
            isinstance(reply, dict)
            and (reply.get("stopping") if control else reply.get("app") == "workshop-dispatch"),
            "端口已被其他进程占用。",
        )
        return reply
    except (OSError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def listen(port, root, token, backups):
    if port is not None:
        return Server(port, root, token, backups)
    try:
        return Server(PORT, root, token, backups)
    except OSError as exc:
        if exc.errno not in {errno.EADDRINUSE, errno.EACCES, 10048, 10013}:
            raise
        # Claim a free loopback port in one bind. Never stop a foreign listener.
        return Server(0, root, token, backups)


def serve(port, root, backups):
    with service_lock(root):
        control = local(root / "control.local.json")
        token = secrets.token_hex(32)
        with listen(port, root, token, backups) as server:
            tmp = local(root / "control.tmp")
            tmp.write_text(dump(dict(port=server.server_port, pid=os.getpid(), token=token)), encoding="utf8")
            os.replace(tmp, control)
            print("车间动态调度智能体", VERSION, server.origin, flush=True)
            try:
                server.serve_forever(poll_interval=0.15)
            except KeyboardInterrupt:
                pass
            finally:
                control.unlink(missing_ok=True)


def control_record(root):
    path = local(root / "control.local.json")
    try:
        data = parse(path.read_bytes())
    except (OSError, ValueError, Problem):
        return {}
    if (
        isinstance(data, dict)
        and type(data.get("port")) is int
        and 1024 <= data["port"] <= 65535
        and isinstance(data.get("token"), str)
    ):
        return data
    return {}


def owner(root, port, health):
    data = control_record(root)
    if (
        health
        and data
        and data["port"] == port
        and health.get("instance") == sha(["service", data["token"]])[:24]
    ):
        return data
    return None


def status(root, requested=None):
    port = requested if requested is not None else control_record(root).get("port")
    if port is None:
        return dict(ok=False, occupied=False)
    try:
        health = api(port)
    except (Problem, ValueError):
        return dict(ok=False, occupied=True)
    if not owner(root, port, health):
        return dict(ok=False, occupied=bool(health))
    return dict(health, port=port, url=f"http://127.0.0.1:{port}/")


def start(port, root, instance, offline):
    health = status(root)
    if not health["ok"]:
        if port is not None:
            require(
                not status(root, port).get("occupied"),
                "指定端口已被其他服务占用。省略 --port 可自动选择可用端口。",
            )
        argv = [
            sys.executable,
            "-I",
            "-B",
            "-S",
            "-X",
            "utf8",
            str(ROOT / "dispatch.py"),
            "serve",
        ]
        if port is not None:
            argv.extend(["--port", str(port)])
        if instance:
            argv.extend(["--instance", instance])
        if offline:
            argv.append("--offline")
        env = {
            k: os.environ[k]
            for k in (
                "WINDIR",
                "SystemRoot",
                "COMSPEC",
                "USERPROFILE",
                "HOME",
                "HOMEDRIVE",
                "HOMEPATH",
                "SYSTEMDRIVE",
                "LANG",
                "DISPATCH_OFFLINE",
            )
            if k in os.environ
        }
        env["TMP"] = env["TEMP"] = str(root)
        process = subprocess.Popen(
            argv,
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )
        for _ in range(100):
            health = status(root)
            if health["ok"]:
                break
            if process.poll() is not None:
                raise Problem("启动失败，可使用 serve 在前台查看错误。")
            time.sleep(0.1)
    require(health["ok"], "服务启动超时，请检查进程或端口。")
    require(port is None or port == health["port"], "该运行库已在其他端口运行，请先查看 status 或停止服务。")
    require(health["version"] == VERSION, "当前工作台版本不同，请先停止再启动。")
    require(
        health["offline"] or not (offline or os.getenv("DISPATCH_OFFLINE") == "1"),
        "服务已在可联网模式运行，请先停止再以 --offline 启动。",
    )
    return health["url"]


def stop(root, port):
    if port is None:
        port = control_record(root).get("port")
        if port is None:
            return "工作台未运行。"
    health = api(port)
    if not health:
        return "工作台未运行。"
    path = local(root / "control.local.json")
    data = owner(root, port, health)
    require(data, "该端口不属于当前实例。")
    require(api(port, data["token"]), "停止请求未成功。")
    for _ in range(100):
        if not path.exists():
            try:
                with service_lock(root):
                    return "工作台已停止。"
            except Problem:
                pass
        time.sleep(0.1)
    raise Problem("服务仍在退出中，请稍后查看 status。")


def verify(root):
    lib = Library()
    try:
        stats = course.verify_files()
        stats.update(
            version=VERSION,
            python=sys.version.split()[0],
            sqlite=sqlite3.sqlite_version,
            knowledge=len(lib.docs),
        )
        if (root / "history.sqlite3").exists():
            stats["history"] = History(root, initialize=False).verify()
        stats["archives"] = {
            group: [sample(ref, group)["ref"] for ref in refs] for group, refs in archive_catalog().items()
        }
        return stats
    finally:
        lib.close()


def maintenance(args, backups):
    print("时序 · 车间动态调度工作台", VERSION)
    print(
        "1. 核验课程原件、知识库与实测存档\n2. 备份调度历史\n3. 从备份恢复历史（请先停止工作台）\n4. 本地自动化测试\n5. 查看服务状态\n0. 退出"
    )
    choice = input("选择操作 ").strip()
    if choice == "0":
        return False
    choices = {"1": "verify", "2": "backup", "3": "restore", "4": "test", "5": "status"}
    require(choice in choices, "请选择 0 到 5 之间的编号。")
    args.action = choices[choice]
    if args.action == "restore":
        files = sorted(backups.glob("dispatch-*.zip"), reverse=True)
        require(files, "尚无历史备份。")
        for i, f in enumerate(files, 1):
            print(i, f.name)
        idx = input("输入要恢复的备份序号，直接回车取消 ").strip()
        if not idx:
            return False
        require(idx.isdecimal() and 0 < int(idx) <= len(files), "备份序号无效。")
        args.file = files[int(idx) - 1].name
        print("将恢复", args.file, "。当前有效历史将先备份。")
        if input("输入 Y 继续，其他键取消 ").strip().upper() != "Y":
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description="第三题 · 车间动态调度智能体")
    parser.add_argument(
        "action",
        choices=(
            "open",
            "start",
            "serve",
            "stop",
            "status",
            "verify",
            "backup",
            "restore",
            "backups",
            "maintain",
            "test",
        ),
    )
    parser.add_argument("file", nargs="?")
    parser.add_argument("--port", type=int, help="固定端口，默认优先使用 38450，遇占用自动选择空闲端口")
    parser.add_argument("--instance", default="", help="使用 tmp 下的独立验收实例")
    parser.add_argument("--offline", action="store_true", help="本进程禁止使用云端模型")
    args = parser.parse_args()
    require(
        (args.port is None or 1024 <= args.port < 65536)
        and re.fullmatch(r"[a-zA-Z0-9_-]{0,50}", args.instance),
        "端口或实例名无效。",
    )
    require(
        hasattr(sqlite3.Connection, "deserialize") and sqlite3.sqlite_version_info >= (3, 38),
        "需要支持 SQLite 序列化和 FTS5 的 Python 3.11 及以上版本。",
    )
    root = local(ROOT / "tmp" / ("dispatch-" + args.instance)) if args.instance else local(DATA)
    backups = root / "backups" if args.instance else local(BACKUPS)
    root.mkdir(parents=True, exist_ok=True)
    if args.offline:
        os.environ["DISPATCH_OFFLINE"] = "1"
    if args.action == "maintain" and not maintenance(args, backups):
        return 0
    if args.action == "serve":
        return serve(args.port, root, backups)
    if args.action in ("open", "start"):
        url = start(args.port, root, args.instance, args.offline)
        print("车间动态调度智能体", VERSION, url)
        if args.action == "open":
            webbrowser.open(url)
    elif args.action == "status":
        print(dump(status(root, args.port)))
    elif args.action == "stop":
        print(stop(root, args.port))
    elif args.action == "verify":
        print(dump(verify(root)))
    elif args.action == "backup":
        print(History(root).backup(backups))
    elif args.action == "backups":
        for f in sorted(backups.glob("dispatch-*.zip"), reverse=True):
            print(f.name)
    elif args.action == "restore":
        require(
            args.file and re.fullmatch(r"dispatch-[\w-]+\.zip", args.file),
            "请指定 backups 列出的 ZIP 文件名。",
        )
        with service_lock(root):
            print(dump(History(root, initialize=False).restore(backups / args.file, backups)))
    elif args.action == "test":
        import unittest

        suite = unittest.defaultTestLoader.discover(str(ROOT / "qa"), top_level_dir=str(ROOT))
        ok = unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
        return int(not ok)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        sys.exit(1)
    except (Problem, sqlite3.Error, OSError) as exc:
        print(
            str(exc)
            if isinstance(exc, Problem)
            else "本地运行失败，请检查端口、权限和运行库。" + type(exc).__name__,
            file=sys.stderr,
        )
        sys.exit(1)
