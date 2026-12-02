# -*- coding: utf-8 -*-
"""cred 的公共错误类型与退出码。

为什么单独成模块：cred.py 与 credkit 下的子模块都要用同一组退出码和异常类。
如果各写一份，将来加一个错误码就会出现两套语义。cred.py 里保留的
EXIT_* 名字只是这里的别名，不改变既有调用方的行为。
"""

from __future__ import annotations

# 与 cred.py 原定义保持完全一致，新增的只有 EXIT_AI_DENIED。
EXIT_OK = 0
EXIT_STALE = 2
EXIT_NEEDS_LOGIN = 3
EXIT_NETWORK = 4
EXIT_CONFIG = 5
EXIT_AI_DENIED = 6  # AI 模式下拒绝输出明文 / 拒绝未授权的读取


class CredError(Exception):
    """带退出码的业务错误。

    参数:
        message: 面向用户的中文说明。
        code: 进程退出码，默认 EXIT_CONFIG。
    """

    def __init__(self, message: str, code: int = EXIT_CONFIG):
        super().__init__(message)
        self.code = code
