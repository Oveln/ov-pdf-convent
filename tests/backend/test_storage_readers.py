"""任务12 D：介质探测、HDD 有界供帧、并发同目标与 direct 导出降级。"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from app import pipeline
from app.core import raster, storage
from app.core.readers import BoundedFrameReader
from test_lazy_volume_run import _make_task, _wait


@pytest.fixture
def pipe(monkeypatch):
    monkeypatch.setenv("OV_LAZY_VOLUME_COUNT", "1")
    monkeypatch.setenv("OV_DECLARED_PLAN", "1")
    instance = pipeline.Pipeline()
    monkeypatch.setattr(pipeline, "pipeline", instance)
    yield instance
    instance.shutdown()


def test_detect_storage_override_and_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("OV_STORAGE_POLICY", "hdd")
    storage.reset_storage_cache()
    assert storage.detect_storage(tmp_path).kind == "hdd"
    assert storage.detect_storage(tmp_path).seek_penalty is True

    monkeypatch.setenv("OV_STORAGE_POLICY", "ssd")
    storage.reset_storage_cache()
    profile = storage.detect_storage(tmp_path)
    assert profile.kind == "ssd" and profile.seek_penalty is False
    assert profile.source == "override"

    # 测试注入优先于环境覆盖，且不落设备缓存
    monkeypatch.setattr(
        storage, "_detect_override",
        lambda _p: storage.StorageProfile("unknown", True, "fallback"),
    )
    storage.reset_storage_cache()
    assert storage.detect_storage(tmp_path).kind == "unknown"


def test_bounded_reader_queue_and_byte_limits(monkeypatch):
    def fake_frames(_path, exif=True, dpi=300):
        for i in range(8):
            yield Image.new("L", (64, 64), i)

    monkeypatch.setattr(raster, "open_frames_lazy", fake_frames)
    with BoundedFrameReader([Path("fake.png")], max_frames_inflight=2) as reader:
        seen = 0
        for _path, _index, frame in reader:
            seen += 1
            assert reader.inflight_frames <= 2
            time.sleep(0.01)
            frame.close()
    assert seen == 8

    # 字节上限小于单帧时只允许一帧在途，消费者取走后才继续
    with BoundedFrameReader(
        [Path("fake.png")], max_frames_inflight=10, max_bytes=1,
    ) as reader:
        seen = 0
        for _path, _index, frame in reader:
            seen += 1
            time.sleep(0.01)
            assert reader.inflight_frames <= 1
            frame.close()
    assert seen == 8
    assert BoundedFrameReader([Path("x")]).max_bytes == 64 * 1024 * 1024

    # 64 MiB 预算：两帧各 40 MiB 时只能有一帧在途，第二帧等消费者取走
    monkeypatch.setattr("app.core.readers._frame_bytes", lambda _f: 40 * 1024 * 1024)
    with BoundedFrameReader([Path("fake.png")], max_frames_inflight=10) as reader:
        for _path, _index, frame in reader:
            time.sleep(0.01)
            assert reader.inflight_frames <= 1
            frame.close()


@pytest.mark.parametrize("kind,mode", [("hdd", "single"), ("ssd", "parallel"), ("unknown", "single")])
def test_hdd_single_and_ssd_parallel_produce_same_pages(
    tmp_path, pipe, monkeypatch, kind, mode,
):
    monkeypatch.setattr(
        storage, "detect_storage",
        lambda _p: storage.StorageProfile(
            kind, kind != "ssd", "override" if kind != "unknown" else "fallback",
        ),
    )
    case = tmp_path / kind
    case.mkdir()
    task_id, _root, out = _make_task(case, pipe, {"卷01": 2, "卷02": 3})
    task = _wait(pipe, task_id)
    assert task.status == "done", (task.error, task.logs[-8:])
    assert task.storage["kind"] == kind
    assert task.readers["mode"] == mode
    if mode == "single":
        assert task.readers["concurrency"] == 1
    else:
        assert task.readers["concurrency"] >= 1
    for volume, pages in (("卷01", 2), ("卷02", 3)):
        item = out / volume / f"{volume}件1.pdf"
        assert item.is_file()
        doc = fitz.open(str(item))
        try:
            assert doc.page_count == pages
        finally:
            doc.close()


def test_direct_meta_export_failure_degrades_task(tmp_path, pipe, sample_png, monkeypatch):
    src = tmp_path / "扫描" / "001"
    src.mkdir(parents=True)
    shutil.copy(sample_png, src / "p01.png")
    out = tmp_path / "out"
    from app.core import report

    def boom(*_a, **_k):
        raise OSError("磁盘已满")

    monkeypatch.setattr(report, "write_files_xlsx", boom)
    created = pipe.create_task(
        "direct_merge",
        {"output_format": "pdf", "output_dir": str(out), "export_meta": True,
         "auto_rotate": False, "skip_existing": False},
        [("p01.png", src / "p01.png")],
        source_folder=str(tmp_path / "扫描"),
    )
    t = _wait(pipe, created.id)
    assert t.status == "error", (t.status, t.error, t.logs[-8:])
    assert t.result == "partial"
    assert any(f["kind"] == "execution_error" for f in t.volume_failures)
    assert (out / "001.pdf").is_file()


def test_concurrent_same_output_name_keeps_both(tmp_path, pipe, sample_png):
    out = tmp_path / "out"
    a = tmp_path / "a" / "001"
    b = tmp_path / "b" / "001"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    shutil.copy(sample_png, a / "p01.png")
    shutil.copy(sample_png, b / "p01.png")
    opts = {"output_format": "pdf", "output_dir": str(out), "auto_rotate": False,
            "skip_existing": False, "overwrite": False}
    ta = pipe.create_task("direct_merge", opts, [("p01.png", a / "p01.png")],
                          source_folder=str(a.parent))
    tb = pipe.create_task("direct_merge", opts, [("p01.png", b / "p01.png")],
                          source_folder=str(b.parent))
    task_a = _wait(pipe, ta.id)
    task_b = _wait(pipe, tb.id)
    assert task_a.status == "done", (task_a.status, task_a.error, task_a.logs[-8:])
    assert task_b.status == "done", (task_b.status, task_b.error, task_b.logs[-8:])
    names = sorted(p.name for p in out.glob("001*.pdf"))
    assert names == ["001.pdf", "001_2.pdf"], names
    for name in names:
        doc = fitz.open(str(out / name))
        try:
            assert doc.page_count == 1
        finally:
            doc.close()
    assert not list(out.glob("*.part"))
