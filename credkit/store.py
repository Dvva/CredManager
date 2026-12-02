# -*- coding: utf-8 -*-
"""单个站点的值文件与 meta.json 读写。

只认"站点名 + 类型"这两个入参，不解析别名、不读 config.toml——
那些是 config.Config 的职责。这样这一层可以脱离配置单独测试：
给一个临时目录就能跑。

依赖：paths。
"""

from __future__ import annotations

import json
from pathlib import Path

from .errors import EXIT_NEEDS_LOGIN, CredError
from .paths import now_iso, save_text, sha256_text


class SiteStore:
    """负责 <home>/sites/<站>/ 下的文件。

    路径约定（与重构前完全一致）：
        sites/<站>/cookie.txt   kind == "cookie"
        sites/<站>/token.txt    其它类型
        sites/<站>/meta.json    site/kind/sha256/updated_at/status/expires_at...
    """

    def __init__(self, home: Path):
        self.home = Path(home)

    # --- 路径 ---
    def site_dir(self, site: str) -> Path:
        return self.home / "sites" / site

    def value_file(self, site: str, kind: str) -> Path:
        return self.site_dir(site) / ("cookie.txt" if kind == "cookie" else "token.txt")

    def meta_file(self, site: str) -> Path:
        return self.site_dir(site) / "meta.json"

    # --- meta ---
    def read_meta(self, site: str) -> dict:
        f = self.meta_file(site)
        if not f.is_file():
            return {}
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def write_meta(self, site: str, meta: dict) -> None:
        save_text(self.meta_file(site), json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    # --- 值 ---
    def read_value(self, site: str, kind: str) -> str:
        f = self.value_file(site, kind)
        if not f.is_file():
            raise CredError("站点 %s 还没有值，先 cred pull 或 cred set" % site, EXIT_NEEDS_LOGIN)
        return f.read_text(encoding="utf-8").strip()

    def save_value(self, site: str, kind: str, value: str) -> None:
        """按类型写值文件（cookie.txt / token.txt）。"""
        save_text(self.value_file(site, kind), value + "\n")

    def has_value(self, site: str, kind: str) -> bool:
        return self.value_file(site, kind).is_file()

    def build_meta(self, site: str, kind: str, value: str, extra: dict | None = None) -> dict:
        """在原 meta 基础上更新 sha256 / updated_at / status，返回新 meta。

        保留业务规则：已存在的 updated_at 与 status 不被覆盖。
        """
        base = self.read_meta(site)
        base.update({"site": site, "kind": kind, "sha256": sha256_text(value)})
        if extra:
            base.update(extra)
        base.setdefault("updated_at", now_iso())
        base.setdefault("status", "ok")
        return base
