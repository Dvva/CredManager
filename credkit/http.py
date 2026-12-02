# -*- coding: utf-8 -*-
"""HTTP 助手：只做两件事——GET JSON 和 POST 表单。

错误统一转成 CredError(EXIT_NETWORK)，消息文本与重构前逐字一致
（特征测试与用户排障都依赖这些字符串）。

依赖：errors。
"""

from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request

from .errors import EXIT_NETWORK, CredError


def get_json(url: str, timeout: int = 15) -> dict:
    """GET 一个 JSON 端点，自动解 gzip。"""
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                body = gzip.decompress(body)
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise CredError("请求失败 HTTP %s：%s" % (exc.code, url), EXIT_NETWORK)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CredError("连不上 CookieCloud（%s）：%s" % (url, exc), EXIT_NETWORK)


def post_form(url: str, data: dict, timeout: int = 15) -> dict:
    """POST 表单并解析 JSON 响应（Telegram Bot API 用）。"""
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise CredError("通知发送失败：%s" % exc, EXIT_NETWORK)
