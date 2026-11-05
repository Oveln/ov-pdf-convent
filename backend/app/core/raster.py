"""图像读写层：多页 TIFF、DPI 元数据、面向 PDF 的编码选择。"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageSequence

from . import orient

Image.MAX_IMAGE_PIXELS = None  # 扫描大图放行


def read_frames(path: Path, max_frames: int = 500, exif: bool = True) -> list[Image.Image]:
    """读取单帧或多帧（多页 TIFF）图像。

    ``exif=True`` 时按 ``Orientation`` 标签转正（手机/扫描仪「元数据转正」的图），
    否则原样返回；见 :mod:`app.core.orient`。
    """
    img = Image.open(path)
    frames: list[Image.Image] = []
    try:
        for i, fr in enumerate(ImageSequence.Iterator(img)):
            frames.append(orient.exif_transposed(fr)[0] if exif else fr.copy())
            if i + 1 >= max_frames:
                break
    finally:
        img.close()
    return frames


def frame_dpi(img: Image.Image, fallback: int) -> int:
    try:
        dpi = img.info.get("dpi")
        if dpi and dpi[0]:
            return max(36, min(1200, int(round(float(dpi[0])))))
    except Exception:
        pass
    return fallback


def save_png(img: Image.Image, path: Path, dpi: int) -> None:
    img.save(path, format="PNG", dpi=(dpi, dpi))


def save_jpg(img: Image.Image, path: Path, quality: int = 85) -> None:
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    kwargs: dict = {"quality": quality}
    dpi = img.info.get("dpi")
    if dpi:
        # PIL 13 显式传 dpi=None 会崩，仅在存在时传入
        kwargs["dpi"] = tuple(round(float(x)) for x in list(dpi)[:2])
    img.save(path, format="JPEG", **kwargs)


def jpg_bytes(img: Image.Image, quality: int = 85, dpi: int = 300) -> bytes:
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, "JPEG", quality=quality, dpi=(dpi, dpi))
    return buf.getvalue()


def save_tiff(frames: list[Image.Image], path: Path, dpi: int) -> None:
    """多页 TIFF：全黑白走 CCITT G4，否则 LZW。"""
    first, rest = frames[0], frames[1:]
    comp = "group4" if all(f.mode == "1" for f in frames) else "tiff_lzw"
    first.save(
        path, format="TIFF",
        save_all=bool(rest), append_images=rest,
        compression=comp, dpi=(dpi, dpi),
    )


def png_bytes(img: Image.Image, dpi: int) -> bytes:
    buf = BytesIO()
    img.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def encode_for_pdf(img: Image.Image, quality: int = 80) -> tuple[bytes, str]:
    """黑白 → PNG(Flate)，灰/彩 → JPEG。返回 (数据, 扩展名)。"""
    if img.mode == "1":
        buf = BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue(), "png"
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), "jpeg"
