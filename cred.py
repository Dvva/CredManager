#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cred —— 个人凭据管理 CLI（Cookie / Token / API Key）。

设计文档：docs/架构设计.md
依赖：标准库；只有 `pull` 需要 cryptography（AES 解密），其余命令不依赖第三方包。

常用：
    cred init                    # 初始化目录与配置
    cred pull                    # 从 CookieCloud 拉取全部 Cookie
    cred list                    # 站点总览
    cred show bili               # 打码查看
    cred print bili              # 原始值（供管道）
    cred export bili --format netscape > cookies.txt
    cred set tg_bot --stdin      # 手动录入 Token
    cred sync --host phone       # 推送到手机
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

# credkit/errors.py 是退出码与异常的单一来源；本地保留同名别名，既有调用方不变。
from credkit import ai_cli as cred_ai  # noqa: E402
from credkit.errors import (  # noqa: E402
    EXIT_AI_DENIED,
    EXIT_CONFIG,
    EXIT_NEEDS_LOGIN,
    EXIT_NETWORK,
    EXIT_OK,
    EXIT_STALE,
    CredError,
)

# ---------- 基础工具 ----------

def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def expand(p: str | os.PathLike) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(str(p))))


def cred_home() -> Path:
    env = os.environ.get("CRED_HOME")
    if env:
        return expand(env)
    return Path.home() / ".config" / "cred"


def setup_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def chmod_600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    if tomllib is None:
        raise CredError("当前 Python 没有 tomllib，需要 3.11+", EXIT_CONFIG)
    with path.open("rb") as fh:
        return tomllib.load(fh)


def save_text(path: Path, text: str, backup: bool = True) -> None:
    """原子写入；默认给旧文件留一份带时间戳的备份。"""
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
    return name.strip().casefold()


# ---------- 配置 ----------

class Config:
    """读取 ~/.config/cred 下的配置，并提供站点解析、值文件、hosts 等只读视图。

    目录约定：
        config.toml   站点定义与输出规则（不含秘密）
        secrets.toml  CookieCloud 的 uuid / password、TG 通知 token
        hosts.toml    接收端设备（也可拆成 hosts/*.toml）
        sites/<站>/   每个站点的值（cookie.txt / token.txt）与 meta.json
    """

    def __init__(self, home: Path | None = None):
        self.home = home or cred_home()
        self.config = load_toml(self.home / "config.toml")
        self.secrets = load_toml(self.home / "secrets.toml")
        self.sites: dict = self.config.get("site", {}) or {}
        self._alias = {}
        for key, conf in self.sites.items():
            for alias in conf.get("aliases", []) or []:
                n = normalize(alias)
                if n in self._alias and self._alias[n] != key:
                    raise CredError("别名冲突：%s 同时指向 %s 和 %s" % (alias, self._alias[n], key), EXIT_CONFIG)
                self._alias[n] = key

    # --- 站点 ---
    def resolve(self, name: str) -> str:
        n = normalize(name)
        if name in self.sites:
            return name
        for key in self.sites:
            if normalize(key) == n:
                return key
        if n in self._alias:
            return self._alias[n]
        raise CredError("未知站点：%s（先 cred list 看看）" % name, EXIT_CONFIG)

    def site(self, name: str) -> dict:
        return self.sites[self.resolve(name)]

    def kind(self, name: str) -> str:
        return self.site(name).get("kind", "cookie")

    def required(self, name: str) -> list:
        return self.site(name).get("required", []) or []

    # --- 路径 ---
    def site_dir(self, name: str) -> Path:
        return self.home / "sites" / self.resolve(name)

    def value_file(self, name: str) -> Path:
        return self.site_dir(name) / ("cookie.txt" if self.kind(name) == "cookie" else "token.txt")

    def meta_file(self, name: str) -> Path:
        return self.site_dir(name) / "meta.json"

    def read_meta(self, name: str) -> dict:
        f = self.meta_file(name)
        if not f.is_file():
            return {}
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def write_meta(self, name: str, meta: dict) -> None:
        save_text(self.meta_file(name), json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    def read_value(self, name: str) -> str:
        f = self.value_file(name)
        if not f.is_file():
            raise CredError("站点 %s 还没有值，先 cred pull 或 cred set" % name, EXIT_NEEDS_LOGIN)
        return f.read_text(encoding="utf-8").strip()

    def write_value(self, name: str, value: str, meta: dict | None = None) -> None:
        save_text(self.value_file(name), value + "\n")
        base = self.read_meta(name)
        base.update({"site": self.resolve(name), "kind": self.kind(name), "sha256": sha256_text(value)})
        if meta:
            base.update(meta)
        base.setdefault("updated_at", now_iso())
        base.setdefault("status", "ok")
        self.write_meta(name, base)

    # --- CookieCloud ---
    def cookiecloud_url(self) -> str:
        return (self.config.get("general", {}) or {}).get("cookiecloud_url", "http://127.0.0.1:8088")

    def cookiecloud_auth(self) -> tuple:
        sec = self.secrets.get("cookiecloud", {}) or {}
        uuid_ = str(sec.get("uuid") or "").strip()
        pw = str(sec.get("password") or "")
        if not uuid_ or not pw:
            raise CredError("secrets.toml 缺少 [cookiecloud] uuid/password，先跑 cred init", EXIT_CONFIG)
        return uuid_, pw

    # --- hosts ---
    def hosts(self) -> dict:
        single = self.home / "hosts.toml"
        folder = self.home / "hosts"
        if folder.is_dir():
            if single.is_file():
                raise CredError("hosts.toml 与 hosts/ 同时存在，只能留一个", EXIT_CONFIG)
            merged = {}
            for f in sorted(folder.glob("*.toml")):
                merged.update(load_toml(f).get("hosts", {}) or {})
            return merged
        return (load_toml(single).get("hosts", {}) or {})


# ---------- CookieCloud 解密 ----------

def evp_bytes_to_key(password: bytes, salt: bytes, key_len: int = 32, iv_len: int = 16) -> tuple:
    """OpenSSL EVP_BytesToKey(MD5)，CryptoJS 用的就是这个。"""
    data = b""
    prev = b""
    while len(data) < key_len + iv_len:
        prev = hashlib.md5(prev + password + salt).digest()
        data += prev
    return data[:key_len], data[key_len:key_len + iv_len]


def decrypt_cookiecloud(encrypted_b64: str, uuid_: str, password: str) -> str:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        raise CredError("缺少 cryptography，执行：pip install cryptography", EXIT_CONFIG)

    raw = base64.b64decode(encrypted_b64)
    if raw[:8] != b"Salted__":
        raise CredError("密文格式不是 Salted__，可能不是 CryptoJS 输出", EXIT_CONFIG)
    salt = raw[8:16]

    # CryptoJS: cryptKey = MD5(uuid + '-' + password).toString().substring(0, 16)
    crypt_key = hashlib.md5((uuid_ + "-" + password).encode("utf-8")).hexdigest()[:16]
    key, iv = evp_bytes_to_key(crypt_key.encode("utf-8"), salt)

    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    data = decryptor.update(raw[16:]) + decryptor.finalize()

    pad = data[-1] if data else 0
    if not 1 <= pad <= 16:
        raise CredError("解密失败：padding 非法，uuid/password 可能不对", EXIT_CONFIG)
    return data[:-pad].decode("utf-8")


# ---------- HTTP ----------

def http_get_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                import gzip

                body = gzip.decompress(body)
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise CredError("请求失败 HTTP %s：%s" % (exc.code, url), EXIT_NETWORK)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CredError("连不上 CookieCloud（%s）：%s" % (url, exc), EXIT_NETWORK)


def http_post_form(url: str, data: dict, timeout: int = 15) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise CredError("通知发送失败：%s" % exc, EXIT_NETWORK)


# ---------- 站点值处理 ----------

def domain_match(cookie_domain: str, domains: list) -> bool:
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


# ---------- 拉取 ----------

def pull_site(cfg: Config, name: str, dry_run: bool = False) -> dict:
    """从 CookieCloud 拉取一个站点：解密 → 按 domains 过滤 → 校验 required → 落盘。

    dry_run=True 只做校验不写文件。返回 {site, value, cookies, meta}。
    校验失败时抛 CredError（EXIT_STALE 表示字段缺失，EXIT_NEEDS_LOGIN 表示没登录）。
    """
    site = cfg.resolve(name)
    conf = cfg.sites[site]
    if conf.get("kind", "cookie") != "cookie":
        raise CredError("站点 %s 不是 Cookie 类型，不能 pull" % site, EXIT_CONFIG)

    uuid_, pw = cfg.cookiecloud_auth()
    url = cfg.cookiecloud_url().rstrip("/") + "/get/" + urllib.parse.quote(uuid_)
    data = http_get_json(url)
    encrypted = data.get("encrypted")
    if not encrypted:
        raise CredError("CookieCloud 返回里没有 encrypted", EXIT_NEEDS_LOGIN)

    plain = decrypt_cookiecloud(encrypted, uuid_, pw)
    try:
        obj = json.loads(plain)
    except json.JSONDecodeError:
        raise CredError("解密结果不是 JSON", EXIT_CONFIG)

    cookies = pick_cookies(obj.get("cookie_data", {}), conf.get("domains", []) or [])
    if not cookies:
        raise CredError("没有匹配到该站点的 Cookie（Edge 里是否登录？）", EXIT_NEEDS_LOGIN)

    value = cookie_string(cookies)
    need = cfg.required(site)
    names = {c.get("name") for c in cookies}
    missing = [x for x in need if x not in names]
    if missing:
        raise CredError("缺少关键字段：%s" % "、".join(missing), EXIT_STALE)

    expires = max((int(c.get("expirationDate") or 0) for c in cookies), default=0)
    meta = {
        "source": "cookiecloud",
        "fields": sorted(names),
        "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(expires)) if expires else None,
        "pulled_at": now_iso(),
        "status": "ok",
        "last_error": None,
    }

    if not dry_run:
        cfg.write_value(site, value, meta)
    return {"site": site, "value": value, "cookies": cookies, "meta": meta}


# ---------- 输出（standalone / patch / template） ----------

def apply_outputs(cfg: Config, name: str, value: str, cookies: list = None, meta: dict = None) -> list:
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


# ---------- 同步 ----------

def remote_client(cfg: Config, host: dict) -> tuple:
    return (
        ["scp", "-P", str(host.get("ssh_port", 22)), "-i", str(expand(host.get("ssh_key", "~/.ssh/id_rsa")))],
        ["ssh", "-p", str(host.get("ssh_port", 22)), "-i", str(expand(host.get("ssh_key", "~/.ssh/id_rsa")))],
        "%s@%s" % (host.get("ssh_user", ""), host.get("ssh_host", "")),
        host.get("remote_home", "~").rstrip("/"),
    )


def sync_host(cfg: Config, host_name: str, host: dict, sites: list, dry_run: bool = False) -> dict:
    """把一个设备的站点文件推过去：先传 .part、远端校验 sha256 再原子 mv。

    只推成品文件；meta.json 和 .bak-* 备份不同步。
    """
    scp_base, ssh_base, target, remote_home = remote_client(cfg, host)
    result = {"host": host_name, "ok": [], "failed": [], "skipped": []}

    for site in sites:
        if site not in cfg.sites:
            continue
        site_dir = cfg.site_dir(site)
        # 推该站点目录下的全部成品：cookie.txt、yt-cookies.txt 等，meta/备份除外
        files = [
            f for f in sorted(site_dir.glob("*"))
            if f.is_file() and not f.name.startswith("meta.") and ".bak-" not in f.name
        ]
        if not files:
            result["skipped"].append(site)
            continue

        remote_dir = remote_home + "/.config/cred/sites/" + site
        if dry_run:
            for local in files:
                result["ok"].append("%s/%s" % (site, local.name))
            continue

        try:
            subprocess.run(ssh_base + [target, "mkdir -p '%s'" % remote_dir],
                           check=True, capture_output=True, timeout=20)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            result["failed"].append("%s: mkdir 失败 %s" % (site, exc))
            continue

        for local in files:
            remote_file = remote_dir + "/" + local.name
            remote_tmp = remote_dir + "/" + local.name + ".part"
            digest = hashlib.sha256(local.read_bytes()).hexdigest()
            try:
                subprocess.run(scp_base + [str(local), "%s:%s" % (target, remote_tmp)],
                               check=True, capture_output=True, timeout=60)
                check = subprocess.run(
                    ssh_base + [target, "sha256sum '%s' | cut -d' ' -f1" % remote_tmp],
                    check=True, capture_output=True, timeout=20, text=True,
                )
                if digest not in check.stdout:
                    raise CredError("远端哈希不一致", EXIT_NETWORK)
                subprocess.run(
                    ssh_base + [target, "mv -f '%s' '%s' && chmod 600 '%s'" % (remote_tmp, remote_file, remote_file)],
                    check=True, capture_output=True, timeout=20,
                )
                result["ok"].append("%s/%s" % (site, local.name))
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, CredError) as exc:
                result["failed"].append("%s/%s: %s" % (site, local.name, exc))

    return result


# ---------- 通知 ----------

def pull_host(cfg: Config, host_name: str, host: dict, dry_run: bool = False) -> dict:
    """从远端把 sites/ 下的 .txt 拉回本地；内容不同才覆盖，旧文件先备份。"""
    scp_base, ssh_base, target, remote_home = remote_client(cfg, host)
    base = remote_home + "/.config/cred/sites"
    result = {"host": host_name, "ok": [], "failed": [], "skipped": []}

    listing = subprocess.run(
        ssh_base + [target, "find '%s' -type f -name '*.txt' 2>/dev/null" % base],
        capture_output=True, text=True, timeout=30,
    )
    if listing.returncode != 0:
        result["failed"].append("列目录失败")
        return result

    for remote in [line.strip() for line in listing.stdout.splitlines() if line.strip()]:
        rel = remote[len(base) + 1:]  # 形如 bilibili/cookie.txt
        local = cfg.home / "sites" / rel
        if dry_run:
            result["ok"].append(rel)
            continue
        tmp = local.with_name(local.name + ".pull")
        local.parent.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(scp_base + ["%s:%s" % (target, remote), str(tmp)],
                           check=True, capture_output=True, timeout=60)
            new_text = tmp.read_text(encoding="utf-8")
            if local.is_file() and local.read_text(encoding="utf-8") == new_text:
                tmp.unlink(missing_ok=True)
                result["skipped"].append(rel)
                continue
            if local.is_file():
                stamp = time.strftime("%Y%m%d-%H%M%S")
                shutil.copy2(local, local.with_name(local.name + ".bak-pull-" + stamp))
            os.replace(tmp, local)
            chmod_600(local)
            result["ok"].append(rel)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            result["failed"].append("%s: %s" % (rel, exc))
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return result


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


def notify(cfg: Config, text: str) -> bool:
    sec = cfg.secrets.get("notify", {}) or {}
    token = str(sec.get("tg_token") or "").strip()
    chat = str(sec.get("tg_chat_id") or "").strip()
    if not token or not chat:
        return False
    try:
        http_post_form("https://api.telegram.org/bot%s/sendMessage" % token,
                       {"chat_id": chat, "text": text, "disable_web_page_preview": "true"})
        return True
    except CredError:
        return False


# ---------- 默认配置模板 ----------

DEFAULT_CONFIG = """# cred 站点配置（TOML）

[general]
cookiecloud_url = "http://127.0.0.1:8088"
default_format = "raw"

[site.bilibili]
kind = "cookie"
aliases = ["bili", "b站", "哔哩哔哩"]
domains = ["bilibili.com"]
required = ["SESSDATA", "bili_jct"]

[[site.bilibili.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/bilibili/cookie.txt"
format = "raw"

[[site.bilibili.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/bilibili/yt-cookies.txt"
format = "netscape"

[site.xiaohongshu]
kind = "cookie"
aliases = ["xhs", "小红书"]
domains = ["xiaohongshu.com"]
required = ["web_session"]

[[site.xiaohongshu.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/xiaohongshu/yt-cookies.txt"
format = "netscape"

[site.tiktok]
kind = "cookie"
aliases = ["tt", "tiktok"]
domains = ["tiktok.com"]
required = ["sessionid"]

[[site.tiktok.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/tiktok/yt-cookies.txt"
format = "netscape"

[site.douyin]
kind = "cookie"
aliases = ["dy", "抖音"]
domains = ["douyin.com"]
required = ["sessionid"]

[[site.douyin.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/douyin/yt-cookies.txt"
format = "netscape"

[site.dlsite]
kind = "cookie"
aliases = ["dls", "dlsite"]
domains = ["dlsite.com"]
required = []

[[site.dlsite.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/dlsite/cookie.txt"
format = "raw"

[site.youtube]
kind = "cookie"
aliases = ["yt", "油管"]
domains = ["youtube.com", "google.com"]
required = ["SID", "HSID"]

[[site.youtube.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/youtube/yt-cookies.txt"
format = "netscape"

# ---------- Patreon（yt-dlp 下载会员内容） ----------
[site.patreon]
kind = "cookie"
aliases = ["pat", "patreon"]
domains = ["patreon.com"]
required = ["session_id"]

[[site.patreon.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/patreon/yt-cookies.txt"
format = "netscape"

# ---------- Pixiv ----------
[site.pixiv]
kind = "cookie"
aliases = ["px", "p站"]
domains = ["pixiv.net"]
required = ["PHPSESSID"]

[[site.pixiv.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/pixiv/cookie.txt"
format = "raw"

[[site.pixiv.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/pixiv/yt-cookies.txt"
format = "netscape"

# ---------- mora（mora.jp 音乐商店） ----------
[site.mora]
kind = "cookie"
aliases = ["mora"]
domains = ["mora.jp"]
required = []

[[site.mora.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/mora/cookie.txt"
format = "raw"

# ---------- 手办维基 Hpoi ----------
[site.hpoi]
kind = "cookie"
aliases = ["手办维基", "hpoi"]
domains = ["hpoi.net"]
required = []

[[site.hpoi.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/hpoi/cookie.txt"
format = "raw"

# ---------- MyFigureCollection ----------
[site.mfc]
kind = "cookie"
aliases = ["mfc", "myfigurecollection"]
domains = ["myfigurecollection.net"]
required = []

[[site.mfc.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/mfc/cookie.txt"
format = "raw"

# ---------- Z-Library（域名常变，以当前能登录的域名为准） ----------
[site.zlib]
kind = "cookie"
aliases = ["zlibrary", "z-lib"]
domains = ["z-lib.io", "z-lib.gs", "z-lib.fm", "singlelogin.re", "singlelogin.se", "1lib.sk"]
required = []

[[site.zlib.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/zlib/cookie.txt"
format = "raw"

[site.tg_bot]
kind = "bot_token"
aliases = ["tg", "telegram-bot"]
source = "manual"

[site.deepseek]
kind = "api_key"
aliases = ["ds", "deepseek-api"]
source = "manual"

[site.alist]
kind = "basic_auth"
aliases = ["al"]
source = "manual"
"""

DEFAULT_HOSTS = """# 接收端设备；role=manager 的机器不用写
[hosts.phone]
role = "receiver"
needs = ["bilibili", "youtube", "dlsite"]
ssh_host = "192.168.10.51"
ssh_port = 8022
ssh_user = "u0_a457"
ssh_key = "~/.ssh/id_rsa"
remote_home = "/data/data/com.termux/files/home"
"""


def cmd_init(args) -> int:
    home = cred_home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "sites").mkdir(exist_ok=True)
    (home / "state").mkdir(exist_ok=True)
    (home / "logs").mkdir(exist_ok=True)

    cfg_path = home / "config.toml"
    if not cfg_path.exists() or args.force:
        save_text(cfg_path, DEFAULT_CONFIG, backup=False)
        print("已生成 %s" % cfg_path)

    hosts_path = home / "hosts.toml"
    if not hosts_path.exists() or args.force:
        save_text(hosts_path, DEFAULT_HOSTS, backup=False)
        print("已生成 %s（手机地址按实际改）" % hosts_path)

    sec_path = home / "secrets.toml"
    if not sec_path.exists() or args.force:
        print("\n配置 CookieCloud（在 Edge 扩展设置里能看到）：")
        url = input("服务器地址 [http://127.0.0.1:8088]: ").strip() or "http://127.0.0.1:8088"
        uuid_ = input("UUID: ").strip()
        pw = getpass.getpass("密码（输入不回显）: ")
        text = (
            "[cookiecloud]\n"
            'url = "%s"\n'
            'uuid = "%s"\n'
            'password = "%s"\n\n'
            "[notify]\n"
            'tg_token = ""\n'
            'tg_chat_id = ""\n'
        ) % (url, uuid_, pw.replace('"', '\\"'))
        save_text(sec_path, text, backup=False)
        chmod_600(sec_path)
        print("已写入 %s" % sec_path)

    print("\n初始化完成。下一步：")
    print("  cred pull        # 拉取 Cookie")
    print("  cred list        # 查看状态")
    return EXIT_OK


# ---------- 命令实现 ----------

def cmd_list(args) -> int:
    cfg = Config()
    rows = []
    for site in cfg.sites:
        meta = cfg.read_meta(site)
        value_file = cfg.value_file(site)
        status = meta.get("status") or ("ok" if value_file.is_file() else "empty")
        rows.append({
            "site": site,
            "aliases": cfg.sites[site].get("aliases", []),
            "kind": cfg.kind(site),
            "status": status,
            "expires_at": meta.get("expires_at"),
            "updated_at": meta.get("updated_at"),
        })
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return EXIT_OK
    if not rows:
        print("还没有站点，先 cred init")
        return EXIT_OK
    print("%-14s %-10s %-10s %-20s %s" % ("站点", "类型", "状态", "过期", "更新时间"))
    for r in rows:
        print("%-14s %-10s %-10s %-20s %s" % (
            r["site"], r["kind"], r["status"], r["expires_at"] or "-", r["updated_at"] or "-"))
    return EXIT_OK


def cmd_show(args) -> int:
    cfg = Config()
    value = cfg.read_value(args.site)
    if cfg.kind(args.site) != "cookie":
        masked = value[:4] + "…" + value[-4:] if len(value) > 8 else "…"
    else:
        parts = []
        for pair in value.split(";"):
            pair = pair.strip()
            if "=" not in pair:
                continue
            k, v = pair.split("=", 1)
            parts.append("%s=%s" % (k, v[:4] + "…" if len(v) > 6 else v))
        masked = "; ".join(parts)
    print("%s (%s): %s" % (cfg.resolve(args.site), cfg.kind(args.site), masked))
    return EXIT_OK


def cmd_print(args) -> int:
    cfg = Config()
    value = cfg.read_value(args.site)
    meta = cfg.read_meta(args.site)
    text = fmt_value(value, cfg.kind(args.site), args.format, None, cfg.sites[cfg.resolve(args.site)].get("domains"))
    if args.field:
        for pair in value.split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                if k.strip() == args.field:
                    print(v.strip())
                    return EXIT_OK
        raise CredError("字段不存在：%s" % args.field, EXIT_CONFIG)
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return EXIT_OK


def cmd_get(args) -> int:
    cfg = Config()
    value = cfg.read_value(args.site)
    payload = {"site": cfg.resolve(args.site), "kind": cfg.kind(args.site), "value": value, "meta": cfg.read_meta(args.site)}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return EXIT_OK


def cmd_path(args) -> int:
    cfg = Config()
    print(cfg.value_file(args.site))
    return EXIT_OK


def cmd_copy(args) -> int:
    cfg = Config()
    value = cfg.read_value(args.site)
    if args.field:
        for pair in value.split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                if k.strip() == args.field:
                    value = v.strip()
                    break
    if sys.platform == "win32":
        subprocess.run(["clip"], input=value, text=True, check=False)
    elif shutil.which("termux-clipboard-set"):
        subprocess.run(["termux-clipboard-set"], input=value, text=True, check=False)
    elif shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=value, text=True, check=False)
    elif shutil.which("xclip"):
        subprocess.run(["xclip", "-selection", "clipboard"], input=value, text=True, check=False)
    else:
        raise CredError("没有可用的剪贴板命令", EXIT_CONFIG)
    print("已复制 %s" % cfg.resolve(args.site))
    return EXIT_OK


def cmd_export(args) -> int:
    """导出为 raw / header / netscape / json / env 格式到标准输出，供管道使用。"""
    cfg = Config()
    name = cfg.resolve(args.site)
    value = cfg.read_value(name)
    cookies = None
    if cfg.kind(name) == "cookie":
        cookies = []
        domains = cfg.sites[name].get("domains", []) or []
        default_dom = "." + domains[0].lstrip(".") if domains else ""
        for item in value.split(";"):
            if "=" not in item:
                continue
            k, v = item.split("=", 1)
            cookies.append({"name": k.strip(), "value": v.strip(), "domain": default_dom, "path": "/", "secure": False, "expirationDate": 0})
    sys.stdout.write(fmt_value(value, cfg.kind(name), args.format, cookies, cfg.sites[name].get("domains")))
    return EXIT_OK


def cmd_set(args) -> int:
    cfg = Config()
    name = cfg.resolve(args.site)
    if args.value:
        value = args.value
    elif args.from_file:
        value = expand(args.from_file).read_text(encoding="utf-8").strip()
    else:
        value = getpass.getpass("输入 %s 的值（不回显）: ").strip()
    if not value:
        raise CredError("值为空，未写入", EXIT_CONFIG)
    cfg.write_value(name, value, {"source": "manual", "status": "ok", "fields": [], "expires_at": None})
    print("已写入 %s" % cfg.value_file(name))
    if args.alias:
        print("别名请在 config.toml 的 aliases 里加：%s" % args.alias)
    return EXIT_OK


def cmd_import(args) -> int:
    cfg = Config()
    name = cfg.resolve(args.site)
    raw = expand(args.from_file).read_text(encoding="utf-8")
    data = json.loads(raw)
    items = data if isinstance(data, list) else data.get("cookies", [])
    cookies = [c for c in items if isinstance(c, dict) and c.get("name")]
    if not cookies:
        raise CredError("导入文件里没有 cookie 数组", EXIT_CONFIG)
    domains = cfg.sites[name].get("domains", []) or []
    picked = [c for c in cookies if domain_match(c.get("domain", ""), domains)] or cookies
    cfg.write_value(name, cookie_string(picked), {"source": "import", "status": "ok", "fields": sorted({c["name"] for c in picked})})
    print("已导入 %d 条 cookie -> %s" % (len(picked), cfg.value_file(name)))
    return EXIT_OK


def cmd_pull(args) -> int:
    """拉取单个站点或全部 Cookie 站点；任一站点失败返回 EXIT_STALE。"""
    cfg = Config()
    targets = [cfg.resolve(args.site)] if args.site else [s for s in cfg.sites if cfg.kind(s) == "cookie"]
    if not targets:
        raise CredError("没有可拉取的 Cookie 站点", EXIT_CONFIG)
    failures = 0
    for site in targets:
        try:
            result = pull_site(cfg, site, dry_run=args.dry_run)
            print("[ok] %s  %d 个字段  %s" % (site, len(result["meta"]["fields"]), result["meta"].get("expires_at") or ""))
            if not args.dry_run:
                for path in apply_outputs(cfg, site, result["value"], result["cookies"], result["meta"]):
                    print("      -> %s" % path)
        except CredError as exc:
            failures += 1
            print("[!!] %s  %s" % (site, exc))
            if exc.code == EXIT_NEEDS_LOGIN:
                cfg.write_meta(site, {**cfg.read_meta(site), "status": "needs_login", "last_error": str(exc)})
    return EXIT_OK if failures == 0 else EXIT_STALE


def cmd_check(args) -> int:
    cfg = Config()
    targets = [cfg.resolve(args.site)] if args.site else list(cfg.sites)
    bad = 0
    for site in targets:
        meta = cfg.read_meta(site)
        value_file = cfg.value_file(site)
        status = meta.get("status", "empty")
        if not value_file.is_file():
            status = "empty"
        elif meta.get("expires_at"):
            try:
                exp = time.mktime(time.strptime(meta["expires_at"], "%Y-%m-%dT%H:%M:%S"))
                if exp and exp < time.time():
                    status = "stale"
            except ValueError:
                pass
        if status in ("stale", "needs_login", "empty"):
            bad += 1
        print("%-14s %s" % (site, status))
    return EXIT_OK if bad == 0 else EXIT_STALE


def cmd_refresh(args) -> int:
    """单站点：拉取 → 生成输出 → 推给需要它的接收端。"""
    cfg = Config()
    name = cfg.resolve(args.site)
    result = pull_site(cfg, name)
    print("[ok] %s 已更新" % name)
    for path in apply_outputs(cfg, name, result["value"], result["cookies"], result["meta"]):
        print("      -> %s" % path)
    if not args.no_push:
        for host_name, host in cfg.hosts().items():
            if host.get("role", "receiver") != "receiver":
                continue
            if name not in (host.get("needs") or [name]):
                continue
            r = sync_host(cfg, host_name, host, [name], dry_run=False)
            print("[sync] %s: ok=%s failed=%s" % (host_name, len(r["ok"]), len(r["failed"])))
    return EXIT_OK


def cmd_sync(args) -> int:
    """向接收端推送（--pull 反向拉取；direction="both" 先拉后推）。"""
    cfg = Config()
    hosts = cfg.hosts()
    if not hosts:
        raise CredError("没有 hosts 配置", EXIT_CONFIG)
    total_fail = 0
    for host_name, host in hosts.items():
        if host.get("role", "receiver") != "receiver":
            continue
        if args.host and host_name != args.host:
            continue

        if args.pull:
            r = pull_host(cfg, host_name, host, dry_run=args.dry_run)
            print("[%s] pull ok=%d failed=%d skipped=%d"
                  % (host_name, len(r["ok"]), len(r["failed"]), len(r["skipped"])))
            for item in r["ok"]:
                print("   <- %s" % item)
            for item in r["failed"]:
                print("   ! %s" % item)
                total_fail += 1
            continue

        # direction = "both"：先拉回远端较新的改动，再推本地
        if host.get("direction") == "both":
            pr = pull_host(cfg, host_name, host, dry_run=args.dry_run)
            print("[%s] pull ok=%d failed=%d" % (host_name, len(pr["ok"]), len(pr["failed"])))
            total_fail += len(pr["failed"])

        sites = host.get("needs") or [s for s in cfg.sites if cfg.kind(s) == "cookie"]
        r = sync_host(cfg, host_name, host, sites, dry_run=args.dry_run)
        print("[%s] ok=%d failed=%d skipped=%d" % (host_name, len(r["ok"]), len(r["failed"]), len(r["skipped"])))
        for item in r["ok"]:
            print("   + %s" % item)
        for item in r["failed"]:
            print("   ! %s" % item)
            total_fail += 1
    return EXIT_OK if total_fail == 0 else EXIT_NETWORK


def cmd_patch(args) -> int:
    cfg = Config()
    name = cfg.resolve(args.site)
    patch_file(expand(args.file), args.format, args.key, cfg.read_value(name))
    print("已更新 %s" % args.file)
    return EXIT_OK


def cmd_render(args) -> int:
    cfg = Config()
    name = cfg.resolve(args.site)
    tpl = expand(args.template)
    if not tpl.is_file():
        raise CredError("模板不存在：%s" % tpl, EXIT_CONFIG)
    value = cfg.read_value(name)
    text = tpl.read_text(encoding="utf-8")
    text = text.replace("{{site}}", name).replace("{{value}}", value).replace("{{cookie}}", value).replace("{{token}}", value)
    save_text(expand(args.out), text)
    print("已生成 %s" % args.out)
    return EXIT_OK


def cmd_exec(args) -> int:
    cfg = Config()
    name = cfg.resolve(args.site)
    value = cfg.read_value(name)
    env = dict(os.environ)
    env["CRED_SITE"] = name
    env["CRED_COOKIE"] = value
    env["CRED_COOKIE_FILE"] = str(cfg.value_file(name))
    if not args.command:
        raise CredError("用法：cred exec <site> -- <命令...>", EXIT_CONFIG)
    try:
        return subprocess.run(args.command, env=env).returncode
    except FileNotFoundError:
        raise CredError("命令不存在：%s" % args.command[0], EXIT_CONFIG)


def cmd_status(args) -> int:
    cfg = Config()
    data = []
    for site in cfg.sites:
        meta = cfg.read_meta(site)
        data.append({
            "site": site,
            "status": meta.get("status", "ok" if cfg.value_file(site).is_file() else "empty"),
            "expires_at": meta.get("expires_at"),
            "updated_at": meta.get("updated_at"),
        })
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for row in data:
            print("%-14s %-10s %s" % (row["site"], row["status"], row["expires_at"] or "-"))
    bad = [d for d in data if d["status"] in ("stale", "needs_login", "empty")]
    return EXIT_OK if not bad else EXIT_STALE


def cmd_notify(args) -> int:
    cfg = Config()
    if args.test:
        ok = notify(cfg, "cred 通知测试：如果你看到这条，说明 TG 通道正常。")
        print("已发送" if ok else "未配置 tg_token / tg_chat_id，未发送")
        return EXIT_OK if ok else EXIT_CONFIG
    raise CredError("用法：cred notify --test", EXIT_CONFIG)


def cmd_maintain(args) -> int:
    cfg = Config()
    issues = []
    for site in [s for s in cfg.sites if cfg.kind(s) == "cookie"]:
        try:
            result = pull_site(cfg, site)
            apply_outputs(cfg, site, result["value"], result["cookies"], result["meta"])
            print("[ok] %s" % site)
        except CredError as exc:
            print("[!!] %s %s" % (site, exc))
            issues.append("%s: %s" % (site, exc))
    for host_name, host in cfg.hosts().items():
        if host.get("role", "receiver") != "receiver":
            continue
        sites = host.get("needs") or [s for s in cfg.sites if cfg.kind(s) == "cookie"]
        r = sync_host(cfg, host_name, host, sites)
        if r["failed"]:
            issues.append("%s 同步失败 %d 个" % (host_name, len(r["failed"])))
        print("[sync] %s ok=%d failed=%d" % (host_name, len(r["ok"]), len(r["failed"])))
    if issues and not args.quiet:
        notify(cfg, "cred 巡检发现 %d 个问题：\n%s" % (len(issues), "\n".join(issues[:10])))
    return EXIT_OK if not issues else EXIT_STALE


def _ssh_read(ssh_base: list, target: str, path: str) -> str:
    result = subprocess.run(ssh_base + [target, "cat %s 2>/dev/null || true" % path],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    return result.stdout


def _ssh_write(scp_base: list, ssh_base: list, target: str, path: str, text: str, tag: str) -> None:
    tmp_local = Path(tempfile.gettempdir()) / ("cred-ssh-" + tag + ".tmp")
    tmp_local.write_text(text, encoding="utf-8", newline="\n")
    remote_tmp = path + ".cred.tmp"
    try:
        # scp 不经过 shell，$HOME / ~ 都不会展开，必须传绝对路径
        subprocess.run(scp_base + [str(tmp_local), "%s:%s" % (target, remote_tmp)],
                       check=True, capture_output=True, timeout=60)
        subprocess.run(
            ssh_base + [target, "mkdir -p $(dirname %s) && mv -f %s %s && chmod 600 %s"
                        % (path, remote_tmp, path, path)],
            check=True, capture_output=True, timeout=20,
        )
    finally:
        try:
            tmp_local.unlink()
        except OSError:
            pass


def _merge_lines(a: str, b: str) -> str:
    """authorized_keys 这类行集合文件：取并集、去重、保留原顺序。"""
    seen, out = set(), []
    for line in (a + "\n" + b).splitlines():
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return "\n".join(out) + ("\n" if out else "")


def cmd_ssh_sync(args) -> int:
    """双向同步 SSH 文件：authorized_keys 用并集，其他文件按 mtime 新者胜。"""
    cfg = Config()
    host = cfg.hosts().get(args.host)
    if not host:
        raise CredError("没有该 host：%s" % args.host, EXIT_CONFIG)
    files = host.get("ssh_files") or {}
    if not files:
        raise CredError("hosts.%s 没有 ssh_files 配置" % args.host, EXIT_CONFIG)

    scp_base, ssh_base, target, remote_home = remote_client(cfg, host)
    failed = 0

    for name, spec in files.items():
        local = expand(spec.get("local", "~/.ssh/" + name))
        remote = spec.get("remote", "~/.ssh/" + name)
        if remote.startswith("~"):
            remote = remote_home + remote[1:]
        mode = spec.get("mode", "newer")
        try:
            local_text = local.read_text(encoding="utf-8") if local.is_file() else ""
            remote_text = _ssh_read(ssh_base, target, remote)

            if mode == "merge":
                merged = _merge_lines(local_text, remote_text)
                changed = []
                if merged != local_text:
                    local.parent.mkdir(parents=True, exist_ok=True)
                    save_text(local, merged)
                    chmod_600(local)
                    changed.append("local")
                if merged != remote_text:
                    _ssh_write(scp_base, ssh_base, target, remote, merged, name)
                    changed.append("remote")
                print("[%s] merge: %s（%d 行）"
                      % (name, ",".join(changed) or "无变化", len(merged.splitlines())))
            else:
                if local_text == remote_text:
                    print("[%s] 无变化" % name)
                    continue
                stat = subprocess.run(
                    ssh_base + [target, "stat -c %%Y %s 2>/dev/null || echo 0" % remote],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                )
                remote_mtime = int((stat.stdout or "0").strip() or 0)
                local_mtime = int(local.stat().st_mtime) if local.is_file() else 0
                if remote_mtime > local_mtime and remote_text:
                    save_text(local, remote_text)
                    chmod_600(local)
                    print("[%s] pull（远端更新）" % name)
                elif local_mtime > remote_mtime and local_text:
                    _ssh_write(scp_base, ssh_base, target, remote, local_text, name)
                    print("[%s] push（本地更新）" % name)
                else:
                    print("[%s] 无变化" % name)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            print("[%s] 失败：%s" % (name, exc))
            failed += 1

    return EXIT_OK if failed == 0 else EXIT_NETWORK


def cmd_doctor(args) -> int:
    """自检：配置/密钥文件、站点数、依赖、CookieCloud 连通性、ssh/scp 是否可用。"""
    cfg = Config()
    print("CRED_HOME      : %s" % cfg.home)
    print("config.toml    : %s" % ("OK" if (cfg.home / "config.toml").is_file() else "缺失"))
    print("secrets.toml   : %s" % ("OK" if (cfg.home / "secrets.toml").is_file() else "缺失"))
    print("站点数量       : %d" % len(cfg.sites))
    print("Python         : %s" % sys.version.split()[0])
    try:
        import cryptography

        print("cryptography   : %s" % cryptography.__version__)
    except ImportError:
        print("cryptography   : 未安装（pull 会失败）")
    try:
        uuid_, _ = cfg.cookiecloud_auth()
        data = http_get_json(cfg.cookiecloud_url().rstrip("/") + "/ping")
        print("CookieCloud    : %s %s" % (cfg.cookiecloud_url(), data))
    except CredError as exc:
        print("CookieCloud    : %s" % exc)
    print("ssh            : %s" % (shutil.which("ssh") or "未找到"))
    print("scp            : %s" % (shutil.which("scp") or "未找到"))
    return EXIT_OK


# ---------- 参数 ----------

def cmd_ai(args) -> int:
    """`cred ai ...` 入口：把凭据以受限方式交给 AI / 自动化测试。"""
    cfg = Config()
    return cred_ai.dispatch(args, cfg, refresher=_ai_refresh)


def _ai_refresh(name: str) -> dict:
    """ensure 用：从 CookieCloud 拉一次并落盘，失败时抛 CredError。"""
    cfg = Config()
    result = pull_site(cfg, name)
    apply_outputs(cfg, name, result["value"], result.get("cookies"))
    return {"site": result["site"], "fields": result["meta"].get("fields")}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cred", description="个人凭据管理 CLI")
    parser.add_argument(
        "--ai",
        action="store_true",
        help="等同设置 CRED_AI=1：禁止会输出明文的命令，只允许 cred ai 子命令",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="初始化目录与配置")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("list", help="站点总览")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="打码查看")
    p.add_argument("site")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("print", help="输出原始值")
    p.add_argument("site")
    p.add_argument("--field")
    p.add_argument("--format", default="raw")
    p.set_defaults(func=cmd_print)

    p = sub.add_parser("get", help="JSON 输出")
    p.add_argument("site")
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("path", help="值文件路径")
    p.add_argument("site")
    p.set_defaults(func=cmd_path)

    p = sub.add_parser("copy", help="复制到剪贴板")
    p.add_argument("site")
    p.add_argument("--field")
    p.set_defaults(func=cmd_copy)

    p = sub.add_parser("export", help="导出指定格式")
    p.add_argument("site")
    p.add_argument("--format", default="raw", choices=["raw", "header", "netscape", "json", "env"])
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("set", help="手动写入值")
    p.add_argument("site")
    p.add_argument("--value")
    p.add_argument("--from", dest="from_file")
    p.add_argument("--alias")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("import", help="从 JSON 导入 Cookie")
    p.add_argument("site")
    p.add_argument("--from", dest="from_file", required=True)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("pull", help="从 CookieCloud 拉取")
    p.add_argument("site", nargs="?")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("check", help="检查状态")
    p.add_argument("site", nargs="?")
    p.add_argument("--online", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("refresh", help="拉取 + 生成 + 推送")
    p.add_argument("site")
    p.add_argument("--no-push", action="store_true")
    p.set_defaults(func=cmd_refresh)

    p = sub.add_parser("sync", help="推送到设备")
    p.add_argument("--host")
    p.add_argument("--sweep", action="store_true")
    p.add_argument("--pull", action="store_true", help="从设备拉回文件")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("patch", help="改已有配置里的密钥")
    p.add_argument("--file", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--format", default="env", choices=["env", "json", "toml", "ini", "regex"])
    p.add_argument("--from", dest="site", required=True)
    p.set_defaults(func=cmd_patch)

    p = sub.add_parser("render", help="模板渲染")
    p.add_argument("--template", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--from", dest="site", required=True)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("exec", help="注入环境变量后执行")
    p.add_argument("site")
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_exec)

    p = sub.add_parser("maintain", help="每日巡检")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_maintain)

    p = sub.add_parser("status", help="汇总状态")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("notify", help="发送通知")
    p.add_argument("--test", action="store_true")
    p.set_defaults(func=cmd_notify)

    p = sub.add_parser("ssh-sync", help="双向同步 SSH 文件（authorized_keys / config）")
    p.add_argument("--host", required=True)
    p.set_defaults(func=cmd_ssh_sync)

    p = sub.add_parser("doctor", help="自检")
    p.set_defaults(func=cmd_doctor)

    cred_ai.register(sub, cmd_ai)

    return parser


def _find_ai_run_separator(raw: list) -> int | None:
    """定位 `cred ai run ... -- <命令>` 里的 `--`，返回它的下标。

    为什么不用 argparse.REMAINDER 直接收：REMAINDER 从第一个位置参数起就把
    后续全部吃掉，`--cookie-file` 会被当成命令的一部分。这里手动在 `--` 处切开，
    `--` 之前交给 argparse，之后原样当作命令。
    """
    head = None
    for index, token in enumerate(raw):
        if token == "ai" and index + 1 < len(raw) and raw[index + 1] == "run":
            head = index + 2
            break
    if head is None:
        return None
    rest = raw[head:]
    if "--" not in rest:
        return None
    return head + rest.index("--")


def main(argv=None) -> int:
    setup_stdout()
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    split = _find_ai_run_separator(raw)
    if split is None:
        args = parser.parse_args(raw)
    else:
        args = parser.parse_args(raw[:split])
        args.argv = raw[split + 1:]
    try:
        # AI 模式下把"会输出明文"的旧命令直接挡掉，避免 AI 误打或照抄旧文档。
        if getattr(args, "ai", False) or cred_ai.ai_mode_enabled():
            command = args.command if isinstance(args.command, str) else ""
            if command in cred_ai.AI_BLOCKED_COMMANDS:
                raise CredError(
                    "AI 模式（CRED_AI=1）禁止 `cred %s`：它会把明文写到输出或剪贴板。\n"
                    "请改用：cred ai run / cred ai file / cred ai check" % args.command,
                    EXIT_AI_DENIED,
                )
        return args.func(args)
    except CredError as exc:
        sys.stderr.write("cred: %s\n" % exc)
        return exc.code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
