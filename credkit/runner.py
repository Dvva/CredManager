# -*- coding: utf-8 -*-
"""子进程执行：边跑边过滤 stdout/stderr，保证密文不会原样回到调用方。

为什么用线程读管道：Windows 的 select 不支持管道，用线程是唯一可移植的做法
（Popen + 两个 reader 线程，主线程 wait）。

为什么要 tail 缓冲：秘密可能跨两次 read() 出现在边界上。做法是每次只把
"最后一个换行之前"的内容吐出去，尾巴留 TAIL_KEEP 字节，等下一块拼过来再处理。
正常行（< TAIL_KEEP）因此不会被切断。
"""

from __future__ import annotations

import codecs
import subprocess
import sys
import threading
from typing import IO

from .errors import CredError, EXIT_CONFIG
from .security import Redactor

# 无换行超长行时，最多保留这么多字符等待下一块。必须大于最长秘密。
TAIL_KEEP = 4096

# 单次读取块大小。
CHUNK = 8192


def run_filtered(
    argv: list[str],
    env: dict,
    redactor: Redactor,
    out: IO | None = None,
    err: IO | None = None,
    cwd: str | None = None,
) -> tuple[int, dict]:
    """执行命令并把两路输出过滤后转发。

    返回:
        (退出码, 统计字典 {"out": 输出侧命中数, "err": 错误侧命中数})
    异常:
        CredError(EXIT_CONFIG) —— 命令不存在。
    """
    out = out or sys.stdout
    err = err or sys.stderr
    stats = {"out": 0, "err": 0}

    try:
        proc = subprocess.Popen(
            argv,
            env=env,
            cwd=cwd,
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
    except FileNotFoundError:
        raise CredError("命令不存在：%s" % argv[0], EXIT_CONFIG)
    except OSError as exc:
        raise CredError("命令无法启动：%s（%s）" % (argv[0], exc), EXIT_CONFIG)

    threads = [
        threading.Thread(target=_pump, args=(proc.stdout, out, redactor, stats, "out"), daemon=True),
        threading.Thread(target=_pump, args=(proc.stderr, err, redactor, stats, "err"), daemon=True),
    ]
    for thread in threads:
        thread.start()

    code = proc.wait()
    for thread in threads:
        thread.join(timeout=5)
    return code, stats


def _pump(stream, target, redactor: Redactor, stats: dict, key: str) -> None:
    """从管道读书，按行边界过滤后写目标，尽量保持实时输出。"""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    carry = ""

    def emit(text: str) -> None:
        if not text:
            return
        cleaned, hits = redactor.redact(text)
        stats[key] += hits
        target.write(cleaned)
        target.flush()

    try:
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            data = carry + decoder.decode(chunk)
            newline = data.rfind("\n")
            if newline >= 0:
                emit(data[: newline + 1])
                carry = data[newline + 1 :]
            else:
                carry = data
                # 没有换行也没有超过保留量，继续攒。
                if len(carry) > TAIL_KEEP:
                    emit(carry[:-TAIL_KEEP])
                    carry = carry[-TAIL_KEEP:]
    finally:
        try:
            stream.close()
        except OSError:
            pass
        # 收尾：把残留和 decoder 尾字节一起吐出。
        try:
            emit(carry + decoder.decode(b"", final=True))
        except Exception:
            emit(carry)
