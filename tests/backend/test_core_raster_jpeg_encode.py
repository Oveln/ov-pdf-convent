"""encode_for_pdf JPEG 优先编码（taskflow #3）+ 产物过滤器/速度验收。

背景（实测，300dpi 2480×3508）：PNG 编码 634ms / 14MB；JPEG q85 编码 19ms /
1.7MB —— 编码+保存占单页耗时约 80%。改为 JPEG 优先后常规页产物过滤器为
``DCTDecode``，超宽页（libjpeg 65500 单边上限）按页回退 PNG → ``FlateDecode``。
"""
from __future__ import annotations

import io
import time

import pymupdf as fitz
import pytest
from PIL import Image

from _helpers import make_image
from app.core import raster, searchable
from app.core.raster import JPEG_MAX_DIMENSION


def _is_jpeg(data: bytes) -> bool:
    return data.startswith(b"\xff\xd8")


def _is_png(data: bytes) -> bool:
    return data.startswith(b"\x89PNG")


def _decoded_mode(data: bytes) -> str:
    with Image.open(io.BytesIO(data)) as im:
        return im.mode


def _page_filters(pdf_path) -> list[str]:
    """fitz 打开产物，逐页取 ``get_images()`` 的 xref 过滤器。"""
    doc = fitz.open(str(pdf_path))
    try:
        filters = []
        for page in doc:
            imgs = page.get_images(full=True)
            assert len(imgs) == 1, f"每页恰好一张图：{imgs}"
            # full=True 元组：(..., name, filter, referencer)，下标 8 是过滤器
            filters.append(imgs[0][8])
        return filters
    finally:
        doc.close()


# ---------------------------------------------------------------- 基本行为


def test_encode_for_pdf_default_uses_jpeg():
    """缺省（quality=None）走 JPEG，quality 来自 settings.JPEG_QUALITY。"""
    data, ext = raster.encode_for_pdf(make_image((30, 20)))
    assert ext == "jpg" and _is_jpeg(data)
    assert _decoded_mode(data) == "RGB"


def test_encode_for_pdf_quality_changes_bytes():
    """quality 来自任务 jpeg_quality：低质量显著更小（透传生效）。"""
    img = make_image((200, 200))
    small, ext1 = raster.encode_for_pdf(img, quality=30)
    large, ext2 = raster.encode_for_pdf(img, quality=95)
    assert (ext1, ext2) == ("jpg", "jpg")
    assert len(small) < len(large)


@pytest.mark.parametrize("mode", ["1", "L"])
def test_encode_for_pdf_grayscale_modes_use_jpeg(mode):
    # 灰度/二值也走 JPEG（档案扫描件常见做法，体积约 PNG 的 1/8）
    color = 1 if mode == "1" else 128
    data, ext = raster.encode_for_pdf(make_image((20, 20), color=color, mode=mode))
    assert ext == "jpg" and _is_jpeg(data)


def test_encode_for_pdf_palette_and_la_converted_to_rgb():
    for img in (make_image((20, 20), mode="P"), make_image((20, 20), mode="LA")):
        data, ext = raster.encode_for_pdf(img)
        assert ext == "jpg" and _is_jpeg(data)
        assert _decoded_mode(data) == "RGB"


def test_encode_for_pdf_dimension_exactly_at_limit_still_jpeg():
    img = Image.new("RGB", (JPEG_MAX_DIMENSION, 4))
    data, ext = raster.encode_for_pdf(img)
    assert ext == "jpg" and _is_jpeg(data)


def test_encode_for_pdf_tall_oversized_falls_back_to_png():
    # 竖向超限同样回退（检查的是 long_side）
    data, ext = raster.encode_for_pdf(Image.new("RGB", (10, JPEG_MAX_DIMENSION + 1)))
    assert ext == "png" and _is_png(data)


# ---------------------------------------------------------------- 产物过滤器


def test_image_pdf_pages_use_dctdecode(tmp_path):
    """常规页：JPEG 优先 → 产物过滤器 DCTDecode（验收 #5）。"""
    out = tmp_path / "dct.pdf"
    searchable.build_image_pdf_iter(
        ((make_image((60, 40), color=(30, 120, 200)), 0) for _ in range(3)),
        300, 85, out)
    assert _page_filters(out) == ["DCTDecode"] * 3


def test_image_pdf_oversized_page_uses_flatedecode(tmp_path):
    """超宽页（> 65500）按页回退 PNG → FlateDecode；其余页仍 DCTDecode。"""
    out = tmp_path / "flate.pdf"
    big = Image.new("RGB", (70000, 10), (10, 10, 10))
    searchable.build_image_pdf_iter(
        ((make_image((60, 40)), 0), (big, 0)), 300, 85, out)
    assert _page_filters(out) == ["DCTDecode", "FlateDecode"]


def test_searchable_pdf_passes_quality_through(tmp_path):
    """_write_pages 把 quality 传进 encode_for_pdf（文本层路径同样 DCTDecode）。"""
    from app.core.ocr.base import Line

    out = tmp_path / "ocr.pdf"
    line = Line(text="测试", box=[(2.0, 2.0), (20.0, 2.0), (20.0, 10.0), (2.0, 10.0)],
                score=0.9, words=[])
    searchable.build_searchable_pdf_iter(
        ((make_image((60, 40)), [line], 0) for _ in range(2)),
        300, 85, out)
    assert _page_filters(out) == ["DCTDecode"] * 2


# ---------------------------------------------------------------- 速度验收


def test_encode_speed_300dpi_a4_under_40ms():
    """验收 #5：单页 300dpi 2480×3508 编码 ≤ 40 ms（实测 JPEG q85 ≈19ms）。

    用渐变图像模拟扫描件内容（纯色 JPEG 会快得不真实）；给热身跑排除
    首次 libjpeg 初始化抖动。
    """
    grad = Image.new("RGB", (2480, 3508))
    px = grad.load()
    for y in range(0, 3508, 8):
        v = (y * 255 // 3508)
        for x in range(0, 2480, 8):
            px[x, y] = (v, (x * 255 // 2480), 128)
    raster.encode_for_pdf(grad, quality=85)          # 热身
    t0 = time.perf_counter()
    data, ext = raster.encode_for_pdf(grad, quality=85)
    dt = (time.perf_counter() - t0) * 1000
    assert ext == "jpg" and _is_jpeg(data)
    assert dt <= 40.0, f"JPEG 编码 {dt:.1f} ms 超过 40 ms 验收线"
