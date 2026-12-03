# -*- coding: utf-8 -*-
"""判向全链路：真字形侧躺页 → 预筛 → 缩略图 OCR 投票 → ``_orient_frame`` 出角。

跟纯单元测试（test_pipeline_lifecycle 的 fake OCR）不同，这里用**真引擎**
（``create_engine("builtin-cpu")``）对真字形渲染的中文页跑完整三段 OCR
（底图 + 90/270 两候选），锁住「预筛放行 → 投票选中 → 角度可把页转回原稿」
整条链。每页 3 次 OCR（约 2~4s），用例数刻意压在 3 个。
"""
from __future__ import annotations

import numpy as np
import pytest

from _orient_samples import fonts_or_skip, make_page
from app import pipeline as pl
from app.core import orient
from app.core.ocr.factory import create_engine


@pytest.fixture(scope="module")
def engine():
    """真引擎：模块级建一次（首载 1~2s），全模块共用。"""
    eng = create_engine("builtin-cpu")
    eng.warmup()
    yield eng


@pytest.fixture(scope="module")
def pipe():
    p = pl.Pipeline()
    try:
        yield p
    finally:
        p.shutdown()


@pytest.fixture
def pipe_with_engine(pipe, engine, monkeypatch):
    """把 ``Pipeline.engine`` 指到模块级真引擎（避开 per-thread 懒加载）。"""
    monkeypatch.setattr(pl.Pipeline, "engine", lambda self: engine)
    return pipe


def test_orient_frame_upright_real_page_untouched(pipe_with_engine, monkeypatch):
    """正立真页：预筛不判侧躺 → 一次 OCR 都不跑，角度 0、帧对象原样返回。"""
    fonts_or_skip()
    base = make_page("simsun", "body", 32)
    calls: list[int] = []

    def counting_ocr(frame, use_cls=True):
        calls.append(1)
        return pipe_with_engine._ocr_quick(frame, use_cls=use_cls)

    monkeypatch.setattr(pipe_with_engine, "_ocr_quick", counting_ocr)
    out, deg = pipe_with_engine._orient_frame(base, None)
    assert deg == 0
    assert out is base, "自动判向不动帧（产物方向不变，文字层另行映射）"
    assert not calls, "预筛不判侧躺的正立页不该进 OCR 投票"


@pytest.mark.parametrize("k", [90, 270])
def test_orient_frame_sideways_real_page_votes_correct_angle(pipe_with_engine, k):
    """侧躺真页（顺时针转 k 度）：投票出的角度必须能把页**像素级**转回原稿。

    判反 = 文字层相对字形转 180°（历史 P1），所以只断言「给了个角度」不够，
    必须验证 ``rotate_cw(页, deg)`` 与原稿逐像素一致。
    """
    fonts_or_skip()
    base = make_page("simsun", "body", 32)
    page = orient.rotate_cw(base, k)
    _out, deg = pipe_with_engine._orient_frame(page, None)
    assert deg in (90, 270), f"侧躺页必须给出 90/270，实际 {deg}"
    back = orient.rotate_cw(page, deg)
    assert np.array_equal(np.asarray(back.convert("L")),
                          np.asarray(base.convert("L"))), \
        f"判向角度 {deg} 不能把页转回原稿（转反了会 180° 颠倒）"
