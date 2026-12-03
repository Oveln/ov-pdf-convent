# -*- coding: utf-8 -*-
"""判向回归：真字形渲染的中文档案页（4 字体 × 2 版式 × 4 字号 × 4 角度）。

旧「空白比」判据（``col_blank > row_blank * 1.25``）对真实中文档案版式全部
失效 —— 行间空白 ≈ 字间空白，侧躺比值只有 1.02~1.26，预筛根本进不去，
OCR 投票从未被触发。本组测试用真字形整页锁住新的条带厚度 CV 判据：
90/270 必判侧躺、0/180 必判正立（无字体的机器整组 skip，不假红）。
"""
from __future__ import annotations

import time

import pytest

from _orient_samples import BODY_SIZES, FONT_IDS, LAYOUTS, fonts_or_skip, make_page
from app.core import orient

PAGE_COMBOS = [(f, l, p) for f in FONT_IDS for l in LAYOUTS for p in BODY_SIZES]


def test_font_corpus_present_or_skip_reason():
    """字体齐不齐都要给个明确说法（CI 上缺字体时本文件整组 skip 有据可查）。"""
    fonts_or_skip()


@pytest.mark.parametrize("font,layout,px", PAGE_COMBOS)
def test_looks_sideways_on_real_chinese_pages(font, layout, px):
    """真字形整页：90/270 必判侧躺，0/180 必判正立。"""
    fonts_or_skip()
    base = make_page(font, layout, px)
    assert orient.looks_sideways(base)[0] is False
    assert orient.looks_sideways(orient.rotate_cw(base, 180))[0] is False
    assert orient.looks_sideways(orient.rotate_cw(base, 90))[0] is True
    assert orient.looks_sideways(orient.rotate_cw(base, 270))[0] is True


def test_band_thickness_cv_swaps_after_rotation():
    """``band_thickness_cv``：正立 ``cv_y < cv_x``（行厚一致、字宽参差），
    转 90° 后两值互换。"""
    fonts_or_skip()
    base = make_page("simsun", "body", 32)
    cv_y, cv_x = orient.band_thickness_cv(base)
    assert cv_y < cv_x
    cv_y90, cv_x90 = orient.band_thickness_cv(orient.rotate_cw(base, 90))
    assert cv_y90 > cv_x90


def test_band_thickness_cv_prefilter_budget():
    """预筛耗时：2480×3508 输入跑 3 次取中位，须 ≤90ms ——
    预筛必须远小于一次缩略图 OCR（0.5~1.2s），否则判向白便宜。"""
    fonts_or_skip()
    base = make_page("simsun", "body", 32)
    ts = []
    for _ in range(3):
        t0 = time.perf_counter()
        orient.band_thickness_cv(base)
        ts.append(time.perf_counter() - t0)
    median_ms = sorted(ts)[1] * 1000
    assert median_ms <= 90.0, f"band_thickness_cv 中位 {median_ms:.1f}ms 超预算"


def test_looks_sideways_skips_structureless_page():
    """两个方向条带都太少（MIN_BANDS）→ 无结构不判（证据带 skip 原因）。

    用空心矩形框：竖边把行投影连成一片、横边把列投影连成一片，
    行/列方向各只有 1 条条带，任何角度都凑不齐判据所需的行结构，
    必须不判（这类页 OCR 层也过不了 MIN_BOXES）。
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (600, 800), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([100, 150, 500, 190], fill="black")   # 上横
    d.rectangle([100, 610, 500, 650], fill="black")   # 下横
    d.rectangle([100, 150, 140, 650], fill="black")   # 左竖
    d.rectangle([460, 150, 500, 650], fill="black")   # 右竖
    sideways, ev = orient.looks_sideways(img)
    assert sideways is False
    assert ev.get("skip") == "too-few-bands"
