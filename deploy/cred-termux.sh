#!/data/data/com.termux/files/usr/bin/bash
# cred - 个人凭据管理（Termux 包装）
# 只做分发读取（list/show/print/get/path/export），拉取与解密在 Windows 上做。
set -eu
export PATH="/data/data/com.termux/files/usr/bin:/system/bin:/system/xbin:$HOME/bin:$PATH"
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8
export CRED_HOME="$HOME/.config/cred"
exec /data/data/com.termux/files/usr/bin/python3 "$HOME/CredManager/cred.py" "$@"
