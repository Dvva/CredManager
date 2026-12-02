# -*- coding: utf-8 -*-
"""Cookie 的解析、过滤与格式化。

这里同时承担一个额外职责：把"值字符串 ↔ 结构化 cookie"的转换集中到一处。
重构前 cred.py 里有 4 处各写一遍 `split(";")`，改规则要改 4 个地方。

依赖：errors。
"""

from __future__ import annotations

import json
import re

from .errors import EXIT_CONFIG, CredError


def parse_pairs(value: str) -> list[tuple[str, str]]:
    """把 "a=1; b=2" 解析成 [(a, 1), (b, 2)]，跳过空项与没有等号的项。"""
    out: list[tuple[str, str]] = []
    for item in (value or "").split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        name, val = item.split("=", 1)
        out.append((name.strip(), val.strip()))
    return out


def domain_match(cookie_domain: str, domains: list) -> bool:
    """判断某个 cookie 的域是否属于本站点配置的 domains（空表示不过滤）。"""
    if not domains:
        return True
    d = (cookie_domain or "").lstrip(".").lower()
    for want in domains:
        w = str(want).lstrip(".").lower()
        if d == w or d.endswith("." + w):
            return True
    return False


def pick_cookies(cookie_data: dict, domains: list) -> list:
    """从 CookieCloud 的 cookie_data（按域名分组）里挑出属于本站点的条目。

    domains 为空表示不过滤；同名 cookie 保留最后一条（新值覆盖旧值）。
    """
    picked = []
    for _dom, items in (cookie_data or {}).items():
        for item in items:
            if domain_match(item.get("domain", ""), domains):
                picked.append(item)
    # 同名取最后一个（新版覆盖旧版）
    dedup = {}
    for item in picked:
        dedup[item.get("name")] = item
    return list(dedup.values())


def cookie_string(cookies: list) -> str:
    return "; ".join("%s=%s" % (c.get("name"), c.get("value")) for c in cookies)


def fmt_netscape(cookies: list, domains: list) -> str:
    """生成 yt-dlp / curl 能直接吃的 Netscape Cookie 文件（7 列制表符分隔）。"""
    lines = ["# Netscape HTTP Cookie File", "# 由 cred 生成，请勿手改"]
    default_domain = "." + str(domains[0]).lstrip(".") if domains else ""
    for c in cookies:
        dom = c.get("domain") or default_domain
        if not dom.startswith("."):
            dom = "." + dom
        secure = "TRUE" if c.get("secure") else "FALSE"
        exp = int(c.get("expirationDate") or 0)
        lines.append("\t".join([dom, "TRUE", c.get("path") or "/", secure, str(exp), c.get("name", ""), c.get("value", "")]))
    return "\n".join(lines) + "\n"


def fmt_value(value: str, kind: str, fmt: str, cookies: list = None, domains: list = None) -> str:
    """把站点值渲染成输出格式：raw / header / netscape / json / env。

    netscape 需要 cookies（来自 pull）；其他格式只依赖字符串值本身。
    """
    fmt = (fmt or "raw").lower()
    if fmt == "raw":
        return value
    if fmt == "header":
        return ("Cookie: " if kind == "cookie" else "Authorization: Bearer ") + value
    if fmt == "netscape":
        if kind != "cookie" or not cookies:
            raise CredError("netscape 格式只适用于 Cookie 站点", EXIT_CONFIG)
        return fmt_netscape(cookies, domains or [])
    if fmt == "json":
        return json.dumps({"kind": kind, "value": value}, ensure_ascii=False)
    if fmt == "env":
        key = re.sub(r"[^A-Za-z0-9]", "_", "CRED_" + str(domains[0] if domains else "VALUE")).upper()
        return 'export %s="%s"' % (key, value.replace('"', '\\"'))
    raise CredError("不支持的格式：%s" % fmt, EXIT_CONFIG)


def mask_value(value: str, kind: str) -> str:
    """打码显示，供 `cred show` 使用。

    规则与重构前逐字一致：非 cookie 显示首尾 4 位；cookie 按字段各留 4 位。
    刻意不复用 security.mask()——那个是给 AI 接口用的，长度阈值不同。
    """
    if kind != "cookie":
        return value[:4] + "…" + value[-4:] if len(value) > 8 else "…"

    parts = []
    for pair in value.split(";"):
        pair = pair.strip()
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        parts.append("%s=%s" % (k, v[:4] + "…" if len(v) > 6 else v))
    return "; ".join(parts)
