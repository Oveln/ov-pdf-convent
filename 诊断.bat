@echo off
rem 启动失败时用这个：把环境、端口、WebView2、依赖导入情况写进 logs\diagnose.txt 并弹窗
rem 用法：双击本文件 → 把弹窗内容或 logs\diagnose.txt 发给维护人员
chcp 65001 >nul
title OV 双层 PDF 转换器 · 诊断
cd /d "%~dp0"

if exist "backend\dist-exe\OV双层PDF转换器\OV双层PDF转换器.exe" (
  set "OV_NO_DIALOG="
  "backend\dist-exe\OV双层PDF转换器\OV双层PDF转换器.exe" --diagnose
  goto :done
)
if exist "backend\dist\OV双层PDF转换器\OV双层PDF转换器.exe" (
  "backend\dist\OV双层PDF转换器\OV双层PDF转换器.exe" --diagnose
  goto :done
)
if exist "%LOCALAPPDATA%\Programs\OV双层PDF转换器\OV双层PDF转换器.exe" (
  "%LOCALAPPDATA%\Programs\OV双层PDF转换器\OV双层PDF转换器.exe" --diagnose
  goto :done
)

rem 兜底：源码方式诊断
where uv >nul 2>nul
if errorlevel 1 (
  echo [错误] 没找到打包版，也没找到 uv。请确认安装目录完整。
  pause
  exit /b 1
)
cd /d "%~dp0backend"
uv run python ..\desktop\launcher.py --diagnose

:done
echo.
echo 诊断结束。日志位置见上面弹窗，或查看：
echo   backend\dist-exe\OV双层PDF转换器\logs\diagnose.txt
pause
