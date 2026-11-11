@echo off
chcp 65001 >nul
rem OV 双层 PDF 转换器 一键启动（浏览器版，排障用）
rem 服务地址：http://127.0.0.1:8000 —— 与独立窗口版是同一套服务，只是不套窗口
title OV 双层 PDF 转换器（浏览器版）
cd /d "%~dp0backend"

where uv >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 uv，请先让维护人员安装：https://docs.astral.sh/uv/
  pause
  exit /b 1
)

echo 正在启动服务，请勿关闭本窗口...
start "" http://127.0.0.1:8000
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
