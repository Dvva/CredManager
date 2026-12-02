# -*- coding: utf-8 -*-
"""cred init 生成的默认配置模板。

这些字符串是 cred init 的自举内容，必须能在一个空目录里直接落地，
所以刻意内嵌在代码里，不读外部文件（Termux 那端只同步一个 .py）。

改动这里的任何字符都会改变 cred init 的产物，属于对外行为变更。
"""

DEFAULT_CONFIG = """# cred 站点配置（TOML）

[general]
cookiecloud_url = "http://127.0.0.1:8088"
default_format = "raw"

[site.bilibili]
kind = "cookie"
aliases = ["bili", "b站", "哔哩哔哩"]
domains = ["bilibili.com"]
required = ["SESSDATA", "bili_jct"]

[[site.bilibili.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/bilibili/cookie.txt"
format = "raw"

[[site.bilibili.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/bilibili/yt-cookies.txt"
format = "netscape"

[site.xiaohongshu]
kind = "cookie"
aliases = ["xhs", "小红书"]
domains = ["xiaohongshu.com"]
required = ["web_session"]

[[site.xiaohongshu.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/xiaohongshu/yt-cookies.txt"
format = "netscape"

[site.tiktok]
kind = "cookie"
aliases = ["tt", "tiktok"]
domains = ["tiktok.com"]
required = ["sessionid"]

[[site.tiktok.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/tiktok/yt-cookies.txt"
format = "netscape"

[site.douyin]
kind = "cookie"
aliases = ["dy", "抖音"]
domains = ["douyin.com"]
required = ["sessionid"]

[[site.douyin.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/douyin/yt-cookies.txt"
format = "netscape"

[site.dlsite]
kind = "cookie"
aliases = ["dls", "dlsite"]
domains = ["dlsite.com"]
required = []

[[site.dlsite.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/dlsite/cookie.txt"
format = "raw"

[site.youtube]
kind = "cookie"
aliases = ["yt", "油管"]
domains = ["youtube.com", "google.com"]
required = ["SID", "HSID"]

[[site.youtube.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/youtube/yt-cookies.txt"
format = "netscape"

# ---------- Patreon（yt-dlp 下载会员内容） ----------
[site.patreon]
kind = "cookie"
aliases = ["pat", "patreon"]
domains = ["patreon.com"]
required = ["session_id"]

[[site.patreon.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/patreon/yt-cookies.txt"
format = "netscape"

# ---------- Pixiv ----------
[site.pixiv]
kind = "cookie"
aliases = ["px", "p站"]
domains = ["pixiv.net"]
required = ["PHPSESSID"]

[[site.pixiv.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/pixiv/cookie.txt"
format = "raw"

[[site.pixiv.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/pixiv/yt-cookies.txt"
format = "netscape"

# ---------- mora（mora.jp 音乐商店） ----------
[site.mora]
kind = "cookie"
aliases = ["mora"]
domains = ["mora.jp"]
required = []

[[site.mora.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/mora/cookie.txt"
format = "raw"

# ---------- 手办维基 Hpoi ----------
[site.hpoi]
kind = "cookie"
aliases = ["手办维基", "hpoi"]
domains = ["hpoi.net"]
required = []

[[site.hpoi.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/hpoi/cookie.txt"
format = "raw"

# ---------- MyFigureCollection ----------
[site.mfc]
kind = "cookie"
aliases = ["mfc", "myfigurecollection"]
domains = ["myfigurecollection.net"]
required = []

[[site.mfc.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/mfc/cookie.txt"
format = "raw"

# ---------- Z-Library（域名常变，以当前能登录的域名为准） ----------
[site.zlib]
kind = "cookie"
aliases = ["zlibrary", "z-lib"]
domains = ["z-lib.io", "z-lib.gs", "z-lib.fm", "singlelogin.re", "singlelogin.se", "1lib.sk"]
required = []

[[site.zlib.outputs]]
mode = "standalone"
path = "~/.config/cred/sites/zlib/cookie.txt"
format = "raw"

[site.tg_bot]
kind = "bot_token"
aliases = ["tg", "telegram-bot"]
source = "manual"

[site.deepseek]
kind = "api_key"
aliases = ["ds", "deepseek-api"]
source = "manual"

[site.alist]
kind = "basic_auth"
aliases = ["al"]
source = "manual"
"""

DEFAULT_HOSTS = """# 接收端设备；role=manager 的机器不用写
[hosts.phone]
role = "receiver"
needs = ["bilibili", "youtube", "dlsite"]
ssh_host = "192.168.10.51"
ssh_port = 8022
ssh_user = "u0_a457"
ssh_key = "~/.ssh/id_rsa"
remote_home = "/data/data/com.termux/files/home"
"""
