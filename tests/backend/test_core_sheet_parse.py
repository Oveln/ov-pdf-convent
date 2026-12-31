"""``app.core.sheet`` 页号解析 / 区间回填 / 问题码 / 覆盖统计（纯函数，无 IO）。"""
from __future__ import annotations

import pytest

from _helpers import sheet_row, sheet_rows
from app.core import sheet
from app.core.sheet import (
    ISSUE_DUP_FILE_NO,
    ISSUE_EMPTY_TITLE,
    ISSUE_END_GT_TOTAL,
    ISSUE_END_LT_START,
    ISSUE_OVERLAP,
    ISSUE_PAGE_SPEC_UNPARSED,
    ISSUE_START_GT_TOTAL,
    ISSUE_START_LT_1,
    MODE_GLOBAL,
    MODE_VOLUME,
    SheetRow,
    format_page_span,
    parse_page_spec,
    resolve_rows,
)

# 客户模板（12 行 / 3 卷 / 40 页）：与 docs/设计/分件合并设计.md §1.3 的验收数据一致
TEMPLATE = (
    sheet_rows(("001-002-0001-001", "1", "题名1"), ("001-002-0001-002", "4-10", "题名2"),
               volume_no="001-002-0001")
    + sheet_rows(("001-002-0002-001", "1", "题名3"), ("001-002-0002-002", "3", "题名4"),
                 ("001-002-0002-003", "5", "题名5"), ("001-002-0002-004", "10", "题名6"),
                 ("001-002-0002-005", "12", "题名7"), ("001-002-0002-006", "14", "题名8"),
                 volume_no="001-002-0002")
    + sheet_rows(("001-002-0003-001", "1", "题名9"), ("001-002-0003-002", "4", "题名10"),
                 ("001-002-0003-003", "5", "题名11"), ("001-002-0003-004", "7-15", "题名12"),
                 volume_no="001-002-0003")
)

TEMPLATE_SPANS = [
    (1, 3, 3, 1, 3), (4, 10, 7, 4, 10),
    (1, 2, 2, 11, 12), (3, 4, 2, 13, 14), (5, 9, 5, 15, 19),
    (10, 11, 2, 20, 21), (12, 13, 2, 22, 23), (14, 15, 2, 24, 25),
    (1, 3, 3, 26, 28), (4, 4, 1, 29, 29), (5, 6, 2, 30, 31), (7, 15, 9, 32, 40),
]


def spans(result: dict) -> list[tuple[int, int, int, int, int]]:
    return [(r["start"], r["end"], r["pages"], r["g_start"], r["g_end"]) for r in result["rows"]]


# ---------------------------------------------------------------- parse_page_spec


@pytest.mark.parametrize("text,expected", [
    ("4", (4, None)),
    ("4-10", (4, 10)),
    ("4–10", (4, 10)),          # en dash
    ("4—10", (4, 10)),          # em dash
    ("4~10", (4, 10)),
    ("4～10", (4, 10)),          # 全角波浪号（NFKC）
    ("4至10", (4, 10)),
    ("4到10", (4, 10)),
    ("４－１０", (4, 10)),        # 全角数字 + 全角连字符
    (" 4 - 10 ", (4, 10)),
    ("第4页至第10页", (4, 10)),
    ("P4-P10", (4, 10)),
    ("p4-p10", (4, 10)),
    ("7-15页", (7, 15)),
    ("共10页", (10, None)),
    ("0", (0, None)),
    (4, (4, None)),              # xlsx 数值单元格（int）
])
def test_parse_page_spec_supported_forms(text, expected):
    assert parse_page_spec(text) == expected


@pytest.mark.parametrize("text", ["abc", "", None, "   ", "1,2,3", "1-2-3", "4.5", "第一章", "页"])
def test_parse_page_spec_unparsable_returns_none_pair(text):
    assert parse_page_spec(text) == (None, None)


def test_format_page_span_always_writes_closed_intervals():
    assert format_page_span(4, 4) == "4-4"
    assert format_page_span(4, 10) == "4-10"


def test_format_page_span_falls_back_when_invalid():
    assert format_page_span(0, 0, fallback="原始") == "原始"
    assert format_page_span(10, 4, fallback="4-10") == "4-10"


# ---------------------------------------------------------------- 模式判定


def test_auto_mode_detects_global_for_increasing_starts():
    res = resolve_rows(sheet_rows(("F1", "1", "一"), ("F2", "4", "二"), ("F3", "8", "三")), 10)
    assert res["mode"] == MODE_GLOBAL


def test_auto_mode_detects_volume_when_start_goes_backwards():
    rows = sheet_rows(("F1", "1", "一"), ("F2", "5", "二"), volume_no="V1")
    rows += sheet_rows(("F3", "1", "三"), ("F4", "2", "四"), volume_no="V2")
    assert resolve_rows(rows, 10)["mode"] == MODE_VOLUME


def test_explicit_mode_is_respected_even_when_auto_would_differ():
    rows = sheet_rows(("F1", "5", "一"), ("F2", "2", "二"))
    res = resolve_rows(rows, 10, mode=MODE_GLOBAL)
    assert res["mode"] == MODE_GLOBAL
    assert res["rows"][0]["end"] == 1        # 下一条 start − 1
    assert res["rows"][1]["end"] == 10       # 末条 = total_pages


def test_unknown_mode_raises_value_error():
    with pytest.raises(ValueError):
        resolve_rows([], 10, mode="bogus")


def test_mode_auto_constant_accepts_uppercase():
    res = resolve_rows(sheet_rows(("F1", "1", "一")), 3, mode="AUTO")
    assert res["mode"] == MODE_GLOBAL


# ---------------------------------------------------------------- global 模式


def test_global_mode_single_value_end_from_next_start():
    res = resolve_rows(sheet_rows(("F1", "1", "一"), ("F2", "4", "二"), ("F3", "8", "三")), 10)
    # 单值 end = 下一条 start − 1：1-3 / 4-7 / 8-10（末条用 total_pages）
    assert spans(res) == [(1, 3, 3, 1, 3), (4, 7, 4, 4, 7), (8, 10, 3, 8, 10)]


def test_resolve_rows_normalizes_numeric_page_spec_from_json():
    # 前端行内编辑可能把页号传成数字：SheetRow.from_dict 先做文本归一化
    res = resolve_rows([{"file_no": "F1", "page_spec": 4.0, "title": "一"}], 10)
    assert res["rows"][0]["page_spec"] == "4"
    assert res["rows"][0]["start"] == 4


def test_global_mode_explicit_end_kept_as_is():
    res = resolve_rows(sheet_rows(("F1", "1-5", "一"), ("F2", "7-9", "二")), 12)
    assert spans(res) == [(1, 5, 5, 1, 5), (7, 9, 3, 7, 9)]


def test_global_mode_total_zero_last_row_ends_at_start():
    res = resolve_rows(sheet_rows(("F1", "1", "一"), ("F2", "6", "二")), 0)
    # 没有 total 时末条退化为「起始页 = 终止页」，不臆造长度
    assert spans(res) == [(1, 5, 5, 1, 5), (6, 6, 1, 6, 6)]
    assert res["total_pages"] == 0


# ---------------------------------------------------------------- volume 模式（客户模板）


def test_customer_template_volume_spans():
    res = resolve_rows(TEMPLATE, 40)
    assert res["mode"] == MODE_VOLUME
    assert res["total_pages"] == 40
    assert len(res["rows"]) == 12
    assert spans(res) == TEMPLATE_SPANS


def test_customer_template_is_fully_covered_and_ok():
    res = resolve_rows(TEMPLATE, 40)
    assert res["covered_pages"] == 40
    assert res["uncovered"] == []
    assert res["overlaps"] == []
    assert res["ok"] is True
    assert all(r["issues"] == [] for r in res["rows"])


def test_customer_template_global_pages_are_contiguous_per_volume():
    res = resolve_rows(TEMPLATE, 40)
    vols = {}
    for r in res["rows"]:
        vols.setdefault(r["volume_no"], []).append(r)
    assert list(vols) == ["001-002-0001", "001-002-0002", "001-002-0003"]
    assert [len(v) for v in vols.values()] == [2, 6, 4]
    for items in vols.values():
        for a, b in zip(items, items[1:]):
            assert a["g_end"] + 1 == b["g_start"]
    assert res["rows"][-1]["g_end"] == 40


def test_volume_explicit_last_end_defines_volume_pages():
    rows = sheet_rows(("F1", "1", "一"), ("F2", "4-10", "二"), volume_no="V1")
    rows += sheet_rows(("F3", "1-5", "三"), volume_no="V2")
    res = resolve_rows(rows, 15)
    assert spans(res) == [(1, 3, 3, 1, 3), (4, 10, 7, 4, 10), (1, 5, 5, 11, 15)]
    assert res["covered_pages"] == 15
    assert res["ok"] is True


def test_volume_multiple_unknown_volumes_allocate_remainder_by_need():
    rows = sheet_rows(("A1", "1", "a1"), ("A2", "6", "a2"), volume_no="A")
    rows += sheet_rows(("B1", "1", "b1"), ("B2", "5", "b2"), volume_no="B")
    res = resolve_rows(rows, 20)
    # 余量 20 按最小需求 6:5 分配 → 卷 A 11 页 / 卷 B 9 页
    assert spans(res) == [
        (1, 5, 5, 1, 5), (6, 11, 6, 6, 11),
        (1, 4, 4, 12, 15), (5, 9, 5, 16, 20),
    ]
    assert res["covered_pages"] == 20
    assert res["ok"] is True


def test_volume_single_unknown_volume_overflow_flags_start_gt_total():
    rows = sheet_rows(("F1", "1", "一"), ("F2", "9", "二"), volume_no="V1")
    # 只一卷且起点递增 → auto 会判 global，这里显式指定 volume 走「卷页数按需分配」分支
    res = resolve_rows(rows, 5, mode=MODE_VOLUME)
    # 卷内页数按最小需求压到 9，但页流只有 5 页 → 必须报出来，不能静默截断
    assert res["rows"][1]["start"] == 9
    assert ISSUE_START_GT_TOTAL in res["rows"][1]["issues"]
    assert ISSUE_END_GT_TOTAL in res["rows"][1]["issues"]
    assert res["ok"] is False


def test_volume_total_zero_uses_min_needs():
    rows = sheet_rows(("F1", "1", "一"), ("F2", "4", "二"), volume_no="V1")
    res = resolve_rows(rows, 0)
    assert spans(res) == [(1, 3, 3, 1, 3), (4, 4, 1, 4, 4)]
    assert res["uncovered"] == []          # total 未知时不报空洞


def test_volume_non_consecutive_same_volume_splits_into_two_runs():
    rows = sheet_rows(("F1", "1", "一"), volume_no="V1")
    rows += sheet_rows(("F2", "1", "二"), volume_no="V2")
    rows += sheet_rows(("F3", "2", "三"), volume_no="V1")
    # 起点 1→1→2 不递减，auto 会判 global；显式 volume 才走「连续相同档号 = 一卷」
    res = resolve_rows(rows, 6, mode=MODE_VOLUME)
    assert spans(res) == [(1, 2, 2, 1, 2), (1, 1, 1, 3, 3), (2, 3, 2, 5, 6)]


# ---------------------------------------------------------------- 问题码


def test_issue_start_lt_1():
    res = resolve_rows(sheet_rows(("F1", "0", "一"), ("F2", "3", "二")), 5)
    assert ISSUE_START_LT_1 in res["rows"][0]["issues"]
    assert res["ok"] is False


def test_issue_start_gt_total_global():
    res = resolve_rows(sheet_rows(("F1", "9-10", "一")), 5)
    issues = res["rows"][0]["issues"]
    assert ISSUE_START_GT_TOTAL in issues and ISSUE_END_GT_TOTAL in issues


def test_issue_end_lt_start():
    res = resolve_rows(sheet_rows(("F1", "7-3", "一")), 10)
    issues = res["rows"][0]["issues"]
    assert ISSUE_END_LT_START in issues
    assert res["rows"][0]["pages"] == 0


def test_issue_end_gt_total_global():
    res = resolve_rows(sheet_rows(("F1", "8-12", "一")), 10)
    assert ISSUE_END_GT_TOTAL in res["rows"][0]["issues"]


def test_issue_dup_file_no_marks_every_duplicate():
    rows = sheet_rows(("F1", "1", "一"), ("F1", "2", "二"))
    res = resolve_rows(rows, 4)
    assert all(ISSUE_DUP_FILE_NO in r["issues"] for r in res["rows"])


def test_issue_empty_title():
    res = resolve_rows([sheet_row(file_no="F1", page_spec="1", title="")], 3)
    assert ISSUE_EMPTY_TITLE in res["rows"][0]["issues"]


# ---------------------------------------------------------------- ok 只由阻塞项决定


def test_ok_ignores_empty_title_all_rows_large_table():
    """真实规模回归：6854 行题名全空、页号自洽 → ok=True，empty_title 只进 advisories。"""
    n = 6854
    rows = [sheet_row(file_no=f"F{i}", page_spec=str(i), title="") for i in range(1, n + 1)]
    res = resolve_rows(rows, n)
    assert res["ok"] is True
    assert res["blocking_issues"] == []
    assert res["advisories"] == [ISSUE_EMPTY_TITLE]
    for r in res["rows"]:
        assert ISSUE_EMPTY_TITLE in r["issues"]  # 行级语义不变，前端仍显示「题名为空」


def test_ok_false_on_real_overlap_and_blocking_fields():
    """存在真重叠 → ok=False；blocking_issues / advisories 正确区分。"""
    rows = sheet_rows(("F1", "1-3", "一"), ("F2", "3-5", ""), ("F3", "6", "三"))
    res = resolve_rows(rows, 6)
    assert res["overlaps"] == [[3, 3]]
    assert res["ok"] is False
    assert res["blocking_issues"] == [ISSUE_OVERLAP]
    assert res["advisories"] == [ISSUE_EMPTY_TITLE]


def test_ok_false_when_no_rows_or_zero_total():
    assert resolve_rows([], 5)["ok"] is False
    assert resolve_rows([sheet_row(file_no="F1", page_spec="1", title="一")], 0)["ok"] is False


def test_issue_page_spec_unparsed_zeroes_numbers():
    res = resolve_rows([sheet_row(file_no="F1", page_spec="abc", title="一")], 5)
    row = res["rows"][0]
    assert ISSUE_PAGE_SPEC_UNPARSED in row["issues"]
    assert (row["start"], row["end"], row["pages"], row["g_start"], row["g_end"]) == (0, 0, 0, 0, 0)


# ---------------------------------------------------------------- 覆盖 / 空洞 / 重叠


def test_overlap_detected_and_rows_flagged():
    rows = sheet_rows(("F1", "1-5", "一"), ("F2", "4-8", "二"))
    res = resolve_rows(rows, 10)
    assert res["overlaps"] == [[4, 5]]
    assert all(ISSUE_OVERLAP in r["issues"] for r in res["rows"])
    assert res["covered_pages"] == 8
    assert res["uncovered"] == [[9, 10]]
    assert res["ok"] is False


def test_gap_detected_without_overlap():
    res = resolve_rows(sheet_rows(("F1", "1-3", "一"), ("F2", "7-8", "二")), 10)
    assert res["uncovered"] == [[4, 6], [9, 10]]
    assert res["overlaps"] == []
    assert res["covered_pages"] == 5
    assert res["ok"] is False


def test_covered_pages_never_exceeds_total():
    rows = sheet_rows(("F1", "1-8", "一"), ("F2", "9-15", "二"))
    res = resolve_rows(rows, 10)
    assert res["covered_pages"] == 10
    assert res["overlaps"] == []


def test_empty_rows_with_total_reports_full_gap():
    res = resolve_rows([], 10)
    assert res["rows"] == []
    assert res["covered_pages"] == 0
    assert res["uncovered"] == [[1, 10]]
    assert res["ok"] is False


def test_total_pages_negative_is_clamped_to_zero():
    res = resolve_rows(sheet_rows(("F1", "1", "一")), -5)
    assert res["total_pages"] == 0
    assert res["uncovered"] == []


# ---------------------------------------------------------------- SheetRow


def test_sheet_row_roundtrip_keys():
    row = SheetRow(idx=2, volume_no="V", file_no="F", page_spec="1-2", title="T",
                   extra="E", start=1, end=2, pages=2, issues=[ISSUE_OVERLAP], g_start=5, g_end=6)
    d = row.to_dict()
    assert set(d) == {"idx", "volume_no", "file_no", "page_spec", "title", "extra",
                      "start", "end", "pages", "issues", "g_start", "g_end"}
    again = SheetRow.from_dict(d)
    assert again.to_dict() == d


def test_sheet_row_from_dict_defaults_g_to_start_end():
    row = SheetRow.from_dict({"start": 3, "end": 4, "pages": 2})
    assert (row.g_start, row.g_end) == (3, 4)


def test_sheet_row_from_dict_tolerates_non_mapping():
    row = SheetRow.from_dict(12345)  # type: ignore[arg-type]
    assert row.to_dict()["start"] == 0 and row.title == ""


def test_sheet_row_from_dict_parses_numeric_text():
    row = SheetRow.from_dict({"start": " 7 ", "end": 8.0, "pages": "1"})
    assert (row.start, row.end, row.pages) == (7, 8, 1)


def test_valid_span_flags():
    assert SheetRow(start=1, end=1).valid_span
    assert not SheetRow(start=0, end=3).valid_span
    assert not SheetRow(start=5, end=3).valid_span
    assert SheetRow(g_start=2, g_end=2).valid_g_span
    assert not SheetRow(g_start=0, g_end=2).valid_g_span


def test_resolve_rows_does_not_mutate_input_dicts():
    raw = [sheet_row(file_no="F1", page_spec="1", title="一")]
    resolve_rows(raw, 3)
    assert "start" not in raw[0] and "issues" not in raw[0]


def test_resolve_rows_fills_passed_sheet_row_object_in_place():
    # 契约：传 SheetRow 时回填的是同一个对象（dict 入参才会复制）；写盘前
    # write_sheet_xlsx 会自己复制一份，避免改写调用方。
    row = SheetRow(volume_no="V", file_no="F", page_spec="1", title="一")
    res = resolve_rows([row], 3)
    assert res["rows"][0]["end"] == 3
    assert (row.start, row.end, row.pages) == (1, 3, 3)


# ---------------------------------------------------------------- 内部工具（回归保护）


def test_sweep_pressure_counts_overlaps():
    assert sheet._sweep([(1, 5), (1, 5)]) == [(1, 5, 2)]
    assert sheet._sweep([(1, 3), (5, 6)]) == [(1, 3, 1), (5, 6, 1)]


def test_merge_adjacent_joins_touching_ranges():
    assert sheet._merge_adjacent([(1, 3), (4, 10)]) == [[1, 10]]
    assert sheet._merge_adjacent([(1, 3), (5, 6)]) == [[1, 3], [5, 6]]


def test_gaps_inside_base_range():
    assert sheet._gaps((1, 10), [[1, 3], [7, 8]]) == [[4, 6], [9, 10]]


def test_allocate_never_below_minimum_need():
    shares = sheet._allocate(20, [6, 5])
    assert shares == [11, 9]
    assert sum(shares) == 20


def test_detect_mode_ignores_unparsable_rows():
    assert sheet._detect_mode([None, 3, None, 5]) == MODE_GLOBAL
    assert sheet._detect_mode([5, None, 3]) == MODE_VOLUME
