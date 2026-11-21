#!/usr/bin/env bash
# OV 文档工作台，Electron 桌面入口；浏览器兼容入口见 start-browser.sh。
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v node >/dev/null 2>&1 || ! command -v pnpm >/dev/null 2>&1; then
  echo "需要 Node.js 和 pnpm。安装后重新运行，或使用 start-browser.sh。" >&2
  exit 1
fi
if [[ ! -x backend/.venv/bin/python ]]; then
  command -v uv >/dev/null 2>&1 || { echo "首次初始化需要 uv。" >&2; exit 1; }
  (cd backend && uv sync)
fi
[[ -e node_modules/electron/cli.js ]] || pnpm install
[[ -d frontend/node_modules/vite ]] || pnpm --dir frontend install
exec pnpm electron:dev "$@"
