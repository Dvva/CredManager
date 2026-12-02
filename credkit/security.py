# -*- coding: utf-8 -*-
"""脱敏核心：把明文凭据变成可过滤的"秘密集合"，并对任意文本做替换。

为什么单独成模块：这是整条安全链路上唯一的判定点。它不碰文件、不碰网络、
不打印，纯函数，可以用单测穷举，也方便将来换成更快的多模式匹配实现。

边界（重要）：
- 只处理长度 >= MIN_SECRET_LEN 的值。cookie 里常见 "=1" 这种短值，
  一并过滤会把正常输出打烂，收益也几乎为零。
- 覆盖原值和 URL 编码形态；不覆盖 base64（凭据不会以 base64 出现在
  正常日志里，做了反而大量误伤）。
- 只做"减少意外泄露"，不做"防止刻意读取"——同账户下后者做不到，
  设计文档里已写明。
"""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

# 短于此长度的值不参与过滤，避免误伤。
MIN_SECRET_LEN = 6

# 替换后的可见标记，格式 <redacted:站点字段>
REDACTED = "<redacted:%s>"


@dataclass(frozen=True)
class Secret:
    """一个需要从输出里抹掉的明文值。

    field 只用于打标（如 SESSDATA / token），不含敏感信息。
    """

    field: str
    value: str


def fingerprint(value: str) -> str:
    """稳定的短指纹，用于比对"是不是同一份凭据"，不能反推内容。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def mask(value: str) -> str:
    """首尾各留 4 个字符的打码形式，仅供人看。"""
    if len(value) <= 10:
        return "…"
    return value[:4] + "…" + value[-4:]


def collect_secrets(value: str, kind: str) -> list[Secret]:
    """把一个站点的值拆成需要过滤的 Secret 列表。

    cookie 类型按 "name=value" 拆分，同时把整串作为一个 Secret
    （整串出现在输出里同样危险）；token 类型整体作为一个 Secret。

    参数:
        value: 站点值文件里的原始内容（cookie 串或 token）。
        kind: "cookie" 或其它（token/api_key/basic_auth）。
    返回:
        Secret 列表，已按值去重。
    """
    value = (value or "").strip()
    if not value:
        return []

    out: list[Secret] = []
    seen: set[str] = set()

    def add(field: str, val: str) -> None:
        val = (val or "").strip()
        if len(val) < MIN_SECRET_LEN or val in seen:
            return
        seen.add(val)
        out.append(Secret(field=field, value=val))

    if kind != "cookie":
        add("token", value)
        return out

    for item in value.split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        name, val = item.split("=", 1)
        add(name.strip() or "cookie", val)

    # 整串 cookie 也可能被原样打印，单独加一条。
    add("cookie", value)
    return out


def _variants(secret: str) -> list[str]:
    """一个值在日志里可能出现的编码形态。"""
    out = [secret]
    for encoded in (quote(secret, safe=""), quote_plus(secret)):
        if encoded != secret and encoded not in out:
            out.append(encoded)
    return out


class Redactor:
    """把一批 Secret 编译成一个替换器；redact() 可在线程里并发调用。

    实现用一个交替正则：变体按长度倒序拼接，保证"长值优先"，
    避免短值先匹配把长值切碎。替换用回调，保留命中的字段名。
    """

    def __init__(self, secrets: list[Secret]):
        mapping: dict[str, str] = {}
        for secret in secrets:
            for variant in _variants(secret.value):
                mapping.setdefault(variant, secret.field)

        self._mapping = mapping
        self._pattern = None
        if mapping:
            ordered = sorted(mapping, key=len, reverse=True)
            self._pattern = re.compile("|".join(re.escape(v) for v in ordered))
        self._lock = threading.Lock()
        self._hits = 0

    def __bool__(self) -> bool:
        return self._pattern is not None

    @property
    def hits(self) -> int:
        with self._lock:
            return self._hits

    @property
    def secret_count(self) -> int:
        return len(self._mapping)

    def redact(self, text: str) -> tuple[str, int]:
        """返回 (过滤后的文本, 本次替换命中数)。空输入原样返回。"""
        if not self._pattern or not text:
            return text, 0

        def _sub(match: re.Match) -> str:
            return REDACTED % self._mapping[match.group(0)]

        cleaned, count = self._pattern.subn(_sub, text)
        if count:
            with self._lock:
                self._hits += count
        return cleaned, count
