"""``app.core.searchable``：双层 PDF 的文本层可读、不可见、按词定位、旋转文本。"""
from __future__ import annotations

import numpy as np
import pymupdf as fitz
import pytest

from _helpers import make_image, ocr_line, ocr_word
from app.core.searchable import build_image_pdf, build_searchable_pdf

DPI = 300
K = 72.0 / DPI


@pytest.fixture
def frame():
    return make_image((300, 400))


def _open(path):
    return fitz.open(str(path))


def _ink_pixels(page, dpi: int = 72) -> int:
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    return int((arr < 200).any(axis=2).sum())


# ---------------------------------------------------------------- 基本结构


def test_page_size_follows_dpi(tmp_path, frame):
    out = tmp_path / "a.pdf"
    build_searchable_pdf([frame], [[]], DPI, 80, out)
    doc = _open(out)
    try:
        assert doc.page_count == 1
        assert doc[0].rect.width == pytest.approx(300 * K)
        assert doc[0].rect.height == pytest.approx(400 * K)
        assert doc[0].get_images()  # 图像层确实插进去了
    finally:
        doc.close()


def test_text_layer_is_extractable(tmp_path, frame):
    out = tmp_path / "b.pdf"
    line = ocr_line("档案数字化 2026", (10, 10, 200, 40), score=0.93)
    build_searchable_pdf([frame], [[line]], DPI, 80, out)
    doc = _open(out)
    try:
        text = doc[0].get_text()
        assert "档案数字化" in text
        assert "2026" in text
        assert doc[0].search_for("档案数字化")        # 检索命中，说明字形映射可用
    finally:
        doc.close()


def test_text_layer_is_invisible(tmp_path, frame):
    out = tmp_path / "c.pdf"
    build_searchable_pdf([frame], [[ocr_line("不可见文本", (10, 10, 200, 40))]], DPI, 80, out)
    doc = _open(out)
    try:
        # render_mode=3 → texttrace 里所有测得的文字 type 都是 3（不可见）
        trace = doc[0].get_texttrace()
        assert trace and {t["type"] for t in trace} == {3}
        # 白底页面上除了图像本身没有任何墨迹：文本层不参与绘制
        assert _ink_pixels(doc[0]) == 0
    finally:
        doc.close()


def test_word_level_boxes_land_on_word_positions(tmp_path, frame):
    out = tmp_path / "d.pdf"
    words = [
        ocr_word("测", (10, 10, 50, 30)),
        ocr_word("试", (50, 10, 90, 30)),
    ]
    build_searchable_pdf([frame], [[ocr_line("测试", (10, 10, 90, 30), words=words)]], DPI, 80, out)
    doc = _open(out)
    try:
        found = {w[4]: w for w in doc[0].get_text("words")}
        assert set(found) == {"测", "试"}
        # 锚点是每个词框的左上角；宽度由字号决定（china-s 不是拉伸字体），只断言左缘
        assert found["测"][0] == pytest.approx(10 * K, abs=0.5)
        assert found["试"][0] == pytest.approx(50 * K, abs=0.5)
        assert found["测"][2] <= found["试"][0] + 0.5          # 不重叠
        for w in found.values():                                 # 纵向落在词框内
            assert 10 * K - 1.0 <= w[1] <= 30 * K
            assert 10 * K - 1.0 <= w[3] <= 30 * K + 1.0
    finally:
        doc.close()


def test_line_without_words_uses_line_box(tmp_path, frame):
    out = tmp_path / "e.pdf"
    build_searchable_pdf([frame], [[ocr_line("整行文本", (10, 10, 90, 30))]], DPI, 80, out)
    doc = _open(out)
    try:
        words = doc[0].get_text("words")
        assert words
        assert words[0][0] == pytest.approx(10 * K, abs=0.5)
        # 行级写入只保证锚点与字号，字宽不会撑满整个行框
        assert max(w[2] for w in words) <= 90 * K + 1.0
        assert max(w[2] for w in words) > words[0][0]
    finally:
        doc.close()


# ---------------------------------------------------------------- 旋转文本


def test_rotated_text_keeps_page_size_and_direction(tmp_path, frame):
    out = tmp_path / "rot.pdf"
    line = ocr_line("侧躺页文字", (10, 10, 90, 30))
    build_searchable_pdf([frame], [[line]], DPI, 80, out, rotations=[90])
    doc = _open(out)
    try:
        page = doc[0]
        # 产物页面方向不变：尺寸仍是原帧（未因 rotate= 扩容）
        assert page.rect.width == pytest.approx(300 * K)
        assert page.rect.height == pytest.approx(400 * K)
        assert "侧躺页文字" in page.get_text()
        dirs = [ln["dir"] for b in page.get_text("dict")["blocks"] if b["type"] == 0
                for ln in b["lines"]]
        assert dirs and all(abs(d[1]) == 1 and d[0] == 0 for d in dirs)  # 竖向排版
        trace = page.get_texttrace()
        assert {t["type"] for t in trace} == {3}
    finally:
        doc.close()


def test_rotation_maps_anchor_back_to_original_frame(tmp_path, frame):
    out = tmp_path / "rot2.pdf"
    # deg=90 时 (x, y) → (y, h−x)：OCR 坐标 (10, 26) → 页面点 (6.24, 96−2.4)
    line = ocr_line("锚点", (10, 10, 90, 30))
    build_searchable_pdf([frame], [[line]], DPI, 80, out, rotations=[90])
    doc = _open(out)
    try:
        words = doc[0].get_text("words")
        assert words
        x0, y0, x1, y1 = words[0][:4]
        assert 0 <= x0 < x1 <= doc[0].rect.width
        assert 0 <= y0 < y1 <= doc[0].rect.height
        # 旋转 90 后文字沿 y 轴延伸：竖向跨度大于横向跨度
        assert (y1 - y0) > (x1 - x0)
    finally:
        doc.close()


def test_rotation_list_shorter_than_frames_defaults_to_zero(tmp_path, frame):
    out = tmp_path / "rot3.pdf"
    build_searchable_pdf([frame, frame], [[ocr_line("一", (10, 10, 60, 30))],
                                          [ocr_line("二", (10, 10, 60, 30))]],
                         DPI, 80, out, rotations=[90])
    doc = _open(out)
    try:
        assert doc.page_count == 2
        dirs = [ln["dir"] for b in doc[1].get_text("dict")["blocks"] if b["type"] == 0
                for ln in b["lines"]]
        assert dirs and all(d == (1.0, 0.0) for d in dirs)
    finally:
        doc.close()


# ---------------------------------------------------------------- 元数据 / 仅图像 PDF


def test_metadata_written(tmp_path, frame):
    out = tmp_path / "meta.pdf"
    build_searchable_pdf([frame], [[]], DPI, 80, out,
                         meta={"title": "卷内目录", "producer": "ov-pdf-convert"})
    doc = _open(out)
    try:
        meta = doc.metadata
        assert meta["title"] == "卷内目录"
        assert meta["producer"] == "ov-pdf-convert"
    finally:
        doc.close()


def test_image_only_pdf_has_no_text_layer(tmp_path, frame):
    out = tmp_path / "img.pdf"
    build_image_pdf([frame], DPI, 80, out, meta={"title": "无文本"})
    doc = _open(out)
    try:
        assert doc.page_count == 1
        assert doc[0].get_text() == ""
        assert doc[0].get_texttrace() == []
        assert doc[0].rect.width == pytest.approx(300 * K)
        assert doc.metadata["title"] == "无文本"
    finally:
        doc.close()


def test_multiple_pages(tmp_path):
    frames = [make_image((100, 120)) for _ in range(3)]
    out = tmp_path / "multi.pdf"
    build_searchable_pdf(frames, [[], [], []], DPI, 80, out)
    doc = _open(out)
    try:
        assert doc.page_count == 3
    finally:
        doc.close()


def test_bilevel_image_encoded_as_jpeg(tmp_path):
    # 2026-12 taskflow #3：encode_for_pdf 改 JPEG 优先——黑白二值转灰度走
    # JPEG（档案扫描常规做法，体积约为 PNG 的 1/8），不再是 PNG
    frame = make_image((200, 100), color=1, mode="1")
    out = tmp_path / "bw.pdf"
    build_image_pdf([frame], DPI, 80, out)
    doc = _open(out)
    try:
        imgs = doc[0].get_images(full=True)
        assert len(imgs) == 1
        # 黑白图现在也是 JPEG(DCTDecode)；只有超宽页（>65500）回退 PNG(Flate)
        assert doc.extract_image(imgs[0][0])["ext"] == "jpeg"
    finally:
        doc.close()


def test_mismatched_page_lines_raises(tmp_path):
    """P3（已修）：页数与文本层不一致时直接报错，不再静默少页。

    归档场景里「少一页」比「报错」危险得多：产物页数必须与源件一致。
    """
    out = tmp_path / "trunc.pdf"
    frames = [make_image((100, 120)), make_image((100, 120))]
    with pytest.raises(ValueError, match="页数与识别结果不一致"):
        build_searchable_pdf(frames, [[ocr_line("只有一页", (5, 5, 60, 20))]], DPI, 80, out)
    assert not out.exists(), "报错时不应留下半成品"
