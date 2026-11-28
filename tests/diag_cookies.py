#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断：列出 CookieCloud 中与关键词匹配的域名及 cookie 字段名（只打印字段名，不打印值）。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cred  # noqa: E402


def main() -> int:
    cred.setup_stdout()
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    cfg = cred.Config()
    uuid_, password = cfg.cookiecloud_auth()
    data = cred.http_get_json(cfg.cookiecloud_url().rstrip("/") + "/get/" + uuid_)
    obj = json.loads(cred.decrypt_cookiecloud(data["encrypted"], uuid_, password))

    cookie_data = obj.get("cookie_data", {}) or {}
    print("cookie 域名总数: %d" % len(cookie_data))
    for dom in sorted(cookie_data):
        if keyword and keyword.lower() not in dom.lower():
            continue
        names = sorted({c.get("name", "") for c in cookie_data[dom]})
        print("%-32s %3d 个: %s" % (dom, len(cookie_data[dom]), ", ".join(names)))

    storage = obj.get("local_storage_data", {}) or {}
    print("\nlocal_storage 域名: %s" % (", ".join(sorted(storage)[:30]) or "（无）"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
