# CredManager

个人凭据管理 CLI：从 **CookieCloud** 拉取浏览器登录态，解密后生成脚本可直接读取的 Cookie / Token 文件，并通过 SSH 在 Windows 与 Android Termux 之间同步。

- `cred.py` —— 单文件 CLI（Python 3.11+）
- `server/cookiecloud_server.py` —— CookieCloud 轻量服务端（标准库，零依赖）
- `docs/架构设计.md` —— 完整设计文档

## 它解决什么

- 不想每次手动复制 Cookie 给 yt-dlp / 下载脚本；
- 多个脚本要读同一份凭据时，统一放 `~/.config/cred/`；
- 改一处（如 PotPlayer 插件配置、环境变量）能自动同步；
- 电脑和手机各拿一份，还能双向同步 SSH 的 `authorized_keys` / `config`。

## 安装

```bash
pip install cryptography   # 只有 pull 需要
```

Python 3.11+（`tomllib` 内置）。

## 快速开始

```bash
cred init          # 交互输入 CookieCloud 地址、uuid、password
cred pull          # 拉取全部 Cookie 站点
cred list
cred print bilibili --field SESSDATA
cred export youtube --format netscape > yt-cookies.txt
```

Windows 上 `cred` 有三个入口（Git Bash / cmd / PowerShell），手机端由 `deploy/cred-termux.sh` 包装。

## 常用命令

| 命令 | 作用 |
|---|---|
| `cred list` / `show` / `print` / `get` / `path` / `copy` | 查看与导出 |
| `cred set <site> --stdin` | 手动录入 Token / API Key |
| `cred pull` / `refresh` | 从 CookieCloud 拉取并生成输出 |
| `cred patch --file ... --key ... --from <site>` | 改已有配置里的字段（支持 jsonc） |
| `cred exec <site> -- cmd` | 注入环境变量后执行 |
| `cred sync --host phone` | 推送到设备（`--pull` 反向拉取） |
| `cred ssh-sync --host phone` | 同步 `authorized_keys` / `config` |
| `cred doctor` | 自检 |

## CookieCloud 服务端

```bash
python server/cookiecloud_server.py            # 默认 127.0.0.1:8088
python server/cookiecloud_server.py --quiet    # 无日志常驻
```

Edge 扩展里把服务器地址指向 `http://127.0.0.1:8088`，填同一个 uuid / password。

## 安全

- 凭据以明文文件保存，靠 NTFS ACL / `chmod 600` 保护；加密只用于离开本机的备份。
- CookieCloud 的 uuid + password 等同全站 Cookie 钥匙，只存本机、不对外。
- 不直读 Chrome / Edge 的 Cookies 数据库（App-Bound 加密解不开），改用扩展同步。
- SSH 私钥不参与任何同步。

## License

[MIT](LICENSE)
