"""目录扫描 / 页流清单 / 分件表端点（真发 HTTP 到 8010）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from _helpers import read_xlsx_grid, sheet_row
from app.core import sheet as sheetmod

pytestmark = pytest.mark.usefixtures("live")


def _xlsx_from_response(resp, tmp_path: Path, name: str = "r.xlsx") -> list[list]:
    assert resp.status_code == 200, resp.text[:300]
    path = tmp_path / name
    path.write_bytes(resp.content)
    return read_xlsx_grid(path)


# ---------------------------------------------------------------- /api/scan


@pytest.mark.parametrize("body,needle", [
    ({}, "folder 不能为空"),
    ({"folder": "   "}, "folder 不能为空"),
])
def test_scan_missing_folder_400(api, live, body, needle):
    r = api.post(f"{live}/api/scan", json=body, timeout=10)
    assert r.status_code == 400 and needle in r.json()["detail"]


def test_scan_nonexistent_folder_400(api, live, tmp_path):
    r = api.post(f"{live}/api/scan", json={"folder": str(tmp_path / "nope")}, timeout=10)
    assert r.status_code == 400 and "目录不存在" in r.json()["detail"]


def test_scan_file_path_400(api, live, sample_png):
    r = api.post(f"{live}/api/scan", json={"folder": str(sample_png)}, timeout=10)
    detail = r.json()["detail"]
    assert r.status_code == 400 and "这不是文件夹" in detail
    assert "本次没有扫描，清单未更新" in detail and "请" in detail


def test_scan_empty_folder_returns_empty_page_stream(api, live, tmp_path):
    empty = tmp_path / "空目录"
    empty.mkdir()
    r = api.post(f"{live}/api/scan", json={"folder": str(empty)}, timeout=10)
    assert r.status_code == 200
    data = r.json()
    assert data["files"] == [] and data["total_pages"] == 0 and data["folders"] == []


def test_scan_archive_folder(api, live, archive_dir):
    r = api.post(f"{live}/api/scan", json={"folder": str(archive_dir)}, timeout=30)
    assert r.status_code == 200
    data = r.json()
    assert len(data["files"]) == 40
    assert data["total_pages"] == 40
    assert data["files"][0]["name"] == "scan_001.png"
    assert data["files"][0]["kind"] == "png"
    assert data["folders"][0]["name"] == "archive"
    assert data["folders"][0]["files"] == 40
    assert Path(data["folder"]).name == "archive"


def test_scan_non_recursive(api, live, samples_dir):
    r = api.post(f"{live}/api/scan", json={"folder": str(samples_dir), "recursive": False},
                 timeout=30)
    assert r.status_code == 200
    names = [f["name"] for f in r.json()["files"]]
    assert "sample1.png" in names and "sample_multi.tiff" in names
    assert all("archive" not in n for n in names)
    assert len(names) == 4


# ---------------------------------------------------------------- /api/scan/export


def test_scan_export_fills_cumulative_pages(api, live, tmp_path):
    body = {"files": [
        {"name": "a.png", "kind": "png", "pages": 2, "size": 2048},
        {"name": "b.tiff", "kind": "tiff", "pages": 3, "size": 0},
        {"name": "c.png", "kind": "png", "pages": 0, "size": 0},
    ], "filename": "页流/清单.xlsx"}
    r = api.post(f"{live}/api/scan/export", json=body, timeout=20)
    assert "spreadsheetml" in r.headers["content-type"]
    # filename 先取 basename（"页流/清单.xlsx" → "清单.xlsx"），再按 RFC 5987 编码
    assert "%E6%B8%85%E5%8D%95.xlsx" in r.headers["content-disposition"]
    grid = _xlsx_from_response(r, tmp_path)
    assert grid[0][:6] == ["序号", "文件名", "类型", "页数", "起始页", "结束页"]
    assert [row[1] for row in grid[1:4]] == ["a.png", "b.tiff", "c.png"]
    assert [row[4] for row in grid[1:4]] == [1, 3, 6]      # 起始页累加
    assert [row[5] for row in grid[1:4]] == [2, 5, 6]      # 页数 0 时起止同为 6
    assert grid[4][0] == "合计" and grid[4][3] == 5


def test_scan_export_empty_files_400(api, live):
    r = api.post(f"{live}/api/scan/export", json={"files": []}, timeout=10)
    assert r.status_code == 400 and "没有可导出" in r.json()["detail"]


def test_scan_export_non_numeric_pages_is_client_error(api, live):
    """RESULTS.md P2：非法 pages 直接抛 ValueError → 500；应是 4xx。"""
    r = api.post(f"{live}/api/scan/export", json={"files": [{"pages": "abc"}]}, timeout=10)
    assert r.status_code == 400, f"服务端返回 {r.status_code}：{r.text[:200]}"


def test_scan_export_non_object_item_is_client_error(api, live):
    r = api.post(f"{live}/api/scan/export", json={"files": [1]}, timeout=10)
    assert r.status_code in (400, 422), f"服务端返回 {r.status_code}：{r.text[:200]}"


# ---------------------------------------------------------------- /api/sheet/validate


def test_sheet_validate_backfills_and_reports_gaps(api, live):
    body = {"rows": [
        sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="一"),
        sheet_row(volume_no="V1", file_no="F2", page_spec="4", title="二"),
    ], "total_pages": 10}
    r = api.post(f"{live}/api/sheet/validate", json=body, timeout=10)
    assert r.status_code == 200
    data = r.json()
    assert data["mode"] == "global"
    assert [row["end"] for row in data["rows"]] == [3, 10]
    assert data["uncovered"] == []
    assert data["covered_pages"] == 10
    assert data["ok"] is True


def test_sheet_validate_reports_overlap(api, live):
    body = {"rows": [
        sheet_row(volume_no="V1", file_no="F1", page_spec="1-5", title="一"),
        sheet_row(volume_no="V1", file_no="F2", page_spec="4-6", title="二"),
    ], "total_pages": 6}
    data = api.post(f"{live}/api/sheet/validate", json=body, timeout=10).json()
    assert data["overlaps"] == [[4, 5]]
    assert data["ok"] is False
    assert all("overlap" in row["issues"] for row in data["rows"])


def test_sheet_validate_missing_body_422(api, live):
    assert api.post(f"{live}/api/sheet/validate", timeout=10).status_code == 422


# ---------------------------------------------------------------- /api/sheet/parse


def test_sheet_parse_roundtrip(api, live, tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1-3", title="题一"),
            sheet_row(volume_no="V1", file_no="F2", page_spec="4-6", title="题二")]
    path = sheetmod.write_sheet_xlsx(rows, tmp_path / "上传.xlsx", total_pages=6, columns="sheet")
    with open(path, "rb") as fh:
        r = api.post(f"{live}/api/sheet/parse",
                     files={"file": ("上传.xlsx", fh, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                     timeout=30)
    assert r.status_code == 200, r.text[:300]
    parsed = r.json()["rows"]
    assert [p["file_no"] for p in parsed] == ["F1", "F2"]
    assert [p["page_spec"] for p in parsed] == ["1-3", "4-6"]
    resolved = sheetmod.resolve_rows(parsed, 6)
    assert resolved["ok"] is True


def test_sheet_parse_garbage_400(api, live):
    r = api.post(f"{live}/api/sheet/parse",
                 files={"file": ("x.xlsx", b"not an xlsx", "application/octet-stream")},
                 timeout=20)
    assert r.status_code == 400
    assert "分件表解析失败" in r.json()["detail"]


# ---------------------------------------------------------------- /api/sheet/export


def test_sheet_export_catalog_columns(api, live, tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1-3", title="题一"),
            sheet_row(volume_no="V1", file_no="F2", page_spec="4-6", title="题二")]
    r = api.post(f"{live}/api/sheet/export",
                 json={"rows": rows, "total_pages": 6, "columns": "catalog",
                       "filename": "卷内目录"}, timeout=20)
    grid = _xlsx_from_response(r, tmp_path)
    assert grid[0][:4] == ["序号", "案卷级档号", "文件级档号", "题名"]
    assert [row[0] for row in grid[1:3]] == [1, 2]
    assert [row[4] for row in grid[1:3]] == ["1-3", "4-6"]


def test_sheet_export_invalid_columns_falls_back_to_sheet(api, live, tmp_path):
    rows = [sheet_row(volume_no="V1", file_no="F1", page_spec="1", title="题一")]
    r = api.post(f"{live}/api/sheet/export",
                 json={"rows": rows, "total_pages": 1, "columns": "bogus"}, timeout=20)
    grid = _xlsx_from_response(r, tmp_path)
    assert grid[0][0] == "案卷级档号"          # 非法 columns → 按分件表列输出


def test_sheet_template_has_three_example_rows(api, live, tmp_path):
    r = api.get(f"{live}/api/sheet/template", timeout=20)
    grid = _xlsx_from_response(r, tmp_path, "模板.xlsx")
    assert grid[0][:5] == ["案卷级档号", "文件级档号", "页号", "题名", "自定义"]
    assert len(grid) == 4                     # 表头 + 3 行示例
    assert grid[1][2] == "1" and grid[2][2] == "4-10"
    assert all(row[3].startswith("示例") for row in grid[1:])


def test_flat_scan_duplicate_names_avoid_existing_suffix_name(tmp_path, monkeypatch):
    from app.api import routes
    source = tmp_path / "flat"
    source.mkdir()
    paths = [source / name for name in ("a.png", "b/a.png", "c/a_2.png")]
    payload = []
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        payload.append({"name": path.name, "path": str(path), "pages": 1,
                        "page_basis": "measured", "size": 1, "rel": path.parent.name if path.parent != source else ""})
    monkeypatch.setattr(routes.fsmod if hasattr(routes, "fsmod") else __import__("app.core.fs", fromlist=["scan_folder"]),
                        "scan_folder", lambda *a, **k: {"folder": str(source), "files": payload, "complete": True})
    entries, _root, meta = routes._scan_entries(str(source), True, page_policy="volume_lazy")
    names = [name for name, _path in entries]
    assert names == ["a.png", "a_3.png", "a_2.png"]
    assert len(meta) == len(entries) == 3
