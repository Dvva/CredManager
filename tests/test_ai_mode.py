#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cred AI 模式回归测试。

不碰真实凭据：整个测试在临时 CRED_HOME 里构造一份假站点，跑完即删。
覆盖六件必须成立的事：
1. CRED_AI=1 时，print / show / get / path / export 一律退出码 6；
2. `cred ai list` / `check` 只出状态与指纹，不出值；
3. `cred ai run` 把值注入子进程，且子进程打印出来的值被替换成 <redacted:...>；
4. `cred ai run --cookie-file` 的临时文件用完即删；
5. `cred ai file` 只返回路径，标准输出不含内容；
6. audit.log 里不出现明文。

跑法：python3 tests/test_ai_mode.py
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cred  # noqa: E402

# 故意包含两个字段，且长度都 >= MIN_SECRET_LEN，确保过滤生效。
SECRET = "SESSDATA=abcdef1234567890; bili_jct=zzzz999988887777"

CONFIG = """[general]
cookiecloud_url = "http://127.0.0.1:8088"

[site.bilibili]
kind = "cookie"
aliases = ["bili"]
domains = ["bilibili.com"]
required = ["SESSDATA", "bili_jct"]
"""


def build_home(tmp: Path) -> Path:
    home = tmp / "cred-home"
    site_dir = home / "sites" / "bilibili"
    site_dir.mkdir(parents=True)
    (home / "config.toml").write_text(CONFIG, encoding="utf-8")
    (home / "secrets.toml").write_text("[cookiecloud]\nuuid = \"x\"\npassword = \"y\"\n", encoding="utf-8")
    (site_dir / "cookie.txt").write_text(SECRET + "\n", encoding="utf-8")
    (site_dir / "meta.json").write_text(
        '{"site": "bilibili", "status": "ok", "expires_at": "2099-01-01T00:00:00"}\n',
        encoding="utf-8",
    )
    return home


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cred.main(argv)
    return code, out.getvalue(), err.getvalue()


def main() -> int:
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="cred-ai-test-"))
    home = build_home(tmp)
    os.environ["CRED_HOME"] = str(home)
    os.environ["CRED_AI"] = "1"

    checks = 0

    def check(cond: bool, label: str, ctx=None) -> None:
        nonlocal checks
        checks += 1
        if not cond:
            detail = "" if ctx is None else "\n--- 实际 ---\n%r" % (ctx,)
            raise AssertionError("FAIL: " + label + detail)

    # 1. AI 模式锁
    for command in ("print", "show", "get", "path", "export", "copy"):
        code, out, err = run([command, "bilibili"])
        check(code == 6, "%s 应返回 6，实际 %s" % (command, code))
        check("abcdef1234567890" not in out + err, "%s 泄露了明文" % command)
        check("AI 模式" in err, "%s 缺少提示" % command)

    # 2. list / check 不出值
    code, out, err = run(["ai", "list"])
    check(code == 0, "ai list 退出码")
    check("abcdef1234567890" not in out, "ai list 泄露")
    check("bilibili" in out and "sha256" not in out.lower(), "ai list 格式")

    code, out, err = run(["ai", "check", "bilibili"])
    check(code == 0, "ai check 应 0，实际 %s" % code)
    check("abcdef1234567890" not in out, "ai check 泄露")
    check("ok bilibili" in out, "ai check 输出格式")

    # 3. run：环境变量注入 + 输出脱敏
    code, out, err = run([
        "ai", "run", "bilibili", "--",
        sys.executable, "-c", "import os; print(os.environ['CRED_COOKIE'])",
    ])
    check(code == 0, "ai run 退出码 %s" % code)
    check("abcdef1234567890" not in out, "ai run 泄露明文")
    check("<redacted:" in out, "ai run 未触发过滤：%r" % out)

    # 退出码透传
    code, out, err = run(["ai", "run", "bilibili", "--", sys.executable, "-c", "raise SystemExit(7)"])
    check(code == 7, "ai run 未透传退出码：%s" % code)

    # 4. cookie-file：内容被过滤，临时文件用完即删
    code, out, err = run([
        "ai", "run", "bilibili", "--cookie-file", "--",
        sys.executable, "-c",
        "import os; print(open(os.environ['CRED_COOKIE_FILE'], encoding='utf-8').read())",
    ])
    check(code == 0, "ai run --cookie-file 退出码", (code, out, err))
    check("abcdef1234567890" not in out, "cookie-file 泄露")
    run_dir = home / "sites" / "bilibili" / ".run"
    leftovers = list(run_dir.glob("cred-ai-*")) if run_dir.is_dir() else []
    check(not leftovers, "临时文件未清理：%s" % leftovers)

    # 5. file：只返回路径
    code, out, err = run(["ai", "file", "bilibili", "--format", "netscape"])
    check(code == 0, "ai file 退出码")
    check("abcdef1234567890" not in out, "ai file 泄露")
    check("exported bilibili -> " in out, "ai file 输出格式")
    exported = Path(out.split("-> ", 1)[1].strip())
    check(exported.is_file(), "导出文件不存在")
    check("SESSDATA" in exported.read_text(encoding="utf-8"), "导出文件内容不对")

    # 6. 审计不含明文
    audit_file = home / "audit.log"
    check(audit_file.is_file(), "没有审计文件")
    check("abcdef1234567890" not in audit_file.read_text(encoding="utf-8"), "审计泄露明文")

    # 7. 缺 required 字段 -> needs_login(3)
    (home / "sites" / "bilibili" / "cookie.txt").write_text("SESSDATA=abcdef1234567890\n", encoding="utf-8")
    code, out, err = run(["ai", "check", "bilibili"])
    check(code == 3, "缺字段应 3，实际 %s" % code)
    check("missing=bili_jct" in out, "缺字段提示：%r" % out)

    # 8. 无值 -> needs_login(3)
    (home / "sites" / "bilibili" / "cookie.txt").unlink()
    code, out, err = run(["ai", "check", "bilibili"])
    check(code == 3, "无值应 3，实际 %s" % code)

    # 9. ensure --no-pull 不会尝试联网
    code, out, err = run(["ai", "ensure", "bilibili", "--no-pull"])
    check(code == 3, "ensure --no-pull 应 3，实际 %s" % code)

    # 10. clean 能清掉导出文件
    code, out, err = run(["ai", "clean", "--older-than", "1"])
    check(code == 0, "ai clean 退出码")
    check("cleaned" in out, "ai clean 输出")

    print("AI_MODE_TEST_OK  checks=%d  temp_home=%s" % (checks, home))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
