"""Run with pytest -s tests/backend/test_scan_index.py for the reproducible benchmark."""
import json
import os
from pathlib import Path
import threading
import time
from concurrent.futures import Future
from contextlib import closing

import psutil
import pymupdf
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from PIL import Image

from app.api import routes
from app import pipeline as pipeline_module
from app.core import fs, scan_index as ix
from app.pipeline import Pipeline
from test_routes_snapshot_size import post_create_task


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setattr(ix, "_scans", {})
    pipe = Pipeline()
    monkeypatch.setattr(routes, "pipeline", pipe)
    monkeypatch.setattr(pipe.orch, "submit", lambda *a: Future())
    yield pipe
    pipe.orch.shutdown()
    if pipe._pool:
        pipe._pool.shutdown()


def fields(scan, out):
    return {"target": "direct_merge", "scan_id": scan.id, "source_folder": str(scan.root),
            "options": json.dumps({"output_dir": str(out), "output_format": "pdf",
                                   "auto_rotate": False, "export_meta": True})}


def wait_scan(response):
    for _ in range(500):
        if response["state"] not in ("scanning", "sorting"):
            return response
        time.sleep(.01)
        response = routes.index_page(response["scan_id"])
    pytest.fail("index did not settle")


def test_real_scan_and_merge(tmp_path, monkeypatch, isolated):
    root = tmp_path / "input"
    for volume in ("卷10", "卷2"):
        d = root / volume
        d.mkdir(parents=True)
        for name in ("10.png", "2.png", ".x.png", "~$temp.png", "1.png"):
            Image.new("RGB", (72, 72), "red").save(d / name)
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        pdf.save(root / "卷2" / "3.pdf")
    expected = fs.scan_folder(root)
    small = routes.scan_folder_endpoint(dict(folder=str(root), index_large=True))
    assert small["complete"] and "scan_id" not in small
    monkeypatch.setattr(fs, "MAX_FILES", 2)
    assert routes.scan_folder_endpoint({"folder": str(root)})["truncated"]
    result = wait_scan(routes.scan_folder_endpoint(dict(folder=str(root), index_large=True)))
    assert result["complete"] and result["folders"] == expected["folders"]
    scan = ix.get(result["scan_id"])
    page = routes.index_page(scan.id, 0, "files")
    assert [(f["rel"], f["pages"]) for f in page["files"]] == [
        (f["rel"], f["pages"]) for f in expected["files"]]
    assert result["total_pages"] == 8
    monkeypatch.setattr(routes, "_tmp_path", lambda name: tmp_path / name)
    listing = Path(routes.export_index(scan.id).path)
    with closing(load_workbook(listing, read_only=True)) as book:
        rows = list(book.active.values)
    assert [row[-1] for row in rows[1:-1]] == [f["rel"] for f in expected["files"]]
    assert rows[-1][3] == 8
    form = fields(scan, tmp_path / "out")
    for invalid in ({"source_folder": str(tmp_path)}, {"target": "split_merge", "options": '{"rows":[{}]}'},
                    {"snapshot": "[]"}, {"scan_id": "invalid"}):
        with pytest.raises(HTTPException):
            post_create_task({**form, **invalid})
    task = isolated.tasks[post_create_task(form)["task_id"]]
    isolated._run_task(task)
    assert task.status == "done", (task.error, task.logs)
    assert task.archive["items"] == 2 and task.archive["pages"] == 8
    for name, n in (("卷2", 5), ("卷10", 3)):
        with pymupdf.open(tmp_path / "out" / (name + ".pdf")) as pdf:
            assert pdf.page_count == n
    assert len(list((tmp_path / "out").glob("*.xlsx"))) == 2
    (root / "卷2" / "1.png").write_bytes(b"changed")
    stale = isolated.tasks[post_create_task(fields(scan, tmp_path / "changed"))["task_id"]]
    isolated._run_task(stale)
    assert stale.status == "error" and not list((tmp_path / "changed").glob("*.pdf"))


def test_retry_flattened_duplicates_after_cancel(tmp_path, monkeypatch, isolated):
    root = tmp_path / "source"
    for parent in ("A", "B"):
        folder = root / parent / "same"
        folder.mkdir(parents=True)
        Image.new("RGB", (64, 64), "red").save(folder / "1.png")
    scan = ix.start(root)
    assert wait_scan(scan.page())["complete"]
    out = tmp_path / "out"
    form = fields(scan, out)
    form["options"] = json.dumps({**json.loads(form["options"]), "keep_structure": False})
    first = isolated.tasks[post_create_task(form)["task_id"]]
    merge = isolated._direct_merge_group

    def cancel_after_one(*args):
        result = merge(*args)
        isolated.cancel(first.id)
        return result

    monkeypatch.setattr(isolated, "_direct_merge_group", cancel_after_one)
    isolated._run_task(first)
    assert first.status == "cancelled" and first.archive["items"] == 1
    assert (out / "same.pdf").exists() and not (out / "same_2.pdf").exists()
    monkeypatch.setattr(isolated, "_direct_merge_group", merge)
    for skipped in (1, 2):
        retry = isolated.tasks[post_create_task(form)["task_id"]]
        isolated._run_task(retry)
        assert retry.status == "done" and retry.archive["skipped"] == skipped
        assert retry.archive["items"] == 2 - skipped
        assert sorted(p.name for p in out.glob("*.pdf")) == ["same.pdf", "same_2.pdf"]


def test_scan_error_cleanup_and_live_task_after_eviction(tmp_path, isolated):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"invalid")
    scan = ix.Scan(tmp_path)
    scan.build()
    assert scan.state == "error" and not scan.path.exists()
    bad.unlink()
    Image.new("RGB", (64, 64)).save(tmp_path / "real.png")
    index = ix.start(tmp_path)
    assert wait_scan(index.page())["complete"]
    job = isolated.tasks[post_create_task(fields(index, tmp_path / "out"))["task_id"]]
    for _ in range(4):
        assert wait_scan(ix.start(tmp_path).page())["complete"]
    with pytest.raises(HTTPException) as exc:
        routes.index_page(index.id)
    assert exc.value.status_code == 404
    isolated._run_task(job)
    assert job.status == "done" and job.scan_index is None


def test_cancel_retry_truncate_and_limit(tmp_path, monkeypatch, isolated):
    started = threading.Event()

    def blocked(root, db, stop):
        started.set()
        stop.wait(3)
        yield "x.jpg", "", 2, 3, 1

    monkeypatch.setattr(ix, "walk", blocked)
    scan = ix.start(tmp_path)
    assert started.wait(3)
    routes.stop_index(scan.id)
    assert wait_scan(scan.page())["state"] == "cancelled"
    monkeypatch.setattr(ix, "MAX_FILES", 2)
    monkeypatch.setattr(ix, "walk", lambda *a: ((str(i)+".jpg", "", 2, 3, 1) for i in range(3)))
    retry = ix.start(tmp_path)
    result = wait_scan(retry.page())
    assert result["truncated"] and result["total_files"] == 2 and not result["complete"]
    with pytest.raises(HTTPException):
        post_create_task(fields(retry, tmp_path))
    with pytest.raises(HTTPException):
        routes.index_page(retry.id, -1)
    with pytest.raises(HTTPException):
        routes.export_index(retry.id)
    monkeypatch.setattr(ix, "MAX_FILES", 3)
    exact = ix.start(tmp_path)
    assert wait_scan(exact.page())["complete"]
    routes.stop_index(exact.id)
    assert exact.page()["state"] == "cancelled" and not exact.page()["complete"]
    with pytest.raises(HTTPException):
        post_create_task(fields(exact, tmp_path))


def test_200k_bounded_scan_and_task(tmp_path, monkeypatch, isolated):
    """Replace disk enumeration only. Real SQLite sort, pagination, multipart and task."""
    n = 200_000

    def inputs(*_):
        for i in range(n - 1, -1, -1):
            folder = f"金甬隧道工程-卷{i // 100}"
            yield os.path.join(folder, f"扫描件{i % 100}.jpg"), folder, 10001, 12345, 1

    monkeypatch.setattr(ix, "walk", inputs)
    process = psutil.Process()
    before = process.memory_info().rss
    peak = before
    stop = threading.Event()

    def sampler():
        nonlocal peak
        while not stop.wait(.01):
            peak = max(peak, process.memory_info().rss)

    sample = threading.Thread(target=sampler, daemon=True)
    sample.start()
    try:
        start = time.perf_counter()
        scan = ix.Scan(tmp_path)
        ix._scans[scan.id] = scan
        scan.build()
        elapsed = time.perf_counter() - start
        assert scan.state == "ready", scan.error
        assert scan.count == scan.pages == n and scan.groups == 2000
        assert scan.max_batch == ix.BATCH
        seen = largest = 0
        for offset in range(0, n, ix.PAGE):
            page = routes.index_page(scan.id, offset, "files")
            assert page["complete"] and page["total_files"] == n and not page["folders"]
            assert len(page["files"]) <= ix.PAGE
            largest = max(largest, len(json.dumps(page, ensure_ascii=False).encode()))
            for f in page["files"]:
                assert f["rel"] == os.path.join(f"金甬隧道工程-卷{seen // 100}", f"扫描件{seen % 100}.jpg")
                seen += 1
        assert seen == n and largest < 256 * 1024
        assert routes.index_page(scan.id, n, "files")["files"] == []
        assert sum(g["files"] for j in range(0, scan.groups, ix.PAGE)
                   for g in routes.index_page(scan.id, j)["folders"]) == n
        form = fields(scan, tmp_path / "out")
        assert len(json.dumps(form)) < 4096 and "snapshot" not in form
        task = isolated.tasks[post_create_task(form)["task_id"]]
        assert post_create_task(form)["deduped"]
        assert len(task.files) == 1 and not task.paths and not task.rel and task.scan_index is scan
        assert isolated.cancel(task.id)
        isolated._run_task(task)
        assert task.status == "cancelled" and task.scan_index is None
        cancelled_at = time.perf_counter()
        scan_peak = peak
        with closing(scan.connect()) as db:
            assert sum(1 for _ in scan.rows(db, "金甬隧道工程-卷1999")) == 100

        # Retry the same handle through the real planner, cursor and task lifecycle.
        # Replace only file stat, image I/O and the output encoder.
        emitted = 0

        class Frame:
            def __init__(self, paths, dpi, counts):
                assert len(paths) == 1 and counts == [1]
                self.path = paths[0]

            def frame(self, pos):
                assert pos == 0
                return self.path

            def close(self):
                pass

        def encode(frames, *args, **kwargs):
            nonlocal emitted
            for path, _, _ in frames:
                assert path.parent.name == f"金甬隧道工程-卷{emitted // 100}"
                assert path.name == f"扫描件{emitted % 100}.jpg"
                emitted += 1

        monkeypatch.setattr(ix, "entry_stat", lambda path: (10001, 12345))
        monkeypatch.setattr(ix.archive, "PageStream", Frame)
        monkeypatch.setattr(isolated, "_orient_frame", lambda frame, task, ocr_context="OCR": (frame, 0))
        monkeypatch.setattr(pipeline_module, "_assemble_output_stream", encode)
        form["options"] = json.dumps({**json.loads(form["options"]), "export_meta": False})
        retry = isolated.tasks[post_create_task(form)["task_id"]]
        isolated._run_task(retry)
        assert retry.status == "done", retry.error
        assert emitted == retry.archive["pages"] == n and retry.archive["items"] == 2000
        assert len(retry.summary()["files"]) == 1
        print(f"\n200k build={elapsed:.2f}s through_cancel={cancelled_at-start:.2f}s "
              f"mock_merge={time.perf_counter()-cancelled_at:.2f}s "
              f"scan_rss_delta={(scan_peak-before)/2**20:.1f}MiB "
              f"peak_rss_delta={(peak-before)/2**20:.1f}MiB db={scan.path.stat().st_size/2**20:.1f}MiB "
              f"max_json={largest}B insert_batch={scan.max_batch}")
    finally:
        stop.set()
        sample.join()
