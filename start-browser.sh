#!/usr/bin/env bash
# OV 双层 PDF 转换器 —— 浏览器版启动（macOS / Linux）
#
# 与 Windows 的「启动-浏览器版.bat」等价：只跑 FastAPI 服务，用浏览器访问，不套原生窗口。
# 适合排障、服务器/远程桌面、以及没有 WebView2 的环境。
#
# 用法：
#   bash start-browser.sh            # http://127.0.0.1:8000
#   OV_PORT=8010 bash start-browser.sh
#   Ctrl+C 停止服务
set -euo pipefail

cd "$(dirname "$0")/backend"
PORT="${OV_PORT:-8000}"
URL="http://127.0.0.1:${PORT}"

if ! command -v uv >/dev/null 2>&1; then
  echo "[错误] 未找到 uv —— 它是本项目的 Python 运行环境管理器。" >&2
  echo "       安装方法（任选其一）：" >&2
  echo "         curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  echo "       或参考 https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

# 后台等端口就绪后再打开浏览器（macOS 用 open，Linux 用 xdg-open；都没有就打印地址）
(
  for ((i = 0; i < 120; i++)); do
    if (exec 3<>"/dev/tcp/127.0.0.1/${PORT}") 2>/dev/null; then
      exec 3>&- 3<&-
      break
    fi
    sleep 0.5
  done
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "${URL}" >/dev/null 2>&1 || true
  elif command -v open >/dev/null 2>&1; then
    open "${URL}" >/dev/null 2>&1 || true
  else
    echo "[提示] 没有找到 xdg-open/open，请手动打开浏览器访问：${URL}"
  fi
) &

echo "正在启动服务，请勿关闭本窗口（Ctrl+C 停止）..."
echo "服务地址：${URL}"
echo

# 前台跑 uvicorn：Ctrl+C 结束进程，浏览器窗口留在用户那边
exec uv run uvicorn app.main:app --host 127.0.0.1 --port "${PORT}"
