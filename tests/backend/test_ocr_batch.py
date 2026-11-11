"""跨页批处理（``app/core/ocr/batch.py``）的等价性与边界。

判定口径（与产品一致）：
* **行数必须相同**、**框必须逐点相同**（det 不变）；
* 文本允许因 rec 的 padding 组成不同而多出空格，但**去掉空白后必须完全相同**；
* 分数只做小容差比较（GPU/CPU 浮点差异）。
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from app.core.ocr.batch import run_many
from app.core.ocr.rapid_common import run_rapid


@pytest.fixture(scope="module")
def ocr():
    from rapidocr import RapidOCR

    return RapidOCR(params={
        "Det.limit_side_len": 1280,
        "Det.limit_type": "max",
        "Rec.rec_batch_num": 16,
    })


def _frames(backend_root, n: int = 4) -> list[Image.Image]:
    s = backend_root / "data" / "samples"
    pool = [s / "sample1.png", s / "sample2.png", s / "sample1.jpg"]
    return [Image.open(pool[i % len(pool)]) for i in range(n)]


def _norm(text: str) -> str:
    return "".join(text.split())


@pytest.mark.parametrize("use_cls", [True, False])
def test_batch_matches_per_page(ocr, backend_root, use_cls):
    frames = _frames(backend_root)
    per_page = [run_rapid(ocr, fr, use_cls=use_cls) for fr in frames]
    batched = run_many(ocr, frames, use_cls=use_cls)

    assert len(batched) == len(frames)
    for pi, (a, b) in enumerate(zip(per_page, batched)):
        assert len(a) == len(b), f"page{pi} 行数 {len(a)} vs {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            assert _norm(x.text) == _norm(y.text), f"page{pi}[{i}] 文本不一致"
            assert np.allclose(x.box, y.box, atol=0.0), f"page{pi}[{i}] 框移位"
            # rec 的 padding 组成变了 → 置信度有漂移（实测最多 ~6%，见设计文档 §8）
            assert abs(x.score - y.score) < 0.2
            if x.words and y.words:
                assert len(x.words) == len(y.words)
                assert all(p.text == q.text for p, q in zip(x.words, y.words))


def test_batch_single_page_delegates(ocr, backend_root):
    frame = _frames(backend_root, 1)[0]
    got = run_many(ocr, [frame])
    assert len(got) == 1
    assert [x.text for x in got[0]] == [x.text for x in run_rapid(ocr, frame)]


def test_batch_empty_input(ocr):
    assert run_many(ocr, []) == []


def test_batch_handles_blank_page(ocr, backend_root):
    frames = _frames(backend_root, 2)
    blank = Image.new("RGB", (600, 400), "white")
    got = run_many(ocr, [blank] + frames)
    assert len(got) == 3
    assert got[0] == [] or all(not ln.text.strip() for ln in got[0])
    assert any(got[1]) and any(got[2])
