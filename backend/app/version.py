# -*- coding: utf-8 -*-
"""应用版本号（程序运行时唯一来源）。

发布新版本时**必须同时修改两处并保持一致**：

1. ``backend/app/version.py`` 的 ``APP_VERSION`` —— 程序内显示（界面 / ``--version`` /
   ``--diagnose`` / ``GET /api/system``）；
2. ``desktop/setup.iss`` 的 ``#define MyAppVersion`` —— 安装包与所有产物文件名。

``desktop/build_release.py`` 在构建一开始就会校验两者一致；不一致直接以中文报错退出，
避免出现「安装包叫 1.2.0、程序里显示 1.1.0」这类交付事故。
"""
from __future__ import annotations

APP_VERSION = "1.2.1"

# 发布通道：stable（正式交付）/ beta（内测）/ dev（开发）。仅展示与排障用，不参与构建逻辑。
BUILD_CHANNEL = "stable"

# 兼容 ``import app; app.__version__`` 之类的常见用法
__version__ = APP_VERSION
