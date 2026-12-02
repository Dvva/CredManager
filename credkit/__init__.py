# -*- coding: utf-8 -*-
"""credkit —— cred 的内部模块包。

拆包原因：cred.py 原本是 1500 行单文件，AI 模式要在"输出明文"这条主链路上
加安全约束，继续往单文件里塞会让改动难以审查。这里按职责切成小模块，
依赖方向严格单向：

    errors  ← 所有模块
    ports   ← 只有 ai_cli（仅类型提示，运行时不依赖具体类）
    security ← errors（纯函数，不碰 IO）
    inject  ← errors（不认识站点结构，只接收格式化好的文本）
    runner  ← security + errors
    audit   ← errors
    ai_cli  ← 以上全部

ai_cli 刻意不 import cred，避免与 cred.py 形成循环依赖；它通过
duck-typed 的 port 对象和注入进来的 refresher 回调访问凭据。
"""

__all__ = ["errors", "security", "inject", "runner", "audit", "ai_cli"]
