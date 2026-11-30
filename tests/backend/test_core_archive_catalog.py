"""``app.core.archive`` / ``app.core.catalog``：页流、合并、命名与分组。"""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from _helpers import make_image, sheet_row
from app.core import archive, catalog
from app.core.searchable import build_image_pdf
from app.core.sheet import SheetRow, resolve_rows


# ---------------------------------------------------------------- 文件名 / 排序


def test_natural_key_orders_numbers_by_value():
    names = ["p10.png", "p2.png", "p1.png"]
    assert [p.name for p in archive.sort_paths([__import__("pathlib").Path(n) for n in names])] == \
           ["p1.png", "p2.png", "p10.png"]


def test_natural_key_case_insensitive():
    assert archive.natural_key("A1") == archive.natural_key("a1")


@pytest.mark.parametrize("name,kind", [("a.PNG", "png"), ("b.TIF", "tif"), ("c.pdf", "pdf"),
                                       ("noext", "bin")])
def test_kind_of(name, kind):
    from pathlib import Path

    assert archive.kind_of(Path(name)) == kind


# ---------------------------------------------------------------- page_count


def test_page_count_png(sample_png):
    assert archive.page_count(sample_png) == 1


def test_page_count_multipage_tiff(sample_tiff):
    with Image.open(sample_tiff) as im:
        assert archive.page_count(sample_tiff) == int(im.n_frames)


def test_page_count_pdf(tmp_path):
    doc = fitz.open()
    for _ in range(4):
        doc.new_page()
    pdf = tmp_path / "four.pdf"
    doc.save(str(pdf))
    doc.close()
    assert archive.page_count(pdf) == 4


def test_page_count_missing_file_falls_back_to_one(tmp_path):
    # 只数页不解码像素；文件坏/不存在时按 1 页兜底（不让整批任务崩）
    assert archive.page_count(tmp_path / "nope.png") == 1


# ---------------------------------------------------------------- PageStream


def test_page_stream_total_and_spans(sample_png, sample_tiff, tmp_path):
    doc = fitz.open()
    doc.new_page()
    doc.new_page()
    pdf = tmp_path / "two.pdf"
    doc.save(str(pdf))
    doc.close()

    with archive.PageStream([sample_png, sample_tiff, pdf]) as stream:
        tif_pages = archive.page_count(sample_tiff)
        assert stream.total == 1 + tif_pages + 2
        spans = stream.spans()
        assert spans[0][1:] == (1, 1)
        assert spans[1][1:] == (2, 1 + tif_pages)
        assert spans[2][1:] == (2 + tif_pages, 3 + tif_pages)


def test_page_stream_file_of_maps_index(sample_png, sample_tiff):
    with archive.PageStream([sample_png, sample_tiff]) as stream:
        assert stream.file_of(0) == (0, 0)
        assert stream.file_of(1) == (1, 0)
        assert stream.file_of(2) == (1, 1)


@pytest.mark.parametrize("index", [-1, 99])
def test_page_stream_out_of_range_raises_index_error(sample_png, index):
    with archive.PageStream([sample_png]) as stream:
        with pytest.raises(IndexError):
            stream.file_of(index)


def test_page_stream_frame_from_image_and_pdf(sample_png, sample_tiff, tmp_path):
    doc = fitz.open()
    page = doc.new_page(width=72, height=36)
    page.insert_text(fitz.Point(5, 20), "pdf page", fontsize=9)
    pdf = tmp_path / "one.pdf"
    doc.save(str(pdf))
    doc.close()

    with archive.PageStream([sample_png, sample_tiff, pdf], dpi=72) as stream:
        tif_pages = archive.page_count(sample_tiff)
        assert stream.frame(0).size == Image.open(sample_png).size
        # 同一多帧 TIFF 内连续取页（内部 seek 复用句柄）
        for i in range(1, tif_pages):
            assert stream.frame(i).size[0] > 0
        # 页流末尾是 PDF：无整页覆盖图 → 按 dpi 渲染（72pt @72dpi = 72px）
        assert stream.frame(tif_pages + 1).size == (72, 36)


def test_page_stream_frames_range(sample_tiff):
    with archive.PageStream([sample_tiff]) as stream:
        frames = stream.frames(1, 2)
        assert len(frames) == 2


def test_page_stream_close_is_idempotent(sample_png):
    stream = archive.PageStream([sample_png])
    stream.frame(0)
    stream.close()
    stream.close()
    assert stream._doc is None and stream._img is None


# ---------------------------------------------------------------- 产物组装


def test_build_item_pdf_writes_title_metadata(tmp_path):
    out = tmp_path / "item.pdf"
    archive.build_item_pdf([make_image((80, 40))], [[]], 300, 80, out, title="第一件")
    doc = fitz.open(str(out))
    try:
        assert doc.page_count == 1
        assert doc.metadata["title"] == "第一件"
        assert doc.metadata["producer"] == "ov-pdf-convert"
        assert doc[0].get_text() == ""
    finally:
        doc.close()


def test_build_item_pdf_with_rotation_and_text(tmp_path):
    from _helpers import ocr_line

    out = tmp_path / "item_rot.pdf"
    archive.build_item_pdf([make_image((80, 40))],
                           [[ocr_line("文字", (5, 5, 40, 20))]], 300, 80, out,
                           title="T", rotations=[90])
    doc = fitz.open(str(out))
    try:
        assert "文字" in doc[0].get_text()
    finally:
        doc.close()


def _item_pdf(path, pages: int):
    frames = [make_image((40, 20)) for _ in range(pages)]
    build_image_pdf(frames, 300, 80, path)
    return path


def test_merge_volume_pdfs_pages_and_bookmarks(tmp_path):
    a = _item_pdf(tmp_path / "a.pdf", 1)
    b = _item_pdf(tmp_path / "b.pdf", 2)
    out = tmp_path / "vol.pdf"
    archive.merge_volume_pdfs([("第一件", a), ("第二件", b)], out, title="V1")
    doc = fitz.open(str(out))
    try:
        assert doc.page_count == 3
        assert doc.get_toc() == [[1, "第一件", 1], [1, "第二件", 2]]
        assert doc.metadata["title"] == "V1"
    finally:
        doc.close()


def test_merge_volume_pdfs_empty_items_writes_nothing(tmp_path):
    out = tmp_path / "empty.pdf"
    archive.merge_volume_pdfs([], out)
    assert not out.exists()


def test_unique_path_appends_suffix(tmp_path):
    first = tmp_path / "x.pdf"
    first.write_bytes(b"1")
    second = archive.unique_path(first)
    assert second.name == "x_2.pdf"
    second.write_bytes(b"2")
    assert archive.unique_path(first).name == "x_3.pdf"


def test_unique_path_keeps_name_when_free(tmp_path):
    p = tmp_path / "free.pdf"
    assert archive.unique_path(p) == p


# ---------------------------------------------------------------- catalog.safe_filename


@pytest.mark.parametrize("name,expected", [
    ("a/b\\c:d*e?f\"g<h>i|j", "a_b_c_d_e_f_g_h_i_j"),
    ("  头尾空格  ", "头尾空格"),
    ("..名字..", "名字"),
    ("a__b", "a_b"),
    ("a _ b", "a_b"),
    ("abc\u3000def", "abc def"),
    ("", "未命名"),
    ("   ", "未命名"),
    ("...", "未命名"),
    ("CON", "_CON"),
    ("con.txt", "_con.txt"),
    ("COM1.dat", "_COM1.dat"),
    ("正常名.pdf", "正常名.pdf"),
])
def test_safe_filename(name, expected):
    assert catalog.safe_filename(name) == expected


def test_safe_filename_truncates_to_max_len():
    long = "字" * 300
    assert len(catalog.safe_filename(long)) == catalog.DEFAULT_MAX_LEN


def test_safe_filename_zero_max_len_disables_truncation():
    long = "a" * 200
    assert len(catalog.safe_filename(long, max_len=0)) == 200


# ---------------------------------------------------------------- catalog.render_name


def test_render_name_explicit_composite_pattern():
    """显式复合模板不是缺省值：原有渲染契约保持不变。"""
    row = sheet_row(volume_no="V1", file_no="V1-001", page_spec="1-3", title="关于××的通知")
    assert catalog.render_name("{file_no}_{title}", row) == "V1-001_关于××的通知"


def test_default_name_pattern_constant_is_file_no():
    assert catalog.DEFAULT_NAME_PATTERN == "{file_no}"


def test_default_name_pattern_renders_file_no_not_title():
    """缺省模板只取件号：题名与件号不同名时输出件号。"""
    row = sheet_row(volume_no="V1", file_no="F1", page_spec="1-3", title="关于××的通知")
    assert catalog.render_name(catalog.DEFAULT_NAME_PATTERN, row) == "F1"


def test_frontend_name_pattern_default_matches_backend():
    """跨端契约：两端默认常量各自等于明确字面值，不能靠互相引用掩盖写错的值。"""
    repo_root = Path(__file__).resolve().parents[2]
    prefs = (repo_root / "frontend" / "src" / "components" / "dense" / "prefs.tsx").read_text(
        encoding="utf-8"
    )
    m = re.search(r"NAME_PATTERN_DEFAULT\s*=\s*'([^']*)'", prefs)
    assert m is not None, "前端 prefs.tsx 里找不到 NAME_PATTERN_DEFAULT 声明"
    assert m.group(1) == "{file_no}", f"前端默认模板变成了 {m.group(1)!r}"
    assert catalog.DEFAULT_NAME_PATTERN == m.group(1) == "{file_no}"


@pytest.mark.parametrize("file_no", ["", "   ", "/:*", ". _"])
def test_default_name_pattern_empty_file_no_falls_back(file_no):
    """空 / 空白 / 全非法件号：渲染为空 → safe_filename 兜底「未命名」。"""
    row = sheet_row(volume_no="V1", file_no=file_no, title="题名仍在")
    assert catalog.render_name(catalog.DEFAULT_NAME_PATTERN, row) == "未命名"


def test_default_name_pattern_missing_file_no_falls_back():
    row = sheet_row(title="只填了题名")
    row.pop("file_no")
    assert catalog.render_name(catalog.DEFAULT_NAME_PATTERN, row) == "未命名"


@pytest.mark.parametrize("pattern,expected", [
    ("{file_no}", "F1"),
    ("{volume_no}-{file_no}", "V1-F1"),
    ("{title}", "题名"),
    ("{extra}", "备注"),
    ("{idx}", "3"),
    ("{bogus}", "未命名"),                    # 未知占位符 → 空串 → 兜底
    ("{file_no}_{bogus}_x", "F1_x"),
])
def test_render_name_placeholders(pattern, expected):
    row = SheetRow(idx=3, volume_no="V1", file_no="F1", title="题名", extra="备注")
    assert catalog.render_name(pattern, row) == expected


def test_render_name_uses_page_numbers_when_resolved():
    rows = resolve_rows([sheet_row(file_no="F1", page_spec="1", title="题")], 5)["rows"]
    row = SheetRow.from_dict(rows[0])
    assert catalog.render_name("{file_no}_p{start}-{end}", row) == "F1_p1-5"


def test_render_name_sanitizes_result():
    row = sheet_row(file_no="A/B", title="标:题")
    assert catalog.render_name("{file_no}_{title}", row) == "A_B_标_题"


def test_render_name_empty_pattern_falls_back():
    assert catalog.render_name("", sheet_row()) == "未命名"


# ---------------------------------------------------------------- 分组


def test_split_by_volume_keeps_first_seen_order():
    rows = [sheet_row(volume_no="V1", file_no="F1"), sheet_row(volume_no="V2", file_no="F2"),
            sheet_row(volume_no="V1", file_no="F3"), sheet_row(volume_no="", file_no="F4")]
    groups = catalog.split_by_volume(rows)
    assert list(groups) == ["V1", "V2", ""]
    assert [r.file_no for r in groups["V1"]] == ["F1", "F3"]


def test_consecutive_volumes_splits_runs():
    rows = [{"volume_no": "V1", "file_no": "F1"}, {"volume_no": "V2", "file_no": "F2"},
            {"volume_no": "V1", "file_no": "F3"}]
    groups = catalog.consecutive_volumes(rows)
    assert [g[0] for g in groups] == ["V1", "V2", "V1"]
    assert [[r.file_no for r in g[1]] for g in groups] == [["F1"], ["F2"], ["F3"]]


def test_consecutive_volumes_accepts_sheet_rows():
    groups = catalog.consecutive_volumes([SheetRow(volume_no="V1", file_no="A"),
                                          SheetRow(volume_no="V1", file_no="B")])
    assert len(groups) == 1
    assert [r.file_no for r in groups[0][1]] == ["A", "B"]


def test_groups_of_empty_input():
    assert catalog.split_by_volume([]) == {}
    assert catalog.consecutive_volumes([]) == []
