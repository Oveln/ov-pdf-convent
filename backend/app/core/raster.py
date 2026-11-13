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
    _ensure_jpeg_encodable(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    kwargs: dict = {"quality": quality}
    dpi = img.info.get("dpi")
    if dpi:
        # PIL 13 显式传 dpi=None 会崩，仅在存在时传入
        kwargs["dpi"] = tuple(round(float(x)) for x in list(dpi)[:2])
    img.save(path, format="JPEG", **kwargs)


def jpg_bytes(img: Image.Image, quality: int = 85, dpi: int = 300) -> bytes:
    _ensure_jpeg_encodable(img)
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


#: libjpeg 单边像素硬上限（帧头 16 位字段再留安全余量）；超出即拒绝编码
JPEG_MAX_DIMENSION = 65500


def _ensure_jpeg_encodable(img: Image.Image) -> None:
    """JPEG 输出前检查单边尺寸，超限抛中文 ValueError（humanize 原样透出）。

    不做前置检查时，Pillow 会把 libjpeg 的尺寸拒绝包装成一句误导性的
    「OSError: broken data stream when writing image file」（真实原因被吞掉），
    上层再误报成「图片文件损坏」。
    """
    long_side = max(img.width, img.height)
    if long_side > JPEG_MAX_DIMENSION:
        raise ValueError(
            f"图片单边 {long_side} 像素，超过 JPEG 上限 {JPEG_MAX_DIMENSION}："
            "请改用 PDF/PNG/TIFF 输出，或降低 DPI 后重试"
        )


def encode_for_pdf(img: Image.Image, quality: int = 80) -> tuple[bytes, str]:
    """一律 PNG(Flate) 无损编码，返回 (数据, 扩展名)。

    曾按「黑白 → PNG，灰/彩 → JPEG」编码；全部改走 PNG 的原因：
    - libjpeg 单边上限 65500 像素，扫描坏 MediaBox 出的超宽页（如实测
      71162×3635）在 JPEG 编码下必然失败，且 Pillow 把编码器失败统一误报成
      「broken data stream when writing image file」，前端再误报「图片损坏」；
    - 档案产物要求保真，无损 PNG 的体积代价可接受。
    quality 参数保留仅为兼容旧调用签名；PNG 不支持的模式（如 CMYK）转 RGB。
    """
    if img.mode not in ("1", "L", "P", "LA", "RGB", "RGBA"):
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue(), "png"
