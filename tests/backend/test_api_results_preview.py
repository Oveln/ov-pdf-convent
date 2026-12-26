"""结果下载 / 打包 / 高亮框 / 预览图端点（真发 HTTP 到 8010，全程不开 OCR）。"""
from __future__ import annotations

import io
import zipfile

import pytest

from _helpers import poll

pytestmark = pytest.mark.usefixtures("live")


def _no_ocr_options(out, **extra):
    opts = {"output_format": "pdf", "auto_rotate": False, "output_dir": str(out)}
    opts.update(extra)
    return opts


def test_download_output_pdf(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      _no_ocr_options(tmp_path / "out"))
    assert detail["status"] == "done"
    name = detail["files"][0]["outputs"][0]
    r = api.get(f"{live}/api/results/{detail['id']}/{name}", timeout=30)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")
    assert name in r.headers["content-disposition"] or ".pdf" in r.headers["content-disposition"]


def test_download_unknown_name_404(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      _no_ocr_options(tmp_path / "out"))
    r = api.get(f"{live}/api/results/{detail['id']}/nope.pdf", timeout=20)
    assert r.status_code == 404 and "没有这个输出文件" in r.json()["detail"]
    assert "nope.pdf" in r.json()["detail"]


def test_download_all_zip(api, live, run_task, make_src, tmp_path, sample_png, sample_png2):
    detail = run_task("image2pdf",
                      make_src(("sample1.png", sample_png), ("sample2.png", sample_png2)),
                      _no_ocr_options(tmp_path / "out"))
    r = api.get(f"{live}/api/results/{detail['id']}/all/all.zip", timeout=30)
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    # 源目录里是磁盘文件名（sample1/sample2），产物名取源文件 stem
    assert sorted(zf.namelist()) == ["sample1.pdf", "sample2.pdf"]
    # Windows 上 mimetypes 给的是 application/x-zip-compressed，只断言是 zip 类型
    assert "zip" in r.headers["content-type"]


def test_download_pagewise_output_with_folder_name(api, live, run_task, make_src, tmp_path,
                                                   sample_tiff):
    """1.2.0：逐页出图的产物名带目录（``<原名>/p001.png``）——下载路由要接住，
    且不能被它抢走固定的 ``/results/{tid}/all/all.zip``。"""
    detail = run_task("tiff2png", make_src(("m.tiff", sample_tiff)),
                      {"output_dir": str(tmp_path / "out")})
    outputs = detail["files"][0]["outputs"]
    assert outputs and outputs[0].endswith("/p001.png"), outputs
    r = api.get(f"{live}/api/results/{detail['id']}/{outputs[0]}", timeout=30)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    rz = api.get(f"{live}/api/results/{detail['id']}/all/all.zip", timeout=30)
    assert rz.status_code == 200 and "zip" in rz.headers["content-type"]
    # 打包下载保留 <原名>/ 目录（zip 内用 / 分隔），解压后不会平铺成一堆 p001.png
    assert sorted(zipfile.ZipFile(io.BytesIO(rz.content)).namelist()) == sorted(outputs)


def test_boxes_empty_without_ocr(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      _no_ocr_options(tmp_path / "out"))
    name = detail["files"][0]["outputs"][0]
    r = api.get(f"{live}/api/boxes/{detail['id']}", params={"file": name, "page": 0}, timeout=20)
    assert r.status_code == 200
    data = r.json()
    assert data["file"] == name and data["page"] == 0
    assert data["page_count"] == 1
    assert data["lines"] == []          # output_format=pdf → 不做 OCR，无高亮框


def test_preview_pdf_as_png(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      _no_ocr_options(tmp_path / "out"))
    name = detail["files"][0]["outputs"][0]
    r = api.get(f"{live}/api/preview/{detail['id']}", params={"file": name, "page": 0}, timeout=30)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content.startswith(b"\x89PNG")
    assert len(r.content) > 1000


def test_preview_defaults_to_first_output(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      _no_ocr_options(tmp_path / "out"))
    r = api.get(f"{live}/api/preview/{detail['id']}", timeout=30)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_preview_page_index_is_clamped(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      _no_ocr_options(tmp_path / "out"))
    r = api.get(f"{live}/api/preview/{detail['id']}",
                params={"page": 999, "dpi": 10}, timeout=30)
    assert r.status_code == 200          # page/dpi 都被 clamp，不报错


def test_preview_tiff_output(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("png2tiff", make_src(("a.png", sample_png)),
                      {"output_dir": str(tmp_path / "out")})
    name = detail["files"][0]["outputs"][0]
    assert name.endswith(".tiff")
    r = api.get(f"{live}/api/preview/{detail['id']}", params={"file": name}, timeout=30)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_preview_zip_output_rejected(api, live, run_task, make_src, tmp_path, sample_tiff):
    # 多页逐页出图默认是散页落盘；要出 .zip 必须显式给 zip_output=True
    detail = run_task("tiff2png", make_src(("m.tiff", sample_tiff)),
                      {"output_dir": str(tmp_path / "out"), "zip_output": True})
    name = detail["files"][0]["outputs"][0]
    assert name.endswith(".zip")
    r = api.get(f"{live}/api/preview/{detail['id']}", params={"file": name}, timeout=30)
    assert r.status_code == 400
    assert "不支持在软件内预览" in r.json()["detail"] and "zip" in r.json()["detail"]


def test_preview_split_merge_tif_output_supported(api, live, run_task, make_src, tmp_path,
                                                  sample_png, sample_png2):
    """RESULTS.md P2：``_run_split_merge`` 的 TIF 产物 kind 是 ``"tif"``，
    而 ``routes.preview`` 只认 ``("png","jpg","tiff")`` —— 同一份 TIFF 产物，
    split_merge 出来的打不开预览、png2tiff 出来的可以。"""
    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "2", "title": "第二件"},
    ]
    detail = run_task("split_merge",
                      make_src(("a.png", sample_png), ("b.png", sample_png2)),
                      {"rows": rows, "output_format": "tif", "auto_rotate": False,
                       "output_dir": str(tmp_path / "out")})
    assert detail["status"] == "done", detail
    name = detail["files"][0]["outputs"][0]
    assert name.endswith(".tif")
    r = api.get(f"{live}/api/preview/{detail['id']}", params={"file": name}, timeout=30)
    assert r.status_code == 200, f"TIF 产物预览被拒：{r.status_code} {r.text[:120]}"
    assert r.headers["content-type"] == "image/png"


def test_download_tif_content_type(api, live, run_task, make_src, tmp_path, sample_png):
    detail = run_task("png2tiff", make_src(("a.png", sample_png)),
                      {"output_dir": str(tmp_path / "out")})
    name = detail["files"][0]["outputs"][0]
    r = api.get(f"{live}/api/results/{detail['id']}/{name}", timeout=30)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/tiff"
    assert r.content[:4] in (b"II*\x00", b"MM\x00*")


def test_preview_dry_run_task_flow(api, live, track, tmp_path, png_bytes):
    """完整链路：建任务 → 轮询 → 下载（一次会话内）。"""
    import json

    src = tmp_path / "src"
    src.mkdir()
    (src / "a.png").write_bytes(png_bytes)
    options = json.dumps({"output_format": "pdf", "auto_rotate": False,
                          "output_dir": str(tmp_path / "out")})
    r = api.post(f"{live}/api/tasks",
                 data={"target": "image2pdf", "options": options,
                       "source_folder": str(src)}, timeout=60)
    assert r.status_code == 200, r.text[:300]
    tid = track.task(r.json()["task_id"])
    detail = poll(api, live, tid)
    assert detail["status"] == "done"
    dl = api.get(f"{live}/api/results/{tid}/{detail['files'][0]['outputs'][0]}", timeout=30)
    assert dl.status_code == 200 and dl.content.startswith(b"%PDF")
