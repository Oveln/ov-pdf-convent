"""706a1fa 只读缺陷复现；默认全跑，也可传 AUD-01 等编号。断言成立表示缺陷存在。"""
from __future__ import annotations

import asyncio
import concurrent.futures
import os
import sys
import threading
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
TMP = Path(__file__).resolve().parent / "_tmp" / str(os.getpid())
TMP.mkdir(parents=True, exist_ok=True)
os.environ["OV_DATA_DIR"] = str(TMP / "data")
os.environ["OV_OUTPUT_DIR"] = str(TMP / "out")
os.environ["OV_FRONTEND_DIST"] = str(TMP / "no_frontend")
sys.path.insert(0, str(ROOT / "backend"))
from app.api import routes as r
from app.core import archive, fs, raster, searchable, volumes
from app.pipeline import Pipeline, Task, FileState
from PIL import Image
import pymupdf as fitz


def folder(name):
    p = TMP / name
    p.mkdir(exist_ok=True)
    return p


def pdf(p, n):
    with fitz.open() as d:
        for _ in range(n):
            d.new_page(width=10, height=10)
        d.save(p)


def aud01():
    p = folder("cache") / "a.pdf"
    pdf(p, 2)
    key = str(p.parent.resolve())
    f = fs.scan_folder(key, defer_pages=True)["files"][0]
    f["pages"] = archive.page_count(p)
    p.unlink()
    pdf(p, 5)  # 数页完、写缓存前替换
    r._cache_batch(key, [f])
    new = fs.scan_folder(key, defer_pages=True)
    r._prefill_scan_from_cache(new)
    assert new["files"][0]["pages"] == 2 and archive.page_count(p) == 5


def aud02():
    d = folder("broken")
    (d / "a.pdf").write_bytes(b"half-written")
    pdf(d / "b.pdf", 2)
    scan = r.scan_folder_endpoint({"folder": str(d)})
    assert scan["total_pages"] == 3 and not scan["pages_pending"]
    assert scan["files"][0]["pages"] == 1  # 损坏文件被宣告为可信一页


def aud03():
    d = folder("names")
    for sub, name in [("a", "x.png"), ("b", "x.png"), ("c", "x_2.png")]:
        (d / sub).mkdir(exist_ok=True)
        (d / sub / name).write_bytes(b"")
    entries, _, meta = r._scan_entries(str(d), True)
    names = [n for n, _ in entries]
    assert names == ["x.png", "x_2.png", "x_2.png"]
    assert len(dict(entries)) == len(meta) == 2


def aud04():
    d = folder("limits")
    for n in range(3):
        (d / f"{n}.png").write_bytes(b"")
    with patch.object(fs, "MAX_FILES", 2):
        scan = fs.scan_folder(d)
    assert len(scan["files"]) == 2 and not scan.get("truncated")
    real = os.scandir
    with patch.object(fs.os, "scandir", side_effect=lambda p: (_ for _ in ()).throw(PermissionError("denied")) if Path(p) == d else real(p)):
        scan = fs.scan_folder(d)
    assert scan["files"] == [] and not scan.get("errors")


def aud05():
    p = folder("tiff") / "501.tif"
    im = Image.new("RGB", (1, 1), "white")
    im.save(p, save_all=True, append_images=[im] * 500)
    assert archive.page_count(p) == 501
    frames = raster.read_frames(p)
    assert len(frames) == 500
    for f in frames:
        f.close()


def aud06():
    out = folder("writers") / "same.pdf"
    red_ready, blue_ready, red_moved = [threading.Event() for _ in range(3)]
    real = os.replace
    errors = []
    def replace(src, dst):
        if threading.current_thread().name == "red":
            red_ready.set()
            assert blue_ready.wait(5)
            real(src, dst)
            red_moved.set()
        else:
            blue_ready.set()
            assert red_moved.wait(5)
            real(src, dst)
    def work(color):
        try:
            if color == "blue":
                assert red_ready.wait(5)
            searchable.build_image_pdf([Image.new("RGB", (8, 8), color)], 72, 90, out)
        except Exception as e:
            errors.append((color, type(e).__name__))
    with patch.object(searchable.os, "replace", side_effect=replace):
        a = threading.Thread(target=work, args=("red",), name="red")
        b = threading.Thread(target=work, args=("blue",), name="blue")
        a.start(); b.start(); a.join(6); b.join(6)
    assert not a.is_alive() and not b.is_alive()
    with fitz.open(out) as d:
        pix = d[0].get_pixmap()
        color = pix.samples[:3]
    assert color[2] > color[0]  # red 调用成功，实际文件却是 blue
    assert errors == [("blue", "FileNotFoundError")], errors


def aud07():
    streams = [volumes.VolumeStream("卷B", "卷B", pages=10), volumes.VolumeStream("卷C", "卷C", pages=10)]
    plan = volumes.bind_volumes([("卷A", 10, 1), ("卷B", 10, 1)], streams)
    assert plan.ok
    assert plan.bindings["卷A"].stream.name == "卷B"
    assert plan.bindings["卷B"].stream.name == "卷C"


def aud08():
    # 不计性能：让同步扫描主动停在事件循环线程，证明 heartbeat 在其间不能执行。
    class Request:
        async def form(self, **kw):
            return {"target": "pdf2png", "source_folder": str(TMP), "options": "{}"}
    async def run():
        seen = []
        async def heartbeat():
            seen.append("heartbeat")
        def blocked(*args):
            seen.append("scan")
            assert "heartbeat" not in seen
            return [], str(TMP), {}
        class FakeTask:
            id = "fake"
        with patch.object(r.pipeline, "find_active_by_fingerprint", return_value=None), patch.object(r, "_scan_entries", side_effect=blocked), patch.object(r.pipeline, "create_task", return_value=FakeTask()):
            beat = asyncio.create_task(heartbeat())
            await r.create_task(Request())
            assert seen == ["scan"]
            await beat
    asyncio.run(run())


def aud09():
    # 正常完成的目录仍被 latest_scan 强引用；不用大目录制造内存压力。
    keys = []
    for i in range(10):
        d = folder(f"retain-{i}")
        pdf(d / "a.pdf", 1)
        scan = fs.scan_folder(d, defer_pages=True)
        scan["generation"] = r._next_scan_generation(scan["folder"])
        thread = r._spawn_page_fill(scan, fs)
        thread.join(5)
        assert not thread.is_alive()
        keys.append(scan["folder"])
    assert all(k in r._page_fill_latest_scan and k not in r._page_fill_active for k in keys)
    assert len(r._page_cache) <= 8


def aud10():
    # A 已替换池但尚未释放旧引擎，B 开始任务后 A 仍会 close B 正在用的引擎。
    p = Pipeline()
    shutdown_entered, resume = threading.Event(), threading.Event()
    closed = []
    class OldPool:
        def shutdown(self, **kw):
            shutdown_entered.set()
            assert resume.wait(5)
    class Engine:
        def close(self):
            closed.append(p._active)
    p._pool = OldPool()
    p._pool_size = 1
    p._engines[123] = Engine()
    with patch("app.pipeline.settings.get_workers", return_value=2):
        a = threading.Thread(target=p._sync_pool_for_task)
        a.start()
        assert shutdown_entered.wait(5)
        p._sync_pool_for_task()  # B 认为新池已就绪
        with p._pool_lock:
            p._active += 1
        resume.set()
        a.join(5)
    assert closed == [1]
    p._active = 0
    p.shutdown()


def aud11():
    p = Pipeline()
    t = Task(id="cancel", target="image2pdf", options={"output_format": "pdf", "auto_rotate": False})
    f = FileState("a.png")
    d = folder("cancel")
    src = d / f.name
    Image.new("RGB", (2, 2), "white").save(src)
    t.files = [f]
    t.paths[f.name] = str(src)
    t.out_dir = str(d)
    t.stems[f.name] = "a"
    p.tasks[t.id] = t
    def orient(frame, task):
        p.cancel(t.id)  # 解码/方向处理后、组装前取消
        return frame, 0
    with patch.object(p, "_orient_frame", side_effect=orient):
        p._safe_file(t, f)
    assert t.cancelled and f.status == "done" and (d / "a.pdf").exists()
    p.shutdown()


def aud12():
    with patch.object(r.time, "time", return_value=123.456):
        a = r._tmp_path("分件表.xlsx")
        b = r._tmp_path("分件表.xlsx")
    a.write_bytes(b"upload-A")
    b.write_bytes(b"upload-B")
    assert a == b and a.read_bytes() == b"upload-B"


def aud13():
    d = folder("exports")
    src = d / "a.png"
    Image.new("RGB", (2, 2), "white").save(src)
    p = Pipeline()
    t = Task(id="exports", target="split_merge", options={
        "output_dir": str(d / "out"), "output_format": "pdf", "auto_rotate": False,
        "merge_volume": True, "export_catalog": False,
        "rows": [{"volume_no": "V", "file_no": "a", "page_spec": "1"},
                 {"volume_no": "V", "file_no": "b", "page_spec": "2"}],
    })
    t.files = [FileState("a.png", pages=1), FileState("b.png", pages=1)]
    t.paths = {"a.png": str(src), "b.png": str(src)}
    with patch.object(archive, "merge_volume_pdfs", side_effect=OSError("disk full")):
        p._run_task(t)
    assert t.status == "done" and not t.error, (t.status, t.error)
    assert any("案卷合并失败" in log for log in t.logs)
    assert not (d / "out" / "V" / "V_案卷.pdf").exists()
    p.shutdown()


def aud14():
    # 可执行源码回归检查：普通批事件不带 generation，前端只在字段存在时才比较。
    routes = (ROOT / "backend/app/api/routes.py").read_text(encoding="utf-8")
    split = (ROOT / "frontend/src/pages/SplitPage.tsx").read_text(encoding="utf-8")
    assert 'bus.publish("scan_progress", {"folder": folder, "files": done})' in routes
    assert 'typeof d.generation === \'number\' && cur.generation !== d.generation' in split
    assert 'if (typeof d.generation === \'number\' && cur.generation !== d.generation) return' in split


def aud15():
    p = Pipeline()
    barrier = threading.Barrier(2)
    class Orch:
        def __init__(self): self.futures = []
        def submit(self, *args):
            f = concurrent.futures.Future()
            self.futures.append(f)
            return f
        def shutdown(self, **kwargs): pass
    p.orch = Orch()
    def lookup(_fingerprint):
        barrier.wait(5)
        return None
    p.find_active_by_fingerprint = lookup
    args = ("image2pdf", {}, [], "", "same", None)
    made = []
    workers = [threading.Thread(target=lambda: made.append(p.create_task(*args))) for _ in range(2)]
    for w in workers: w.start()
    for w in workers: w.join(5)
    assert all(not w.is_alive() for w in workers)
    assert len(made) == 2 and made[0].id != made[1].id
    assert len(p.tasks) == 2
    p.shutdown()


def aud16():
    release = threading.Event()
    started = []
    lock = threading.Lock()
    def blocked(_paths):
        with lock:
            started.append(threading.current_thread().name)
        assert release.wait(5)
        return [1]
    scans = []
    threads = []
    with patch.object(fs, "_count_pages", side_effect=blocked):
        for i in range(20):
            d = folder(f"parallel-scan-{i}")
            p = d / "a.pdf"
            p.write_bytes(b"mock")
            scan = {"folder": str(d.resolve()), "generation": i + 1,
                    "files": [{"path": str(p), "pages": None}], "pages_pending": True}
            scans.append(scan)
            th = r._spawn_page_fill(scan, fs)
            threads.append(th)
        for _ in range(100):
            if len(started) == 20:
                break
            threading.Event().wait(0.01)
        assert len(started) == 20, len(started)
        release.set()
        for th in threads:
            th.join(5)
            assert not th.is_alive()


CASES = {f"AUD-{i:02}": globals()[f"aud{i:02}"] for i in range(1, 17)}
if __name__ == "__main__":
    for case in sys.argv[1:] or CASES:
        CASES[case]()
        print(f"{case} REPRODUCED")
