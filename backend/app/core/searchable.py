"""双层 PDF 组装：图像层 + 不可见 OCR 文本层（PyMuPDF）。"""
from __future__ import annotations

from pathlib import Path

import pymupdf as fitz
from PIL import Image

from .ocr.base import Line
from .orient import unrotate_point
from .raster import encode_for_pdf


def build_searchable_pdf(
    frames: list[Image.Image],
    page_lines: list[list[Line]],
    dpi: int,
    quality: int,
    out_path: Path,
    meta: dict | None = None,
    rotations: list[int] | None = None,
) -> None:
    """frames: 每页图像；page_lines: 每页 OCR 行（像素坐标）。

    ``rotations[i]``：第 i 页 OCR 时为了把文字转正而**顺时针转过的角度**（0/90/180/270）。
    此时 ``page_lines[i]`` 的坐标是「转正后」的坐标系，这里会把锚点映射回原图
    （:func:`app.core.orient.unrotate_point`）并用 ``rotate=`` 写入旋转文本，
    使隐形文字**压在原图真实字形上**，而页面图像保持源方向不变。
    """
    rots = list(rotations or [])
    # 归档场景宁可报错，也不能静默少页（zip 截断会让产物页数与源件不符）
    if len(page_lines) != len(frames):
        raise ValueError(
            f"页数与识别结果不一致：{len(frames)} 页图像 vs {len(page_lines)} 页文本层"
        )
    doc = fitz.open()
    try:
        k = 72.0 / dpi
        for idx, (frame, lines) in enumerate(zip(frames, page_lines)):
            deg = int(rots[idx]) % 360 if idx < len(rots) else 0
            size_pt = (frame.width * k, frame.height * k)
            w_pt = frame.width * k
            h_pt = frame.height * k
            page = doc.new_page(width=w_pt, height=h_pt)
            data, _ext = encode_for_pdf(frame, quality)
            page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), stream=data)
            for ln in lines:
                xs = [float(p[0]) for p in ln.box]
                ys = [float(p[1]) for p in ln.box]
                x0, y0 = min(xs) * k, min(ys) * k
                x1, y1 = max(xs) * k, max(ys) * k
                h = max(y1 - y0, 3.0)
                fs = min(h * 0.9, 28.0)
                try:
                    if ln.words:
                        # 词/字级定位：每个词写在自己的框里，选中区域与可见文字对齐
                        for w in ln.words:
                            wxs = [float(p[0]) for p in w.box]
                            wys = [float(p[1]) for p in w.box]
                            wx0, wy0 = min(wxs) * k, min(wys) * k
                            wx1, wy1 = max(wxs) * k, max(wys) * k
                            hw = max(wy1 - wy0, 2.5)
                            wfs = min(hw * 0.9, 28.0)
                            ax, ay = unrotate_point(wx0, wy0 + hw * 0.8, deg, size_pt)
                            page.insert_text(
                                fitz.Point(ax, ay), w.text,
                                fontsize=wfs, fontname="china-s", render_mode=3,
                                rotate=deg,
                            )
                    else:
                        # render_mode=3 → 不可见文本；china-s 为内置 CJK 字体
                        ax, ay = unrotate_point(x0, y0 + h * 0.8, deg, size_pt)
                        page.insert_text(
                            fitz.Point(ax, ay), ln.text,
                            fontsize=fs, fontname="china-s", render_mode=3,
                            rotate=deg,
                        )
                except Exception:
                    continue  # 单行失败不影响整页
        if meta:
            doc.set_metadata(meta)
        doc.save(str(out_path), deflate=True, garbage=3)
    finally:
        doc.close()


def build_image_pdf(
    frames: list[Image.Image],
    dpi: int,
    quality: int,
    out_path: Path,
    meta: dict | None = None,
) -> None:
    """仅图像层 PDF（不插任何文本）：页面尺寸与编码同 :func:`build_searchable_pdf`。

    用于 ``options.output_format="pdf"`` —— 跳过 OCR，产物没有文本层，速度快得多。
    """
    doc = fitz.open()
    try:
        k = 72.0 / dpi
        for frame in frames:
            w_pt = frame.width * k
            h_pt = frame.height * k
            page = doc.new_page(width=w_pt, height=h_pt)
            data, _ext = encode_for_pdf(frame, quality)
            page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), stream=data)
        if meta:
            doc.set_metadata(meta)
        doc.save(str(out_path), deflate=True, garbage=3)
    finally:
        doc.close()
