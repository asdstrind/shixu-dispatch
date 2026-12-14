"""Prepare the private Windows interpreter from a pinned, SHA-256 verified PSF archive."""

from __future__ import annotations

import argparse
import hashlib
import io
import sys
import urllib.request
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "3.14.11"
FILENAME = f"python-{VERSION}-embed-amd64.zip"
SOURCE = f"https://www.python.org/ftp/python/{VERSION}/{FILENAME}"
# https://www.python.org/downloads/release/python-31411/  Windows embeddable package (64-bit)
CHECKSUM = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
DIRECTORY = Path("runtime/python-x64")


def internal(path):
    target = (ROOT / path).resolve()
    if not target.is_relative_to(ROOT) or target == ROOT:
        raise ValueError("目标不在本项目目录中。")
    return target


def archive(fetch=False):
    source = internal(Path("tmp") / FILENAME)
    if source.exists():
        content = source.read_bytes()
    elif fetch:
        with urllib.request.urlopen(SOURCE, timeout=60) as response:
            content = response.read(20_000_000)
    else:
        raise ValueError(f"请先准备 tmp/{FILENAME}，或使用 --fetch 下载官方压缩包。")
    if hashlib.sha256(content).hexdigest() != CHECKSUM:
        raise ValueError("Python 运行包与官方 SHA-256 不符，已停止。")
    if not source.exists():
        source.parent.mkdir(parents=True, exist_ok=True)
        with source.open("xb") as out:
            out.write(content)
    with ZipFile(io.BytesIO(content)) as zf:
        entries = {name: zf.read(name) for name in zf.namelist()}
        if (
            any(Path(name).name != name or name in (".", "..") for name in entries)
            or not {"LICENSE.txt", "python.exe", "python314.zip"} <= entries.keys()
        ):
            raise ValueError("Python 运行包内容异常。")
    return entries


def install(fetch=False):
    entries = archive(fetch)
    dest = internal(DIRECTORY)
    if dest.exists():
        if set(p.name for p in dest.iterdir()) != entries.keys() or any(
            internal(dest / name).read_bytes() != data for name, data in entries.items()
        ):
            raise ValueError("已存在不同的 Python 目录，未覆盖任何文件。")
        return dest
    stage = dest.with_name("python-stage-" + uuid4().hex)
    stage.mkdir(parents=True)
    for name, data in entries.items():
        (stage / name).write_bytes(data)
    stage.rename(dest)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="仅当本地无安装包时，从 python.org 下载已固定版本。"
    )
    try:
        print(install(parser.parse_args().fetch))
    except (OSError, ValueError) as exc:
        print("准备失败。", exc, file=sys.stderr)
        sys.exit(1)
