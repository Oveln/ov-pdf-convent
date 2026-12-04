"""任务12 C：按卷惰性计数、卷级失败隔离与全量帧读取回归。"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from PIL import Image

from app import pipeline
from app.core import declared
from app.metrics import metrics
from test_page_count_reuse import _make_pdf


@pytest.fixture
def pipe(monkeypatch):
    monkeypatch.setenv("OV_LAZY_VOLUME_COUNT", "1")
    monkeypatch.setenv("OV_DECLARED_PLAN", "1")
    instance = pipeline.Pipeline()
    old_depth = metrics.queue_depth
    monkeypatch.setattr(pipeline, "pipeline", instance)
    from app.api import routes

    monkeypatch.setattr(routes, "pipeline", instance)
    yield instance
    metrics.queue_depth = old_depth
    instance.shutdown()


def _make_tiff(path: Path, pages: int) -> Path:
    frames = [Image.new("RGB", (32, 16), (i % 255, 0, 0)) for i in range(pages)]
    frames[0].save(path, save_all=True, append_images=frames[1:], format="TIFF")
    return path


def _row(volume: str, pages: int, file_no: str | None = None) -> dict:
    return {
        "volume_no": volume,
        "file_no": file_no or f"{volume}件1",
        "page_spec": f"1-{pages}",
        "title": volume,
    }


def _make_task(tmp_path: Path, pipe, volumes: dict[str, int], *,
               declared_pages: dict[str, int] | None = None):
    """按 {卷名: 实际页数} 建源目录、分件表与任务；声明页数可单独指定。"""
    declared_pages = declared_pages or {}
    root = tmp_path / "src"
    root.mkdir()
    saved: list[tuple[str, Path]] = []
    meta: dict[str, dict] = {}
    rows: list[dict] = []
    for volume, actual in volumes.items():
        folder = root / volume
        folder.mkdir()
        pdf = folder / f"{volume}.pdf"
        _make_pdf(pdf, actual)
        name = pdf.name
        saved.append((name, pdf))
        meta[name] = {
            "pages": 0,
            "page_basis": "pending",
            "size": pdf.stat().st_size,
            "rel": f"{volume}/{pdf.name}",
        }
        rows.append(_row(volume, declared_pages.get(volume, actual)))
    plan = declared.derive_declared_volumes(rows, list(volumes), "volume")
    assert plan["ok"]
    out = tmp_path / "out"
    options = {
        "rows": rows,
        "page_policy": "volume_lazy",
        "output_dir": str(out),
        "layout": "by_volume",
        "merge_volume": True,
        "export_catalog": True,
        "export_meta": True,
        "dpi": 72,
        "_declared_plan": plan,
    }
    task = pipe.create_task(
        "split_merge", options, saved, source_folder=str(root), file_meta=meta,
    )
    return task.id, root, out


def _wait(pipe, task_id: str, timeout: float = 90.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = pipe.tasks[task_id]
        if task.status not in ("queued", "running"):
            return task
        time.sleep(0.05)
    raise AssertionError(f"任务未在 {timeout}s 内结束：{pipe.tasks[task_id].status}")


def test_three_volumes_success_and_page_numbers_follow_successful_volumes(tmp_path, pipe):
    task_id, _root, out = _make_task(tmp_path, pipe, {"卷01": 2, "卷02": 3, "卷03": 2})
    task = _wait(pipe, task_id)

    assert task.status == "done", (task.error, task.logs[-12:], task.volume_failures)
    assert task.result == "success"
    assert task.volume_failures == []
    assert task.archive["volumes"] == 3
    assert task.archive["pages"] == 7
    assert [v["pages_start"] for v in task.volumes] == [1, 3, 6]
    assert [v["pages_end"] for v in task.volumes] == [2, 5, 7]
    for volume in ("卷01", "卷02", "卷03"):
        assert (out / volume / f"{volume}件1.pdf").exists()
        assert list((out / volume).glob(f"{volume}_案卷.pdf")), f"{volume} 未合卷"
    assert (out / "_卷内目录.xlsx").exists()


def test_short_volume_is_isolated_and_not_merged(tmp_path, pipe):
    # 卷02 的声明是 3 页，实际只有 2 页
    task_id, _root, out = _make_task(
        tmp_path, pipe, {"卷01": 2, "卷02": 2, "卷03": 2},
        declared_pages={"卷02": 3},
    )
    task = _wait(pipe, task_id)
    assert task.status == "error"
    assert task.result == "partial"
    assert len(task.volume_failures) == 1
    failure = task.volume_failures[0]
    assert failure["volume"] == "卷02"
    assert failure["kind"] == "short"
    assert failure["declared_pages"] == 3 and failure["actual_pages"] == 2
    assert not (out / "卷02").exists(), "失败卷不应留下任何产物"
    assert (out / "卷01" / "卷01件1.pdf").exists()
    assert (out / "卷03" / "卷03件1.pdf").exists()
    assert (out / "卷02件1.pdf").exists() is False
    assert (out / "_失败卷汇总.xlsx").exists()


def test_corrupt_volume_is_isolated(tmp_path, pipe):
    task_id, root, out = _make_task(tmp_path, pipe, {"卷01": 2, "卷02": 2})
    bad = root / "卷02" / "卷02.pdf"
    data = bad.read_bytes()
    bad.write_bytes(data[: len(data) // 2])

    task = _wait(pipe, task_id)
    assert task.result == "partial"
    assert len(task.volume_failures) == 1
    assert task.volume_failures[0]["volume"] == "卷02"
    assert task.volume_failures[0]["kind"] == "corrupt"
    assert (out / "卷01" / "卷01件1.pdf").exists()
    assert not (out / "卷02").exists()


def test_501_frame_tiff_reads_all_frames(tmp_path, pipe):
    root = tmp_path / "src"
    folder = root / "卷01"
    folder.mkdir(parents=True)
    tiff = _make_tiff(folder / "卷01.tiff", 501)
    name = "卷01.tiff"
    meta = {name: {"pages": 0, "page_basis": "pending", "size": tiff.stat().st_size,
                   "rel": f"卷01/{tiff.name}"}}
    rows = [_row("卷01", 501)]
    plan = declared.derive_declared_volumes(rows, ["卷01"], "volume")
    assert plan["ok"]
    out = tmp_path / "out"
    created = pipe.create_task(
        "split_merge",
        {"rows": rows, "page_policy": "volume_lazy", "output_dir": str(out),
         "layout": "by_volume", "merge_volume": True, "dpi": 72, "_declared_plan": plan},
        [(name, tiff)], source_folder=str(root), file_meta=meta,
    )
    task = _wait(pipe, created.id, timeout=120)
    assert task.volume_failures == []
    assert task.status == "done"
    item = out / "卷01" / "卷01件1.pdf"
    assert item.exists()
    from app.core import archive

    assert archive.page_count(item) == 501


def test_lazy_volume_flag_off_uses_full_library_path(tmp_path, pipe, monkeypatch):
    monkeypatch.setenv("OV_LAZY_VOLUME_COUNT", "0")
    task_id, _root, out = _make_task(tmp_path, pipe, {"卷01": 2, "卷02": 2})
    task = _wait(pipe, task_id)
    assert task.status == "done"
    assert task.result == "success"
    assert (out / "卷01" / "卷01件1.pdf").exists()
    assert (out / "卷02" / "卷02件1.pdf").exists()


def test_source_changed_during_count_fails_volume(tmp_path, pipe, monkeypatch):
    import os

    from app.core import archive

    task_id, root, out = _make_task(tmp_path, pipe, {"卷01": 2, "卷02": 2})
    original = archive.page_count_info

    def counting(path):
        info = original(path)
        if path.name == "卷02.pdf":
            st = path.stat()
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        return info

    monkeypatch.setattr(archive, "page_count_info", counting)
    task = _wait(pipe, task_id)
    assert task.result == "partial"
    assert task.volume_failures[0]["volume"] == "卷02"
    assert task.volume_failures[0]["kind"] == "source_changed"
    assert (out / "卷01" / "卷01件1.pdf").exists()
    assert not (out / "卷02").exists()


def test_failure_summary_api_hides_details_in_list_and_exports(tmp_path, pipe):
    from app.api import routes

    task_id, _root, _out = _make_task(
        tmp_path, pipe, {"卷01": 2, "卷02": 2}, declared_pages={"卷02": 3},
    )
    task = _wait(pipe, task_id)
    assert task.volume_failures

    summary = next(s for s in pipe.list_summaries() if s["id"] == task_id)
    assert summary["volume_failure_count"] == 1
    assert summary["volume_failures"] == []

    detail = routes.get_task(task_id)
    assert len(detail["volume_failures"]) == 1
    assert detail["volume_failures"][0]["kind"] == "short"

    response = routes.export_volume_failures(task_id)
    assert response.body[:2] == b"PK", "失败汇总应为可下载的 xlsx"
