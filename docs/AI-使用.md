# cred AI 接口使用说明

> 目的：让 AI / 自动化测试**能用**凭据完成登录，但**读不到**凭据内容。
> 适用于 agent 跑测试脚本、自动下载、接口联调等场景。

## 0. 一句话上手

```bash
export CRED_AI=1                        # 进入 AI 模式（旧命令自动禁用）
cred ai check bilibili                  # 只看能不能用
cred ai run bilibili -- yt-dlp "$URL"   # 用它跑命令，输出自动脱敏
```

## 1. 为什么要单独一套命令

原来的 `cred print` / `get` / `export` / `copy` / `show` 都会把明文写进标准输出。
AI 一旦照抄旧文档或在调试时误打一条，凭据就进了对话上下文、会话日志、甚至被
写进它生成的代码里。

`cred ai` 把这几种"必然泄露"的动作换成三个受控交付形态：

| 你需要什么 | 用哪个 | AI 能看到什么 |
|---|---|---|
| 让某个程序带着登录态跑 | `cred ai run` | 程序的输出（已脱敏） |
| 要一个 cookie 文件给别的工具 | `cred ai file` | 只有文件路径 |
| 只想知道"现在登录还有效吗" | `cred ai check` / `ensure` | 状态、指纹、过期时间 |

## 2. 命令参考

### 2.1 `cred ai list`

站点总览，只有状态、过期时间和 8 位指纹。

```text
站点             类型       状态           过期                     指纹
bilibili       cookie   ok           2028-01-02T00:00:00    1a2b3c4d
deepseek       api_key  ok           -                      e5f6a7b8
pixiv          cookie   empty        -                      -
```

指纹是 `sha256(值)[:8]`，可以用来判断"两个脚本拿到的是不是同一份凭据"，不能反推内容。

### 2.2 `cred ai check <site>`

```bash
$ cred ai check bilibili
ok bilibili sha256=1a2b3c4d expires=2028-01-02T00:00:00 status=ok
```

| 情况 | 输出 | 退出码 |
|---|---|---|
| 可用 | `ok ...` | 0 |
| 存在但临期/掉登录风险 | `warn <site> stale ...` | 2 |
| 没有值 / 关键字段缺失 | `err <site> needs_login（...）` | 3 |
| 配置或读取错误 | `err <site> ...` | 5 |

### 2.3 `cred ai ensure <site>`

`check` 不通过时，自动从 CookieCloud 拉一次再检查。适合放在测试脚本开头：

```bash
cred ai ensure bilibili || { echo "需要人工在 Edge 重新登录 bilibili"; exit 1; }
```

加 `--no-pull` 只检查、不联网。

### 2.4 `cred ai run <site> [选项] -- <命令...>`

把值注入子进程，**并把子进程输出里的值替换掉**。

```bash
# 注入成 CRED_COOKIE（默认）
cred ai run bilibili -- python tests/check_login.py

# 注入成自定义变量名
cred ai run deepseek --env DEEPSEEK_API_KEY -- python tests/api.py

# 需要 cookie 文件时：生成临时 netscape 文件，命令里用 {file} 引用
cred ai run bilibili --cookie-file -- yt-dlp --cookies {file} "$URL"
```

规则：

- `--` 之前是 cred 自己的参数，之后原样当作命令，**必须写 `--`**；
- 子进程的 stdout / stderr 都经过脱敏，命中替换成 `<redacted:字段名>`；
- 带上 `CRED_SITE` 环境变量；
- 子进程退出码原样返回；
- `--cookie-file` 的临时文件在命令结束后删除，失败也删。

### 2.5 `cred ai file <site>`

只生成文件并返回路径，不把内容写到标准输出。

```bash
$ cred ai file bilibili --format netscape
exported bilibili -> C:\Users\12138\.config\cred\exports\bilibili-20261203-014512.txt
```

- 默认位置 `~/.config/cred/exports/`，权限 0600；
- `--out PATH` 可指定位置；
- `--format netscape|raw|header`；
- 用 `cred ai clean` 清理过期文件。

> 注意：这个文件是明文。A 档方案只保证"AI 不通过命令输出看到内容"，
> 不保证"AI 读不到这个文件"——它的路径就在输出里。敏感场景请用 `run`。

### 2.6 `cred ai audit [-n 20]` 与 `cred ai clean`

```bash
$ cred ai audit -n 5
2026-12-03T01:45:12+0800  run      bilibili     code=0   yt-dlp --cookies /path/... URL
```

审计记录写在 `~/.config/cred/audit.log`，只记时间 / 站点 / 命令 / 退出码 / 脱敏命中数，
**不记值**。命令参数本身也会先过一遍脱敏。

`cred ai clean [--older-than 24]` 清理超过 24 小时的导出文件和遗留临时文件。

## 3. AI 模式的锁

设置 `CRED_AI=1`（或 `cred --ai ...`）后，这些命令直接返回退出码 6：

```text
print   get   show   export   copy   path   import
```

错误信息会提示改用 `cred ai run / file / check`。

推荐在 agent 的环境里固定设置：

```bash
export CRED_AI=1    # 写进测试脚本入口、CI 变量、或 agent 的 shell 配置
```

## 4. 在测试脚本里怎么用

### 4.1 pytest 夹具

```python
# conftest.py
import os, subprocess

def require_login(site: str) -> None:
    code = subprocess.run(["cred", "ai", "ensure", site]).returncode
    if code != 0:
        raise RuntimeError(f"{site} 未登录，请在 Edge 里重新登录后重跑")
```

测试里需要真实 cookie 的环境变量时，用 `cred ai run` 包住 pytest：

```bash
cred ai run bilibili -- pytest tests/
```

这样 `CRED_COOKIE` 在测试进程里可用，而 pytest 打印出来的内容会被过滤。

### 4.2 Playwright / 浏览器自动化

Playwright 需要 cookie 内容本身，必须由测试代码注入：

```bash
cred ai run bilibili --cookie-file -- python tests/playwright_login.py
```

测试脚本里读 `CRED_COOKIE_FILE` 转成 Playwright 的 cookie 列表。
这条路 AI 理论上能读到内容（它写的脚本），属于 A 档的已知边界；
要在 Web 场景彻底隔离，需另做"受保护浏览器 profile"（B3，未实现）。

### 4.3 yt-dlp

```bash
cred ai run bilibili --cookie-file -- yt-dlp --cookies {file} -f "bv*" "$URL"
```

## 5. 安全边界（必读）

这个方案能挡住：

- AI 误打 `cred print` 拿到明文；
- 测试脚本把 cookie 打进日志 / 断言消息 / 异常栈；
- AI 照抄旧文档输出凭据；
- 审计里出现凭据。

这个方案**挡不住**：

- AI 主动去读 `~/.config/cred/sites/...` 下的文件；
- AI 读 `cred ai file` 生成的文件；
- AI 自己写代码遍历进程环境变量。

原因是：**AI 和凭据在同一个 Windows 账户下运行，账户对凭据文件有读权限。**
这是操作系统层面的边界，换命令设计解决不了。

要真正做到"AI 怎么都拿不到"，需要换安全主体：

| 做法 | 说明 | 代价 |
|---|---|---|
| 独立低权限账户 + 常驻服务 | 凭据只给服务账户读，AI 通过命名管道请求 | 要建账户、注册计划任务 |
| 出口代理 | AI 只发 HTTP 请求，代理在出口加 Cookie 头 | 对 yt-dlp / 浏览器不适用 |
| 受保护浏览器 profile | cookie 只进 ACL 受限的 Chromium 目录 | 只覆盖 Web 测试 |

## 6. 代码结构

```
cred.py                  现有 CLI：加 AI 模式锁、注册 ai 子命令、提供 refresher
credkit/
  errors.py              退出码与 CredError（单一来源）
  ports.py               CredPort 协议（ai_cli 只依赖它，不依赖具体 Config）
  security.py            脱敏核心：secret 收集、编码变体、正则替换（纯函数）
  inject.py              注入：环境变量 / 0600 临时文件 + 清理
  runner.py              子进程执行 + 流式过滤（线程读管道，兼容 Windows）
  audit.py               JSONL 审计
  ai_cli.py              ai 子命令装配
tests/
  test_ai_mode.py        AI 模式回归测试（44 项断言，用假凭据）
```

依赖是单向的：`ai_cli → runner → (security, inject, audit) → errors`。
`ai_cli` 刻意不 import `cred`，通过 port 对象和 refresher 回调解耦，避免循环依赖。

## 7. 验证

```bash
python3 -m py_compile cred.py credkit/*.py tests/test_ai_mode.py
python3 tests/test_ai_mode.py     # 期望输出 AI_MODE_TEST_OK checks=44
```
