# -*- coding: utf-8 -*-
"""把凭据按站点配置"落地"：standalone / patch / template / env 四种输出模式。

这一层是"值 → 外部文件/环境变量"的唯一边界，因此集中了所有写文件副作用。
接收 cfg 对象（duck typing），只用它的 resolve / sites / site_dir / config 四个成员。

依赖：paths、cookies、errors。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from .cookies import fmt_value
from .errors import EXIT_CONFIG, CredError
from .paths import expand, save_text


def apply_outputs(cfg, name: str, value: str, cookies: list = None, meta: dict = None) -> list:
    """按站点配置执行全部 outputs（standalone / patch / template / env），并写镜像文件。

    返回写过的路径或 env:KEY，供命令层打印。
    """
    site = cfg.resolve(name)
    conf = cfg.sites[site]
    domains = conf.get("domains", []) or []
    done = []

    for out in conf.get("outputs", []) or []:
        mode = out.get("mode", "standalone")
        path = expand(out.get("path", ""))

        if mode == "standalone":
            fmt = out.get("format", "raw")
            text = fmt_value(value, conf.get("kind", "cookie"), fmt, cookies, domains)
            save_text(path, text)
            done.append(str(path))

        elif mode == "patch":
            fmt = out.get("format", "env")
            key = out.get("key") or out.get("pointer") or ""
            patch_file(path, fmt, key, value)
            done.append(str(path))

        elif mode == "template":
            tpl = expand(out.get("template", ""))
            if not tpl.is_file():
                raise CredError("模板不存在：%s" % tpl, EXIT_CONFIG)
            text = tpl.read_text(encoding="utf-8")
            text = (text.replace("{{site}}", site)
                        .replace("{{value}}", value)
                        .replace("{{cookie}}", value)
                        .replace("{{token}}", value))
            save_text(path, text)
            done.append(str(path))

        elif mode == "env":
            # 写环境变量：value="path" 写文件路径（短，适合 setx），value="raw" 写明文（仅短值）
            env_key = out.get("key") or ""
            if not env_key:
                raise CredError("env 输出缺少 key", EXIT_CONFIG)
            if out.get("value", "path") == "path":
                target_file = cfg.site_dir(site) / ("yt-cookies.txt" if conf.get("kind", "cookie") == "cookie" else "token.txt")
                payload = str(target_file)
            else:
                payload = value
            set_env_var(env_key, payload)
            done.append("env:%s" % env_key)

        else:
            raise CredError("未知 output 模式：%s" % mode, EXIT_CONFIG)

    # 可选：把所有站点的值额外镜像到统一目录，方便不同脚本读同一份
    mirror = (cfg.config.get("general", {}) or {}).get("mirror_dir")
    if mirror:
        mirror_dir = expand(mirror) / site
        name = "cookie.txt" if conf.get("kind", "cookie") == "cookie" else "token.txt"
        save_text(mirror_dir / name, value)
        done.append(str(mirror_dir / name))

    return done


def patch_file(path: Path, fmt: str, key: str, value: str) -> None:
    """就地改已有配置里的一个字段，支持 env / json / jsonc / ini / toml / regex。

    jsonc（带 // 注释的 JSON，如 PotPlayer 配置）只做正则替换，保持原文件格式。
    """
    fmt = (fmt or "env").lower()
    if not path.exists():
        raise CredError("patch 目标不存在：%s" % path, EXIT_CONFIG)

    if fmt == "json":
        obj = json.loads(path.read_text(encoding="utf-8"))
        node = obj
        parts = [p for p in key.split("/") if p]
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value
        save_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
        return

    text = path.read_text(encoding="utf-8")

    if fmt == "jsonc":
        # PotPlayer 这类配置带 // 注释，不能用 json.loads；只替换目标键的字符串值，保留原格式
        pattern = re.compile(r'("%s"\s*:\s*)"(?:[^"\\]|\\.)*"' % re.escape(key))
        if not pattern.search(text):
            raise CredError("jsonc 里找不到 key：%s" % key, EXIT_CONFIG)
        text = pattern.sub(lambda m: m.group(1) + json.dumps(value, ensure_ascii=False), text, count=1)
        save_text(path, text)
        return

    if fmt == "env":
        pattern = re.compile(r"^(\s*(?:export\s+)?)%s\s*=.*$" % re.escape(key), re.M)
        line = "%s=%s" % (key, value)
        if pattern.search(text):
            text = pattern.sub(lambda m: m.group(1) + line, text, count=1)
        else:
            text = text.rstrip("\n") + "\n" + line + "\n"
    elif fmt == "ini":
        pattern = re.compile(r"^(\s*)%s\s*=.*$" % re.escape(key), re.M)
        if not pattern.search(text):
            raise CredError("ini 里找不到 key：%s" % key, EXIT_CONFIG)
        text = pattern.sub(lambda m: m.group(1) + "%s = %s" % (key, value), text, count=1)
    elif fmt == "toml":
        pattern = re.compile(r'^(\s*)%s\s*=.*$' % re.escape(key), re.M)
        if not pattern.search(text):
            raise CredError("toml 里找不到 key：%s" % key, EXIT_CONFIG)
        text = pattern.sub(lambda m: '%s%s = "%s"' % (m.group(1), key, value.replace('"', '\\"')), text, count=1)
    elif fmt == "regex":
        pattern = re.compile(key)
        if not pattern.search(text):
            raise CredError("正则没有匹配：%s" % key, EXIT_CONFIG)
        text = pattern.sub(lambda _m: value, text, count=1)
    else:
        raise CredError("不支持的 patch 格式：%s" % fmt, EXIT_CONFIG)

    save_text(path, text)


def set_env_var(name: str, value: str) -> None:
    """把值写进用户环境变量。Windows 用 setx（单值上限 1024 字符），Linux 用 environment.d。"""
    if sys.platform == "win32":
        result = subprocess.run(["setx", name, value], capture_output=True, text=True)
        if result.returncode != 0:
            raise CredError("setx 失败（%s）：值可能超过 1024 字符" % name, EXIT_CONFIG)
        return
    envd = Path.home() / ".config" / "environment.d"
    envd.mkdir(parents=True, exist_ok=True)
    f = envd / "cred.conf"
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    lines = [l for l in lines if not l.startswith(name + "=")]
    lines.append("%s=%s" % (name, value))
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
