"""图像读写层：多页 TIFF、DPI 元数据、面向 PDF 的编码选择。"""
from __future__ import annotations

import logging
import struct
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageSequence

from . import orient

logger = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = None  # 扫描大图放行


def read_frames(path: Path, max_frames: int | None = 500, exif: bool = True) -> list[Image.Image]:
    """读取单帧或多帧（多页 TIFF）图像。

    ``exif=True`` 时按 ``Orientation`` 标签转正（手机/扫描仪「元数据转正」的图），
    否则原样返回；见 :mod:`app.core.orient`。

    ``max_frames`` 默认 500 只用于有界预览；**完整转换必须显式传 ``None``**，
    否则第 501 帧起会被静默丢弃（AUD-05：转换完成后要核对帧数等于计数值）。
    """
    img = Image.open(path)
    frames: list[Image.Image] = []
    try:
        for i, fr in enumerate(ImageSequence.Iterator(img)):
            frames.append(orient.exif_transposed(fr)[0] if exif else fr.copy())
            if max_frames is not None and i + 1 >= max_frames:
                break
    finally:
        img.close()
    return frames


def open_frames_lazy(path: Path, exif: bool = True, dpi: int = 300):
    """逐帧惰性读取：任何时刻只驻留当前帧（多页 TIFF/PDF 不整表进内存）。

    - 图像：Pillow ``ImageSequence.Iterator`` 逐帧 seek，``copy()`` 后交出，
      文件在迭代结束/异常时关闭；``exif=True`` 仍按 Orientation 转正。
    - PDF：PyMuPDF 逐页渲染（``render.page_to_pil``），不缓存整份页图。

    调用方必须完整消费或显式 ``close()`` 生成器；生成器 ``finally`` 会关文件。
    """
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        import pymupdf as fitz

        from .render import page_to_pil

        doc = fitz.open(str(path))
        try:
            for page in doc:
                yield page_to_pil(page, dpi)
        finally:
            doc.close()
        return

    img = Image.open(path)
    try:
        for frame in ImageSequence.Iterator(img):
            out = orient.exif_transposed(frame)[0] if exif else frame.copy()
            # copy 后才 seek 下一帧：Pillow 的 Iterator 复用同一图像对象
            yield out.copy()
    finally:
        img.close()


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
    """JPEG 输出前检查单边尺寸，超限抛中文 ValueError。

    不做前置检查时，Pillow 会把 libjpeg 的尺寸拒绝包装成一句误导性的
    「OSError: broken data stream when writing image file」（真实原因被吞掉），
    上层再误报成「图片文件损坏」。

    抛出的 ValueError 在两个路径上被消费：
    - :func:`encode_for_pdf`（PDF 页编码）：**按页回退 PNG**，不整批失败；
    - ``save_jpg`` / ``jpg_bytes``（JPG/TIFF 直出路径）：原样透出给用户，
      提示换输出格式或降 DPI（这两条路径没有 PNG 兜底，报错是正确行为）。
    """
    long_side = max(img.width, img.height)
    if long_side > JPEG_MAX_DIMENSION:
        raise ValueError(
            f"图片单边 {long_side} 像素，超过 JPEG 上限 {JPEG_MAX_DIMENSION}："
            "请降低 DPI 或换输出格式后重试"
        )


def encode_for_pdf(img: Image.Image, quality: int | None = None) -> tuple[bytes, str]:
    """JPEG 优先编码（质量来自任务 ``jpeg_quality``，缺省 ``settings.JPEG_QUALITY``）。

    嵌入 PDF 的页面尺寸/内容都已知且不透明，JPEG 有损是档案扫描件的标准做法：
    300dpi A4 页实测编码 19 ms / 1.7 MB（PNG 634 ms / 14 MB），产物体积约 1/8，
    ``insert_image`` 直收 JPEG 流还免去 PyMuPDF 再压缩。

    异常回退（**按页**，不是整批失败）：任一边超过 ``JPEG_MAX_DIMENSION``
    （libjpeg 单边 65500 上限）或 JPEG 编码本身抛错（如 Pillow 把 libjpeg
    失败误报成「OSError: broken data stream when writing image file」）→ 本页
    PNG。超宽页此前是全 PNG 编码的唯一理由，现在只在回退路径出现，产物为
    FlateDecode；常规页过滤器为 DCTDecode。
    CMYK 等非常规模式先转 RGB；黑白/灰度（"1"/"L"）也走 JPEG——二值转灰度
    是档案扫描的常规做法，体积约为 PNG 的 1/8。
    """
    if img.mode == "1":
        img = img.convert("L")
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if quality is None:
        from .. import settings  # 延迟导入避免循环依赖
        quality = settings.JPEG_QUALITY
    try:
        _ensure_jpeg_encodable(img)
        buf = BytesIO()
        img.save(buf, "JPEG", quality=int(quality))
        return buf.getvalue(), "jpg"
    except (OSError, ValueError) as e:
        # 超限（ValueError）或编码异常（OSError，含 Pillow 的 broken data stream
        # 误报）→ 本页回退 PNG（Flate），整批继续；其余异常不吞，让它暴露。
        # 每页记一条 warning（含尺寸与原因）：超宽页是坏 MediaBox 的征兆，
        # 静默回退会让人以为产物完全正常。
        logger.warning("JPEG 编码失败，本页回退 PNG：%dx%d px，%s",
                       img.width, img.height, e)
        buf = BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue(), "png"
