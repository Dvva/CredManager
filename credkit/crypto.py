# -*- coding: utf-8 -*-
"""CookieCloud 密文解密（CryptoJS 兼容）。

只依赖标准库 + 可选的 cryptography。cryptography 延迟导入，保证没装它的机器
仍然能用 list / show / set 等不涉及拉取的命令。

依赖：errors。
"""

from __future__ import annotations

import base64
import hashlib

from .errors import EXIT_CONFIG, CredError


def evp_bytes_to_key(password: bytes, salt: bytes, key_len: int = 32, iv_len: int = 16) -> tuple:
    """OpenSSL EVP_BytesToKey(MD5)，CryptoJS 用的就是这个。"""
    data = b""
    prev = b""
    while len(data) < key_len + iv_len:
        prev = hashlib.md5(prev + password + salt).digest()
        data += prev
    return data[:key_len], data[key_len:key_len + iv_len]


def decrypt_cookiecloud(encrypted_b64: str, uuid_: str, password: str) -> str:
    """解 CBC 密文，返回明文 JSON 字符串。

    异常:
        CredError(EXIT_CONFIG) —— 缺 cryptography / 不是 Salted__ / padding 非法。
    """
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        raise CredError("缺少 cryptography，执行：pip install cryptography", EXIT_CONFIG)

    raw = base64.b64decode(encrypted_b64)
    if raw[:8] != b"Salted__":
        raise CredError("密文格式不是 Salted__，可能不是 CryptoJS 输出", EXIT_CONFIG)
    salt = raw[8:16]

    # CryptoJS: cryptKey = MD5(uuid + '-' + password).toString().substring(0, 16)
    crypt_key = hashlib.md5((uuid_ + "-" + password).encode("utf-8")).hexdigest()[:16]
    key, iv = evp_bytes_to_key(crypt_key.encode("utf-8"), salt)

    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    data = decryptor.update(raw[16:]) + decryptor.finalize()

    pad = data[-1] if data else 0
    if not 1 <= pad <= 16:
        raise CredError("解密失败：padding 非法，uuid/password 可能不对", EXIT_CONFIG)
    return data[:-pad].decode("utf-8")
