"""内置 CPU 引擎包：直接复用宿主自带的 rapidocr，零额外二进制。

这个包的作用是证明契约成立：宿主不需要知道「CPU 引擎」是怎么实现的，
只需要 ``create(ctx) -> engine``。
"""
from __future__ import annotations


def create(ctx: dict):
    from app.core.ocr.onnx_engine import OnnxRapidEngine

    return OnnxRapidEngine(params=(ctx.get("params") or None))
