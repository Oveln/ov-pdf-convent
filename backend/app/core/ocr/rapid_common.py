"""rapidocr 结果 → 宿主 ``Line``/``Word`` 的公共转换。

之所以单独抽出来：内置 CPU 引擎和各个引擎包（DirectML / ROCm / MNN-Vulkan…）
用的是同一个 RapidOCR，词框配对逻辑只应该有一份。改这里 = 所有引擎同时生效。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from .base import Line, Word


def output_to_lines(res) -> list[Line]:
    """``RapidOCROutput``（或任何带 txts/scores/boxes/word_results 的对象）→ ``Line``。"""
    lines: list[Line] = []
    if res is None or getattr(res, "txts", None) is None:
        return lines
    boxes = np.asarray(res.boxes, dtype=np.float32)
    word_results = getattr(res, "word_results", ()) or ()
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


def run_rapid(ocr, frame: Image.Image, use_cls: bool = True) -> list[Line]:
    """识别一帧。

    ``use_cls=False`` 会关掉 rapidocr 的 180° 分类器（逐行自动翻正）。判向时必须关掉：
    分类器会把「上下颠倒」的候选也翻成可读文本，导致两个候选的识别分几乎一样，
    判向就失去判据（见 :meth:`app.pipeline.Pipeline._orient_frame`）。
    """
    arr = np.ascontiguousarray(np.asarray(frame.convert("RGB"))[:, :, ::-1])  # RGB→BGR
    res = ocr(
        arr,
        return_word_box=True,
        return_single_char_box=True,
        use_cls=use_cls,
    )
    return output_to_lines(res)
