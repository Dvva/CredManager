#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CookieCloud 轻量服务端（单文件，标准库，零第三方依赖）。

协议只覆盖官方的三个端点，足够 Edge 扩展与 cred 客户端使用：

    POST /update       扩展上传加密数据，body: {"uuid": "...", "encrypted": "..."}
    GET  /get/<uuid>   客户端取回，返回 {"encrypted": "..."}
    GET  /ping         健康检查，返回 {"action": "pong"}

设计约束：
    - 只监听 127.0.0.1，不对局域网开放；需要时用 --host 显式改。
    - 只存密文，服务端不接触 uuid/password，日志也不打印密文正文。
    - uuid 做白名单校验，防止路径穿越。
    - 先写临时文件再原子替换，避免扩展上传到一半时留下坏文件。

用法示例：
    python cookiecloud_server.py
    python cookiecloud_server.py --port 8088 --data-dir "C:/Users/12138/.config/cookiecloud/data"
    pythonw cookiecloud_server.py --quiet        # Windows 无窗口常驻
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

# uuid 只允许字母、数字、点、下划线、连字符，长度 8~64，首字符必须字母或数字。
# 这条规则同时挡住 "../"、"..\\"、绝对路径等路径穿越写法。
UUID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")

# 单个上传包的上限。Cookie 全量通常几百 KB，10MB 已经很宽松。
DEFAULT_MAX_BYTES = 10 * 1024 * 1024


def _now() -> str:
    """本地时间字符串，用于日志。"""
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _setup_stdout() -> None:
    """Windows 控制台默认 GBK，打印中文/特殊字符时容易炸，统一改成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def make_handler(data_dir: Path, max_bytes: int, quiet: bool, debug: bool = False):
    """生成带配置的请求处理器类。"""

    class Handler(BaseHTTPRequestHandler):
        # 明确使用 HTTP/1.1，并保证每个响应都带 Content-Length
        protocol_version = "HTTP/1.1"
        server_version = "CookieCloudLite/1.0"
        sys_version = ""

        # ---------- 基础工具 ----------

        def log_message(self, fmt: str, *args) -> None:
            """访问日志：默认打印，--quiet 时静默。不记录请求体。"""
            if not quiet:
                sys.stderr.write("[%s] %s\n" % (_now(), fmt % args))

        def _reject(self, code: int, msg: str, detail: str = "") -> None:
            """拒绝请求，并把具体原因写进日志，方便排查扩展端格式问题。"""
            sys.stderr.write("[%s] reject %d: %s %s\n" % (_now(), code, msg, detail))
            self._send_json(code, {"action": "error", "message": msg})

        def _maybe_gunzip(self, raw: bytes) -> bytes:
            """新版扩展会把请求体 gzip 压缩后再发，Content-Type 仍写 application/json。"""
            if raw[:2] == b"\x1f\x8b" or (self.headers.get("Content-Encoding") or "").lower() == "gzip":
                try:
                    return gzip.decompress(raw)
                except OSError:
                    return raw
            return raw

        def _parse_body(self, raw: bytes):
            """兼容两种常见提交格式：JSON 和 form-urlencoded。"""
            ctype = (self.headers.get("Content-Type") or "").lower()

            if "application/x-www-form-urlencoded" in ctype:
                return self._parse_form(raw)

            try:
                obj = json.loads(raw.decode("utf-8"))
                return obj if isinstance(obj, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass

            # 兜底：有些客户端不带 Content-Type，仍按表单再试一次
            return self._parse_form(raw)

        def _parse_form(self, raw: bytes):
            from urllib.parse import parse_qs

            try:
                qs = parse_qs(raw.decode("utf-8"))
            except UnicodeDecodeError:
                return None
            if not qs:
                return None
            return {k: v[0] for k, v in qs.items()}

        def _send_json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._send_cors()
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_cors(self) -> None:
            """扩展从 chrome-extension:// 发起请求，必须放行跨域。"""
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "86400")

        # ---------- 路由 ----------

        def do_OPTIONS(self) -> None:
            """跨域预检。"""
            self.send_response(204)
            self._send_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            path = urlparse(self.path).path

            if path == "/ping":
                self._send_json(200, {"action": "pong"})
                return

            if path == "/":
                self._send_json(
                    200,
                    {
                        "service": "cookiecloud-lite",
                        "endpoints": ["POST /update", "GET /get/<uuid>", "GET /ping"],
                    },
                )
                return

            if path.startswith("/get/"):
                uuid = unquote(path[len("/get/"):]).strip()
                if not UUID_RE.match(uuid):
                    self._send_json(400, {"action": "error", "message": "invalid uuid"})
                    return

                target = data_dir / uuid
                if not target.is_file():
                    self._send_json(404, {"action": "error", "message": "not found"})
                    return

                try:
                    encrypted = target.read_text(encoding="utf-8")
                except OSError as exc:
                    self._send_json(500, {"action": "error", "message": "read failed: %s" % exc})
                    return

                self._send_json(200, {"encrypted": encrypted})
                return

            self._send_json(404, {"action": "error", "message": "not found"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path != "/update":
                self._send_json(404, {"action": "error", "message": "not found"})
                return

            # 先看声明长度，超限直接拒绝，避免把大包读进内存
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = 0
            if length <= 0:
                self._reject(400, "empty body", "content-type=%r" % self.headers.get("Content-Type"))
                return
            if length > max_bytes:
                self._reject(413, "payload too large", "length=%d" % length)
                return

            raw = self.rfile.read(length)
            if debug:
                sys.stderr.write(
                    "[%s] debug: content-type=%r encoding=%r length=%d raw[:16]=%r\n"
                    % (
                        _now(),
                        self.headers.get("Content-Type"),
                        self.headers.get("Content-Encoding"),
                        length,
                        raw[:16],
                    )
                )

            raw = self._maybe_gunzip(raw)
            if debug:
                sys.stderr.write("[%s] debug: decoded[:300]=%r\n" % (_now(), raw[:300]))

            obj = self._parse_body(raw)
            if not isinstance(obj, dict):
                self._reject(400, "invalid body", "content-type=%r" % self.headers.get("Content-Type"))
                return

            uuid = str(obj.get("uuid") or "").strip()
            encrypted = obj.get("encrypted")

            if not UUID_RE.match(uuid):
                self._reject(400, "invalid uuid", "uuid=%r keys=%r" % (uuid, sorted(obj.keys())))
                return
            if not isinstance(encrypted, str) or not encrypted:
                self._reject(400, "missing encrypted", "keys=%r" % (sorted(obj.keys()),))
                return

            try:
                data_dir.mkdir(parents=True, exist_ok=True)
                # 先写临时文件，再原子替换：扩展中途断开也不会留下半截文件
                tmp = data_dir / (uuid + ".tmp")
                tmp.write_text(encrypted, encoding="utf-8")
                os.replace(tmp, data_dir / uuid)
            except OSError as exc:
                self._send_json(500, {"action": "error", "message": "write failed: %s" % exc})
                return

            self._send_json(200, {"action": "done"})

    return Handler


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CookieCloud 轻量服务端（单文件，标准库实现）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认只允许本机")
    parser.add_argument("--port", type=int, default=8088, help="监听端口")
    parser.add_argument(
        "--data-dir",
        default=str(Path.home() / ".config" / "cookiecloud" / "data"),
        help="密文存放目录",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help="单次上传大小上限（字节）",
    )
    parser.add_argument("--quiet", action="store_true", help="不打印访问日志")
    parser.add_argument("--debug", action="store_true", help="打印请求体前 300 字节，排查扩展格式问题")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    _setup_stdout()
    args = parse_args(argv)

    data_dir = Path(os.path.expanduser(args.data_dir)).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    # Linux / Termux 上收紧目录权限；Windows 不做处理，由 icacls 负责
    if os.name == "posix":
        try:
            os.chmod(data_dir, 0o700)
        except OSError:
            pass

    handler = make_handler(data_dir, args.max_bytes, args.quiet, args.debug)
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        sys.stderr.write("启动失败：%s（端口被占用？换个 --port 试试）\n" % exc)
        return 1

    shown_host = args.host
    sys.stderr.write(
        "[%s] CookieCloud Lite 已启动\n"
        "  监听：http://%s:%d\n"
        "  数据：%s\n"
        "  扩展里把服务器地址填成上面这个\n"
        % (_now(), shown_host, args.port, data_dir)
    )

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\n[%s] 收到中断，正在退出\n" % _now())
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
