#!/usr/bin/env bash
# OV 双层 PDF 转换器 —— 诊断（macOS / Linux）
#
# 与 Windows 的「诊断.bat」等价：把运行环境、端口、WebView/依赖导入情况写进
# logs/diagnose.txt，并打印到终端（POSIX 下启动器不弹窗，直接看输出即可）。
#
# 用法：
#   bash diagnose.sh              # 源码方式诊断
#   bash diagnose.sh --browser    # 强制按浏览器模式检查
#
# 日志位置（源码方式）：<仓库根>/logs/diagnose.txt；崩溃：logs/crash.log
set -euo pipefail

# 保存仓库根目录：launcher.py 在源码模式下把日志写在仓库根/logs/
REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "${REPO_ROOT}/backend"

if ! command -v uv >/dev/null 2>&1; then
  echo "[错误] 未找到 uv，无法运行源码方式诊断。" >&2
  echo "       安装方法：curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  echo "       参考 https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

echo "正在收集诊断信息（源码方式）..."
echo

# 不用 exec：诊断跑完后还要把日志路径提示出来
set +e
uv run python ../desktop/launcher.py --diagnose "$@"
STATUS=$?
set -e

echo
echo "诊断完成（退出码：${STATUS}）。日志文件：${REPO_ROOT}/logs/diagnose.txt"
echo "启动/崩溃日志：${REPO_ROOT}/logs/app.log 、${REPO_ROOT}/logs/crash.log"
echo "把上面这些内容发给维护人员即可。"
exit "${STATUS}"
