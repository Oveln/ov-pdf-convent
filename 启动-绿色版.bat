@echo off
rem 直接启动「已修复」的绿色版（backend\dist-exe\OV双层PDF转换器\）。
rem 注意：onedir 包必须整个文件夹一起用，exe 不能单独拷出来（会缺 _internal 打不开）。
chcp 65001 >nul
title OV 双层 PDF 转换器
cd /d "%~dp0"

set "EXE=backend\dist-exe\OV双层PDF转换器\OV双层PDF转换器.exe"
if not exist "%EXE%" (
  echo [错误] 没找到绿色版：%EXE%
  echo 请先运行打包命令，或改用根目录的「启动.bat」（源码方式）。
  pause
  exit /b 1
)
if not exist "backend\dist-exe\OV双层PDF转换器\_internal" (
  echo [错误] 缺少 _internal 目录：请把整个「OV双层PDF转换器」文件夹一起保留，不要只拷 exe。
  pause
  exit /b 1
)
start "" "%EXE%"
exit /b 0
