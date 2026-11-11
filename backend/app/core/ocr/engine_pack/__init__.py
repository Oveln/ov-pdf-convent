"""引擎包（Engine Pack）：可插拔模型运行时。

设计一句话：**宿主不认识任何具体硬件后端**，只认 ``manifest.json`` 契约；
运行时（onnxruntime + DirectML/ROCm/CUDA、MNN-Vulkan、OpenVINO、torch+ROCm…）
按平台打包成独立目录，运行时按「GPU 探测 → 评分 → 加载 → 失败回退」动态装配。

目录结构（一个包 = 一个可下载/可删除的目录）::

    runtimes/win-x64-amd-dml/
        manifest.json        # 契约：平台、厂商、入口、权重、文件哈希
        adapter.py           # 唯一被宿主调用的文件：create(ctx) -> engine
        runtime/             # 原生二进制（onnxruntime 包、DirectML.dll…）

宿主侧模块：
    manifest   —— 解析/校验 manifest
    probe      —— 采集主机事实（OS/Arch/GPU 厂商与显存/可用 EP）
    registry   —— 扫描目录、过滤兼容、按 rank 选包
    loader     —— 装配 sys.path / DLL 目录 / 环境变量，导入 adapter
    remote     —— isolation=process 的包在子进程里跑（不同 ORT 版本可共存）
    host       —— 对外唯一入口：create_engine / describe
"""
from __future__ import annotations

from .host import create_engine, describe, list_engines

__all__ = ["create_engine", "describe", "list_engines"]
