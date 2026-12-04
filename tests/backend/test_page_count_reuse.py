"""页数复用链路（taskflow #3）：同一目录的 ``archive.page_count`` 只在快照构建处发生。

背景：旧链路里「选目录 → 预览 → 提交 → 运行规划」会把同一批 PDF/TIFF 数页
**4 次**（/api/scan、/api/tasks、/api/tasks/preview、运行时规划），目标机磁盘
40 MB/s 时每次都是白等。改造后页数的**唯一计数入口**是快照构建处（路由层
扫描/复核），后续规划/复核一律从任务快照（FileState / counts 映射）复用。

本文件用 monkeypatch 包装 ``archive.page_count`` 计数，逐层断言调用次数；
F1（审核 finding）补了 routes 层直调与**真跑**的运行路径两条腿——函数层
复用 ≠ 端到端复用，契约要落在 ``routes.scan_folder_endpoint`` /
``routes.create_task`` / ``_run_direct_merge`` / ``_run_split_merge`` 上。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from app import pipeline
from app.api import routes
from app.core import archive, fs, volumes


class _FakeFuture:
    """orch.submit 的替身：任务不会被真跑，add_done_callback 挂着不触发。"""

    def add_done_callback(self, cb) -> None:  # noqa: ANN001
        self._cb = cb  # 永不完成，回调不触发

    def exception(self):  # noqa: ANN201
        return None


def _stub_submit(monkeypatch) -> None:
    """阻止 create_task 真跑任务（只要 FileState/规划，不要引擎/线程池）。"""
    monkeypatch.setattr(pipeline.pipeline.orch, "submit",
                        lambda *a, **k: _FakeFuture())


@pytest.fixture
def page_calls(monkeypatch):
    """包装 ``archive.page_count`` 记录每次调用的路径（真实实现照常执行）。"""
    calls: list[str] = []
    real = archive.page_count

    def wrapped(path, *args, **kwargs):
        calls.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(archive, "page_count", wrapped)
    return calls


def _make_pdf(path: Path, pages: int) -> None:
    import pymupdf as fitz

    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=72, height=36).insert_text(
            fitz.Point(5, 20), f"p{i}", fontsize=9)
    doc.save(str(path))
    doc.close()


def _make_tiff(path: Path, pages: int) -> None:
    from PIL import Image

    first = Image.new("RGB", (40, 30), "white")
    rest = [Image.new("RGB", (40, 30), "black") for _ in range(pages - 1)]
    first.save(path, format="TIFF", save_all=True, append_images=rest)


@pytest.fixture
def src_dir(tmp_path, sample_png):
    """一个 PDF（3 页）+ 一个多页 TIFF（2 页）+ 一张 PNG 的源目录。"""
    d = tmp_path / "src"
    d.mkdir()
    _make_pdf(d / "doc.pdf", 3)
    _make_tiff(d / "vol.tiff", 2)
    shutil.copy(sample_png, d / "img.png")
    return d


def _entries(scan: dict) -> list[tuple[str, Path]]:
    return [(f["name"], Path(f["path"])) for f in scan["files"]]


# ---------------------------------------------------------------- 扫描 / 快照


def test_scan_folder_counts_each_page_file_once(src_dir, page_calls):
    """快照构建处是唯一的计数入口：每个 PDF/TIFF 恰好数一次。"""
    scan = fs.scan_folder(src_dir)
    assert scan["total_pages"] == 3 + 2 + 1
    assert len(page_calls) == 2
    assert page_calls.count(str(src_dir / "doc.pdf")) == 1
    assert page_calls.count(str(src_dir / "vol.tiff")) == 1


def test_defer_scan_defers_page_counting(src_dir, page_calls):
    """defer_pages=True（分件合并「秒开」）：零开文件，页数留空待后台补。"""
    scan = fs.scan_folder(src_dir, defer_pages=True)
    assert page_calls == []                      # 枚举零开文件
    by_name = {f["name"]: f for f in scan["files"]}
    assert by_name["doc.pdf"]["pages"] is None
    assert by_name["vol.tiff"]["pages"] is None
    assert by_name["img.png"]["pages"] == 1      # 纯图像立即可用
    assert scan["pages_pending"] is True
    assert scan["pending_count"] == 2
    assert scan["total_pages"] == 1              # 只累计已知页数


def test_fill_snapshot_reuses_pages_without_reopening(src_dir, page_calls):
    """快照 size+mtime 全部一致 → 直接复用页数，不再打开任何文件。"""
    files = fs.scan_folder(src_dir, defer_pages=True)["files"]
    snapshot = [{"path": f["path"], "size": f["size"], "mtime": f["mtime"],
                 "pages": 3 if f["name"] == "doc.pdf" else 2}
                for f in files if f["pages"] is None]
    recount = fs.fill_pages_from_snapshot(files, snapshot)
    assert page_calls == []                      # 一条都没数
    by_name = {f["name"]: f for f in files}
    assert by_name["doc.pdf"]["pages"] == 3
    assert by_name["vol.tiff"]["pages"] == 2
    assert recount == []


def test_fill_snapshot_recounts_only_stale_file(src_dir, page_calls):
    """任一文件 size+mtime 变了 → 只对该文件重数，其余照常复用。"""
    files = fs.scan_folder(src_dir, defer_pages=True)["files"]
    snapshot = [{"path": f["path"], "size": f["size"], "mtime": f["mtime"],
                 "pages": 3 if f["name"] == "doc.pdf" else 2}
                for f in files if f["pages"] is None]
    # 模拟 doc.pdf 在扫描后被改动（size 变化 → 复核失败）
    for s in snapshot:
        if s["path"].endswith("doc.pdf"):
            s["size"] = int(s["size"]) + 1
    recount = fs.fill_pages_from_snapshot(files, snapshot)
    assert page_calls == [str(src_dir / "doc.pdf")]   # 只重数这一个
    by_name = {f["name"]: f for f in files}
    assert by_name["doc.pdf"]["pages"] == 3           # 现场数回真值
    assert by_name["vol.tiff"]["pages"] == 2          # 复用快照
    assert recount == [str(src_dir / "doc.pdf")]


def test_fill_without_snapshot_keeps_old_behavior(src_dir, page_calls):
    """不带快照 → 全部现场数页（旧调用行为不变）。"""
    files = fs.scan_folder(src_dir, defer_pages=True)["files"]
    recount = fs.fill_pages_from_snapshot(files, None)
    assert sorted(recount) == [str(src_dir / "doc.pdf"), str(src_dir / "vol.tiff")]
    assert len(page_calls) == 2


def test_fill_snapshot_ignores_bad_entries(src_dir, page_calls):
    """快照里的脏数据（缺页数/负数/size 对不上）按不匹配处理，不影响其余条目。"""
    files = fs.scan_folder(src_dir, defer_pages=True)["files"]
    snapshot = [{"path": f["path"], "size": f["size"], "mtime": f["mtime"],
                 "pages": 3 if f["name"] == "doc.pdf" else 2}
                for f in files if f["pages"] is None]
    snapshot[1]["pages"] = 0                        # 非法页数 → 不盲信
    fs.fill_pages_from_snapshot(files, snapshot)
    by_name = {f["name"]: f for f in files}
    assert by_name["doc.pdf"]["pages"] == 3         # 合法条目复用
    assert by_name["vol.tiff"]["pages"] == 2        # 非法条目现场数回真值
    assert page_calls == [str(src_dir / "vol.tiff")]


# ---------------------------------------------------------------- 规划复用


def test_plan_direct_groups_reuses_counts(src_dir, page_calls, tmp_path):
    """plan_direct_groups 带 counts：规划阶段零读盘；缺项才现场数页。"""
    entries = [("doc.pdf", src_dir / "doc.pdf"), ("vol.tiff", src_dir / "vol.tiff"),
               ("img.png", src_dir / "img.png")]
    counts = {str(src_dir / "doc.pdf"): 3, str(src_dir / "vol.tiff"): 2,
              str(src_dir / "img.png"): 1}
    planned = pipeline.plan_direct_groups(
        entries, src_dir, {}, tmp_path / "out", counts=counts)
    assert page_calls == []
    assert [g["pages"] for g in planned] == [6]     # 一组（同在 src 根）

    # 缺页数的文件才现场数页（PNG 的 page_count 不开文件、恒 1，但同样走 fallback）
    pipeline.plan_direct_groups(
        entries, src_dir, {}, tmp_path / "out",
        counts={str(src_dir / "doc.pdf"): 3})
    assert page_calls == [str(src_dir / "vol.tiff"), str(src_dir / "img.png")]


def test_plan_direct_groups_without_counts_keeps_old_behavior(src_dir, page_calls, tmp_path):
    """不传 counts 的旧调用行为不变：规划阶段自己逐文件数页。"""
    entries = [("doc.pdf", src_dir / "doc.pdf"), ("vol.tiff", src_dir / "vol.tiff")]
    pipeline.plan_direct_groups(entries, src_dir, {}, tmp_path / "out")
    assert len(page_calls) == 2


def test_build_volume_streams_reuses_counts(tmp_path, page_calls):
    """卷流构建（分件合并按目录分卷）复用 counts，缺项才现场数页。"""
    d = tmp_path / "root"
    (d / "卷一").mkdir(parents=True)
    (d / "卷二").mkdir()
    _make_pdf(d / "卷一" / "a.pdf", 3)
    _make_tiff(d / "卷二" / "b.tiff", 2)
    entries = [("a.pdf", d / "卷一" / "a.pdf"), ("b.tiff", d / "卷二" / "b.tiff")]
    counts = {str(d / "卷一" / "a.pdf"): 3, str(d / "卷二" / "b.tiff"): 2}
    streams = volumes.build_volume_streams(entries, d, counts=counts)
    assert page_calls == []
    assert [(s.name, s.pages) for s in streams] == [("卷一", 3), ("卷二", 2)]

    # 缺项 fallback：只数缺的那本
    streams = volumes.build_volume_streams(
        entries, d, counts={str(d / "卷一" / "a.pdf"): 3})
    assert page_calls == [str(d / "卷二" / "b.tiff")]
    assert [(s.name, s.pages) for s in streams] == [("卷一", 3), ("卷二", 2)]


def test_page_stream_reuses_counts(src_dir, page_calls):
    """PageStream 以 counts= 复用（_run_split_merge 的用法）。"""
    paths = [src_dir / "doc.pdf", src_dir / "vol.tiff"]
    counts = {str(paths[0]): 3, str(paths[1]): 2}
    stream = archive.PageStream(paths, 300, counts=counts)
    try:
        assert stream.total == 5
    finally:
        stream.close()
    assert page_calls == []                          # 零读盘


# ---------------------------------------------------------------- 全链路


def test_full_chain_counts_once_per_file(tmp_path, src_dir, page_calls, monkeypatch):
    """验收 #1：选目录 → 预览 → 提交 → 运行规划 后，page_count 总次数 = 文件数。

    （现状基线 4×：/api/scan、/api/tasks、/api/tasks/preview、运行时规划各一遍）
    """
    scan = fs.scan_folder(src_dir)                   # ① 选目录：快照构建（2 次）
    entries = _entries(scan)
    pages = {f["path"]: int(f["pages"]) for f in scan["files"]}
    assert len(page_calls) == 2

    opts = {"output_dir": str(tmp_path / "out")}

    # ② 预览：复用快照，不再读盘
    pipeline.pipeline.preview("direct_merge", opts, entries,
                              source_folder=str(src_dir), pages=pages)
    assert len(page_calls) == 2

    # ③ 提交：不真跑任务（submit 置空），页数/大小/相对目录进 FileState
    _stub_submit(monkeypatch)
    sizes = {f["name"]: int(f["size"]) for f in scan["files"]}
    meta = {name: {"pages": pages[str(path)], "size": sizes[name], "rel": ""}
            for name, path in entries}
    task = pipeline.pipeline.create_task(
        "direct_merge", opts, entries, source_folder=str(src_dir), file_meta=meta)
    assert len(page_calls) == 2
    by_name = {f.name: f for f in task.files}
    assert by_name["doc.pdf"].pages == 3
    assert by_name["vol.tiff"].pages == 2
    assert by_name["img.png"].pages == 1
    assert by_name["doc.pdf"].size == sizes["doc.pdf"]

    # ④ 运行规划：counts 来自任务快照，PageStream 以 counts= 复用
    counts = {str(Path(task.paths[f.name])): f.pages
              for f in task.files if f.pages > 0}
    planned = pipeline.plan_direct_groups(
        entries, src_dir, opts, Path(tmp_path / "out"), counts=counts)
    assert len(page_calls) == 2
    assert [g["pages"] for g in planned] == [6]
    stream = archive.PageStream([Path(task.paths[f.name]) for f in task.files],
                                300, counts=counts)
    try:
        assert stream.total == 6
    finally:
        stream.close()

    # 总账：每个 PDF/TIFF 恰好一次
    assert len(page_calls) == 2
    assert page_calls.count(str(src_dir / "doc.pdf")) == 1
    assert page_calls.count(str(src_dir / "vol.tiff")) == 1


# ---------------------------------------------------------------- 任务快照字段


def test_create_task_filestate_keeps_pages_size_rel(tmp_path, src_dir, monkeypatch):
    """FileState 的 pages/size/rel 由 create_task 的 file_meta 传入，不再丢弃。"""
    _stub_submit(monkeypatch)
    saved = [("doc.pdf", src_dir / "doc.pdf")]
    meta = {"doc.pdf": {"pages": 3, "size": 12345, "rel": "sub"}}
    task = pipeline.pipeline.create_task(
        "direct_merge", {"output_dir": str(tmp_path / "out")}, saved,
        source_folder=str(src_dir), file_meta=meta)
    f = task.files[0]
    assert (f.pages, f.size, f.rel) == (3, 12345, "sub")


def test_create_task_without_meta_keeps_old_fields(tmp_path, src_dir, monkeypatch):
    """不传 file_meta 的旧调用行为不变：pages/size/rel 回落旧默认。"""
    _stub_submit(monkeypatch)
    task = pipeline.pipeline.create_task(
        "direct_merge", {"output_dir": str(tmp_path / "out")},
        [("doc.pdf", src_dir / "doc.pdf")], source_folder=str(src_dir))
    f = task.files[0]
    assert f.pages == 0 and f.size == 0


def test_safe_file_skip_existing_uses_filestate_pages(tmp_path, src_dir, page_calls):
    """skip_existing 判定优先用 FileState.pages（任务快照），没快照才现场数页。"""
    out_root = tmp_path / "out"
    t = pipeline.Task(
        id="t-skip", target="pdf2jpg", options={"skip_existing": True},
        paths={"doc.pdf": str(src_dir / "doc.pdf")},
        files=[pipeline.FileState(name="doc.pdf", pages=3)],
        out_dir=str(out_root), rel={"doc.pdf": ""}, stems={})
    out = pipeline._convert_out_path("pdf2jpg", out_root, "", "doc", 3, t.options)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"x")

    pipeline.pipeline._safe_file(t, t.files[0])
    assert t.files[0].status == "skipped"
    assert page_calls == []                          # 快照有页数 → 零读盘

    # 没快照（pages=0）→ 旧 fallback：现场数页
    t2 = pipeline.Task(
        id="t-skip2", target="pdf2jpg", options={"skip_existing": True},
        paths={"doc.pdf": str(src_dir / "doc.pdf")},
        files=[pipeline.FileState(name="doc.pdf", pages=0)],
        out_dir=str(out_root), rel={"doc.pdf": ""}, stems={})
    pipeline.pipeline._safe_file(t2, t2.files[0])
    assert t2.files[0].status == "skipped"
    assert page_calls == [str(src_dir / "doc.pdf")]
    assert t2.files[0].pages == 3                    # 数回的页数写回 FileState


# ---------------------------------------------------------------- routes 层直调（F1）

_PDF = "doc.pdf"
_TIFF = "vol.tiff"


def _terminal_seen(events: list[dict], timeout: float = 15.0) -> bool:
    """等后台补页线程的终态事件（files==[]）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if any(e.get("files") == [] for e in events):
            return True
        time.sleep(0.02)
    return False


def test_scan_endpoint_defer_batches_scan_progress(src_dir, page_calls, monkeypatch):
    """/api/scan defer_pages：响应零开文件；scan_progress 按批（``_PAGE_FILL_BATCH``）
    推送，最后一批 ``files: []`` 为终态（F1）。审核 Minor④ 回归：旧断言
    ``len≤64`` 只有 2 个待数页文件时恒真——这里把批常量注入成 1、给足 3 个
    PDF/TIFF，断言「确实分了 3 批、每批恰 1 个文件」。"""
    events: list[dict] = []
    monkeypatch.setattr(routes.bus, "publish",
                        lambda type_, data: events.append(data))
    # 后台线程是异步起跑的：用 gate 卡住数页，才能确定性断言「响应零读盘」
    gate = threading.Event()
    real_count = fs._count_pages
    monkeypatch.setattr(fs, "_count_pages",
                        lambda paths: (gate.wait(10), real_count(paths))[1])
    _make_pdf(src_dir / "extra.pdf", 1)              # 第 3 个待数页文件
    monkeypatch.setattr(routes, "_PAGE_FILL_BATCH", 1)   # 每文件一批
    resp = routes.scan_folder_endpoint(
        {"folder": str(src_dir), "recursive": True, "defer_pages": True, "page_policy": "legacy"})
    assert resp["pages_pending"] is True and resp["pending_count"] == 3
    by_name = {f["name"]: f for f in resp["files"]}
    assert (by_name[_PDF]["pages"], by_name[_TIFF]["pages"],
            by_name["extra.pdf"]["pages"]) == (None, None, None)
    assert by_name["img.png"]["pages"] == 1          # 纯图像立即可用
    assert page_calls == []                          # 线程被卡住：响应时还没数页
    gate.set()

    assert _terminal_seen(events), f"终态事件没到：{events}"
    batches = [e for e in events if e["files"]]
    assert len(batches) == 3, f"批常量=1 时应正好 3 批：{events}"
    assert all(len(b["files"]) == 1 for b in batches)
    assert {b["files"][0]["path"] for b in batches} == {
        str(src_dir / _PDF), str(src_dir / _TIFF), str(src_dir / "extra.pdf")}
    assert all(b["folder"] == str(src_dir.resolve()) for b in batches)
    # 页数确实被补上了（每个 PDF/TIFF 恰好数一次）
    assert sorted(page_calls) == [str(src_dir / _PDF), str(src_dir / "extra.pdf"),
                                  str(src_dir / _TIFF)]


def test_spawn_page_fill_merges_new_files_into_running_thread(src_dir, page_calls,
                                                              monkeypatch):
    """F4：同目录重复请求**并入**在跑线程的队列——两次扫描间新增的 PDF/TIFF
    也能被数到，而不是被旧线程的初始列表漏掉。"""
    events: list[dict] = []
    monkeypatch.setattr(routes.bus, "publish",
                        lambda type_, data: events.append(data))
    real_count = fs._count_pages
    entered = threading.Event()
    gate = threading.Event()

    def gated_count(paths):
        entered.set()                                # 第一批已进入数页（线程活着）
        gate.wait(10)
        return real_count(paths)

    monkeypatch.setattr(fs, "_count_pages", gated_count)
    scan1 = fs.scan_folder(src_dir, defer_pages=True)
    routes._spawn_page_fill(scan1, fs)
    assert entered.wait(5), "补页线程没启动"

    # 线程被 gate 卡住期间：目录新增一个 PDF，第二次扫描 → 去重命中 → 并入
    _make_pdf(src_dir / "new.pdf", 1)
    scan2 = fs.scan_folder(src_dir, defer_pages=True)
    routes._spawn_page_fill(scan2, fs)
    gate.set()

    assert _terminal_seen(events), f"终态事件没到：{events}"
    # 并入成功：scan2 新增的 new.pdf 也被数到页（漏掉就是只数旧两个）
    assert page_calls.count(str(src_dir / "new.pdf")) == 1
    assert {str(src_dir / "new.pdf"), str(src_dir / _PDF),
            str(src_dir / _TIFF)} <= set(page_calls)
    by_name = {f["name"]: f for f in scan2["files"]}
    assert by_name["new.pdf"]["pages"] == 1
    assert by_name[_PDF]["pages"] == 3               # scan2 的文件 dict 也在队列里被回填


def test_spawn_page_fill_no_merge_into_dying_thread(src_dir, page_calls, monkeypatch):
    """审核 Minor① 回归（609fa97 复现路径）：终态判定/弹出标记与并入必须同锁。

    旧实现的窗口：线程取完队列 → break → 终态发布（bus.publish 内阻塞）
    → finally 弹标记，全程无锁；此时第二次扫描把新文件并进濒死队列后直接
    return，新文件永远 pages=None（终态一到前端按非 null 求和 → 总页数偏
    小）。这里在**终态事件**的发布里阻塞（此时旧实现还握着「还活着」标记
    却已不再取队列），窗口内并发并入新 PDF，断言它仍被数到页。
    """
    events: list[dict] = []
    real_publish = routes.bus.publish
    entered = threading.Event()
    gate = threading.Event()

    def gated_publish(type_, data):
        if type_ == "scan_progress" and data.get("files") == [] and not entered.is_set():
            # 终态事件：队列已空、线程即将退出 —— 旧实现从 break 到 finally
            # 弹标记之间无锁，并发扫描会并进濒死队列
            entered.set()
            gate.wait(10)
        events.append({"type": type_, **data})
        return real_publish(type_, data)

    monkeypatch.setattr(routes.bus, "publish", gated_publish)
    scan1 = fs.scan_folder(src_dir, defer_pages=True)
    routes._spawn_page_fill(scan1, fs)
    assert entered.wait(5), "补页线程没发终态（没卡到终态发布的窗口）"

    # 线程阻塞在终态发布里：目录新增 PDF，第二次扫描并入
    _make_pdf(src_dir / "new.pdf", 1)
    scan2 = fs.scan_folder(src_dir, defer_pages=True)
    routes._spawn_page_fill(scan2, fs)
    gate.set()

    assert _terminal_seen(events), f"终态事件没到：{events}"
    # 新文件在窗口内并入，仍被数到页（旧实现：永远数不到）
    assert page_calls.count(str(src_dir / "new.pdf")) == 1
    by_name = {f["name"]: f for f in scan2["files"]}
    assert by_name["new.pdf"]["pages"] == 1
    # 终态语义：新文件的 done 事件之后必须还有一次终态（并入它的线程负责收尾；
    # 旧实现根本没有这个 done 事件）
    new_done_idx = next(i for i, e in enumerate(events)
                        if any(f["path"].endswith("new.pdf") for f in e.get("files", [])))
    assert any(e.get("files") == [] for e in events[new_done_idx + 1:]), \
        f"新文件页数到达后没有终态收尾：{events}"
    # 线程退出后不留「还活着」标记（泄漏会让后续请求永远并入死队列）
    folder_key = str(src_dir.resolve())
    deadline = time.time() + 5
    while time.time() < deadline and folder_key in routes._page_fill_active:
        time.sleep(0.02)
    assert folder_key not in routes._page_fill_active


def test_create_task_endpoint_with_snapshot_route(src_dir, page_calls, monkeypatch,
                                                  tmp_path):
    """POST /api/tasks 带 snapshot：全匹配 → 复核零读盘；mtime 变了 → 只重数该文件。

    （taskflow #10 之后路由收 ``Request``、显式解析 multipart——经
    ``test_routes_snapshot_size.post_create_task`` 构造真 multipart 请求体直调。）
    """
    from test_routes_snapshot_size import post_create_task

    _stub_submit(monkeypatch)

    def _fields(pages_off: str | None = None, out: str = "out") -> dict[str, str]:
        scan = fs.scan_folder(src_dir)               # 非 defer：pages 已填好
        page_calls.clear()                           # 快照构建本身要数页，清掉再复核
        items = []
        for f in scan["files"]:
            if f["pages"] is not None:               # PDF/TIFF（+页数=1 的图像）
                mtime = f["mtime"]
                if pages_off == f["name"]:
                    mtime += 1.0                     # 模拟文件被改动
                items.append({"path": f["path"], "size": f["size"],
                              "mtime": mtime, "pages": int(f["pages"])})
        return {
            "source_folder": str(src_dir),
            "recursive": "true",
            "target": "direct_merge",
            "options": json.dumps({"output_format": "pdf", "auto_rotate": False,
                                   "output_dir": str(tmp_path / out)}),
            "snapshot": json.dumps(items),
        }

    # 全部一致：服务端复核零读盘
    r = post_create_task(_fields())
    assert page_calls == []
    task_id = r["task_id"]
    t = pipeline.pipeline.tasks[task_id]
    assert {f.name: f.pages for f in t.files} == {_PDF: 3, _TIFF: 2, "img.png": 1}

    # 一个文件 mtime 变了：只对它重数
    pipeline.pipeline.tasks.pop(task_id, None)
    pipeline.pipeline._order.remove(task_id)
    r2 = post_create_task(_fields(pages_off=_PDF, out="out2"))
    assert page_calls == [str(src_dir / _PDF)]       # 只重数失配的那一个
    t2 = pipeline.pipeline.tasks[r2["task_id"]]
    assert {f.name: f.pages for f in t2.files} == {_PDF: 3, _TIFF: 2, "img.png": 1}


# ---------------------------------------------------------------- 运行路径真跑（F1）


@pytest.fixture
def pipe():
    p = pipeline.Pipeline()
    try:
        yield p
    finally:
        p.shutdown()


def _wait(t, timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline and t.status in ("queued", "running"):
        time.sleep(0.05)
    return t


def _snapshot_entries(src, page_calls):
    """routes 层 _scan_entries + snapshot：返回 (entries, folder, meta)。"""
    scan = fs.scan_folder(src)                       # 快照构建（唯一计数入口）
    snapshot = [{"path": f["path"], "size": f["size"], "mtime": f["mtime"],
                 "pages": int(f["pages"])} for f in scan["files"]]
    page_calls.clear()
    entries, folder, meta = routes._scan_entries(str(src), True, snapshot)
    assert page_calls == []                          # 复核零读盘
    return entries, folder, meta


def test_direct_merge_run_plans_from_snapshot(tmp_path, src_dir, page_calls, pipe):
    """真跑 _run_direct_merge：counts 经 job["counts"] 进 PageStream，规划+流水
    全程零 page_count（页数只来自任务快照）。"""
    entries, folder, meta = _snapshot_entries(src_dir, page_calls)
    t = pipe.create_task("direct_merge",
                         {"output_format": "pdf", "auto_rotate": False,
                          "output_dir": str(tmp_path / "out")},
                         entries, source_folder=folder, file_meta=meta)
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert (tmp_path / "out" / "src.pdf").is_file()
    # 运行全程零读盘：规划、PageStream、导出全走快照
    assert page_calls == []


def test_split_merge_run_plans_from_snapshot(tmp_path, src_dir, page_calls, pipe):
    """真跑 _run_split_merge：PageStream 以 counts= 复用，零 page_count。"""
    entries, folder, meta = _snapshot_entries(src_dir, page_calls)
    rows = [{"volume_no": "V", "file_no": "F1", "page_spec": "1-3", "title": "前件"},
            {"volume_no": "V", "file_no": "F2", "page_spec": "4-5", "title": "后件"}]
    t = pipe.create_task("split_merge",
                         {"rows": rows, "output_format": "pdf", "auto_rotate": False,
                          "output_dir": str(tmp_path / "out")},
                         entries, source_folder=folder, file_meta=meta)
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert [f.name for f in t.files] == ["F1", "F2"]
    assert all(f.status == "done" for f in t.files)
    # 页流顺序 = 自然排序（doc.pdf 3 页在前、vol.tiff 2 页在后），count 全部来自快照
    assert page_calls == []


@pytest.fixture
def defer_tiff_dir(tmp_path, sample_tiff):
    folder = tmp_path / "defer-tiff"
    folder.mkdir()
    shutil.copyfile(sample_tiff, folder / sample_tiff.name)
    return folder, archive.page_count(sample_tiff)


def _post_defer_scan(folder):
    """直接向 ASGI router POST，不依赖可选的 TestClient/httpx 包。"""
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(routes.router)
    body = json.dumps({"folder": str(folder), "defer_pages": True, "page_policy": "legacy"}).encode()
    sent = []
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": "/api/scan",
        "raw_path": b"/api/scan", "query_string": b"", "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8013),
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 200
    return json.loads(b"".join(m.get("body", b"") for m in sent))


def test_defer_scan_small_tiff_returns_completed_snapshot(defer_tiff_dir):
    """A：小目录的完成页数必须随 HTTP 快照返回，不能依赖先到的 WS。"""
    folder, expected = defer_tiff_dir
    response = _post_defer_scan(folder)
    assert response["pages_pending"] is False
    assert response["files"][0]["pages"] == expected


def test_defer_scan_retry_refreshes_pending_snapshot(defer_tiff_dir, monkeypatch):
    """B：首次不等待会 pending；恢复短等待后重扫可拿到完整快照。"""
    folder, expected = defer_tiff_dir
    gate = threading.Event()
    real_count = fs._count_pages
    real_spawn = routes._spawn_page_fill
    threads = []

    def spawn(scan, fsmod):
        thread = real_spawn(scan, fsmod)
        if thread is not None:
            threads.append(thread)
        return thread

    monkeypatch.setattr(routes, "_spawn_page_fill", spawn)
    monkeypatch.setattr(routes, "_PAGE_FILL_JOIN_S", 0.0)
    monkeypatch.setattr(fs, "_count_pages",
                        lambda paths: (gate.wait(10), real_count(paths))[1])
    try:
        first = _post_defer_scan(folder)
        assert first["pages_pending"] is True
        assert first["files"][0]["pages"] is None
    finally:
        gate.set()
        for thread in threads:
            thread.join(5)
    monkeypatch.setattr(routes, "_PAGE_FILL_JOIN_S", 0.25)
    second = _post_defer_scan(folder)
    assert second["pages_pending"] is False
    assert second["files"][0]["pages"] == expected


def test_spawn_page_fill_returns_thread_without_join(defer_tiff_dir, monkeypatch):
    """C：不等待时仍返回真实 Thread，并入已有队列时返回 None。"""
    folder, _ = defer_tiff_dir
    gate = threading.Event()
    real_count = fs._count_pages
    monkeypatch.setattr(routes, "_PAGE_FILL_JOIN_S", 0.0)
    monkeypatch.setattr(fs, "_count_pages",
                        lambda paths: (gate.wait(10), real_count(paths))[1])
    thread = routes._spawn_page_fill(fs.scan_folder(folder, defer_pages=True), fs)
    try:
        assert isinstance(thread, threading.Thread)
        thread.join(routes._PAGE_FILL_JOIN_S)
        assert thread.is_alive()
        assert routes._spawn_page_fill(fs.scan_folder(folder, defer_pages=True), fs) is None
    finally:
        gate.set()
        if isinstance(thread, threading.Thread):
            thread.join(5)


def test_scan_route_cache_survives_event_before_response(tmp_path, monkeypatch):
    """真实路由+补页线程：快速终态先于响应应用时，响应/pages 仍完整。"""
    folder = tmp_path / "early"
    folder.mkdir()
    for i in range(80):
        (folder / f"{i}.pdf").write_bytes(b"pdf")
    monkeypatch.setattr(fs, "_count_pages", lambda paths: [i % 5 + 1 for i, _ in enumerate(paths)])
    monkeypatch.setattr(routes, "_PAGE_FILL_BATCH", 64)
    routes._page_cache.clear()
    response = _post_defer_scan(folder)
    deadline = time.time() + 5
    while time.time() < deadline and str(folder.resolve()) in routes._page_fill_active:
        time.sleep(.01)
    pages = routes.scan_pages_endpoint(str(folder))
    assert pages["complete"] and len(pages["pages"]) == 80
    assert not any(f["pages"] is None for f in response["files"])
    assert response["total_pages"] == sum(f["pages"] for f in response["files"])


def test_scan_route_rescan_during_fill_reuses_cached_batch(tmp_path, monkeypatch):
    """真实路由重扫并入：已取出批次也从缓存回填，pages 最终覆盖全目录。"""
    folder = tmp_path / "rescan"
    folder.mkdir()
    for i in range(130):
        (folder / f"{i}.pdf").write_bytes(b"pdf")
    entered, first_gate, second_entered, second_gate = (
        threading.Event(), threading.Event(), threading.Event(), threading.Event())
    calls = []

    def slow_count(paths):
        calls.extend(map(str, paths))
        if not entered.is_set():
            entered.set()
            first_gate.wait(5)
        else:
            second_entered.set()
            second_gate.wait(5)
        return [2] * len(paths)

    monkeypatch.setattr(fs, "_count_pages", slow_count)
    monkeypatch.setattr(routes, "_PAGE_FILL_BATCH", 64)
    monkeypatch.setattr(routes, "_PAGE_FILL_JOIN_S", 0)
    routes._page_cache.clear()
    first = _post_defer_scan(folder)
    assert entered.wait(5)
    # 允许第一批写入 cache，再发起第二次真实路由调用。
    first_gate.set()
    deadline = time.time() + 5
    while time.time() < deadline and not second_entered.is_set():
        time.sleep(.01)
    second = _post_defer_scan(folder)
    assert all(f["pages"] == 2 for f in second["files"][:64])
    second_gate.set()
    deadline = time.time() + 5
    while time.time() < deadline and str(folder.resolve()) in routes._page_fill_active:
        time.sleep(.01)
    result = routes.scan_pages_endpoint(str(folder))
    assert result["complete"] and len(result["pages"]) == 130
    assert sum(result["pages"].values()) == 260
    assert second["total_pages"] == 128
    assert sum(f["pages"] is None for f in second["files"]) == 66
    assert len(calls) == 130


def test_scan_pages_ignores_replaced_file(tmp_path, monkeypatch):
    folder = tmp_path / "replace"
    folder.mkdir()
    file = folder / "one.pdf"
    file.write_bytes(b"old")
    st = file.stat()
    routes._page_cache[str(folder.resolve())] = {str(file): (st.st_size, st.st_mtime_ns, 9)}
    file.write_bytes(b"replacement longer")
    result = routes.scan_pages_endpoint(str(folder))
    assert result["pages"] == {} and result["complete"] is False


def test_spawn_page_fill_without_generation_publishes_terminal(src_dir, monkeypatch):
    """旧调用者不带 generation：真实补页线程仍发终态，快照与恢复接口均完整。"""
    events: list[dict] = []
    monkeypatch.setattr(routes.bus, "publish",
                        lambda type_, data: events.append(data))
    monkeypatch.setattr(fs, "_count_pages", lambda paths: [4] * len(paths))
    scan = fs.scan_folder(src_dir, defer_pages=True)
    assert "generation" not in scan
    thread = routes._spawn_page_fill(scan, fs)
    assert thread is not None
    thread.join(5)
    assert not thread.is_alive()
    terminals = [e for e in events if e.get("files") == []]
    assert len(terminals) == 1, f"缺 generation 不应打断终态发布：{events}"
    assert terminals[0]["generation"] == 0
    assert scan["pages_pending"] is False and scan["pending_count"] == 0
    assert scan["total_pages"] == 9
    recovered = routes.scan_pages_endpoint(str(src_dir))
    assert recovered["complete"] is True and len(recovered["pages"]) == 2


def test_early_terminal_recovers_unapplied_pending_response(tmp_path, monkeypatch):
    """HTTP 已复制 pending 快照但尚未应用，真实线程先收尾：缓存覆盖跨批全文件。"""
    folder = tmp_path / "unapplied"
    folder.mkdir()
    for i in range(70):
        (folder / f"{i}.pdf").write_bytes(b"pdf")
    entered, gate = threading.Event(), threading.Event()
    events: list[dict] = []

    def count(paths):
        entered.set()
        assert gate.wait(5), "测试未释放计数线程"
        return [3] * len(paths)

    monkeypatch.setattr(fs, "_count_pages", count)
    monkeypatch.setattr(routes, "_PAGE_FILL_JOIN_S", 0)
    monkeypatch.setattr(routes.bus, "publish",
                        lambda type_, data: events.append(data))
    try:
        # 保留响应但不「应用」；数页线程仍被阻塞，确保它是过时的 pending 副本。
        response = _post_defer_scan(folder)
        assert entered.wait(5)
        assert response["pages_pending"] and response["total_pages"] == 0
    finally:
        gate.set()
    assert _terminal_seen(events, timeout=5), f"终态未先到：{events}"
    assert all(f["pages"] is None for f in response["files"])
    recovered = routes.scan_pages_endpoint(response["folder"])
    assert recovered["complete"] is True
    assert set(recovered["pages"]) == {f["path"] for f in response["files"]}
    assert sum(recovered["pages"].values()) == 210


@pytest.mark.parametrize("is_file", [False, True])
def test_scan_pages_invalid_directory_returns_400(tmp_path, is_file):
    from fastapi import HTTPException

    folder = tmp_path / "invalid"
    if is_file:
        folder.write_text("not a directory", encoding="utf-8")
    with pytest.raises(HTTPException) as caught:
        routes.scan_pages_endpoint(str(folder))
    assert caught.value.status_code == 400
    detail = caught.value.detail
    assert ("这不是文件夹：" if is_file else "目录不存在：") in detail
    assert "本次没有扫描，清单未更新" in detail
    assert "请" in detail


def test_scan_endpoint_file_path_is_four_element_400(tmp_path):
    """选成文件而不是文件夹：对象 + 发生 + 影响 + 下一步都要说清。"""
    from fastapi import HTTPException

    f = tmp_path / "package.json"
    f.write_text("{}", encoding="utf-8")
    with pytest.raises(HTTPException) as caught:
        routes.scan_folder_endpoint({"folder": str(f)})
    detail = caught.value.detail
    assert caught.value.status_code == 400
    assert detail.startswith("这不是文件夹：")
    assert "本次没有扫描，清单未更新。" in detail
    assert "请选择一个文件夹" in detail


def test_scan_endpoints_share_permission_denied_four_element_400(tmp_path, monkeypatch):
    """根目录无权限：/api/scan 与后台补页用的 /api/scan/pages 文案必须一致。"""
    from fastapi import HTTPException

    folder = tmp_path / "locked"
    folder.mkdir()
    real_scandir = fs.os.scandir

    def denied(path):
        if Path(path).resolve() == folder.resolve():
            raise PermissionError(13, "拒绝访问", str(path))
        return real_scandir(path)

    monkeypatch.setattr(fs.os, "scandir", denied)
    details = []
    for call in (lambda: routes.scan_folder_endpoint({"folder": str(folder)}),
                 lambda: routes.scan_pages_endpoint(str(folder))):
        with pytest.raises(HTTPException) as caught:
            call()
        assert caught.value.status_code == 400
        details.append(caught.value.detail)
    assert details[0] == details[1]
    detail = details[0]
    assert "没有权限读取目录" in detail
    assert "本次没有扫描，清单未更新。" in detail
    assert "请换一个有权限的目录" in detail
