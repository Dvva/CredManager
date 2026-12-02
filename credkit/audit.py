# -*- coding: utf-8 -*-
"""使用审计：记"什么时候、哪个站、跑了什么命令、结果如何"。

绝不记录值本身。argv 也会先过一遍脱敏，防止有人把 token 写在命令行上。
审计失败不能影响主流程（测试脚本不能因为写日志失败而挂），所以所有异常吞掉，
只返回 False。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

AUDIT_NAME = "audit.log"


def audit_path(home: Path) -> Path:
    return Path(home) / AUDIT_NAME


def record(home: Path, **event) -> bool:
    """追加一条 JSONL 审计记录。

    参数:
        home: CRED_HOME（审计文件放在它下面）。
        **event: 任意可 JSON 序列化的字段，建议包含 kind/site/argv/code/hits。
    返回:
        写入成功返回 True；任何 IO 错误返回 False，不抛异常。
    """
    try:
        path = audit_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event},
            ensure_ascii=False,
        )
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")
        _chmod_600(path)
        return True
    except (OSError, TypeError, ValueError):
        return False


def read_recent(home: Path, limit: int = 30) -> list[dict]:
    """读最近的审计记录（文件本身不大，整读后切尾）。"""
    path = audit_path(home)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    rows = []
    for line in lines[-max(1, limit) :]:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _chmod_600(path: Path) -> None:
    try:
        import os

        os.chmod(path, 0o600)
    except OSError:
        pass
