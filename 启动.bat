@echo off
chcp 65001 >nul
rem OV 双层 PDF 转换器 一键启动（独立窗口版，推荐）
rem 首次运行会自动安装运行环境（需要联网），之后离线可用
rem 窗口优先级：Edge WebView2 原生窗口 → Edge/Chrome 应用窗口 → 默认浏览器
rem 想强制用浏览器：设置环境变量 OV_WINDOW_MODE=browser，或运行「启动-浏览器版.bat」
title OV 双层 PDF 转换器
cd /d "%~dp0backend"

where uv >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 uv，请先让维护人员安装：https://docs.astral.sh/uv/
  pause
  exit /b 1
)

echo 正在启动（独立窗口），请稍候...
uv run python ..\desktop\launcher.py
if errorlevel 1 (
  echo.
  echo 启动失败，请把上面的信息发给维护人员。
  pause
)
