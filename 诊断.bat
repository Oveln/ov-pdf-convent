@echo off
chcp 65001 >nul
rem 启动失败时用这个：把环境、端口、WebView2、依赖导入情况写进 logs\diagnose.txt 并弹窗
rem 用法：双击本文件 → 把弹窗内容或 logs\diagnose.txt 发给维护人员
rem 探测顺序：绿色版（release\green\）→ 已安装版（%LOCALAPPDATA%\Programs\）→ 源码方式（uv run）
title OV 双层 PDF 转换器 · 诊断
cd /d "%~dp0"

if exist "release\green\OV双层PDF转换器\OV双层PDF转换器.exe" (
  "release\green\OV双层PDF转换器\OV双层PDF转换器.exe" --diagnose
  set "LOGDIR=release\green\OV双层PDF转换器\logs"
  goto :done
)
if exist "%LOCALAPPDATA%\Programs\OV双层PDF转换器\OV双层PDF转换器.exe" (
  "%LOCALAPPDATA%\Programs\OV双层PDF转换器\OV双层PDF转换器.exe" --diagnose
  set "LOGDIR=%LOCALAPPDATA%\Programs\OV双层PDF转换器\logs"
  goto :done
)

rem 兜底：源码方式诊断（日志写在仓库根目录 logs\）
where uv >nul 2>nul
if errorlevel 1 (
  echo [错误] 没找到绿色版/已安装版，也没找到 uv。请确认安装目录完整，或先装 uv（https://docs.astral.sh/uv/）。
  pause
  exit /b 1
)
cd /d "%~dp0backend"
uv run python ..\desktop\launcher.py --diagnose
set "LOGDIR=%~dp0logs"

:done
echo.
echo 诊断结束。日志位置见上面弹窗，或查看：
echo   %LOGDIR%\diagnose.txt
pause
