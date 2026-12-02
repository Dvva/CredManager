#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cred 冒烟测试：构造 CryptoJS 兼容密文 → 上传本机服务 → 解密 → pull → 生成 netscape。

运行前提：本机 8088 有 CookieCloud Lite 服务（server/cookiecloud_server.py），
测试用的 uuid 是专属的，不会影响真实数据。
"""

import base64
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cred  # noqa: E402

UUID = "smoketest1234"
PW = "smokepass"
BASE = "http://127.0.0.1:8088"

PLAIN = {
    "cookie_data": {
        "bilibili.com": [
            {"name": "SESSDATA", "value": "sess-abc", "domain": ".bilibili.com",
             "path": "/", "secure": True, "expirationDate": int(time.time()) + 86400},
            {"name": "bili_jct", "value": "jct-xyz", "domain": ".bilibili.com",
             "path": "/", "secure": False, "expirationDate": int(time.time()) + 86400},
        ],
        "other.com": [
            {"name": "should_not", "value": "appear", "domain": ".other.com"},
        ],
    },
    "local_storage_data": {},
}


def encrypt_plain(obj: dict, uuid_: str, password: str) -> str:
    """按 CryptoJS 的方式加密：AES-256-CBC + EVP_BytesToKey(MD5) + Salted__。"""
    raw = json.dumps(obj).encode("utf-8")
    salt = os.urandom(8)
    crypt_key = hashlib.md5((uuid_ + "-" + password).encode("utf-8")).hexdigest()[:16].encode("utf-8")
    key, iv = cred.evp_bytes_to_key(crypt_key, salt)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(raw) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(b"Salted__" + salt + ciphertext).decode("ascii")


def upload(uuid_: str, encrypted: str) -> None:
    body = json.dumps({"uuid": uuid_, "encrypted": encrypted}).encode("utf-8")
    req = urllib.request.Request(
        BASE + "/update", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert data.get("action") == "done", data


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="cred-smoke-"))
    (tmp / "sites").mkdir()
    (tmp / "config.toml").write_text(
        '[general]\n'
        'cookiecloud_url = "%s"\n'
        '\n'
        '[site.bilibili]\n'
        'kind = "cookie"\n'
        'aliases = ["bili"]\n'
        'domains = ["bilibili.com"]\n'
        'required = ["SESSDATA", "bili_jct"]\n'
        % BASE,
        encoding="utf-8",
    )
    (tmp / "secrets.toml").write_text(
        '[cookiecloud]\n'
        'uuid = "%s"\n'
        'password = "%s"\n' % (UUID, PW),
        encoding="utf-8",
    )
    os.environ["CRED_HOME"] = str(tmp)

    cfg = cred.Config()
    assert cfg.resolve("bili") == "bilibili"

    encrypted = encrypt_plain(PLAIN, UUID, PW)
    # 解密往返
    assert cred.decrypt_cookiecloud(encrypted, UUID, PW) == json.dumps(PLAIN), "解密往返失败"

    upload(UUID, encrypted)

    result = cred.pull_site(cfg, "bilibili")
    assert "SESSDATA=sess-abc" in result["value"], result["value"]
    assert "should_not" not in result["value"], "域名过滤失败"
    assert cfg.read_value("bilibili").startswith("SESSDATA")

    netscape = cred.fmt_netscape(result["cookies"], ["bilibili.com"])
    assert "SESSDATA" in netscape and "\t" in netscape

    # 别名 + 打码路径
    assert cfg.kind("bili") == "cookie"

    print("SMOKE_OK")
    print("temp_home =", tmp)
    # 只打指纹，不打明文：这个测试经常在有日志采集的环境里跑。
    print("cookie_sha256 =", cred.sha256_text(result["value"])[:8])
    print("netscape_lines =", len(netscape.strip().splitlines()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
