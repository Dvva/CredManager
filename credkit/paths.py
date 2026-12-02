# -*- coding: utf-8 -*-
"""路径、文件与文本工具。

这一层只管"东西放在哪、怎么安全写"，不含任何业务判断：
不认识站点、不认识 cookie、不认识命令行。

依赖：仅标准库 + errors。任何模块都可以依赖这里，它不依赖任何业务模块。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
import tomllib
from pathlib import Path

from .errors import EXIT_CONFIG, CredError


def now_iso() -> str:
    """本地时区的 ISO 时间戳，形如 2026-12-03T01:45:12+0800。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def expand(p: str | os.PathLike) -> Path:
    """展开 ~ 与环境变量，返回 Path。"""
    return Path(os.path.expanduser(os.path.expandvars(str(p))))


def cred_home() -> Path:
    """凭据根目录：优先 CRED_HOME，否则 ~/.config/cred。"""
    env = os.environ.get("CRED_HOME")
    if env:
        return expand(env)
    return Path.home() / ".config" / "cred"


def setup_stdout() -> None:
    """把标准流强制成 UTF-8。Windows 控制台默认 GBK，中文会乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def chmod_600(path: Path) -> None:
    """尽力收紧权限。Windows 上只影响只读位，失败忽略。"""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_toml(path: Path) -> dict:
    """读 TOML；文件不存在返回空字典。缺 tomllib 时抛配置错误。"""
    if not path.is_file():
        return {}
    if tomllib is None:
        raise CredError("当前 Python 没有 tomllib，需要 3.11+", EXIT_CONFIG)
    with path.open("rb") as fh:
        return tomllib.load(fh)


def save_text(path: Path, text: str, backup: bool = True) -> None:
    """原子写入；默认给旧文件留一份带时间戳的备份。

    先写 .tmp 再 os.replace，避免写一半断电留下残缺文件。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and path.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, path.with_name(path.name + ".bak-" + stamp))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    chmod_600(path)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize(name: str) -> str:
    """别名/站点名归一化：去空白 + casefold。"""
    return name.strip().casefold()
