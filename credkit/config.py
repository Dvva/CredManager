# -*- coding: utf-8 -*-
"""配置门面：站点解析、别名、hosts、CookieCloud 认证。

这是 cred.py 与其它模块之间的稳定接口。重构时刻意**保留全部方法签名**，
所以 `cfg.read_value("bili")` 这类调用一行都不用改。

内部只做两件事：
1. 把站点名/别名解析成规范站点名；
2. 把读写委托给 SiteStore（按解析后的名字）。

依赖：paths、store。
"""

from __future__ import annotations

from pathlib import Path

from .errors import EXIT_CONFIG, CredError
from .paths import cred_home, load_toml, normalize
from .store import SiteStore


class Config:
    """读取 ~/.config/cred 下的配置，并提供站点解析、值文件、hosts 等视图。

    目录约定：
        config.toml   站点定义与输出规则（不含秘密）
        secrets.toml  CookieCloud 的 uuid / password、TG 通知 token
        hosts.toml    接收端设备（也可拆成 hosts/*.toml）
        sites/<站>/   每个站点的值（cookie.txt / token.txt）与 meta.json
    """

    def __init__(self, home: Path | None = None):
        self.home = home or cred_home()
        self.store = SiteStore(self.home)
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

    # --- 路径（委托 store） ---
    def site_dir(self, name: str) -> Path:
        return self.store.site_dir(self.resolve(name))

    def value_file(self, name: str) -> Path:
        return self.store.value_file(self.resolve(name), self.kind(name))

    def meta_file(self, name: str) -> Path:
        return self.store.meta_file(self.resolve(name))

    def has_value(self, name: str) -> bool:
        return self.store.has_value(self.resolve(name), self.kind(name))

    # --- 值 / meta（委托 store） ---
    def read_meta(self, name: str) -> dict:
        return self.store.read_meta(self.resolve(name))

    def write_meta(self, name: str, meta: dict) -> None:
        self.store.write_meta(self.resolve(name), meta)

    def read_value(self, name: str) -> str:
        return self.store.read_value(self.resolve(name), self.kind(name))

    def write_value(self, name: str, value: str, meta: dict | None = None) -> None:
        site = self.resolve(name)
        kind = self.kind(site)
        self.store.save_value(site, kind, value)
        self.store.write_meta(site, self.store.build_meta(site, kind, value, meta))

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
