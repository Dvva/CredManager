# -*- coding: utf-8 -*-
"""凭据注入：把明文交到子进程手里，并保证能清理干净。

刻意不认识"站点/协议"：只接收已经格式化好的文本（cookie 串或 netscape 内容），
这样它可以脱离 cred 单独测试，也方便以后加新的注入方式（如命名管道）。
"""

from __future__ import annotations

import os
import secrets as _secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

# 临时文件名前缀：cred ai clean 只清理自己生成的文件。
TEMP_PREFIX = "cred-ai-"


@dataclass
class Injection:
    """一次注入的结果。

    env: 要传给子进程的完整环境变量。
    temp_files: 需要在结束时删除的文件，cleanup() 会尽力删掉。
    file_var: 若注入了 cookie 文件，这里是保存路径的环境变量名。
    """

    env: dict
    temp_files: list[Path] = field(default_factory=list)
    file_var: str | None = None

    def apply_argv(self, argv: list[str]) -> list[str]:
        """把命令里的 {file} 占位符替换成本次临时文件的真实路径。"""
        if not self.file_var or self.file_var not in self.env:
            return list(argv)
        path = self.env[self.file_var]
        return [str(a).replace("{file}", path) for a in argv]

    def cleanup(self) -> None:
        """删除本次产生的临时文件；失败不抛异常，避免掩盖真实退出码。"""
        for path in self.temp_files:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                continue
        self.temp_files.clear()


def inject_env(base_env: dict, var_name: str, value: str) -> Injection:
    """把值注入成一个环境变量。"""
    env = dict(base_env)
    env[var_name] = value
    return Injection(env=env)


def inject_temp_file(
    base_env: dict,
    var_name: str,
    text: str,
    directory: Path,
    suffix: str = ".txt",
) -> Injection:
    """把文本写成一个 0600 临时文件，并把路径注入成环境变量。

    文件放在站点目录下的 .run/ 里（与凭据同权限），用完由调用方 cleanup。
    路径不打印到标准输出，避免 AI 直接看到；但同账户下 AI 仍能读到，
    这是 A 档方案的已知边界，设计文档已写明。
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    _chmod(directory, 0o700)

    name = "%s%s-%s%s" % (TEMP_PREFIX, time.strftime("%Y%m%d"), _secrets.token_hex(6), suffix)
    path = directory / name

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")
    _chmod(path, 0o600)

    env = dict(base_env)
    env[var_name] = str(path)
    return Injection(env=env, temp_files=[path], file_var=var_name)


def _chmod(path: Path, mode: int) -> None:
    """POSIX 上设权限；Windows 上 chmod 只影响只读位，忽略失败即可。"""
    try:
        os.chmod(path, mode)
    except OSError:
        pass
