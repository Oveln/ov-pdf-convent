"""任务生命周期端点：建任务 / 预览 / 列表 / 详情 / 日志 / 清单 / 取消 / 删除 / 清理。"""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf as fitz
import pytest

from _helpers import poll, read_xlsx_grid

pytestmark = pytest.mark.usefixtures("live")


def _create(api, live, track, target, options, source_folder, timeout=120):
    data = {"target": target, "options": json.dumps(options),
            "source_folder": str(source_folder)}
    r = api.post(f"{live}/api/tasks", data=data, timeout=60)
    assert r.status_code == 200, f"{r.status_code} {r.text[:300]}"
    return track.task(r.json()["task_id"])


def _png_src(tmp_path, png_bytes, name="a.png") -> Path:
    """把样张写成本次用例的源目录（路径式提交用）。"""
    d = tmp_path / "src"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(png_bytes)
    return d


def _task_ids(api, live):
    return {t["id"] for t in api.get(f"{live}/api/tasks", timeout=20).json()}


# ---------------------------------------------------------------- 建任务：参数校验


def test_create_task_missing_target_422(api, live):
    assert api.post(f"{live}/api/tasks", data={}, timeout=20).status_code == 422


def test_create_task_unknown_target_400(api, live):
    r = api.post(f"{live}/api/tasks", data={"target": "nope"}, timeout=20)
    assert r.status_code == 400 and "转换方向不受支持" in r.json()["detail"]


def test_create_task_bad_json_400(api, live):
    r = api.post(f"{live}/api/tasks",
                 data={"target": "image2pdf", "options": "{bad json"}, timeout=20)
    assert r.status_code == 400 and "不是合法 JSON" in r.json()["detail"]


def test_create_task_without_source_folder_400(api, live):
    r = api.post(f"{live}/api/tasks", data={"target": "image2pdf"}, timeout=20)
    assert r.status_code == 400 and "源目录为空" in r.json()["detail"]


def test_create_task_split_merge_without_sheet_400(api, live, tmp_path, sample_png):
    src = _png_src(tmp_path, sample_png.read_bytes())
    r = api.post(f"{live}/api/tasks",
                 data={"target": "split_merge", "source_folder": str(src)}, timeout=30)
    assert r.status_code == 400
    assert "分件表为空" in r.json()["detail"]


def test_create_task_source_folder_missing_is_client_error(api, live, tmp_path):
    """DEF-2（Lead 已确认）：``_scan_entries`` 未捕获异常 → 500；期望 400。"""
    r = api.post(f"{live}/api/tasks",
                 data={"target": "image2pdf", "source_folder": str(tmp_path / "nope")},
                 timeout=20)
    assert r.status_code == 400, f"服务端返回 {r.status_code}：{r.text[:200]}"


def test_create_task_source_folder_is_file_is_client_error(api, live, sample_png):
    r = api.post(f"{live}/api/tasks",
                 data={"target": "image2pdf", "source_folder": str(sample_png)},
                 timeout=20)
    assert r.status_code == 400, f"服务端返回 {r.status_code}：{r.text[:200]}"


# ---------------------------------------------------------------- 预览（dry-run）


def test_preview_rejects_unknown_target(api, live):
    r = api.post(f"{live}/api/tasks/preview", json={"target": ""}, timeout=10)
    assert r.status_code == 400 and "未知 target" in r.json()["detail"]


def test_preview_rejects_non_object_options(api, live, archive_dir):
    r = api.post(f"{live}/api/tasks/preview",
                 json={"target": "image2pdf", "options": ["not-an-object"],
                       "source_folder": str(archive_dir)}, timeout=20)
    assert r.status_code == 400 and "任务选项必须是 JSON 对象" in r.json()["detail"]


def test_preview_requires_source(api, live):
    r = api.post(f"{live}/api/tasks/preview", json={"target": "image2pdf"}, timeout=10)
    assert r.status_code == 400 and "source_folder" in r.json()["detail"]


def test_preview_missing_folder_is_client_error(api, live, tmp_path):
    """DEF-2：预览路径同样绕过 try，返回 500。"""
    r = api.post(f"{live}/api/tasks/preview",
                 json={"target": "image2pdf", "source_folder": str(tmp_path / "nope")},
                 timeout=20)
    assert r.status_code == 400, f"服务端返回 {r.status_code}：{r.text[:200]}"


def test_preview_is_dry_run(api, live, tmp_path, sample_png):
    out = tmp_path / "预览输出"
    out.mkdir()
    r = api.post(f"{live}/api/tasks/preview",
                 json={"target": "image2pdf",
                       "options": {"output_dir": str(out)},
                       "source_folder": str(sample_png.parent)}, timeout=60)
    assert r.status_code == 200, r.text[:300]
    data = r.json()
    assert data["out_root"] == str(out)
    assert data["output_dir_explicit"] is True
    assert data["total_groups"] >= 4
    assert all(g["status"] == "new" for g in data["groups"])
    assert list(out.iterdir()) == []          # 预览不写盘


def test_preview_split_merge_groups(api, live, tmp_path, sample_png):
    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "2", "title": "第二件"},
    ]
    r = api.post(f"{live}/api/tasks/preview",
                 json={"target": "split_merge",
                       "options": {"rows": rows, "output_dir": str(tmp_path / "o")},
                       "source_folder": str(sample_png.parent)}, timeout=60)
    assert r.status_code == 200
    data = r.json()
    names = [g["name"] for g in data["groups"]]
    # 缺省命名模板 = 件号（与前端 NAME_PATTERN_DEFAULT 一致），题名不再进文件名
    assert names == ["F1", "F2"]
    assert data["groups"][0]["out_path"].endswith(str(Path("V1") / "F1.pdf"))
    assert data["total_pages"] >= 4

    # 显式模板：占位符按分件表列回填，不跟随缺省值迁移
    r2 = api.post(f"{live}/api/tasks/preview",
                  json={"target": "split_merge",
                        "options": {"rows": rows, "name_pattern": "{file_no}_{title}",
                                    "output_dir": str(tmp_path / "o2")},
                        "source_folder": str(sample_png.parent)}, timeout=60)
    assert r2.status_code == 200, r2.text[:300]
    names2 = [g["name"] for g in r2.json()["groups"]]
    assert names2 == ["F1_第一件", "F2_第二件"]

    # 显式 {title} 对照：历史默认值作为显式选择时仍按题名命名
    r3 = api.post(f"{live}/api/tasks/preview",
                  json={"target": "split_merge",
                        "options": {"rows": rows, "name_pattern": "{title}",
                                    "output_dir": str(tmp_path / "o3")},
                        "source_folder": str(sample_png.parent)}, timeout=60)
    assert r3.status_code == 200, r3.text[:300]
    assert [g["name"] for g in r3.json()["groups"]] == ["第一件", "第二件"]


def test_preview_then_real_run_names_match(api, live, track, make_src, tmp_path,
                                            sample_png, sample_png2):
    """同一隔离源 + 同一 options：先预览后真跑，实际落盘名 == 预览路径。

    不核对 ``t.files[].name``（它本来就取件号，不能证明文件名模板生效），
    而是核对真实磁盘产物名与 PDF 页数。
    """
    src = make_src(("a.png", sample_png), ("b.png", sample_png2))
    out = tmp_path / "out"
    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "2", "title": "第二件"},
    ]
    options = {"rows": rows, "output_format": "pdf", "auto_rotate": False,
               "output_dir": str(out)}
    r = api.post(f"{live}/api/tasks/preview",
                 json={"target": "split_merge", "options": options,
                       "source_folder": str(src)}, timeout=60)
    assert r.status_code == 200, r.text[:300]
    preview_paths = [g["out_path"] for g in r.json()["groups"]]
    assert [Path(p).name for p in preview_paths] == ["F1.pdf", "F2.pdf"]

    tid = _create(api, live, track, "split_merge", options, src)
    detail = poll(api, live, tid)
    assert detail["status"] == "done", detail.get("error")
    outputs = sorted(name for f in detail["files"] for name in f["outputs"])
    assert outputs == ["F1.pdf", "F2.pdf"]
    for p in preview_paths:
        path = Path(p)
        assert path.is_file(), f"预览路径 {p} 没有真实产物"
        doc = fitz.open(str(path))
        try:
            assert doc.page_count == 1
        finally:
            doc.close()


# ---------------------------------------------------------------- 列表 / 详情 / 日志


def test_task_list_is_relative_to_created_task(api, live, track, tmp_path, png_bytes):
    before = _task_ids(api, live)
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")},
                  source_folder=_png_src(tmp_path, png_bytes))
    rows = api.get(f"{live}/api/tasks", timeout=20).json()
    ids = [t["id"] for t in rows]
    assert tid in ids
    # 只断言「新增了一条」，不断言服务端历史条数（8010 上有其他用例/僵尸任务）
    assert set(ids) - before == {tid}
    assert set(rows[0]) >= {"id", "target", "status", "files", "pages_total", "out_dir"}


def test_task_detail_fields(api, live, track, tmp_path, png_bytes):
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")},
                  source_folder=_png_src(tmp_path, png_bytes))
    detail = poll(api, live, tid)
    assert detail["status"] == "done"
    assert detail["target"] == "image2pdf"
    assert detail["pages_total"] == 1 and detail["pages_done"] == 1
    f = detail["files"][0]
    assert f["name"] == "a.png" and f["status"] == "done"
    assert f["outputs"] == ["a.pdf"]
    assert set(f["stage_ms"]) <= {"decode", "ocr", "assemble", "render", "orient_pages",
                                  "fastpath_extracted"}
    assert detail["logs"] >= 3                # 创建 / 开始 / 结束
    assert detail["out_dir"] == str(tmp_path / "out")


def test_task_log_download(api, live, track, tmp_path, png_bytes):
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")},
                  source_folder=_png_src(tmp_path, png_bytes))
    poll(api, live, tid)
    r = api.get(f"{live}/api/tasks/{tid}/log", timeout=20)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert tid + ".log" in r.headers["content-disposition"] or ".log" in r.headers["content-disposition"]
    text = r.content.decode("utf-8")
    assert "任务创建" in text and "任务结束" in text
    assert text.strip().splitlines()[0].split()[1] in ("INFO", "WARN", "ERROR")


def test_task_log_unknown_404(api, live):
    assert api.get(f"{live}/api/tasks/nope/log", timeout=10).status_code == 404


# ---------------------------------------------------------------- 清单导出


def test_task_export_xlsx(api, live, track, tmp_path, png_bytes):
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")},
                  source_folder=_png_src(tmp_path, png_bytes))
    poll(api, live, tid)
    r = api.post(f"{live}/api/tasks/{tid}/export", timeout=30)
    assert r.status_code == 200
    path = tmp_path / f"{tid}_清单.xlsx"
    path.write_bytes(r.content)
    grid = read_xlsx_grid(path)
    assert grid[0][:6] == ["序号", "文件名", "类型", "页数", "起始页", "结束页"]
    assert grid[1][1] == "a.png"
    assert grid[1][2] == "png"                 # 类型列取原件扩展名
    assert grid[1][3] == 1
    assert grid[1][7] == "已完成"              # 状态列中文
    assert grid[1][8] == "a.pdf"
    assert grid[-1][0] == "合计"


def test_task_export_unknown_404(api, live):
    assert api.post(f"{live}/api/tasks/nope/export", timeout=10).status_code == 404


# ---------------------------------------------------------------- 取消 / 删除 / 清理


def test_cancel_finished_task_is_idempotent(api, live, track, tmp_path, png_bytes):
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")},
                  source_folder=_png_src(tmp_path, png_bytes))
    poll(api, live, tid)
    r = api.post(f"{live}/api/tasks/{tid}/cancel", timeout=20)
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_cancel_unknown_404(api, live):
    assert api.post(f"{live}/api/tasks/nope/cancel", timeout=10).status_code == 404


def test_delete_finished_task(api, live, track, tmp_path, src_dir):
    # 全部用例都走 source_folder：原件留在 tmp_path，随用例一起清理
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")}, source_folder=src_dir)
    poll(api, live, tid)
    r = api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "false"}, timeout=20)
    assert r.status_code == 200
    assert r.json()["removed"] == [tid]
    assert api.get(f"{live}/api/tasks/{tid}", timeout=10).status_code == 404


def test_delete_unknown_404(api, live):
    assert api.delete(f"{live}/api/tasks/nope", timeout=10).status_code == 404


def test_delete_files_keeps_custom_output_dir(api, live, track, tmp_path, png_bytes):
    out = tmp_path / "自定义输出"
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False, "output_dir": str(out)},
                  source_folder=_png_src(tmp_path, png_bytes))
    poll(api, live, tid)
    r = api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)
    assert r.status_code == 200
    # 输出目录名不是本流水线命名格式 → 只删记录，不动用户目录
    assert (out / "a.pdf").is_file()


def test_purge_reports_removed_ids(api, live, track, tmp_path, src_dir):
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")}, source_folder=src_dir)
    poll(api, live, tid)
    r = api.post(f"{live}/api/tasks/purge", json={"delete_files": False}, timeout=30)
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert tid in data["removed"]
    assert data["count"] == len(data["removed"])
    assert api.get(f"{live}/api/tasks/{tid}", timeout=10).status_code == 404


def test_purge_without_body(api, live):
    r = api.post(f"{live}/api/tasks/purge", timeout=30)
    assert r.status_code == 200
    assert {"ok", "removed", "count", "delete_files"} <= set(r.json())


def test_purge_keeps_running_tasks(api, live):
    """未结束的任务（含 8010 上的僵尸）不能被 purge 清掉。"""
    rows = api.get(f"{live}/api/tasks", timeout=20).json()
    running = {t["id"] for t in rows if t["status"] in ("queued", "running")}
    api.post(f"{live}/api/tasks/purge", timeout=30)
    after = _task_ids(api, live)
    assert running <= after


# ---------------------------------------------------------------- 404 链路


def test_404_chain(api, live):
    assert api.get(f"{live}/api/tasks/nope", timeout=10).status_code == 404
    assert api.post(f"{live}/api/tasks/nope/export", timeout=10).status_code == 404
    assert api.post(f"{live}/api/tasks/nope/cancel", timeout=10).status_code == 404
    assert api.delete(f"{live}/api/tasks/nope", timeout=10).status_code == 404
    assert api.get(f"{live}/api/results/nope/x.pdf", timeout=10).status_code == 404
    assert api.get(f"{live}/api/results/nope/all/all.zip", timeout=10).status_code == 404
    assert api.get(f"{live}/api/boxes/nope", params={"file": "x"}, timeout=10).status_code == 404
    assert api.get(f"{live}/api/preview/nope", timeout=10).status_code == 404
    assert api.get(f"{live}/api/tasks/nope/log", timeout=10).status_code == 404


def test_boxes_requires_file_param(api, live, track, tmp_path, png_bytes):
    tid = _create(api, live, track, "image2pdf",
                  {"output_format": "pdf", "auto_rotate": False,
                   "output_dir": str(tmp_path / "out")},
                  source_folder=_png_src(tmp_path, png_bytes))
    poll(api, live, tid)
    assert api.get(f"{live}/api/boxes/{tid}", timeout=10).status_code == 422
