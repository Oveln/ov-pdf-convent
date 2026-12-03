"""``app.core.raster`` / ``app.core.render``：图像解码、DPI、多页 TIFF、PDF→图方向。"""
from __future__ import annotations

import io

import pymupdf as fitz
import pytest
from PIL import Image

from _helpers import make_image
from app.core import raster, render


def _pdf_with_image(path, size=(100, 50), rotation: int = 0):
    img_path = path.with_name(path.stem + "_cover.png")
    make_image(size, color=(30, 120, 200)).save(img_path)
    doc = fitz.open()
    page = doc.new_page(width=size[0], height=size[1])
    page.insert_image(fitz.Rect(0, 0, size[0], size[1]), filename=str(img_path))
    if rotation:
        page.set_rotation(rotation)
    doc.save(str(path))
    doc.close()
    return path


def _text_pdf(path, size=(72, 36)):
    doc = fitz.open()
    page = doc.new_page(width=size[0], height=size[1])
    page.insert_text(fitz.Point(5, 20), "text page", fontsize=10)
    doc.save(str(path))
    doc.close()
    return path


# ---------------------------------------------------------------- read_frames


def test_read_frames_single_png(sample_png):
    frames = raster.read_frames(sample_png)
    assert len(frames) == 1
    assert frames[0].size == Image.open(sample_png).size


def test_read_frames_multipage_tiff(sample_tiff):
    with Image.open(sample_tiff) as im:
        expected = int(getattr(im, "n_frames", 1))
    frames = raster.read_frames(sample_tiff)
    assert len(frames) == expected >= 2


def test_read_frames_respects_max_frames(sample_tiff):
    frames = raster.read_frames(sample_tiff, max_frames=2)
    assert len(frames) == 2


def test_read_frames_exif_false_keeps_orientation(tmp_path):
    p = tmp_path / "exif6.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    make_image((40, 24)).save(p, format="JPEG", exif=exif.tobytes())
    assert raster.read_frames(p, exif=True)[0].size == (24, 40)
    assert raster.read_frames(p, exif=False)[0].size == (40, 24)


def test_read_frames_survives_source_deleted(sample_png, tmp_path):
    import shutil

    copy = tmp_path / "copy.png"
    shutil.copy(sample_png, copy)
    frames = raster.read_frames(copy)
    copy.unlink()
    frames[0].load()                       # 句柄已关，仍能取像素
    assert frames[0].size[0] > 0


# ---------------------------------------------------------------- frame_dpi


def test_frame_dpi_reads_png_metadata(tmp_path):
    p = tmp_path / "dpi150.png"
    make_image((20, 10)).save(p, format="PNG", dpi=(150, 150))
    assert raster.frame_dpi(Image.open(p), 300) == 150


def test_frame_dpi_falls_back_without_metadata():
    assert raster.frame_dpi(make_image((20, 10)), 300) == 300


@pytest.mark.parametrize("dpi,expected", [(20, 36), (2000, 1200)])
def test_frame_dpi_clamped(tmp_path, dpi, expected):
    p = tmp_path / f"dpi{dpi}.png"
    make_image((20, 10)).save(p, format="PNG", dpi=(dpi, dpi))
    assert raster.frame_dpi(Image.open(p), 300) == expected


def test_frame_dpi_tolerates_string_values():
    img = make_image((10, 10))
    img.info["dpi"] = ("300.0", "300.0")   # 多页 TIFF 读回来是字符串
    assert raster.frame_dpi(img, 72) == 300


# ---------------------------------------------------------------- 保存


def test_save_png_roundtrip_with_dpi(tmp_path):
    out = tmp_path / "x.png"
    raster.save_png(make_image((40, 30), color=(255, 0, 0)), out, 200)
    with Image.open(out) as im:
        assert im.size == (40, 30)
        assert round(im.info["dpi"][0]) == 200


def test_save_jpg_converts_mode(tmp_path):
    out = tmp_path / "x.jpg"
    raster.save_jpg(make_image((40, 30), mode="P"), out, quality=70)
    with Image.open(out) as im:
        assert im.mode == "RGB"
        assert im.size == (40, 30)


def test_save_jpg_keeps_source_dpi(tmp_path):
    src = make_image((30, 20))
    src.info["dpi"] = (300, 300)
    out = tmp_path / "dpi.jpg"
    raster.save_jpg(src, out, quality=80)
    with Image.open(out) as im:
        assert round(im.info["dpi"][0]) == 300


def test_save_tiff_multipage_bilevel_uses_group4(tmp_path):
    frames = [make_image((40, 30), color=1, mode="1") for _ in range(3)]
    out = tmp_path / "g4.tif"
    raster.save_tiff(frames, out, 300)
    with Image.open(out) as im:
        assert im.n_frames == 3
        assert im.info["compression"] == "group4"


def test_save_tiff_multipage_color_uses_lzw(tmp_path):
    frames = [make_image((40, 30), color=(10, 20, 30)) for _ in range(2)]
    out = tmp_path / "lzw.tif"
    raster.save_tiff(frames, out, 300)
    with Image.open(out) as im:
        assert im.n_frames == 2
        assert im.info["compression"] == "tiff_lzw"


def test_png_and_jpg_bytes_headers():
    png = raster.png_bytes(make_image((10, 10)), 300)
    jpg = raster.jpg_bytes(make_image((10, 10)), quality=80, dpi=300)
    assert png.startswith(b"\x89PNG")
    assert jpg.startswith(b"\xff\xd8")


# ---------------------------------------------------------------- encode_for_pdf
# 2026-12 taskflow #3：encode_for_pdf 改 **JPEG 优先**（quality 缺省
# settings.JPEG_QUALITY，来自任务 jpeg_quality）——300dpi A4 实测 JPEG 编码
# 19ms/1.7MB vs PNG 634ms/14MB，档案扫描件标准做法；任一边超过 JPEG 65500
# 上限或编码异常 → **按页回退 PNG**（超宽页回归场景不再整批失败）。
# 旧「全 PNG」断言（b19cb4a 前的行为）随本次改动一并更新。


def test_encode_for_pdf_bilevel_is_jpeg():
    # 黑白二值转灰度走 JPEG：档案扫描常规做法，体积约为 PNG 的 1/8
    data, ext = raster.encode_for_pdf(make_image((20, 20), color=1, mode="1"))
    assert ext == "jpg" and data.startswith(b"\xff\xd8")
    with Image.open(io.BytesIO(data)) as im:
        assert im.mode == "L"


@pytest.mark.parametrize("mode", ["RGB", "L", "P"])
def test_encode_for_pdf_all_modes_are_jpeg(mode):
    data, ext = raster.encode_for_pdf(make_image((20, 20), mode=mode), quality=70)
    assert ext == "jpg" and data.startswith(b"\xff\xd8")


def test_encode_for_pdf_cmyk_converted_to_rgb_jpeg():
    data, ext = raster.encode_for_pdf(Image.new("CMYK", (20, 20), (10, 20, 30, 0)))
    assert ext == "jpg" and data.startswith(b"\xff\xd8")
    with Image.open(io.BytesIO(data)) as im:
        assert im.mode == "RGB"


def test_encode_for_pdf_oversized_page_falls_back_to_png():
    # 回归：71162×3635 坏 MediaBox 超宽页此前在 JPEG 编码下报
    # 「broken data stream when writing image file」（libjpeg 65500 上限）。
    # 现在超限**按页回退 PNG**（不整批失败），该页产物为 FlateDecode。
    big = Image.new("RGB", (70000, 10))
    data, ext = raster.encode_for_pdf(big)
    assert ext == "png" and data.startswith(b"\x89PNG")


def test_encode_for_pdf_encoding_error_falls_back_to_png(monkeypatch):
    # JPEG 编码本身抛错（如 Pillow 误报 broken data stream）→ 本页回退 PNG，
    # 而不是把整批任务打断
    def boom(img):
        raise OSError("broken data stream when writing image file")

    monkeypatch.setattr(raster, "_ensure_jpeg_encodable", boom)
    data, ext = raster.encode_for_pdf(make_image((20, 20)))
    assert ext == "png" and data.startswith(b"\x89PNG")


# ---------------------------------------------------------------- JPEG 尺寸上限


def test_jpg_bytes_rejects_oversized_dimension():
    big = Image.new("RGB", (65501, 10))
    with pytest.raises(ValueError, match="JPEG 上限"):
        raster.jpg_bytes(big, quality=80, dpi=300)


def test_save_jpg_rejects_oversized_dimension(tmp_path):
    big = Image.new("RGB", (10, 65501))
    with pytest.raises(ValueError, match="JPEG 上限"):
        raster.save_jpg(big, tmp_path / "big.jpg", quality=85)


# ---------------------------------------------------------------- PDF → 图


def test_pdf_to_frames_single_cover_image_extracted(tmp_path):
    pdf = _pdf_with_image(tmp_path / "img.pdf", (100, 50))
    frames, stats = render.pdf_to_frames(pdf, 300)
    assert stats == {"extracted": 1, "rendered": 0, "rotated": 0}
    assert frames[0].size == (100, 50)      # 直抽原图，不重采样


def test_pdf_to_frames_applies_page_rotation(tmp_path):
    pdf = _pdf_with_image(tmp_path / "rot.pdf", (100, 50), rotation=90)
    frames, stats = render.pdf_to_frames(pdf, 300)
    # /Rotate 90 的页面显示是竖的，直抽的内嵌图必须跟着转
    assert stats["rotated"] == 1
    assert frames[0].size == (50, 100)


def test_pdf_to_frames_text_page_renders_at_dpi(tmp_path):
    pdf = _text_pdf(tmp_path / "text.pdf", (72, 36))
    frames, stats = render.pdf_to_frames(pdf, 144)
    assert stats == {"extracted": 0, "rendered": 1, "rotated": 0}
    assert frames[0].size == (144, 72)


def test_pdf_to_frames_prefer_extract_false_forces_render(tmp_path):
    pdf = _pdf_with_image(tmp_path / "img2.pdf", (100, 50))
    frames, stats = render.pdf_to_frames(pdf, 144, prefer_extract=False)
    assert stats["extracted"] == 0 and stats["rendered"] == 1
    assert frames[0].size == (200, 100)     # 100pt @144dpi


def test_pdf_to_frames_page_count(tmp_path):
    doc = fitz.open()
    for i in range(3):
        doc.new_page(width=72, height=36).insert_text(fitz.Point(5, 20), f"p{i}", fontsize=9)
    pdf = tmp_path / "three.pdf"
    doc.save(str(pdf))
    doc.close()
    frames, stats = render.pdf_to_frames(pdf, 72)
    assert len(frames) == 3
    assert stats["rendered"] == 3
