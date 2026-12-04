# -*- coding: utf-8 -*-
"""应用版本号（程序运行时唯一来源）。

发布新版本时改这里的 ``APP_VERSION``：界面状态栏、``GET /api/system`` 与 Electron
便携包产物文件名都取自它。（旧 pywebview 管线与 ``desktop/setup.iss`` 的交叉校验
已随该管线于 2026-11-21 移除。）
"""
from __future__ import annotations

APP_VERSION = "1.3.6"

# 发布通道：stable（正式交付）/ beta（内测）/ dev（开发）。仅展示与排障用，不参与构建逻辑。
BUILD_CHANNEL = "stable"

# 兼容 ``import app; app.__version__`` 之类的常见用法
__version__ = APP_VERSION
