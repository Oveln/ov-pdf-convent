"""图像读写层：多页 TIFF、DPI 元数据、面向 PDF 的编码选择。"""
from __future__ import annotations

import struct
from collections.abc import Iterable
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


# ---------------------------------------------------------------- 流式多页 TIFF

#: TIFF 字段类型字节数（TIFF 6.0 §1：类型 1–13）
_TIFF_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
#: 值即使能内联（count×size ≤ 4）也必须是绝对偏移的标签
_TIFF_OFFSET_TAGS = frozenset({273, 324, 330})  # StripOffsets / TileOffsets / SubIFDs


def _relocate_tiff_segment(seg: bytearray, endian: str, ifd_rel: int, delta: int) -> int:
    """把「无头单页 TIFF」（去掉了 8 字节文件头）里的绝对偏移整体平移 ``+delta``。

    ``ifd_rel``：IFD 在段内的相对位置（= 文件头里记录的 IFD 偏移 − 8）。按 TIFF
    规范，count×size > 4 的字段值是指向数据的偏移；另有 StripOffsets/TileOffsets/
    SubIFDs 三个标签即便内联也是偏移。返回 IFD 的条目数（拼接链要用）。
    """
    (n,) = struct.unpack_from(f"{endian}H", seg, ifd_rel)
    for i in range(n):
        off = ifd_rel + 2 + i * 12
        tag, typ, cnt = struct.unpack_from(f"{endian}HHI", seg, off)
        size = _TIFF_TYPE_SIZE.get(typ, 1) * cnt
        if size > 4 or tag in _TIFF_OFFSET_TAGS:
            (val,) = struct.unpack_from(f"{endian}I", seg, off + 8)
            struct.pack_into(f"{endian}I", seg, off + 8, val + delta)
            # StripOffsets / TileOffsets / SubIFDs 的数组「元素」也是绝对偏移，逐个平移
            # （StripByteCounts 279 等数组元素是长度，绝不能动 —— 不在偏移标签集合里）
            if size > 4 and tag in _TIFF_OFFSET_TAGS:
                arr = val - 8  # 数组在段内的相对位置（blob 坐标 − 8 字节头）
                fmt = f"{endian}I" if typ == 4 else (f"{endian}H" if typ == 3 else None)
                if fmt:
                    for k in range(cnt):
                        (ev,) = struct.unpack_from(fmt, seg, arr + k * _TIFF_TYPE_SIZE[typ])
                        struct.pack_into(fmt, seg, arr + k * _TIFF_TYPE_SIZE[typ], ev + delta)
    return n


def save_tiff_stream(pages: Iterable[Image.Image], path: Path, dpi: int) -> int:
    """流式多页 TIFF：逐页单独编码 → 按 IFD 链拼接，内存只驻留一页 + 一页压缩字节。

    Pillow 的 ``save_all`` 会把 ``append_images`` 物化成列表且逐帧载入像素
    （页 N 写盘时页 1..N-1 仍驻留），无法流式；这里利用「单页 TIFF = 8 字节头 +
    IFD + 数据」的自包含结构：每页压出完整单页 TIFF 后剥掉文件头、把段内绝对
    偏移平移到输出文件坐标、再把上一页 IFD 的 next 指针链过来。
    压缩按页自选（黑白页 G4、其余 LZW）；整批同质的真实扫描输出与
    :func:`save_tiff` 结果一致。返回写入页数；页流为空时不产出文件并抛错。
    """
    count = 0
    first_ifd_abs = 0
    last_ifd_abs = -1
    last_entries = 0
    with open(path, "wb") as fh:
        fh.write(b"II" + struct.pack("<HI", 42, 0))  # 先占位，首页 IFD 位置后补
        try:
            for fr in pages:
                comp = "group4" if fr.mode == "1" else "tiff_lzw"
                buf = BytesIO()
                fr.save(buf, format="TIFF", compression=comp, dpi=(dpi, dpi))
                blob = buf.getvalue()
                endian = "<" if blob[:2] == b"II" else ">"
                (ifd_off,) = struct.unpack_from(f"{endian}I", blob, 4)
                ifd_rel = ifd_off - 8
                seg = bytearray(blob[8:])
                ifd_abs = fh.tell()
                n = _relocate_tiff_segment(seg, endian, ifd_rel, ifd_abs - 8)
                fh.write(seg)
                if count == 0:
                    first_ifd_abs = ifd_abs + ifd_rel
                else:
                    next_at = last_ifd_abs + 2 + 12 * last_entries
                    fh.seek(next_at)
                    fh.write(struct.pack(f"{endian}I", ifd_abs + ifd_rel))
                    fh.seek(0, 2)  # 回到末尾继续追加
                last_ifd_abs = ifd_abs + ifd_rel
                last_entries = n
                count += 1
            if count == 0:
                raise ValueError("没有可写入的页：页流为空或已取消")
            fh.seek(4)
            fh.write(struct.pack("<I", first_ifd_abs))
        except BaseException:
            fh.close()
            path.unlink(missing_ok=True)
            raise
    return count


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
