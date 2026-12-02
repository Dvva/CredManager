# -*- coding: utf-8 -*-
"""Telegram Bot 通知。

只做一件事：配了 token/chat_id 就发一条文本，没配就返回 False。
失败不抛异常——通知失败不应该让巡检命令整体失败。

依赖：http、errors。
"""

from __future__ import annotations

from .errors import CredError
from .http import post_form


def notify(cfg, text: str) -> bool:
    """发送通知；未配置或发送失败返回 False。"""
    sec = cfg.secrets.get("notify", {}) or {}
    token = str(sec.get("tg_token") or "").strip()
    chat = str(sec.get("tg_chat_id") or "").strip()
    if not token or not chat:
        return False
    try:
        post_form("https://api.telegram.org/bot%s/sendMessage" % token,
                  {"chat_id": chat, "text": text, "disable_web_page_preview": "true"})
        return True
    except CredError:
        return False
