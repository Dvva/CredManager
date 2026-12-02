# -*- coding: utf-8 -*-
"""AI 专用接口（`cred ai ...`）。

设计目标只有一句：**AI 能用凭据，但读不到凭据内容**。

为此这个模块把"读值"变成三种受控交付形态：
    run   —— 注入给子进程执行，输出自动脱敏（最安全，首选）
    file  —— 生成一个 0600 文件并只返回路径（AI 需要文件时用，内容它自己不去读）
    check/ensure —— 只回答登录态是否有效，不接触内容

依赖关系：只依赖 credkit 内部模块 + 由调用方注入的 port 对象和 refresher 回调，
不 import cred，因此与 cred.py 没有循环依赖。

输出契约（供测试脚本/agent 解析）：
    ok <site> sha256=<8位> expires=<ISO|null> status=<ok|stale|needs_login>
    exported <site> -> <path>
    err <site> <原因>
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from . import audit, inject, runner, security
from .errors import (
    EXIT_CONFIG,
    EXIT_NEEDS_LOGIN,
    EXIT_OK,
    EXIT_STALE,
    CredError,
)

# AI 模式下直接拒绝的旧命令：它们都会把明文写进标准输出或剪贴板。
AI_BLOCKED_COMMANDS = frozenset(
    {"print", "get", "show", "export", "copy", "path", "import"}
)

# 交付给 AI 的文件默认放在这里，可用 `cred ai clean` 清理。
EXPORT_DIRNAME = "exports"


def ai_mode_enabled() -> bool:
    """环境变量 CRED_AI 是否为真值（1/true/yes/on 都算）。"""
    raw = os.environ.get("CRED_AI", "").strip().lower()
    return raw not in ("", "0", "false", "no", "off")


# ---------- argparse 注册 ----------

def register(sub: argparse._SubParsersAction, handler=None) -> None:
    """把 `ai` 子命令挂到 cred 的主解析器上。

    handler: cred.py 里的 cmd_ai；传进来是为了让本模块不认识 cred.py。
    """
    parser = sub.add_parser(
        "ai",
        help="AI 专用接口（不输出明文，只提供状态/执行/文件）",
        description="给 AI / 自动化测试用的安全接口：不会把凭据内容打到标准输出。",
    )
    if handler is not None:
        parser.set_defaults(func=handler)
    a = parser.add_subparsers(dest="ai_command", required=True)

    q = a.add_parser("list", help="站点总览（只含状态与指纹）")
    q.add_argument("--json", action="store_true")

    q = a.add_parser("check", help="检查某站点凭据是否可用")
    q.add_argument("site")

    q = a.add_parser("ensure", help="不可用时自动拉取一次再检查")
    q.add_argument("site")
    q.add_argument("--no-pull", action="store_true", help="只检查，不触发拉取")

    q = a.add_parser("run", help="注入凭据执行命令，输出自动脱敏")
    q.add_argument("site")
    q.add_argument("--env", dest="env_name", default="CRED_COOKIE",
                   help="注入的环境变量名，默认 CRED_COOKIE")
    q.add_argument("--cookie-file", action="store_true",
                   help="额外生成临时 netscape 文件，命令里用 {file} 引用")
    # 不在这里定义命令位置参数：argparse 的 REMAINDER 会把 `--cookie-file` 一并吞掉。
    # 命令部分由 cred.main 在 `--` 处切开后注入到 args.argv。必须写成：
    #   cred ai run <site> [选项] -- <命令...>

    q = a.add_parser("file", help="生成凭据文件并只返回路径")
    q.add_argument("site")
    q.add_argument("--format", default="netscape",
                   choices=["netscape", "raw", "header"])
    q.add_argument("--out", help="指定输出路径（默认 ~/.config/cred/exports/）")

    q = a.add_parser("audit", help="查看最近的使用记录")
    q.add_argument("-n", type=int, default=20)

    q = a.add_parser("clean", help="清理过期的导出文件与临时文件")
    q.add_argument("--older-than", type=int, default=24, help="小时数，默认 24")


# ---------- 分发 ----------

def dispatch(args, port, refresher=None) -> int:
    """执行 `cred ai <子命令>`。

    参数:
        args: argparse 解析出的命名空间（需含 ai_command）。
        port: 满足 ports.CredPort 的对象（通常是 cred.Config）。
        refresher: 可选回调，签名 (site) -> dict，用于 ensure 时触发拉取。
    """
    handlers = {
        "list": _cmd_list,
        "check": _cmd_check,
        "ensure": _cmd_ensure,
        "run": _cmd_run,
        "file": _cmd_file,
        "audit": _cmd_audit,
        "clean": _cmd_clean,
    }
    handler = handlers.get(getattr(args, "ai_command", ""))
    if handler is None:
        raise CredError("未知的 ai 子命令", EXIT_CONFIG)
    if handler is _cmd_ensure:
        return handler(args, port, refresher)
    return handler(args, port)


# ---------- 各子命令 ----------

def _cmd_list(args, port) -> int:
    rows = []
    for name in port.sites:
        meta = port.read_meta(name) or {}
        value_file = port.value_file(name)
        if value_file.is_file():
            try:
                value = value_file.read_text(encoding="utf-8").strip()
            except OSError:
                value = ""
            status = meta.get("status") or ("ok" if value else "empty")
            fingerprint = security.fingerprint(value) if value else "-"
        else:
            status = "empty"
            fingerprint = "-"
        rows.append({
            "site": name,
            "kind": port.kind(name),
            "status": status,
            "expires_at": meta.get("expires_at"),
            "sha256": fingerprint,
        })

    if getattr(args, "json", False):
        import json

        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print("%-14s %-8s %-12s %-22s %s" % ("站点", "类型", "状态", "过期", "指纹"))
        for row in rows:
            print("%-14s %-8s %-12s %-22s %s" % (
                row["site"], row["kind"], row["status"],
                row["expires_at"] or "-", row["sha256"],
            ))
    return EXIT_OK


def _cmd_check(args, port) -> int:
    return _check(port, args.site)


def _cmd_ensure(args, port, refresher) -> int:
    code = _check(port, args.site)
    if code == EXIT_OK:
        return EXIT_OK
    if getattr(args, "no_pull", False) or refresher is None:
        return code

    print("refresh %s ..." % args.site)
    try:
        refresher(args.site)
    except CredError as exc:
        print("err %s %s" % (args.site, exc))
        audit.record(port.home, kind="ensure", site=args.site, code=exc.code, note=str(exc)[:200])
        return exc.code
    except Exception as exc:  # 网络等未知错误不能把栈丢给测试脚本
        print("err %s %s" % (args.site, exc))
        audit.record(port.home, kind="ensure", site=args.site, code=EXIT_CONFIG, note=str(exc)[:200])
        return EXIT_CONFIG
    return _check(port, args.site)


def _check(port, site: str) -> int:
    """只回答"能不能用"，从不打印值。"""
    name = port.resolve(site)
    value_file = port.value_file(name)
    if not value_file.is_file():
        print("err %s needs_login（没有值，先 cred pull）" % name)
        return EXIT_NEEDS_LOGIN

    try:
        value = value_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        print("err %s 读取失败：%s" % (name, exc))
        return EXIT_CONFIG
    if not value:
        print("err %s needs_login（值为空）" % name)
        return EXIT_NEEDS_LOGIN

    meta = port.read_meta(name) or {}
    status = meta.get("status") or "ok"
    if status == "needs_login":
        print("err %s needs_login" % name)
        return EXIT_NEEDS_LOGIN

    if port.kind(name) == "cookie":
        present = set()
        for item in value.split(";"):
            if "=" in item:
                present.add(item.split("=", 1)[0].strip())
        missing = [field for field in port.required(name) if field not in present]
        if missing:
            print("err %s missing=%s" % (name, ",".join(missing)))
            return EXIT_NEEDS_LOGIN

    if status == "stale":
        print("warn %s stale sha256=%s expires=%s" % (
            name, security.fingerprint(value), meta.get("expires_at") or "-"))
        return EXIT_STALE

    print("ok %s sha256=%s expires=%s status=%s" % (
        name, security.fingerprint(value), meta.get("expires_at") or "-", status))
    return EXIT_OK


def _cmd_file(args, port) -> int:
    name = port.resolve(args.site)
    value = port.read_value(name)
    kind = port.kind(name)
    domains = (port.sites.get(name) or {}).get("domains") or []

    text = _format_for_file(value, kind, domains, args.format)

    if args.out:
        path = Path(os.path.expanduser(os.path.expandvars(args.out)))
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        export_dir = Path(port.home) / EXPORT_DIRNAME
        export_dir.mkdir(parents=True, exist_ok=True)
        _chmod(export_dir, 0o700)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = export_dir / ("%s-%s.%s" % (name, stamp, _ext_for(args.format)))

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    _chmod(path, 0o600)

    # 只给路径，不给内容；提醒一句免得长期堆在磁盘上。
    print("exported %s -> %s" % (name, path))
    audit.record(port.home, kind="file", site=name, code=EXIT_OK,
                 path=str(path), fmt=args.format)
    return EXIT_OK


def _cmd_run(args, port) -> int:
    name = port.resolve(args.site)
    value = port.read_value(name)
    kind = port.kind(name)
    domains = (port.sites.get(name) or {}).get("domains") or []

    argv = list(getattr(args, "argv", []) or [])
    while argv and argv[0] == "--":
        argv.pop(0)
    if not argv:
        raise CredError("用法：cred ai run <site> [--env 变量名] [--cookie-file] -- <命令...>", EXIT_CONFIG)

    redactor = security.Redactor(security.collect_secrets(value, kind))

    injection = inject.inject_env(dict(os.environ), args.env_name, value)
    injection.env["CRED_SITE"] = name

    if getattr(args, "cookie_file", False):
        if kind != "cookie":
            raise CredError("站点 %s 不是 Cookie 类型，不能 --cookie-file" % name, EXIT_CONFIG)
        text = _to_netscape(value, domains)
        run_dir = Path(port.home) / "sites" / name / ".run"
        file_injection = inject.inject_temp_file(injection.env, "CRED_COOKIE_FILE", text, run_dir)
        injection.env = file_injection.env
        injection.temp_files.extend(file_injection.temp_files)
        injection.file_var = file_injection.file_var

    argv = injection.apply_argv(argv)

    started = time.time()
    try:
        code, stats = runner.run_filtered(argv, injection.env, redactor)
    finally:
        injection.cleanup()

    audit.record(
        port.home,
        kind="run",
        site=name,
        argv=_audit_argv(argv, redactor),
        code=code,
        hits=stats["out"] + stats["err"],
        seconds=round(time.time() - started, 2),
    )
    return code


def _cmd_audit(args, port) -> int:
    rows = audit.read_recent(port.home, int(args.n))
    if not rows:
        print("（暂无记录）")
        return EXIT_OK
    for row in rows:
        print("%s  %-8s %-12s code=%-3s %s" % (
            row.get("ts", "-"),
            row.get("kind", "-"),
            row.get("site", "-"),
            row.get("code", "-"),
            " ".join(row.get("argv") or [])[:60],
        ))
    return EXIT_OK


def _cmd_clean(args, port) -> int:
    """删除过期的导出文件与遗留临时文件；只碰自己生成的命名。"""
    import time as _time

    deadline = _time.time() - max(1, int(args.older_than)) * 3600
    removed = 0

    candidates: list[Path] = []
    export_dir = Path(port.home) / EXPORT_DIRNAME
    if export_dir.is_dir():
        candidates.extend(export_dir.glob("*.txt"))
        candidates.extend(export_dir.glob("*.netscape"))
        candidates.extend(export_dir.glob("*.raw"))
        candidates.extend(export_dir.glob("*.header"))

    sites_dir = Path(port.home) / "sites"
    if sites_dir.is_dir():
        for run_dir in sites_dir.glob("*/.run"):
            if run_dir.is_dir():
                candidates.extend(run_dir.glob(inject.TEMP_PREFIX + "*"))

    for path in candidates:
        try:
            if path.is_file() and path.stat().st_mtime < deadline:
                path.unlink()
                removed += 1
        except OSError:
            continue

    print("cleaned %d file(s)" % removed)
    return EXIT_OK


# ---------- 格式化 ----------

def _to_netscape(value: str, domains: list) -> str:
    """把 "a=1; b=2" 转成 yt-dlp 能吃的 Netscape Cookie 文件。

    这里刻意不调用 cred.fmt_netscape：那要连带 pick_cookies 的站点结构，
    会把这个模块和 cred.Config 绑死。格式本身只有 10 行，重复是值得的。
    """
    domain = "." + (domains[0].lstrip(".") if domains else "localhost")
    lines = ["# Netscape HTTP Cookie File", "# generated by cred ai, delete after use", ""]
    for item in value.split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        name, val = item.split("=", 1)
        lines.append("%s\tTRUE\t/\tFALSE\t0\t%s\t%s" % (domain, name.strip(), val.strip()))
    return "\n".join(lines) + "\n"


def _format_for_file(value: str, kind: str, domains: list, fmt: str) -> str:
    if fmt == "netscape":
        if kind != "cookie":
            raise CredError("只有 cookie 类型能导出 netscape", EXIT_CONFIG)
        return _to_netscape(value, domains)
    if fmt == "header":
        return "Cookie: %s\n" % value
    if kind == "cookie":
        return value + "\n"
    return value + "\n"


def _ext_for(fmt: str) -> str:
    return {"netscape": "txt", "header": "header", "raw": "raw"}.get(fmt, "txt")


def _audit_argv(argv: list, redactor) -> list:
    """命令行参数先脱敏再进审计，避免有人把 token 写在命令行上。"""
    joined = " ".join(argv)
    cleaned, _ = redactor.redact(joined)
    return cleaned.split(" ")[:12]


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass
