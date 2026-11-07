"""OCR 引擎：rapidocr v3 统一包（PP-OCRv6），CPU 单引擎。

2026-11-03 按用户决策移除 GPU(DirectML) 档：本机实测 CPU 快于 GPU
（小模型 + 逐页小批负载，见 docs/测试报告.md §3），仅保留 CPU 引擎。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from ... import settings
from .base import Line, Word


class OnnxRapidEngine:
    def __init__(self) -> None:
        from rapidocr import RapidOCR

        params: dict = {
            # 实测最优默认（12400F）：更高的 det 分辨率 + 更大 rec batch
            "Det.limit_side_len": settings.OCR_DET_SIDE,
            "Det.limit_type": settings.OCR_DET_TYPE,
            "Rec.rec_batch_num": settings.OCR_REC_BATCH,
        }
        self._ocr = RapidOCR(params=params)
        self.name = "rapidocr-v3(cpu)"
        self.device = "cpu"

    def warmup(self) -> None:
        img = np.full((64, 320, 3), 255, dtype=np.uint8)
        try:
            self._ocr(img, return_word_box=True)
        except Exception:
            pass  # 预热失败不阻断启动

    def run(self, frame: Image.Image, use_cls: bool = True) -> list[Line]:
        """识别一帧。

        ``use_cls=False`` 会关掉 rapidocr 的 180° 分类器（逐行自动翻正）。判向时必须关掉：
        分类器会把「上下颠倒」的候选也翻成可读文本，导致两个候选的识别分几乎一样，
        判向就失去判据（见 :meth:`app.pipeline.Pipeline._orient_frame`）。
        """
        arr = np.ascontiguousarray(np.asarray(frame.convert("RGB"))[:, :, ::-1])  # RGB→BGR
        res = self._ocr(arr, return_word_box=True, return_single_char_box=True, use_cls=use_cls)
        lines: list[Line] = []
        if res is None or res.txts is None:
            return lines
        boxes = np.asarray(res.boxes, dtype=np.float32)
        word_results = res.word_results or ()
        for i, txt in enumerate(res.txts):
            words: list[Word] | None = None
            if i < len(word_results) and word_results[i]:
                try:
                    items = [(t, b) for (t, _s, b) in word_results[i] if b is not None]
                    if items:
                        words = [
                            Word(text=str(t), box=np.asarray(b, dtype=np.float32))
                            for t, b in items
                        ]
                except Exception:
                    words = None
            lines.append(Line(
                text=str(txt),
                score=float(res.scores[i]),
                box=boxes[i],
                words=words,
            ))
        return lines
