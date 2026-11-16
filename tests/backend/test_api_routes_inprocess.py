"""路由函数**进程内**直调：验证坏入参必须先被拒，而不是把服务拖出僵尸任务。

为什么要进程内：像 ``options="[]"`` 这种入参在 8010 上会真的建出一个永远 running 的
任务（见 test_pipeline_lifecycle.py 的 P0），跑一次测试就多一条僵尸。这里改用
``asyncio.run(routes.create_task(...))`` 直调同一个函数，隔离在 pytest 进程里。
"""
from __future__ import annotations

import asyncio
import io

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app import pipeline as pl
from app.api import routes


def _upload(name: str, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name, size=len(data))


def _create(files, target="image2pdf", options="{}", source_folder=None, intake_id=None):
    return routes.create_task(files=files, intake_id=intake_id, source_folder=source_folder,
                              recursive=True, target=target, options=options)


def _assert_rejected_before_task(coro_factory, status=400):
    """执行协程并断言：抛 HTTPException(status) 且没有登记任务。"""
    before = set(pl.pipeline.tasks)
    try:
        asyncio.run(coro_factory())
    except HTTPException as exc:
        assert exc.status_code == status, f"期望 {status}，实际 {exc.status_code}: {exc.detail}"
        assert set(pl.pipeline.tasks) == before, "非法请求仍然创建了任务"
    else:
        pytest.fail(f"非法请求没被拒绝，且新建了任务：{sorted(set(pl.pipeline.tasks) - before)}")


# ---------------------------------------------------------------- 建任务


def test_create_task_rejects_list_options(png_bytes):
    """P0/P2：options="[]" 应为 400；现状会建任务，随后 _run_task 抛 AttributeError、
    任务永久 running（Lead 在 8010 上复现过）。"""
    _assert_rejected_before_task(
        lambda: _create([_upload("a.png", png_bytes)], options="[]"))


def test_create_task_rejects_null_options(png_bytes):
    _assert_rejected_before_task(
        lambda: _create([_upload("a.png", png_bytes)], options="null"))


def test_create_task_rejects_source_folder_that_is_a_file(sample_png):
    """DEF-2：``_scan_entries`` 未捕获 NotADirectoryError（HTTP 层会变 500）。"""
    _assert_rejected_before_task(
        lambda: _create(None, source_folder=str(sample_png)))


def test_create_task_rejects_missing_source_folder(tmp_path):
    _assert_rejected_before_task(
        lambda: _create(None, source_folder=str(tmp_path / "nope")))


def test_create_task_rejects_unknown_target_without_touching_pipeline():
    _assert_rejected_before_task(lambda: _create(None, target="bogus"))


def test_create_task_rejects_split_merge_without_rows(png_bytes):
    _assert_rejected_before_task(
        lambda: _create([_upload("a.png", png_bytes)], target="split_merge"))


def test_create_task_rejects_invalid_json(png_bytes):
    _assert_rejected_before_task(
        lambda: _create([_upload("a.png", png_bytes)], options="{bad"))


# ---------------------------------------------------------------- 提交幂等（P1）


def _seed_task(task_id: str, fingerprint: str, status: str) -> None:
    t = pl.Task(id=task_id, target="image2pdf", options={}, status=status,
                fingerprint=fingerprint)
    pl.pipeline.tasks[task_id] = t
    pl.pipeline._order.append(task_id)


def _drop_task(task_id: str) -> None:
    pl.pipeline.tasks.pop(task_id, None)
    if task_id in pl.pipeline._order:
        pl.pipeline._order.remove(task_id)


def test_create_task_duplicate_active_submission_deduped(tmp_path):
    """P1：同批次（source_folder）+ 同参数、任务仍在跑 → 复用既有 task_id。

    前端的防重复守卫一刷新就失效；重复提交必须由后端幂等兜住（deduped=true）。
    """
    fp = pl.task_fingerprint("image2pdf", str(tmp_path), {"dpi": 300})
    _seed_task("duprun", fp, "running")
    try:
        r = asyncio.run(_create(None, source_folder=str(tmp_path),
                                options='{"dpi": 300}'))
        assert r == {"task_id": "duprun", "deduped": True}
        # 没有建新任务（去重命中时连目录扫描都不该发生）
        assert set(pl.pipeline.tasks) == {"duprun"}
    finally:
        _drop_task("duprun")


def test_create_task_finished_same_fingerprint_not_deduped(tmp_path):
    """终态任务不参与去重：跑完允许再跑，请求继续走正常建任务流程。"""
    fp = pl.task_fingerprint("image2pdf", str(tmp_path), {"dpi": 300})
    _seed_task("fin1", fp, "done")
    try:
        with pytest.raises(HTTPException) as ei:
            asyncio.run(_create(None, source_folder=str(tmp_path),
                                options='{"dpi": 300}'))
        # 没命中去重才会走到目录扫描：空目录 → 400「没有可处理的图像/PDF」
        assert ei.value.status_code == 400
        assert "可处理" in ei.value.detail
        assert set(pl.pipeline.tasks) == {"fin1"}
    finally:
        _drop_task("fin1")


# ---------------------------------------------------------------- 扫描清单导出


def test_scan_export_rejects_non_numeric_pages():
    """P2：``int(f.get("pages") or 0)`` 没有 try —— 非法值应 400，不是 500。"""
    with pytest.raises(HTTPException) as ei:
        routes.scan_export({"files": [{"pages": "abc"}]})
    assert ei.value.status_code == 400


def test_scan_export_rejects_non_object_item():
    with pytest.raises(HTTPException) as ei:
        routes.scan_export({"files": [1]})
    assert ei.value.status_code == 400


# ---------------------------------------------------------------- 预览


def test_preview_validates_options_type(archive_dir):
    with pytest.raises(HTTPException) as ei:
        routes.preview_task({"target": "image2pdf", "options": ["x"],
                             "source_folder": str(archive_dir)})
    assert ei.value.status_code == 400
    assert "对象" in ei.value.detail


def test_preview_rejects_missing_folder(tmp_path):
    with pytest.raises(HTTPException) as ei:
        routes.preview_task({"target": "image2pdf", "source_folder": str(tmp_path / "nope")})
    assert ei.value.status_code == 400       # DEF-2：现状是未捕获的 FileNotFoundError


def test_preview_requires_source():
    with pytest.raises(HTTPException) as ei:
        routes.preview_task({"target": "image2pdf"})
    assert ei.value.status_code == 400


# ---------------------------------------------------------------- 配置


def test_config_rejects_blank_output_dir():
    with pytest.raises(HTTPException) as ei:
        routes.set_config({"output_dir": "   "})
    assert ei.value.status_code == 400


def test_config_rejects_unusable_path():
    with pytest.raises(HTTPException) as ei:
        routes.set_config({"output_dir": "bad\x00path"})
    assert ei.value.status_code == 400
