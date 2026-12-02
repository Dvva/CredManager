# -*- coding: utf-8 -*-
"""credkit —— cred 的内部模块包。

按职责分层，依赖只能向下：

    errors            （退出码与 CredError，无依赖）
      ↑
    paths             （路径、原子写、TOML、权限）
      ↑
    store             （单站点值文件与 meta）
      ↑
    config            （站点解析、别名、hosts、认证门面）
      ↑
    cookies / crypto / http        （领域纯逻辑）
      ↑
    outputs / sync / notify / templates
      ↑
    ports / security / inject / runner / audit / ai_cli   （AI 接口层）
      ↑
    cred.py           （CLI 层：cmd_* + build_parser + main）

两条硬约束：
1. `ai_cli` 不 import `cred`——凭据通过 duck-typed port 传入，刷新通过 refresher 回调注入；
2. 纯逻辑层（cookies / crypto / http / security）不 import config——这样才能脱离
   配置文件单独测试。

模块级说明见 docs/模块说明.md。
"""

__all__ = [
    "errors",
    "paths",
    "store",
    "config",
    "crypto",
    "http",
    "cookies",
    "outputs",
    "sync",
    "notify",
    "templates",
    "ports",
    "security",
    "inject",
    "runner",
    "audit",
    "ai_cli",
]
