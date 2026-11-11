#!/usr/bin/env bash
# OV 双层 PDF 转换器 —— 源码方式一键启动（macOS / Linux）
#
# 与 Windows 的「启动.bat」等价：先起本地服务，再由 desktop/launcher.py 打开界面。
# 首次运行会用 uv 自动下载 CPython 3.12 与全部依赖（需要联网），之后离线可用。
#
# 说明：
#   * launcher.py 是平台感知的：非 Windows 上会自动降级为默认浏览器打开（不会崩）。
#     原生窗口（WebView2）目前只有 Windows 有，POSIX 上不保证真窗口。
#   * 需要先安装 uv：https://docs.astral.sh/uv/getting-started/installation/
#   * 排障请用 diagnose.sh；只想用浏览器访问请用 start-browser.sh。
#
# 用法：
#   bash start.sh            # 默认端口 8000
#   OV_PORT=8010 bash start.sh
set -euo pipefail

# 切到 backend 目录（脚本自己在仓库根目录，无论从哪里调用都能定位）
cd "$(dirname "$0")/backend"

if ! command -v uv >/dev/null 2>&1; then
  echo "[错误] 未找到 uv —— 它是本项目的 Python 运行环境管理器。" >&2
  echo "       安装方法（任选其一）：" >&2
  echo "         curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  echo "       或参考 https://docs.astral.sh/uv/getting-started/installation/" >&2
  echo "       装好后重新执行：bash start.sh" >&2
  exit 1
fi

echo "正在启动（源码方式），首次运行会自动安装依赖，请稍候..."
echo "服务地址：http://127.0.0.1:${OV_PORT:-8000}"
echo "提示：POSIX 平台尚未实机验证；若窗口没弹出，请手动打开上面的地址，或用 start-browser.sh。"
echo

# exec 让 Ctrl+C 直接把信号交给 uv/python，不留孤儿进程
exec uv run python ../desktop/launcher.py "$@"
