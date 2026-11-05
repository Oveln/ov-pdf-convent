"""PDF → 图像：优先直抽内嵌原图（快路径，零重采样），否则整页渲染（保真路径）。"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pymupdf as fitz
from PIL import Image


def _page_single_cover_image(page: "fitz.Page") -> Image.Image | None:
    """整页仅一张内嵌图时直接抽取原始图像字节。"""
    imgs = page.get_images(full=True)
    if len(imgs) != 1:
        return None
    xref = imgs[0][0]
    try:
        base = page.parent.extract_image(xref)
        img = Image.open(BytesIO(base["image"]))
        img.load()
        return img
    except Exception:
        return None


def page_to_pil(page: "fitz.Page", dpi: int) -> Image.Image:
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def pdf_to_frames(pdf_path: Path, dpi: int, prefer_extract: bool = True):
    """返回 (frames, stats)。stats: {extracted, rendered, rotated}。

    快路径抽出的是**内嵌原图**，不含页面 `/Rotate`；这里按 ``page.rotation``
    顺时针转一次，保证产物方向与「页面显示」一致（否则 PDF 里看着是竖的，
    导出的 PNG/JPG/TIFF 却是横躺的）。
    """
    frames: list[Image.Image] = []
    stats = {"extracted": 0, "rendered": 0, "rotated": 0}
    doc = fitz.open(str(pdf_path))
    try:
        for page in doc:
            img = _page_single_cover_image(page) if prefer_extract else None
            if img is not None:
                rot = int(page.rotation or 0) % 360
                if rot:
                    img = img.rotate(-rot, expand=True)
                    stats["rotated"] += 1
                stats["extracted"] += 1
            else:
                img = page_to_pil(page, dpi)
                stats["rendered"] += 1
            frames.append(img)
    finally:
        doc.close()
    return frames, stats
