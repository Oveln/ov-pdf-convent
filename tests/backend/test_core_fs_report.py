"""``app.core.fs``（目录扫描）+ ``app.core.report``（清单 xlsx）。"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from _helpers import read_xlsx_grid
from app.core import fs, report


@pytest.fixture
def tree(tmp_path, sample_png, sample_tiff):
    root = tmp_path / "扫描"
    (root / "sub").mkdir(parents=True)
    for name in ("a10.png", "a2.png", "a1.png"):
        shutil.copy(sample_png, root / name)
    shutil.copy(sample_png, root / "sub" / "b1.png")
    shutil.copy(sample_tiff, root / "sub" / "b2.tiff")
    (root / ".hidden.png").write_bytes((sample_png).read_bytes())
    (root / "~$临时.png").write_bytes((sample_png).read_bytes())
    (root / "说明.txt").write_text("x", encoding="utf-8")
    return root


# ---------------------------------------------------------------- is_supported / relative_of


@pytest.mark.parametrize("name,ok", [("a.PNG", True), ("a.tif", True), ("a.pdf", True),
                                     ("a.docx", False), ("a", False)])
def test_is_supported(name, ok):
    assert fs.is_supported(name) is ok


def test_relative_of_returns_relative_path(tmp_path):
    root = tmp_path
    assert fs.relative_of(root / "a" / "b.png", root) == str(Path("a") / "b.png")
    assert fs.relative_of(Path("D:/other/b.png"), root) == "b.png"
    assert fs.relative_of(root / "x.png", None) == "x.png"


# ---------------------------------------------------------------- scan_folder


def test_scan_folder_recursive_files_sorted_naturally(tree):
    res = fs.scan_folder(tree, recursive=True)
    names = [f["name"] for f in res["files"]]
    # 目录参与排序、数字按值排（a1 < a2 < a10），隐藏/临时/非图像文件被跳过
    assert names == ["a1.png", "a2.png", "a10.png", "b1.png", "b2.tiff"]
    assert res["folder"] == str(tree.resolve())
    assert res["total_pages"] == 1 + 1 + 1 + 1 + 3
    assert all(f["size"] > 0 for f in res["files"])
    assert res["files"][-1]["kind"] == "tiff"
    assert res["files"][-1]["rel"] == str(Path("sub") / "b2.tiff")


def test_scan_folder_non_recursive(tree):
    res = fs.scan_folder(tree, recursive=False)
    assert [f["name"] for f in res["files"]] == ["a1.png", "a2.png", "a10.png"]
    assert res["total_pages"] == 3


def test_scan_folder_groups_by_directory(tree):
    res = fs.scan_folder(tree, recursive=True)
    groups = res["folders"]
    assert [g["name"] for g in groups] == ["扫描", "sub"]
    assert [g["files"] for g in groups] == [3, 2]
    assert [g["pages"] for g in groups] == [3, 4]
    assert groups[1]["rel"] == "sub"


def test_scan_folder_missing_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        fs.scan_folder(tmp_path / "nope")


def test_scan_folder_file_raises_not_a_directory(sample_png):
    with pytest.raises(NotADirectoryError):
        fs.scan_folder(sample_png)


def test_scan_folder_empty_directory(tmp_path):
    res = fs.scan_folder(tmp_path)
    assert res["files"] == [] and res["total_pages"] == 0 and res["folders"] == []


def test_group_by_dir_relative_to_root(tree):
    res = fs.scan_folder(tree, recursive=True)
    groups = fs.group_by_dir(res["files"], tree)
    assert [g["rel"] for g in groups] == ["", "sub"]


def test_group_by_dir_without_root_gives_empty_rel(tree):
    res = fs.scan_folder(tree, recursive=True)
    groups = fs.group_by_dir(res["files"], None)
    assert all(g["rel"] == "" for g in groups)


# ---------------------------------------------------------------- report


def test_write_files_xlsx_structure_and_totals(tmp_path):
    rows = [
        {"name": "a.png", "kind": "png", "pages": 3, "start": 1, "end": 3,
         "size": 2048, "status": "已完成", "outputs": ["a.pdf", "a.tif"]},
        {"name": "b.tiff", "kind": "tiff", "pages": 5, "start": 4, "end": 8,
         "size": 1024, "status": "失败", "outputs": []},
    ]
    out = report.write_files_xlsx(rows, tmp_path / "清单.xlsx", title="页流清单")
    grid = read_xlsx_grid(out)
    # 行数恒为 len(rows) + 2（表头 + 数据 + 合计）
    assert len(grid) == 4
    assert grid[0][:5] == ["序号", "文件名", "类型", "页数", "起始页"]
    assert grid[1][0] == 1 and grid[1][1] == "a.png" and grid[1][2] == "png"
    assert grid[1][3] == 3 and grid[1][4] == 1 and grid[1][5] == 3
    assert grid[1][6] == 2.0                       # 2048 B → 2.0 KB
    assert grid[1][8] == "a.pdf、a.tif"            # 多份输出用、连接
    total = grid[3]
    assert total[0] == "合计" and total[1] == "—"
    assert total[3] == 8                           # 总页数
    assert total[6] == 3.0                         # 总大小 KB
    assert total[4] is None and total[5] is None


def test_write_files_xlsx_invalid_span_uses_placeholder(tmp_path):
    out = report.write_files_xlsx([{"name": "x", "pages": 0, "start": 0, "end": 0}],
                                  tmp_path / "x.xlsx")
    grid = read_xlsx_grid(out)
    assert grid[1][4] == "—" and grid[1][5] == "—"


def test_write_files_xlsx_empty_rows(tmp_path):
    out = report.write_files_xlsx([], tmp_path / "empty.xlsx")
    grid = read_xlsx_grid(out)
    assert len(grid) == 2
    assert grid[1][0] == "合计" and grid[1][3] == 0 and grid[1][6] == 0.0


@pytest.mark.parametrize("title,expected", [
    ("页流清单", "页流清单"),
    ("含/非法:字符[的]标题", "含_非法_字符_的_标题"),
    ("x" * 40, "x" * 31),
    ("", "文件清单"),
])
def test_write_files_xlsx_sheet_title_sanitized(tmp_path, title, expected):
    out = report.write_files_xlsx([], tmp_path / "t.xlsx", title=title)
    from openpyxl import load_workbook

    wb = load_workbook(str(out))
    try:
        assert wb.sheetnames[0] == expected
    finally:
        wb.close()


def test_write_files_xlsx_creates_directories(tmp_path):
    out = report.write_files_xlsx([], tmp_path / "a" / "b" / "c.xlsx")
    assert out.is_file()


def test_write_files_xlsx_tolerates_non_mapping_rows(tmp_path):
    # 非 dict 行被过滤，不让报表因为脏数据崩掉
    out = report.write_files_xlsx([1, "x", {"name": "ok"}], tmp_path / "d.xlsx")  # type: ignore[list-item]
    grid = read_xlsx_grid(out)
    assert len(grid) == 3 and grid[1][1] == "ok"


def test_write_files_xlsx_numeric_text_pages(tmp_path):
    out = report.write_files_xlsx([{"name": "n", "pages": "12", "size": "2048"}],
                                  tmp_path / "num.xlsx")
    grid = read_xlsx_grid(out)
    assert grid[1][3] == 12 and grid[1][6] == 2.0
