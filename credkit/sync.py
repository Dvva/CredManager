# -*- coding: utf-8 -*-
"""通过 ssh / scp 把凭据文件推到接收端，或从接收端拉回。

刻意不引入 paramiko：本机已有 OpenSSH，用子进程调 ssh/scp 失败时排障更直接
（用户能复现同一条命令）。

依赖：paths、errors。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time

from .errors import EXIT_NETWORK, CredError
from .paths import chmod_600, expand


def remote_client(cfg, host: dict) -> tuple:
    """构造 scp / ssh 命令前缀与远端目标。"""
    return (
        ["scp", "-P", str(host.get("ssh_port", 22)), "-i", str(expand(host.get("ssh_key", "~/.ssh/id_rsa")))],
        ["ssh", "-p", str(host.get("ssh_port", 22)), "-i", str(expand(host.get("ssh_key", "~/.ssh/id_rsa")))],
        "%s@%s" % (host.get("ssh_user", ""), host.get("ssh_host", "")),
        host.get("remote_home", "~").rstrip("/"),
    )


def sync_host(cfg, host_name: str, host: dict, sites: list, dry_run: bool = False) -> dict:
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


def pull_host(cfg, host_name: str, host: dict, dry_run: bool = False) -> dict:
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
