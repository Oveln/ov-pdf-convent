"""页流登记（intake）端点：上传 → 查询 → 导出 → 复用建任务 → 释放。"""
from __future__ import annotations

import json

import pytest

from _helpers import read_xlsx_grid

pytestmark = pytest.mark.usefixtures("live")


def _upload_files(*paths):
    handles = [open(p, "rb") for p in paths]
    multipart = [("files", (p.name, fh, "application/octet-stream"))
                 for p, fh in zip(paths, handles)]
    return handles, multipart


def test_intake_upload_returns_page_stream(api, live, track, sample_png, sample_tiff):
    handles, multipart = _upload_files(sample_png, sample_tiff)
    try:
        r = api.post(f"{live}/api/intake", files=multipart, timeout=60)
    finally:
        for fh in handles:
            fh.close()
    assert r.status_code == 200, r.text[:400]
    data = r.json()
    iid = track.intake(data["intake_id"])
    assert data["total_pages"] == 1 + 3
    assert [f["name"] for f in data["files"]] == ["sample1.png", "sample_multi.tiff"]
    assert [f["pages"] for f in data["files"]] == [1, 3]
    assert data["files"][0]["kind"] == "png" and data["files"][1]["kind"] == "tiff"
    assert data["files"][0]["size"] > 0

    again = api.get(f"{live}/api/intake/{iid}", timeout=20)
    assert again.status_code == 200
    assert again.json() == data


def test_intake_upload_without_files_400(api, live):
    r = api.post(f"{live}/api/intake", timeout=10)
    assert r.status_code == 400 and "没有文件" in r.json()["detail"]


def test_intake_export_page_stream_xlsx(api, live, track, tmp_path, sample_png, sample_tiff):
    handles, multipart = _upload_files(sample_png, sample_tiff)
    try:
        r = api.post(f"{live}/api/intake", files=multipart, timeout=60)
    finally:
        for fh in handles:
            fh.close()
    iid = track.intake(r.json()["intake_id"])

    exp = api.post(f"{live}/api/intake/{iid}/export", timeout=30)
    assert exp.status_code == 200
    assert "spreadsheetml" in exp.headers["content-type"]
    path = tmp_path / "页流清单.xlsx"
    path.write_bytes(exp.content)
    grid = read_xlsx_grid(path)
    assert grid[0][:6] == ["序号", "文件名", "类型", "页数", "起始页", "结束页"]
    assert grid[1][1] == "sample1.png" and grid[1][4] == 1 and grid[1][5] == 1
    assert grid[2][1] == "sample_multi.tiff" and grid[2][4] == 2 and grid[2][5] == 4
    assert grid[3][0] == "合计" and grid[3][3] == 4


def test_intake_create_task_reuses_upload(api, live, track, tmp_path, sample_png):
    handles, multipart = _upload_files(sample_png)
    try:
        r = api.post(f"{live}/api/intake", files=multipart, timeout=60)
    finally:
        for fh in handles:
            fh.close()
    iid = track.intake(r.json()["intake_id"])

    out = tmp_path / "out"
    task = api.post(f"{live}/api/tasks",
                    data={"target": "image2pdf", "intake_id": iid,
                          "options": json.dumps({"output_format": "pdf",
                                                 "auto_rotate": False,
                                                 "output_dir": str(out)})},
                    timeout=60)
    assert task.status_code == 200, task.text[:300]
    tid = track.task(task.json()["task_id"])

    from _helpers import poll

    detail = poll(api, live, tid)
    assert detail["status"] == "done", detail
    assert detail["files"][0]["outputs"] == ["sample1.pdf"]
    assert (out / "sample1.pdf").is_file()


def test_intake_unknown_ids_404(api, live):
    assert api.get(f"{live}/api/intake/deadbeef", timeout=10).status_code == 404
    assert api.delete(f"{live}/api/intake/deadbeef", timeout=10).status_code == 404
    assert api.post(f"{live}/api/intake/deadbeef/export", timeout=10).status_code == 404


def test_intake_drop_then_gone(api, live, track, sample_png):
    handles, multipart = _upload_files(sample_png)
    try:
        r = api.post(f"{live}/api/intake", files=multipart, timeout=60)
    finally:
        for fh in handles:
            fh.close()
    iid = track.intake(r.json()["intake_id"])

    assert api.delete(f"{live}/api/intake/{iid}", params={"remove_files": "true"},
                      timeout=20).json() == {"ok": True}
    assert api.get(f"{live}/api/intake/{iid}", timeout=10).status_code == 404


def test_task_from_expired_intake_404(api, live):
    r = api.post(f"{live}/api/tasks",
                 data={"target": "image2pdf", "intake_id": "expired000"},
                 timeout=20)
    assert r.status_code == 404
    assert "过期" in r.json()["detail"]


def test_preview_from_intake(api, live, track, tmp_path, sample_png):
    handles, multipart = _upload_files(sample_png)
    try:
        r = api.post(f"{live}/api/intake", files=multipart, timeout=60)
    finally:
        for fh in handles:
            fh.close()
    iid = track.intake(r.json()["intake_id"])

    res = api.post(f"{live}/api/tasks/preview",
                   json={"target": "image2pdf", "intake_id": iid,
                         "options": {"output_dir": str(tmp_path / "out")}}, timeout=30)
    assert res.status_code == 200, res.text[:300]
    data = res.json()
    assert data["total_groups"] == 1
    assert data["groups"][0]["file_no"] == "sample1"
    assert data["total_pages"] == 1
