"""件数页数汇总导出（任务 16）：两工作表 xlsx + ``POST /api/sheet/summary``。

覆盖用户口径：导入分件表后（还没扫描完 / 还没开始合并）即可导出：

- Sheet 1「案卷汇总」：案卷题名（取案卷级档号）/ 案卷件数 / 案卷页数；
- Sheet 2「文件页数」：文件级档号 / 页数（无效行写原因，不写 0）；
- 全空表 → 400；导出过程不扫描源目录。
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from _helpers import sheet_row
from app.api import routes
from app.core import fs
from app.core.sheet import resolve_rows, write_summary_xlsx

SUMMARY_PATH = "/api/sheet/summary"


def _read_workbook(source: str | Path | bytes) -> tuple[list[list], list[list]]:
    """读汇总 xlsx 的两个工作表 → ``(案卷汇总网格, 文件页数网格)``。"""
    handle = io.BytesIO(source) if isinstance(source, bytes) else str(source)
    wb = load_workbook(handle)
    try:
        assert wb.sheetnames == ["案卷汇总", "文件页数"], wb.sheetnames
        ws1 = wb["案卷汇总"]
        ws2 = wb["文件页数"]
        return (
            [list(r) for r in ws1.iter_rows(values_only=True)],
            [list(r) for r in ws2.iter_rows(values_only=True)],
        )
    finally:
        wb.close()


# ---------------------------------------------------------------- 真实规模（客户表形态）


def test_summary_real_scale_matches_resolve(tmp_path):
    """283 卷 / 6854 行：逐卷件数/页数与 resolve_rows 完全一致，总数正确。"""
    volumes, total_rows = 283, 6854
    base, remainder = divmod(total_rows, volumes)
    rows: list[dict] = []
    for v in range(1, volumes + 1):
        label = f"J·HAGS·4XH-{v:03d}"
        count = base + (1 if v <= remainder else 0)
        for k in range(1, count + 1):
            rows.append(sheet_row(
                volume_no=label,
                file_no=f"{label}-{k:03d}",
                page_spec=str(k),  # 每卷从 1 起算的单值页号（客户表形态）
                title=f"文件{k}",
            ))
    assert len(rows) == total_rows

    out = tmp_path / "分件统计.xlsx"
    write_summary_xlsx(rows, out, total_pages=total_rows)
    grid1, grid2 = _read_workbook(out)

    resolved = resolve_rows(rows, total_rows)["rows"]
    order: list[str] = []
    counts: dict[str, int] = {}
    pages: dict[str, int] = {}
    for row in resolved:
        label = row["volume_no"]
        if label not in counts:
            order.append(label)
            counts[label] = 0
            pages[label] = 0
        if row["pages"] > 0:
            counts[label] += 1
            pages[label] += int(row["pages"])

    assert grid1[0] == ["案卷题名", "案卷件数", "案卷页数"]
    assert len(grid1) == 1 + volumes          # 表头 + 283 卷，无跳过行说明
    assert [tuple(r) for r in grid1[1:]] == [
        (label, counts[label], pages[label]) for label in order
    ]
    assert sum(r[1] for r in grid1[1:]) == total_rows
    assert sum(r[2] for r in grid1[1:]) == total_rows

    assert grid2[0] == ["文件级档号", "页数"]
    assert len(grid2) == 1 + total_rows
    assert all(isinstance(r[1], int) and r[1] >= 1 for r in grid2[1:])
    assert grid2[1][0] == "J·HAGS·4XH-001-001"
    assert [r[1] for r in grid2[1:4]] == [1, 1, 1]
    assert sum(r[1] for r in grid2[1:]) == total_rows


# ---------------------------------------------------------------- 页号无法解析


def test_unparsed_rows_skipped_from_sheet1_with_reason_in_sheet2(tmp_path):
    rows = [
        sheet_row(volume_no="V1", file_no="F1", page_spec="1"),
        sheet_row(volume_no="V1", file_no="F2", page_spec="不是页号"),
        sheet_row(volume_no="V1", file_no="F3", page_spec="4"),
        sheet_row(volume_no="V2", file_no="F4", page_spec="1-2"),
    ]
    out = tmp_path / "skip.xlsx"
    write_summary_xlsx(rows, out, total_pages=6)
    grid1, grid2 = _read_workbook(out)

    # F2 不计入 V1 的件数/页数；V1 = F1(1-3,3 页) + F3(4,1 页)
    assert grid1[:3] == [
        ["案卷题名", "案卷件数", "案卷页数"],
        ["V1", 2, 4],
        ["V2", 1, 2],
    ]
    assert grid1[3][0] == "另有 1 行因页号无法解析被跳过"

    assert grid2[0] == ["文件级档号", "页数"]
    assert [tuple(r) for r in grid2[1:]] == [
        ("F1", 3),
        ("F2", "页号无法解析"),
        ("F3", 1),
        ("F4", 2),
    ]


def test_empty_span_is_not_written_as_zero(tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="5-3")]
    out = tmp_path / "bad-span.xlsx"
    write_summary_xlsx(rows, out, total_pages=5)
    grid1, grid2 = _read_workbook(out)

    assert grid1[1] == ["V1", 0, 0]
    assert grid2[1][1] == "页号区间无效"
    assert grid2[1][1] != 0
    assert grid1[2][0] == "另有 1 行因页号无法解析被跳过"


# ---------------------------------------------------------------- 空表 / 路由


def test_summary_route_registered():
    paths = {getattr(route, "path", "") for route in routes.router.routes}
    assert SUMMARY_PATH in paths


@pytest.mark.parametrize("body", [
    {"rows": [], "total_pages": 0},
    {},
    {"rows": [{"volume_no": "", "file_no": "", "page_spec": "", "title": "", "extra": ""}]},
])
def test_empty_sheet_returns_400_with_four_elements(body):
    with pytest.raises(HTTPException) as ei:
        routes.sheet_summary(body)
    assert ei.value.status_code == 400
    detail = ei.value.detail
    assert "分件表为空" in detail
    assert "本次没有导出" in detail
    assert "请先导入或填写分件表后重试" in detail


def test_summary_does_not_scan_source_directory(monkeypatch):
    """护栏：导出只算表、只写 xlsx；任何对源目录的扫描都会让本用例失败。"""
    def boom(*_args, **_kwargs):
        raise AssertionError("导出件数页数汇总不应扫描源目录")

    monkeypatch.setattr(fs, "scan_folder", boom)
    rows = [
        sheet_row(volume_no="J·HAGS·4XH-41", file_no="F1", page_spec="1"),
        sheet_row(volume_no="J·HAGS·4XH-41", file_no="F2", page_spec="2"),
    ]
    resp = routes.sheet_summary({
        "rows": rows,
        "total_pages": 2,
        "filename": "分件统计.xlsx",
    })
    assert resp.status_code == 200
    grid1, grid2 = _read_workbook(resp.body)
    assert grid1[1] == ["J·HAGS·4XH-41", 2, 2]
    assert [tuple(r) for r in grid2[1:]] == [("F1", 1), ("F2", 1)]
    assert "spreadsheetml" in resp.media_type
