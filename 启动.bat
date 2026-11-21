@echo off
chcp 65001 >nul
setlocal
title OV 文档工作台 - Electron
cd /d "%~dp0"

where node >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 Node.js，请先安装 Node.js 和 pnpm，或使用正式安装版。
  pause
  exit /b 1
)
where pnpm >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 pnpm，请先安装 pnpm。
  pause
  exit /b 1
)
if not exist "backend\.venv\Scripts\python.exe" (
  where uv >nul 2>nul
  if errorlevel 1 (
    echo [错误] 后端环境尚未安装，需要 uv 初始化 Python 环境。
    pause
    exit /b 1
  )
  pushd backend
  uv sync
  if errorlevel 1 (
    popd
    pause
    exit /b 1
  )
  popd
)
if not exist "node_modules\electron\cli.js" (
  echo 正在安装桌面运行环境，首次需要联网...
  call pnpm install
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
if not exist "frontend\node_modules\vite" (
  call pnpm --dir frontend install
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
echo 正在启动 Electron 文档工作台...
call pnpm electron:dev
if errorlevel 1 (
  echo 启动失败。请查看上方信息；详细排障见 docs\手册\Electron工作台.md 与 logs\app.log。
  pause
)
endlocal
