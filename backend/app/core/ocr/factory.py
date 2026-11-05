"""引擎工厂：CPU 单引擎（2026-11-03 按用户决策移除 GPU 档，历史数据见测试报告）。"""
from __future__ import annotations


def create_engine(name: str = "auto"):
    name = (name or "auto").strip().lower()
    if name in ("auto", "cpu"):
        from .onnx_engine import OnnxRapidEngine

        return OnnxRapidEngine()
    if name == "dml":
        raise ValueError("GPU(DirectML) 档已按需求移除，本版本仅保留 CPU 引擎")
    raise ValueError(f"未知引擎: {name}")
