"""``app.core.sheet`` 的 xlsx 读写：表头识别、5 个列位置参数、往返一致性。"""
from __future__ import annotations

from datetime import date, datetime

import pytest
from openpyxl import load_workbook

from _helpers import read_xlsx_rows, sheet_row, sheet_rows, write_grid_xlsx
from app.core import sheet
from app.core.sheet import SheetRow, read_sheet_xlsx, resolve_rows, write_sheet_xlsx

HEADER = ["案卷级档号", "文件级档号", "页号", "题名", "自定义", "页数"]

CUSTOMER_GRID = [HEADER] + [
    ["001-002-0001", "001-002-0001-001", 1, "题名1", "文件1", 3],
    ["001-002-0001", "001-002-0001-002", "4-10", "题名2", "文件2", 7],
    ["001-002-0002", "001-002-0002-001", 1, "题名3", "文件3", 2],
    ["001-002-0002", "001-002-0002-002", 3, "题名4", "文件4", 2],
]


# ---------------------------------------------------------------- 表头 / 列位置识别


@pytest.mark.parametrize("header,field", [
    ("案卷级档号", "volume_no"),
    ("案卷号", "volume_no"),
    ("文件级档号", "file_no"),
    ("件号", "file_no"),
    ("页号", "page_spec"),
    ("页码", "page_spec"),
    ("起止页", "page_spec"),
    ("页次", "page_spec"),
    ("页", "page_spec"),
    ("题名", "title"),
    ("标题", "title"),
    ("自定义", "extra"),
    ("备注", "extra"),
    ("说明", "extra"),
    ("页数", ""),          # 导出附带的列，不能当成页号
    ("序号", ""),
    ("", ""),
])
def test_match_field_keywords(header, field):
    assert sheet._match_field(header) == field


def test_match_field_normalizes_noise_and_traditional_chinese():
    assert sheet._match_field("(案卷级)档号") == "volume_no"
    assert sheet._match_field("【題名】") == "title"
    assert sheet._match_field("頁 號") == "page_spec"


def test_normalize_columns_is_one_based_and_drops_invalid():
    got = sheet._normalize_columns({"volume_no": 1, "file_no": 3, "page_spec": 0,
                                    "title": "4", "extra": -2, "bogus": 5, "x": "abc"})
    # 1 基列号 → 0 基下标；0/负数/非法字段/非法列号一律丢弃（0 = 走表头识别）
    assert got == {"volume_no": 0, "file_no": 2, "title": 3}


def test_normalize_columns_accepts_none():
    assert sheet._normalize_columns(None) == {}


# ---------------------------------------------------------------- read_sheet_xlsx


def test_read_customer_template_header_detected(sheet_file):
    path = sheet_file(CUSTOMER_GRID)
    rows = read_sheet_xlsx(path)
    assert len(rows) == 4
    assert rows[0]["volume_no"] == "001-002-0001"
    assert rows[0]["file_no"] == "001-002-0001-001"
    assert rows[0]["page_spec"] == "1"      # 数值单元格去掉 .0
    assert rows[0]["title"] == "题名1"
    assert rows[0]["extra"] == "文件1"
    assert rows[1]["page_spec"] == "4-10"   # 文本区间原样保留
    assert rows[0]["start"] == 0 and rows[0]["idx"] == 0


def test_read_skips_page_count_column_as_page_spec(sheet_file):
    # 「页数」在「页号」右边，若被当成页号会读到 3/7/2…
    rows = read_sheet_xlsx(sheet_file(CUSTOMER_GRID))
    assert [r["page_spec"] for r in rows] == ["1", "4-10", "1", "3"]


def test_read_traditional_chinese_header(sheet_file):
    # _TRAD_MAP 覆盖 頁/檔/題/號/個/數/備/註
    grid = [["案卷號", "件號", "頁號", "題名", "備註"],
            ["A", "A-1", "1", "题一", "注"]]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert rows == [{"idx": 0, "volume_no": "A", "file_no": "A-1", "page_spec": "1",
                     "title": "题一", "extra": "注", "start": 0, "end": 0, "pages": 0,
                     "issues": [], "g_start": 0, "g_end": 0}]


def test_read_traditional_header_with_ji_character(sheet_file):
    """RESULTS.md P2：`_TRAD_MAP` 缺 級→级，繁体「文件級檔號」识别不出来。

    其余表头字段能识别（4 个 ≥ 阈值 2），所以不退化到位置映射，但 file_no 整列
    读成空串 —— 按件号命名的模板（``{file_no}_{title}``）会退化成只有题名，
    分件合并的任务行也会变成「件001」。
    """
    grid = [["案卷級檔號", "文件級檔號", "頁號", "題名", "備註"],
            ["A", "A-1", "1", "题一", "注"]]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert len(rows) == 1
    assert rows[0]["volume_no"] == "A" and rows[0]["page_spec"] == "1"
    assert rows[0]["file_no"] == "A-1"


def test_read_positional_when_header_unrecognisable(sheet_file):
    grid = [["V1", "F1", "1", "关于××的通知", "文件甲"],
            ["V1", "F2", "4", "××工作报告", "文件乙"]]
    rows = read_sheet_xlsx(sheet_file(grid))
    # 前 5 行识别不到 ≥2 个字段 → 退化为 A–E 位置映射，首行即数据
    assert [r["file_no"] for r in rows] == ["F1", "F2"]
    assert [r["page_spec"] for r in rows] == ["1", "4"]
    assert rows[0]["volume_no"] == "V1" and rows[0]["title"] == "关于××的通知"
    assert rows[0]["extra"] == "文件甲"


def test_read_headerless_first_row_with_title_keywords_is_data(sheet_file):
    """P3（已修）：无表头时，首行「题名/备注」字样不再被误判为表头。

    真表头必须能定位到 页号/案卷级档号/文件级档号 之一；只有「题名+备注」的行
    是数据，按 A–E 位置映射读入，不能静默丢一行。
    """
    grid = [["V1", "F1", "1", "题名一", "备注一"],
            ["V1", "F2", "4", "题名二", "备注二"]]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert len(rows) == 2
    assert rows[0]["file_no"] == "F1"
    assert rows[0]["title"] == "题名一"
    assert rows[1]["page_spec"] == "4"


def test_read_columns_1based_override_shuffled_order(sheet_file):
    # 客户模板列顺序被打乱：页号在第 1 列、自定义在第 3 列…
    grid = [["页号", "题名", "自定义", "案卷级档号", "文件级档号"],
            ["1", "题一", "注一", "V1", "F1"],
            ["5", "题二", "注二", "V1", "F2"]]
    rows = read_sheet_xlsx(sheet_file(grid), columns={
        "volume_no": 4, "file_no": 5, "page_spec": 1, "title": 2, "extra": 3,
    })
    assert [r["page_spec"] for r in rows] == ["1", "5"]
    assert rows[0]["volume_no"] == "V1" and rows[0]["file_no"] == "F1"
    assert rows[0]["title"] == "题一" and rows[0]["extra"] == "注一"


def test_read_columns_zero_falls_back_to_header_detection(sheet_file):
    rows = read_sheet_xlsx(sheet_file(CUSTOMER_GRID),
                           columns={"volume_no": 0, "file_no": 0, "page_spec": 0})
    assert rows[0]["file_no"] == "001-002-0001-001"
    assert len(rows) == 4


def test_read_columns_ignore_unknown_fields(sheet_file):
    rows = read_sheet_xlsx(sheet_file(CUSTOMER_GRID), columns={"bogus": 1, "volume_col": 2})
    # 非 POSITIONAL_FIELDS 的键被忽略（volume_col 不是后端字段名），仍走表头识别
    assert rows[0]["volume_no"] == "001-002-0001"


def test_read_skips_blank_rows(sheet_file):
    grid = [HEADER,
            ["V1", "F1", 1, "题一", "", 1],
            [None, None, None, None, None, None],
            ["   ", "", "", "", "", ""],
            ["V1", "F2", 2, "题二", "", 1]]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert [r["file_no"] for r in rows] == ["F1", "F2"]


def test_read_cell_types_converted(sheet_file):
    grid = [HEADER,
            ["V1", "F1", 7, date(2020, 1, 2), "", 1],
            ["V1", "F2", 8.5, datetime(2021, 3, 4, 5, 6), "", 1]]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert rows[0]["page_spec"] == "7"
    assert rows[0]["title"] == "2020-01-02"
    assert rows[1]["page_spec"] == "8.5"
    assert rows[1]["title"] == "2021-03-04 05:06:00"


def test_read_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_sheet_xlsx(tmp_path / "nope.xlsx")


def test_read_empty_workbook_returns_empty_list(tmp_path):
    path = write_grid_xlsx(tmp_path / "empty.xlsx", [])
    assert read_sheet_xlsx(path) == []


def test_read_header_beyond_first_five_rows_is_found(sheet_file):
    """P3（已修）：表头在前 12 行内都能认出来（原先只扫 5 行，说明行一多就整表错位）。"""
    grid = [[f"说明{i}"] * 6 for i in range(6)] + [HEADER] + [
        ["V1", "F1", 1, "题一", "", 1]
    ]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert len(rows) == 1, f"说明行应被跳过，实际读到 {len(rows)} 行"
    assert rows[0]["volume_no"] == "V1" and rows[0]["file_no"] == "F1"
    assert rows[0]["page_spec"] == "1" and rows[0]["title"] == "题一"


def test_read_partial_header_keeps_unmapped_fields_empty(sheet_file):
    grid = [["页号", "题名"], [1, "题一"], [4, "题二"]]
    rows = read_sheet_xlsx(sheet_file(grid))
    assert [r["page_spec"] for r in rows] == ["1", "4"]
    assert [r["title"] for r in rows] == ["题一", "题二"]
    assert rows[0]["volume_no"] == "" and rows[0]["file_no"] == ""


def test_generic_header_requires_explicit_mapping(sheet_file):
    grid = [["列1", "列2", "列3", "列4", "列5"], ["V1", "F1", "1", "题一", ""]]
    with pytest.raises(sheet.AmbiguousColumnsError, match="页号列"):
        read_sheet_xlsx(sheet_file(grid))


def test_headerless_volume_and_remark_keywords_never_drop_rows(sheet_file):
    grid = [["案卷01", "F1", "1-2", "会议记录", "备注一"],
            ["案卷01", "F2", "3-4", "文件标题", "备注二"]]
    parsed = read_sheet_xlsx(sheet_file(grid))
    assert [(row["file_no"], row["page_spec"]) for row in parsed] == [("F1", "1-2"), ("F2", "3-4")]


def test_read_generic_column_label_header_skipped_when_columns_given(sheet_file):
    # 给了列位置时 _looks_like_header 会补判首行是表头（参考软件列位置模式的行为）
    grid = [["列1", "列2", "列3", "列4", "列5"],
            ["V1", "F1", "1", "题一", ""]]
    rows = read_sheet_xlsx(sheet_file(grid), columns={
        "volume_no": 1, "file_no": 2, "page_spec": 3, "title": 4, "extra": 5,
    })
    assert len(rows) == 1
    assert rows[0]["volume_no"] == "V1" and rows[0]["page_spec"] == "1"


# ---------------------------------------------------------------- write_sheet_xlsx


def test_write_sheet_columns_layout(tmp_path):
    out = write_sheet_xlsx(sheet_rows(("F1", "1-3", "题一")), tmp_path / "a.xlsx",
                           total_pages=3, columns="sheet")
    wb = load_workbook(str(out))
    try:
        ws = wb[wb.sheetnames[0]]
        assert ws.title == "分件表"
        assert [c.value for c in ws[1]] == ["案卷级档号", "文件级档号", "页号", "题名", "自定义", "页数"]
        row = [ws.cell(row=2, column=i).value for i in range(1, 7)]
        assert row == ["V1", "F1", "1-3", "题一", None, 3]  # 空串在 xlsx 里落为 None
        assert ws.freeze_panes == "A2"
        assert ws["A1"].font.bold is True
        assert ws.column_dimensions["A"].width == 18
        assert ws["F2"].alignment.horizontal == "center"
        assert ws["D2"].alignment.horizontal == "left"
    finally:
        wb.close()


def test_write_catalog_columns_layout_and_sequence(tmp_path):
    rows = sheet_rows(("F1", "1-3", "题一"), ("F2", "4-6", "题二"))
    out = write_sheet_xlsx(rows, tmp_path / "c.xlsx", total_pages=6, columns="catalog")
    wb = load_workbook(str(out))
    try:
        ws = wb[wb.sheetnames[0]]
        assert ws.title == "卷内目录"
        assert [c.value for c in ws[1]] == ["序号", "案卷级档号", "文件级档号", "题名", "页号", "页数", "备注"]
        assert [ws.cell(row=r, column=1).value for r in (2, 3)] == [1, 2]
        assert ws.cell(row=2, column=4).value == "题一"
        assert ws.cell(row=2, column=5).value == "1-3"
        assert ws.cell(row=2, column=6).value == 3
    finally:
        wb.close()


def test_write_roundtrip_sheet_matches_resolve(tmp_path):
    raw = [sheet_row(file_no=f"F{i}", page_spec=p, title=f"题{i}")
           for i, p in enumerate(["1", "4", "8"], 1)]
    before = resolve_rows(raw, 10)
    out = write_sheet_xlsx(raw, tmp_path / "rt.xlsx", total_pages=10, columns="sheet")
    after = resolve_rows(read_sheet_xlsx(out), 10)
    assert [(r["start"], r["end"], r["pages"]) for r in before["rows"]] == \
           [(r["start"], r["end"], r["pages"]) for r in after["rows"]]


def test_write_roundtrip_catalog_matches_resolve(tmp_path):
    raw = sheet_rows(("F1", "1", "题一"), ("F2", "4-6", "题二"))
    before = resolve_rows(raw, 6)
    out = write_sheet_xlsx(raw, tmp_path / "rt2.xlsx", total_pages=6, columns="catalog")
    after = resolve_rows(read_sheet_xlsx(out), 6)
    assert [(r["g_start"], r["g_end"]) for r in before["rows"]] == \
           [(r["g_start"], r["g_end"]) for r in after["rows"]]
    # 目录导出的「备注」列要能回读到 extra
    assert read_sheet_xlsx(out)[0]["extra"] == ""


def test_write_without_total_keeps_original_page_spec(tmp_path):
    out = write_sheet_xlsx([sheet_row(file_no="F1", page_spec="4-10", title="题")],
                           tmp_path / "raw.xlsx", total_pages=0, columns="sheet")
    assert read_xlsx_rows(out)[0]["页号"] == "4-10"


def test_write_resolves_before_writing(tmp_path):
    out = write_sheet_xlsx([sheet_row(file_no="F1", page_spec="1", title="题")],
                           tmp_path / "resolved.xlsx", total_pages=9, columns="sheet")
    row = read_xlsx_rows(out)[0]
    assert row["页号"] == "1-9" and row["页数"] == 9


def test_single_page_export_roundtrips_as_closed_interval(tmp_path):
    raw = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="单页")]
    out = write_sheet_xlsx(raw, tmp_path / "single.xlsx", total_pages=1, columns="sheet")
    parsed = read_sheet_xlsx(out)
    assert parsed[0]["page_spec"] == "1-1"
    from app.core.declared import derive_declared_volumes
    plan = derive_declared_volumes(parsed, ["V1"], "volume")
    assert plan["ok"] and plan["volumes"][0]["declared_pages"] == 1


def test_existing_single_value_input_is_still_accepted_by_resolver(tmp_path):
    # 旧用户表的单值格式保留：末件标量仍是待实测，而不是被当成非法格式。
    from app.core.declared import derive_declared_volumes
    plan = derive_declared_volumes(
        [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="旧格式")], ["V1"], "volume"
    )
    assert not plan["ok"]
    assert "末件页号未写成闭区间" in plan["volumes"][0]["reason"]


def test_write_does_not_mutate_input(tmp_path):
    raw = [sheet_row(file_no="F1", page_spec="1", title="题")]
    write_sheet_xlsx(raw, tmp_path / "keep.xlsx", total_pages=5, columns="sheet")
    assert "start" not in raw[0]
    obj = SheetRow(file_no="F2", page_spec="1", title="题")
    write_sheet_xlsx([obj], tmp_path / "keep2.xlsx", total_pages=5, columns="sheet")
    assert (obj.start, obj.end) == (0, 0)


def test_write_creates_parent_directory(tmp_path):
    target = tmp_path / "deep" / "deeper" / "x.xlsx"
    assert not target.parent.exists()
    write_sheet_xlsx([], target)
    assert target.is_file()


def test_write_rejects_unknown_columns_mode(tmp_path):
    with pytest.raises(ValueError):
        write_sheet_xlsx([], tmp_path / "bad.xlsx", columns="whatever")


def test_write_empty_rows_produces_header_only(tmp_path):
    out = write_sheet_xlsx([], tmp_path / "empty.xlsx", columns="sheet")
    grid = [list(r) for r in _iter_grid(out)]
    assert grid[0][:3] == ["案卷级档号", "文件级档号", "页号"]
    assert all(all(v is None for v in row) for row in grid[1:])


def _iter_grid(path):
    wb = load_workbook(str(path))
    try:
        ws = wb[wb.sheetnames[0]]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
