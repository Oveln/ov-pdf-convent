@echo off
chcp 65001 >nul
rem OV 双层 PDF 转换器 —— 直接启动绿色版（release\green\OV双层PDF转换器\）。
rem 注意：onedir 包必须整个文件夹一起用，exe 不能单独拷出来（会缺 _internal 打不开）。
title OV 双层 PDF 转换器
cd /d "%~dp0"

set "EXE=release\green\OV双层PDF转换器\OV双层PDF转换器.exe"
if not exist "%EXE%" (
  echo [错误] 没找到绿色版：%EXE%
  echo 请先运行打包命令生成交付包（见 README「构建交付包」），或改用根目录的「启动.bat」（源码方式）。
  pause
  exit /b 1
)
if not exist "release\green\OV双层PDF转换器\_internal" (
  echo [错误] 缺少 _internal 目录：请把整个「OV双层PDF转换器」文件夹一起保留，不要只拷 exe。
  echo        正确做法：把 release\green\OV双层PDF转换器\ 整个文件夹拷到目标机器。
  pause
  exit /b 1
)
start "" "%EXE%"
exit /b 0
