#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cred CLI 特征测试（characterization test）。

作用：在模块化重构**之前**把现有行为逐条钉死。重构期间任何一步改坏，
这里会立刻报出"哪个命令、哪一行输出"变了。

原则：
- 只走公开行为（命令行参数 → 退出码 + 标准输出），不 import 内部函数做断言；
- 每个用例独立临时 CRED_HOME，互不影响；
- 不依赖真实凭据、不联网、不调 ssh。

跑法：python3 tests/test_cli_behavior.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cred  # noqa: E402

COOKIE = "SESSDATA=abcdef1234567890; bili_jct=zzzz999988887777"
TOKEN = "sk-test-1234567890abcdef"
EXPIRES = "2099-01-01T00:00:00"
UPDATED = "2026-01-01T00:00:00+0800"

CONFIG = """[general]
cookiecloud_url = "http://127.0.0.1:8088"

[site.bilibili]
kind = "cookie"
aliases = ["bili", "b站"]
domains = ["bilibili.com"]
required = ["SESSDATA", "bili_jct"]

[site.deepseek]
kind = "api_key"
aliases = ["ds"]
source = "manual"

[site.empty_site]
kind = "cookie"
domains = ["example.com"]
required = []
"""


def build_home() -> Path:
    import tempfile

    home = Path(tempfile.mkdtemp(prefix="cred-behavior-")) / "cred-home"
    site_dir = home / "sites" / "bilibili"
    site_dir.mkdir(parents=True)
    (home / "config.toml").write_text(CONFIG, encoding="utf-8")
    (home / "secrets.toml").write_text("[cookiecloud]\nuuid = \"u\"\npassword = \"p\"\n", encoding="utf-8")
    (site_dir / "cookie.txt").write_text(COOKIE + "\n", encoding="utf-8")
    (site_dir / "meta.json").write_text(json.dumps({
        "site": "bilibili", "kind": "cookie", "status": "ok",
        "expires_at": EXPIRES, "updated_at": UPDATED,
    }, ensure_ascii=False), encoding="utf-8")

    ds_dir = home / "sites" / "deepseek"
    ds_dir.mkdir(parents=True)
    (ds_dir / "token.txt").write_text(TOKEN + "\n", encoding="utf-8")
    (ds_dir / "meta.json").write_text(json.dumps({"site": "deepseek", "kind": "api_key", "status": "ok"}), encoding="utf-8")
    return home


def run(argv: list[str], home: Path) -> tuple[int, str, str]:
    os.environ["CRED_HOME"] = str(home)
    os.environ.pop("CRED_AI", None)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cred.main(argv)
    return code, out.getvalue(), err.getvalue()


class Checks:
    def __init__(self) -> None:
        self.count = 0

    def eq(self, actual, expected, label, ctx=None) -> None:
        self.count += 1
        if actual != expected:
            detail = "" if ctx is None else "\n--- 上下文 ---\n%r" % (ctx,)
            raise AssertionError("FAIL: %s\n  期望: %r\n  实际: %r%s" % (label, expected, actual, detail))

    def true(self, cond, label, ctx=None) -> None:
        self.count += 1
        if not cond:
            detail = "" if ctx is None else "\n--- 上下文 ---\n%r" % (ctx,)
            raise AssertionError("FAIL: %s%s" % (label, detail))


def main() -> int:
    ck = Checks()

    # ---------- list ----------
    home = build_home()
    code, out, err = run(["list"], home)
    ck.eq(code, 0, "list 退出码", (out, err))
    lines = out.strip().splitlines()
    ck.eq(lines[0].split(), ["站点", "类型", "状态", "过期", "更新时间"], "list 表头")
    rows = {line.split()[0]: line.split() for line in lines[1:]}
    ck.eq(rows["bilibili"], ["bilibili", "cookie", "ok", EXPIRES, UPDATED], "list bilibili 行")
    ck.eq(rows["deepseek"], ["deepseek", "api_key", "ok", "-", "-"], "list deepseek 行")
    ck.eq(rows["empty_site"], ["empty_site", "cookie", "empty", "-", "-"], "list empty_site 行")

    code, out, err = run(["list", "--json"], home)
    data = json.loads(out)
    ck.eq(code, 0, "list --json 退出码")
    ck.eq([r["site"] for r in data], ["bilibili", "deepseek", "empty_site"], "list --json 顺序")
    ck.eq(data[0]["aliases"], ["bili", "b站"], "list --json 别名")

    # ---------- show / print / get / path ----------
    code, out, err = run(["show", "bilibili"], home)
    ck.eq(out, "bilibili (cookie): SESSDATA=abcd…; bili_jct=zzzz…\n", "show cookie 打码")

    code, out, err = run(["show", "bili"], home)
    ck.eq(out, "bilibili (cookie): SESSDATA=abcd…; bili_jct=zzzz…\n", "show 别名 bili")

    code, out, err = run(["show", "b站"], home)
    ck.eq(out, "bilibili (cookie): SESSDATA=abcd…; bili_jct=zzzz…\n", "show 别名 b站")

    code, out, err = run(["show", "deepseek"], home)
    ck.eq(out, "deepseek (api_key): sk-t…cdef\n", "show token 打码")

    code, out, err = run(["print", "bilibili"], home)
    ck.eq((code, out), (0, COOKIE + "\n"), "print 原值")

    code, out, err = run(["print", "bilibili", "--field", "SESSDATA"], home)
    ck.eq((code, out), (0, "abcdef1234567890\n"), "print --field")

    code, out, err = run(["print", "bilibili", "--format", "header"], home)
    ck.eq((code, out), (0, "Cookie: " + COOKIE + "\n"), "print header 格式")

    code, out, err = run(["print", "deepseek", "--format", "header"], home)
    ck.eq((code, out), (0, "Authorization: Bearer " + TOKEN + "\n"), "print token header")

    code, out, err = run(["print", "bilibili", "--field", "NOPE"], home)
    ck.eq(code, 5, "print 字段不存在退出码")
    ck.eq(err, "cred: 字段不存在：NOPE\n", "print 字段不存在消息")

    code, out, err = run(["get", "bilibili"], home)
    payload = json.loads(out)
    ck.eq((code, payload["site"], payload["kind"], payload["value"]), (0, "bilibili", "cookie", COOKIE), "get JSON")
    ck.eq(payload["meta"]["expires_at"], EXPIRES, "get meta")

    code, out, err = run(["path", "bilibili"], home)
    ck.eq((code, out), (0, str(home / "sites" / "bilibili" / "cookie.txt") + "\n"), "path cookie")

    code, out, err = run(["path", "deepseek"], home)
    ck.eq((code, out), (0, str(home / "sites" / "deepseek" / "token.txt") + "\n"), "path token")

    # ---------- export ----------
    code, out, err = run(["export", "bilibili", "--format", "raw"], home)
    ck.eq((code, out), (0, COOKIE), "export raw")

    code, out, err = run(["export", "bilibili", "--format", "netscape"], home)
    expected = (
        "# Netscape HTTP Cookie File\n"
        "# 由 cred 生成，请勿手改\n"
        ".bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\tabcdef1234567890\n"
        ".bilibili.com\tTRUE\t/\tFALSE\t0\tbili_jct\tzzzz999988887777\n"
    )
    ck.eq((code, out), (0, expected), "export netscape")

    code, out, err = run(["export", "bilibili", "--format", "env"], home)
    ck.eq((code, out), (0, 'export CRED_BILIBILI_COM="%s"' % COOKIE), "export env")

    code, out, err = run(["export", "bilibili", "--format", "json"], home)
    ck.eq((code, out), (0, json.dumps({"kind": "cookie", "value": COOKIE}, ensure_ascii=False)), "export json")

    # ---------- set / import ----------
    code, out, err = run(["set", "deepseek", "--value", "sk-new-value"], home)
    ck.eq(code, 0, "set 退出码")
    ck.eq(out, "已写入 %s\n" % (home / "sites" / "deepseek" / "token.txt"), "set 提示")
    ck.eq((home / "sites" / "deepseek" / "token.txt").read_text(encoding="utf-8"), "sk-new-value\n", "set 落盘")
    meta = json.loads((home / "sites" / "deepseek" / "meta.json").read_text(encoding="utf-8"))
    ck.eq(meta["source"], "manual", "set meta source")

    import_file = home / "import.json"
    import_file.write_text(json.dumps([
        {"name": "SESSDATA", "value": "new-sess", "domain": ".bilibili.com"},
        {"name": "other", "value": "skip-me", "domain": ".other.com"},
    ]), encoding="utf-8")
    code, out, err = run(["import", "bilibili", "--from", str(import_file)], home)
    ck.eq(code, 0, "import 退出码")
    ck.eq(out, "已导入 1 条 cookie -> %s\n" % (home / "sites" / "bilibili" / "cookie.txt"), "import 提示")
    ck.eq((home / "sites" / "bilibili" / "cookie.txt").read_text(encoding="utf-8"), "SESSDATA=new-sess\n", "import 域名过滤")

    # ---------- check / status ----------
    home = build_home()
    code, out, err = run(["check", "bilibili"], home)
    ck.eq((code, out), (0, "bilibili       ok\n"), "check ok")

    code, out, err = run(["check"], home)
    ck.eq(code, 2, "check 全量有 empty 时退出码")
    ck.eq(out, "bilibili       ok\ndeepseek       ok\nempty_site     empty\n", "check 全量输出")

    code, out, err = run(["status"], home)
    ck.eq(code, 2, "status 有 empty 时退出码")
    ck.eq(out.strip().splitlines()[0].split(), ["bilibili", "ok", EXPIRES], "status bilibili 行")

    code, out, err = run(["status", "--json"], home)
    ck.eq(code, 2, "status --json 退出码")
    ck.eq([r["site"] for r in json.loads(out)], ["bilibili", "deepseek", "empty_site"], "status --json 顺序")

    # 过期 -> stale
    home2 = build_home()
    (home2 / "sites" / "bilibili" / "meta.json").write_text(json.dumps({
        "site": "bilibili", "kind": "cookie", "status": "ok", "expires_at": "2000-01-01T00:00:00",
    }), encoding="utf-8")
    code, out, err = run(["check", "bilibili"], home2)
    ck.eq((code, out), (2, "bilibili       stale\n"), "check 过期")

    # ---------- patch ----------
    home = build_home()
    target = home / "target.env"
    target.write_text("OTHER=1\nTOKEN=old\n", encoding="utf-8")
    code, out, err = run(["patch", "--file", str(target), "--key", "TOKEN", "--format", "env", "--from", "bilibili"], home)
    ck.eq(code, 0, "patch env 退出码")
    ck.eq(out, "已更新 %s\n" % target, "patch 提示")
    ck.eq(target.read_text(encoding="utf-8"), "OTHER=1\nTOKEN=%s\n" % COOKIE, "patch env 内容")

    target2 = home / "target.json"
    target2.write_text('{"a": {"b": "old"}}', encoding="utf-8")
    code, out, err = run(["patch", "--file", str(target2), "--key", "a/b", "--format", "json", "--from", "deepseek"], home)
    ck.eq(code, 0, "patch json 退出码")
    ck.eq(json.loads(target2.read_text(encoding="utf-8"))["a"]["b"], TOKEN, "patch json 内容")

    # ---------- render ----------
    tpl = home / "tpl.txt"
    tpl.write_text("site={{site}}\nvalue={{value}}\n", encoding="utf-8")
    out_file = home / "rendered.txt"
    code, out, err = run(["render", "--template", str(tpl), "--out", str(out_file), "--from", "bilibili"], home)
    ck.eq(code, 0, "render 退出码")
    ck.eq(out_file.read_text(encoding="utf-8"), "site=bilibili\nvalue=%s\n" % COOKIE, "render 内容")

    # ---------- exec ----------
    probe = home / "exec_probe.txt"
    code, out, err = run([
        "exec", "bilibili", sys.executable, "-c",
        "import os,pathlib; pathlib.Path(%r).write_text(os.environ['CRED_COOKIE'] + '|' + os.environ['CRED_SITE'])" % str(probe),
    ], home)
    ck.eq(code, 0, "exec 退出码", (out, err))
    ck.eq(probe.read_text(encoding="utf-8"), COOKIE + "|bilibili", "exec 注入")

    # ---------- doctor ----------
    code, out, err = run(["doctor"], home)
    ck.eq(code, 0, "doctor 退出码")
    ck.true("CRED_HOME      : %s" % home in out, "doctor CRED_HOME 行", out)
    ck.true("站点数量       : 3" in out, "doctor 站点数量", out)
    ck.true("config.toml    : OK" in out, "doctor config 行", out)

    # ---------- 错误路径 ----------
    code, out, err = run(["print", "nope"], home)
    ck.eq(code, 5, "未知站点退出码")
    ck.eq(err, "cred: 未知站点：nope（先 cred list 看看）\n", "未知站点消息")

    code, out, err = run(["path", "empty_site"], home)
    ck.eq(code, 0, "empty_site 路径仍可输出")

    code, out, err = run(["show", "empty_site"], home)
    ck.eq(code, 3, "empty_site 无值时退出码")
    ck.eq(err, "cred: 站点 empty_site 还没有值，先 cred pull 或 cred set\n", "无值消息")

    # ---------- init ----------
    home3 = Path(build_home().parent) / "init-home"
    with mock.patch("builtins.input", side_effect=["", "uuid-abc"]), \
         mock.patch("cred.getpass.getpass", return_value="pw-xyz"):
        code, out, err = run(["init", "--force"], home3)
    ck.eq(code, 0, "init 退出码", (out, err))
    ck.true((home3 / "config.toml").is_file(), "init 生成 config.toml")
    ck.true("[site.bilibili]" in (home3 / "config.toml").read_text(encoding="utf-8"), "init config 内容")
    secrets_text = (home3 / "secrets.toml").read_text(encoding="utf-8")
    ck.true('uuid = "uuid-abc"' in secrets_text, "init uuid")
    ck.true('password = "pw-xyz"' in secrets_text, "init password")

    print("CLI_BEHAVIOR_OK  checks=%d" % ck.count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
