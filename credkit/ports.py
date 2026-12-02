# -*- coding: utf-8 -*-
"""凭据源的端口定义（Protocol）。

ai_cli 只依赖这个接口，不依赖 cred.Config 这个具体类。这样：
- 单测可以塞一个 30 行的假实现，不需要真实凭据目录；
- 以后凭据改成放在服务端 / DPAPI 仓库，只换适配器，ai_cli 一行不改。

运行时不检查继承，纯粹是类型提示用途（duck typing）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable


@runtime_checkable
class CredPort(Protocol):
    """ai_cli 需要的全部凭据能力。cred.Config 天然满足其中大部分。"""

    home: Path
    sites: dict

    def resolve(self, name: str) -> str: ...

    def kind(self, name: str) -> str: ...

    def required(self, name: str) -> list: ...

    def read_value(self, name: str) -> str: ...

    def value_file(self, name: str) -> Path: ...

    def read_meta(self, name: str) -> dict: ...
