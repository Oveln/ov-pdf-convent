"""双层 PDF 组装：图像层 + 不可见 OCR 文本层（PyMuPDF）。

流式契约（内存安全，2026-11-14 起）：``build_*_pdf_iter`` 接受**逐页迭代器**，
边取页边写页，任何时刻内存里只驻留一页的位图 + 编码字节 —— 10000 页级别批量
不再随「件页数」线性吃内存。写盘走 ``<产物名>.part`` 临时文件，全部页写完才
原子替换成正式产物：中途取消 / 崩溃不会留下半截可误用的 PDF。
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import pymupdf as fitz
from PIL import Image

from .ocr.base import Line
from .orient import unrotate_point
from .raster import encode_for_pdf


def _write_pages(
    pages: Iterable[tuple[Image.Image, list[Line], int]],
    dpi: int,
    out_path: Path,
    meta: dict | None,
    with_text: bool,
    quality: int | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """逐页写 PDF 公共体：``with_text`` 决定是否插不可见文本层。

    ``quality`` 透传给 :func:`raster.encode_for_pdf`（JPEG 优先编码的质量，
    来自任务 ``jpeg_quality``；缺省回落 ``settings.JPEG_QUALITY``）。

    页流为空（取消 / 无输入）时**不产出文件**并抛 ValueError —— 归档场景宁可
    报错，也不能静默写出空 PDF（ zip 截断会让产物页数与源件不符，同旧契约）。
    """
    doc = fitz.open()
    try:
        k = 72.0 / dpi
        for frame, lines, deg in pages:
            if cancel_check is not None:
                cancel_check()  # 页边界响应取消：绝不继续写新产物（AUD-12）
            deg = int(deg) % 360
            size_pt = (frame.width * k, frame.height * k)
            w_pt = frame.width * k
            h_pt = frame.height * k
            page = doc.new_page(width=w_pt, height=h_pt)
            data, _ext = encode_for_pdf(frame, quality=quality)
            page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), stream=data)
            if not with_text:
                continue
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
        if doc.page_count == 0:
            raise ValueError(
                f"没有可写入的页（页流为空或任务已取消）：本次没有生成双层 PDF。"
                f"请重新选择页范围后重试。"
            )
        # 存到带 nonce 的 .part 临时文件再原子替换：并发同目标不互搬临时文件（AUD-06）
        if meta:
            doc.set_metadata(meta)
        tmp = out_path.with_name(f"{out_path.name}.{os.getpid()}-{uuid.uuid4().hex[:8]}.part")
        try:
            doc.save(str(tmp), deflate=True, garbage=3)
        except BaseException:
            tmp.unlink(missing_ok=True)  # 存盘失败不留残件
            raise
    finally:
        doc.close()
    try:
        os.replace(tmp, out_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def build_searchable_pdf_iter(
    pages: Iterable[tuple[Image.Image, list[Line], int]],
    dpi: int,
    quality: int,
    out_path: Path,
    meta: dict | None = None,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """流式双层 PDF。``pages`` 逐页产出 ``(帧, 该页 OCR 行, OCR 转正角度)``。

    角度为该页 OCR 时为了把文字转正而**顺时针转过的角度**（0/90/180/270）；
    此时 ``lines`` 的坐标是「转正后」的坐标系，这里会把锚点映射回原图
    （:func:`app.core.orient.unrotate_point`）并用 ``rotate=`` 写入旋转文本，
    使隐形文字**压在原图真实字形上**，而页面图像保持源方向不变。
    ``quality`` 透传给 ``encode_for_pdf``（JPEG 优先编码的质量）。
    """
    _write_pages(pages, dpi, out_path, meta, with_text=True, quality=quality,
                 cancel_check=cancel_check)


def build_image_pdf_iter(
    pages: Iterable[tuple[Image.Image, int]],
    dpi: int,
    quality: int,
    out_path: Path,
    meta: dict | None = None,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """流式仅图像层 PDF（不插任何文本）：``pages`` 逐页产出 ``(帧, 角度)``。

    页面尺寸与编码同 :func:`build_searchable_pdf_iter`；角度仅为签名对齐，不参与写入。
    ``quality`` 透传给 ``encode_for_pdf``（JPEG 优先编码的质量）。
    """
    _write_pages(((fr, [], 0) for fr, _d in pages), dpi, out_path, meta, with_text=False,
                 quality=quality, cancel_check=cancel_check)


def build_searchable_pdf(
    frames: list[Image.Image],
    page_lines: list[list[Line]],
    dpi: int,
    quality: int,
    out_path: Path,
    meta: dict | None = None,
    rotations: list[int] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """整件列表版（兼容旧调用）：委托给流式实现，页数校验失败宁可报错也不静默少页。"""
    rots = list(rotations or [])
    if len(page_lines) != len(frames):
        raise ValueError(
            f"页数与识别结果不一致（{len(frames)} 页图像对 {len(page_lines)} 页文本层）："
            f"本次没有生成双层 PDF。请重新扫描并重跑本卷。"
        )

    def it() -> Iterator[tuple[Image.Image, list[Line], int]]:
        for i, fr in enumerate(frames):
            deg = int(rots[i]) % 360 if i < len(rots) else 0
            yield fr, page_lines[i], deg

    _write_pages(it(), dpi, out_path, meta, with_text=True, quality=quality,
                 cancel_check=cancel_check)


def build_image_pdf(
    frames: list[Image.Image],
    dpi: int,
    quality: int,
    out_path: Path,
    meta: dict | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """仅图像层 PDF（不插任何文本）：整件列表版（兼容旧调用），委托流式实现。"""
    _write_pages(((fr, [], 0) for fr in frames), dpi, out_path, meta, with_text=False,
                 quality=quality, cancel_check=cancel_check)
