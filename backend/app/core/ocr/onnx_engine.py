"""OCR 引擎：rapidocr v3 统一包（PP-OCRv6），CPU 单引擎。

2026-11-03 按用户决策移除 GPU(DirectML) 档：本机实测 CPU 快于 GPU
（小模型 + 逐页小批负载，见 docs/测试报告/测试报告.md §3），仅保留 CPU 引擎。

2026-11-07：本类成为**内置 CPU 引擎包**（``runtimes/builtin-cpu``）的实现体，
GPU/其它后端改为可插拔引擎包（``app/core/ocr/engine_pack``），本类保持行为不变。
2026-11-08：新增 ``run_many``（跨页批处理），单页 ``run`` 语义完全不变。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from ... import settings
from .base import Line
from .batch import run_many as _run_many
from .rapid_common import run_rapid


class OnnxRapidEngine:
    def __init__(self, params: dict | None = None) -> None:
        from rapidocr import RapidOCR

        self._params: dict = {
            # 实测最优默认（12400F）：更高的 det 分辨率 + 更大 rec batch
            "Det.limit_side_len": settings.OCR_DET_SIDE,
            "Det.limit_type": settings.OCR_DET_TYPE,
            "Rec.rec_batch_num": settings.OCR_REC_BATCH,
        }
        self._params.update(params or {})
        self._ocr = RapidOCR(params=self._params)
        self.name = "rapidocr-v3(cpu)"
        self.device = "cpu"

    def warmup(self) -> None:
        img = np.full((64, 320, 3), 255, dtype=np.uint8)
        try:
            self._ocr(img, return_word_box=True)
        except Exception:
            pass  # 预热失败不阻断启动

    def run(self, frame: Image.Image, use_cls: bool = True) -> list[Line]:
        """识别一帧（词框配对逻辑见 :func:`app.core.ocr.rapid_common.run_rapid`）。"""
        return run_rapid(self._ocr, frame, use_cls=use_cls)

    def run_many(self, frames: list[Image.Image], use_cls: bool = True) -> list[list[Line]]:
        """跨页批处理：det 逐页，cls/rec 合并成大批次（见 :mod:`app.core.ocr.batch`）。"""
        return _run_many(self._ocr, frames, use_cls=use_cls)
