"""``app.pipeline`` 任务生命周期 / 无 OCR 真跑的转换路径 / 已定位缺陷回归。

本文件里的任务都在进程内跑（不碰 8010），因此可以放心制造「僵尸任务」而不会污染
正在运行的服务；``auto_rotate=False`` + ``output_format=pdf|tif`` 保证全程不调用
OCR 引擎。
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import numpy as np
import pymupdf as fitz
import pytest
from PIL import Image

from _helpers import make_image, ocr_line
from app import pipeline as pl
from app.metrics import metrics
from app.pipeline import FileState, Pipeline, Task


@pytest.fixture
def pipe():
    p = Pipeline()
    try:
        yield p
    finally:
        p.shutdown()


def _wait(t: Task, timeout: float = 20.0) -> Task:
    deadline = time.time() + timeout
    while time.time() < deadline and t.status in ("queued", "running"):
        time.sleep(0.05)
    return t


def _noise_pdf(path: Path, pages: int = 1, size: int = 160) -> Path:
    rng = np.random.default_rng(7)
    arr = rng.integers(0, 256, (size, size, 3), dtype=np.uint8)
    img_path = path.with_name(path.stem + "_noise.png")
    Image.fromarray(arr).save(img_path)
    doc = fitz.open()
    for _ in range(pages):
        page = doc.new_page(width=size, height=size)
        page.insert_image(fitz.Rect(0, 0, size, size), filename=str(img_path))
    doc.save(str(path))
    doc.close()
    return path


# ---------------------------------------------------------------- Task / summary


def test_task_summary_shape():
    t = Task(id="abc", target="image2pdf", options={})
    t.files = [FileState(name="a", pages=3, pages_done=1, outputs=[{"name": "a.pdf"}])]
    t.logs = ["x", "y"]
    s = t.summary()
    assert s["id"] == "abc" and s["target"] == "image2pdf" and s["status"] == "queued"
    assert s["pages_total"] == 3 and s["pages_done"] == 1
    assert s["files"][0]["outputs"] == ["a.pdf"]
    assert s["logs"] == 2                      # 只给条数
    assert "out_dir" in s and "archive" in s and "source_folder" in s


def test_stage_ms_is_thread_safe():
    """_StageMs 的读操作拿快照：并发写时 items()/get() 不能抛 RuntimeError。"""
    stage = pl._StageMs()
    stop = threading.Event()

    def writer():
        i = 0
        while not stop.is_set():
            stage[f"k{i}"] = float(i)
            i += 1

    th = threading.Thread(target=writer, daemon=True)
    th.start()
    try:
        deadline = time.time() + 0.3
        reads = 0
        while time.time() < deadline:
            items = stage.items()
            assert isinstance(items, list)
            stage.get("k0")
            reads += 1
        assert reads > 100
    finally:
        stop.set()
        th.join(timeout=2)


# ---------------------------------------------------------------- 记录清理


def _add_task(pipe: Pipeline, tid: str, status: str = "done", **kw) -> Task:
    t = Task(id=tid, target="image2pdf", options={}, status=status, **kw)
    pipe.tasks[tid] = t
    pipe._order.append(tid)
    return t


def test_remove_active_task_raises(pipe):
    _add_task(pipe, "run1", status="running")
    with pytest.raises(ValueError):
        pipe.remove("run1")


def test_remove_finished_task(pipe):
    _add_task(pipe, "done1")
    assert pipe.remove("done1") is True
    assert "done1" not in pipe.tasks and "done1" not in pipe._order
    assert pipe.remove("done1") is False


def test_purge_finished_keeps_active(pipe):
    _add_task(pipe, "a", status="done")
    _add_task(pipe, "b", status="running")
    _add_task(pipe, "c", status="error")
    _add_task(pipe, "d", status="queued")
    removed = pipe.purge_finished()
    assert removed == ["a", "c"]
    assert set(pipe.tasks) == {"b", "d"}


def test_delete_task_files_only_touches_own_dirs(pipe, tmp_path):
    """只删本流水线命名的产物目录；用户自选目录与源文件目录一律不碰。"""
    own = tmp_path / "20260101_120000_abcdef"
    own.mkdir()
    (own / "a.pdf").write_bytes(b"x")
    custom = tmp_path / "用户自选输出"
    custom.mkdir()
    (custom / "b.pdf").write_bytes(b"x")

    t = _add_task(pipe, "t1", out_dir=str(own))
    pipe._delete_task_files(t)
    assert not own.exists()                    # 本流水线命名格式 → 删

    t2 = _add_task(pipe, "t2", out_dir=str(custom))
    pipe._delete_task_files(t2)
    assert custom.exists()                     # 输出目录名不匹配 → 保留


def test_delete_task_files_never_touches_source_dir(pipe, tmp_path):
    """路径式输入：原件在用户目录里，delete_files 也不删源目录。"""
    src = tmp_path / "扫描件"
    src.mkdir()
    (src / "x.png").write_bytes(b"x")
    t = _add_task(pipe, "t3", source_folder=str(src))
    t.paths["x.png"] = str(src / "x.png")
    pipe._delete_task_files(t)
    assert src.exists() and (src / "x.png").is_file()


# ---------------------------------------------------------------- 方向 / 高亮框


def test_orient_frame_disabled_returns_frame_and_zero(pipe, sample_png):
    frame = Image.open(sample_png)
    out, deg = pipe._orient_frame(frame, Task(id="x", target="a", options={"auto_rotate": False}))
    assert deg == 0 and out.size == frame.size


def test_orient_frame_manual_rotation(pipe, sample_png):
    frame = Image.open(sample_png).resize((120, 80))
    t = Task(id="x", target="a", options={"auto_rotate": False, "rotate_deg": 90})
    out, deg = pipe._orient_frame(frame, t)
    assert out.size == (80, 120) and deg == 0


def test_boxes_from_lines_normalised():
    frame = make_image((100, 200))
    boxes = Pipeline._boxes_from_lines([ocr_line("文字", (10, 20, 60, 40), score=0.887)], frame, 0)
    assert boxes == [{"x0": 0.1, "y0": 0.1, "x1": 0.6, "y1": 0.2, "text": "文字", "score": 0.887}]


def test_boxes_from_lines_unrotates_for_deg_90():
    frame = make_image((100, 200))
    boxes = Pipeline._boxes_from_lines([ocr_line("文", (10, 20, 60, 40))], frame, 90)
    # (10,20)-(60,40) → (y, 200−x) → (20,140)-(40,190)，再按原图尺寸归一化
    assert boxes[0]["x0"] == pytest.approx(0.2)
    assert boxes[0]["y0"] == pytest.approx(0.7)
    assert boxes[0]["x1"] == pytest.approx(0.4)
    assert boxes[0]["y1"] == pytest.approx(0.95)


# ---------------------------------------------------------------- 组装 / 转换（无 OCR）


def test_assemble_output_image_only_pdf(tmp_path):
    out = tmp_path / "a.pdf"
    pages = iter([(make_image((80, 40)), [], 0)])
    pl._assemble_output_stream(pages, 300, 80, out, title="T", need_ocr=False)
    doc = fitz.open(str(out))
    try:
        assert doc.page_count == 1 and doc[0].get_text() == ""
    finally:
        doc.close()


def test_assemble_output_multipage_tif(tmp_path):
    out = tmp_path / "a.tif"
    frames = [make_image((40, 20), color=1, mode="1") for _ in range(2)]
    pages = iter([(f, [], 0) for f in frames])
    assert pl._assemble_output_stream(pages, 300, 80, out, need_ocr=False) == 2
    with Image.open(out) as im:
        assert im.n_frames == 2


def test_dispatch_image2pdf_without_ocr(pipe, sample_png, tmp_path):
    t = Task(id="t", target="image2pdf",
             options={"output_format": "pdf", "auto_rotate": False}, out_dir=str(tmp_path))
    t.paths["a.png"] = str(sample_png)
    t.stems["a.png"] = "a"
    fs = FileState(name="a.png")
    pipe._dispatch(t, fs)
    assert [o["name"] for o in fs.outputs] == ["a.pdf"]
    assert fs.pages == 1 and fs.pages_done == 1
    doc = fitz.open(str(tmp_path / "a.pdf"))
    try:
        assert doc.page_count == 1 and doc[0].get_text() == ""
    finally:
        doc.close()


def test_dispatch_png2tiff(pipe, sample_png, tmp_path):
    t = Task(id="t", target="png2tiff", options={}, out_dir=str(tmp_path))
    t.paths["a.png"] = str(sample_png)
    t.stems["a.png"] = "a"
    fs = FileState(name="a.png")
    pipe._dispatch(t, fs)
    assert fs.outputs[0]["kind"] == "tiff"
    assert (tmp_path / "a.tiff").is_file()


def test_dispatch_pdf2png_multipage_folder_default(pipe, tmp_path):
    """默认（zip_output=False）每个 PDF 一个同名文件夹、页名 p001…；zip_output=True 才出 zip。"""
    pdf = _noise_pdf(tmp_path / "doc.pdf", pages=2)
    t = Task(id="t", target="pdf2png", options={"dpi": 72}, out_dir=str(tmp_path))
    t.paths["doc.pdf"] = str(pdf)
    fs = FileState(name="doc.pdf")
    pipe._dispatch(t, fs)
    assert [o["name"] for o in fs.outputs] == ["doc/p001.png", "doc/p002.png"]
    assert fs.pages == 2
    assert fs.stage_ms.get("fastpath_extracted") == 2.0
    assert all((tmp_path / o["name"]).is_file() for o in fs.outputs)


def test_dispatch_pdf2png_multipage_zip_when_enabled(pipe, tmp_path):
    pdf = _noise_pdf(tmp_path / "doc.pdf", pages=2)
    t = Task(id="t", target="pdf2png", options={"dpi": 72, "zip_output": True},
             out_dir=str(tmp_path))
    t.paths["doc.pdf"] = str(pdf)
    fs = FileState(name="doc.pdf")
    pipe._dispatch(t, fs)
    assert [o["name"] for o in fs.outputs] == ["doc.png.zip"]
    assert (tmp_path / "doc.png.zip").is_file()


def test_dispatch_pdf2jpg_uses_option_quality(pipe, tmp_path):
    """RESULTS.md P2：``_save_jpgs`` 读的是 settings.JPEG_QUALITY，忽略 options.jpeg_quality。"""
    pdf = _noise_pdf(tmp_path / "q.pdf", size=200)
    sizes = {}
    for quality in (5, 95):
        out_dir = tmp_path / f"q{quality}"
        t = Task(id=f"q{quality}", target="pdf2jpg",
                 options={"dpi": 72, "jpeg_quality": quality}, out_dir=str(out_dir))
        t.paths["q.pdf"] = str(pdf)
        pipe._dispatch(t, FileState(name="q.pdf"))
        sizes[quality] = (out_dir / "q" / "p001.jpg").stat().st_size
    assert sizes[95] > sizes[5] * 1.5, f"jpeg_quality 未生效：{sizes}"


def test_safe_file_skips_existing_output(pipe, sample_png, tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"old")
    t = Task(id="t", target="image2pdf",
             options={"output_format": "pdf", "skip_existing": True}, out_dir=str(tmp_path))
    t.paths["a.png"] = str(sample_png)
    t.stems["a.png"] = "a"
    fs = FileState(name="a.png")
    pipe._safe_file(t, fs)
    assert fs.status == "skipped" and fs.pages == 1
    assert (tmp_path / "a.pdf").read_bytes() == b"old"


# ---------------------------------------------------------------- 真跑（无 OCR）


def test_run_task_image2pdf_merge(pipe, sample_png, sample_png2, tmp_path):
    before_depth = metrics.queue_depth
    t = pipe.create_task("image2pdf",
                         {"merge": True, "output_format": "pdf", "auto_rotate": False,
                          "output_dir": str(tmp_path / "out")},
                         [("a.png", sample_png), ("b.png", sample_png2)])
    _wait(t)
    assert t.status == "done", (t.status, t.error)
    out = Path(t.out_dir) / "合并文档.pdf"
    assert out.is_file()
    doc = fitz.open(str(out))
    try:
        assert doc.page_count == 2
    finally:
        doc.close()
    assert metrics.queue_depth == before_depth   # 正常任务必须归还队列计数（相对断言）


@pytest.mark.parametrize("out_fmt,ext", [("pdf", ".pdf"), ("tif", ".tif")])
def test_run_task_split_merge_without_ocr(pipe, sample_png, sample_png2, tmp_path, out_fmt, ext):
    """缺省命名模板 = 件号：预览路径与真实落盘名逐件相等（不只核对 t.files[].name）。"""
    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "2", "title": "第二件"},
    ]
    out = tmp_path / "out"
    entries = [("a.png", sample_png), ("b.png", sample_png2)]
    options = {"rows": rows, "output_format": out_fmt, "auto_rotate": False,
               "output_dir": str(out)}
    planned = pipe.preview("split_merge", options, entries)
    preview_paths = sorted(Path(g["out_path"]).name for g in planned["groups"])
    assert preview_paths == [f"F1{ext}", f"F2{ext}"]

    t = pipe.create_task("split_merge", options, entries)
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert [f.name for f in t.files] == ["F1", "F2"]
    assert all(f.status == "done" for f in t.files)
    # 实际落盘名 == 预览路径（规划与真跑两条独立 fallback 都取同一个默认常量）
    produced = sorted(p.name for p in (out / "V1").glob(f"*{ext}"))
    assert produced == preview_paths
    for name in produced:
        path = out / "V1" / name
        assert path.is_file() and path.stat().st_size > 0, name
        if ext == ".pdf":
            doc = fitz.open(str(path))
            try:
                assert doc.page_count == 1
            finally:
                doc.close()
        else:
            with Image.open(path) as im:
                assert getattr(im, "n_frames", 1) == 1
    assert (out / "_卷内目录.xlsx").is_file() and (out / "_分件清单.xlsx").is_file()
    assert t.archive == {"volumes": 1, "items": 2, "pages": 2, "skipped": 0, "rotated": 0}


def test_run_task_direct_merge_without_ocr(pipe, sample_png, sample_png2, tmp_path):
    src = tmp_path / "扫描" / "001-002-0001"
    src.mkdir(parents=True)
    shutil.copy(sample_png, src / "p01.png")
    shutil.copy(sample_png2, src / "p02.png")
    out = tmp_path / "out"
    t = pipe.create_task("direct_merge",
                         {"output_format": "pdf", "auto_rotate": False,
                          "output_dir": str(out)},
                         [("p01.png", src / "p01.png"), ("p02.png", src / "p02.png")],
                         source_folder=str(tmp_path / "扫描"))
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert (out / "001-002-0001.pdf").is_file()
    assert t.archive["volumes"] == 1 and t.archive["pages"] == 2


def test_run_task_all_skipped_still_done(pipe, png_bytes, tmp_path):
    """跳过合并（skip_existing）命中时任务仍算 done（_SKIP_OK）。"""
    png = tmp_path / "a.png"
    png.write_bytes(png_bytes)
    out = tmp_path / "out"
    out.mkdir()
    (out / "a.pdf").write_bytes(b"old")
    t = pipe.create_task("image2pdf",
                         {"output_format": "pdf", "auto_rotate": False,
                          "skip_existing": True, "output_dir": str(out)},
                         [("a.png", png)])
    _wait(t)
    assert t.status == "done", (t.status, t.error)
    assert [f.status for f in t.files] == ["skipped"]
    assert (out / "a.pdf").read_bytes() == b"old"


def test_late_cancel_during_finalize_still_done(pipe, sample_png, sample_png2,
                                                tmp_path, monkeypatch):
    """P1 竞态：全部件已 done、只在收尾导出阶段收到取消 → 仍按 done 收尾。

    修复前：收尾段见 `t.cancelled` 直接 return，整批被标「已取消」且
    卷内目录 / 分件清单全没写 —— 用户点取消晚了一点点，完整结果全被扔掉。
    """
    from app.core import sheet as sheetmod

    orig_write = sheetmod.write_sheet_xlsx

    def write_and_cancel(*args, **kw):
        for task in list(pipe.tasks.values()):
            task.cancelled = True  # 模拟：目录导出刚开始时用户点了「取消」
        return orig_write(*args, **kw)

    monkeypatch.setattr(sheetmod, "write_sheet_xlsx", write_and_cancel)

    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "2", "title": "第二件"},
    ]
    out = tmp_path / "out"
    t = pipe.create_task("split_merge",
                         {"rows": rows, "output_format": "pdf", "auto_rotate": False,
                          "output_dir": str(out)},
                         [("a.png", sample_png), ("b.png", sample_png2)])
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert all(f.status == "done" for f in t.files)
    # 迟到的取消没有跳过收尾导出
    assert (out / "_卷内目录.xlsx").is_file() and (out / "_分件清单.xlsx").is_file()


# ---------------------------------------------------------------- P1：90/270 选反


def _flat_lines(lefts, widths, y=0, h=10, score=0.9):
    return [ocr_line(f"l{i}", (x, y + i, x + w, y + i + h), score=score)
            for i, (x, w) in enumerate(zip(lefts, widths))]


def _tall_lines(n=8):
    # 侧躺页的预筛证据：竖排框（高 > 宽）
    return [ocr_line(f"v{i}", (100 + i * 20, 100, 110 + i * 20, 160)) for i in range(n)]


def test_orient_frame_picks_upright_candidate(pipe, monkeypatch):
    """P1（已修）：判向改用「关掉 180° 分类器后的原始识别分」投票。

    历史缺陷：``align_score`` 的极性依赖版面（左对齐页正立为正、两端对齐页相反），
    取 min 或 max 都会在某些版面上选反。现在比较的是 **raw 识别分**：
    正立候选 ≈0.95、上下颠倒候选 ≈0.60（真样张实测 0.996 vs 0.634）。
    """
    upright = _flat_lines([50, 50, 50, 50, 50, 50], [150, 210, 250, 190, 230, 270], score=0.95)
    flipped = _flat_lines([50, 110, 150, 90, 130, 170], [150, 150, 150, 150, 150, 150], score=0.60)
    seq = [_tall_lines(), upright, flipped]
    calls: list[tuple] = []

    def fake_ocr(frame, use_cls=True):
        calls.append((frame.size, use_cls))
        return seq[min(len(calls) - 1, len(seq) - 1)]

    monkeypatch.setattr(pl.orient, "looks_sideways", lambda img: (True, {"col_blank": 0.9,
                                                                       "row_blank": 0.4}))
    monkeypatch.setattr(pipe, "_ocr_quick", fake_ocr)

    frame = make_image((400, 300))
    _out, deg = pipe._orient_frame(frame, None)
    assert len(calls) == 3                     # 预筛 1 次 + 两个候选各 1 次
    assert [c[1] for c in calls] == [True, False, False], "候选投票必须关掉 cls"
    assert deg == 90, "正立候选（识别分更高）没被选中"


def test_orient_frame_keeps_page_when_candidates_tie(pipe, monkeypatch):
    """两个候选分不开时宁可不转（误转会把文字层整体转 180°）。"""
    same = _flat_lines([50, 50, 50, 50, 50, 50], [150, 210, 250, 190, 230, 270], score=0.9)
    seq = [_tall_lines(), same, same]
    calls: list[int] = []

    def fake_ocr(frame, use_cls=True):
        calls.append(1)
        return seq[min(len(calls) - 1, len(seq) - 1)]

    monkeypatch.setattr(pl.orient, "looks_sideways", lambda img: (True, {"col_blank": 0.9,
                                                                       "row_blank": 0.4}))
    monkeypatch.setattr(pipe, "_ocr_quick", fake_ocr)
    _out, deg = pipe._orient_frame(make_image((400, 300)), None)
    assert deg == 0


def test_orient_frame_prefilter_fail_skips_ocr(pipe, monkeypatch):
    """预筛不判侧躺 → 一次 OCR 都不能跑（便宜层必须兜住绝大多数页）。"""
    calls: list[int] = []
    monkeypatch.setattr(pl.orient, "looks_sideways",
                        lambda img: (False, {"row_blank": 0.8, "col_blank": 0.3}))
    monkeypatch.setattr(pipe, "_ocr_quick", lambda frame, use_cls=True: calls.append(1))
    frame = make_image((400, 300))
    out, deg = pipe._orient_frame(frame, None)
    assert deg == 0
    assert not calls, "预筛没放行就跑 OCR，判向就不便宜了"
    assert out is frame, "不判侧躺时帧必须原样返回"


def test_orient_frame_small_score_diff_keeps_page(pipe, monkeypatch):
    """两候选识别分差距 < ``ORIENT_MIN_SCORE_DIFF`` → 宁可不转。

    全零差距（完全打平）已有用例；这里锁「差距很小但非零」也必须放弃 ——
    分不开时转错就是把文字层转 180°。
    """
    good = _flat_lines([50, 50, 50, 50, 50, 50], [150, 210, 250, 190, 230, 270], score=0.95)
    near = _flat_lines([50, 110, 150, 90, 130, 170], [150, 150, 150, 150, 150, 150], score=0.92)
    seq = [_tall_lines(), good, near]
    calls: list[int] = []

    def fake_ocr(frame, use_cls=True):
        calls.append(1)
        return seq[min(len(calls) - 1, len(seq) - 1)]

    monkeypatch.setattr(pl.orient, "looks_sideways", lambda img: (True, {"col_blank": 0.9,
                                                                       "row_blank": 0.4}))
    monkeypatch.setattr(pipe, "_ocr_quick", fake_ocr)
    monkeypatch.setattr(pl, "ORIENT_MIN_SCORE_DIFF", 0.5)   # 0.95 vs 0.92 差 0.03 < 0.5
    _out, deg = pipe._orient_frame(make_image((400, 300)), None)
    assert deg == 0


# ---------------------------------------------------------------- P0（Lead 定位）


def _blocked_output_dir(tmp_path) -> Path:
    """一个必然建不出来的输出目录：父路径是普通文件。"""
    blocker = tmp_path / "blocked.bin"
    blocker.write_bytes(b"x")
    return blocker / "输出"


def test_pipeline_bad_output_dir_ends_in_error(pipe, sample_png, tmp_path):
    """P0（已修）：output_dir 建不出来 → 任务立刻以 ``error`` 收尾并可清理。

    修复前：``_run_task`` 的 ``out_dir.mkdir()`` 在 ``try`` 之外，线程池吞掉异常，
    任务永久 ``running``、``error`` 为空、``remove()`` 抛 409。
    """
    bad = _blocked_output_dir(tmp_path)
    t = pipe.create_task("image2pdf",
                         {"output_dir": str(bad), "auto_rotate": False,
                          "output_format": "pdf"},
                         [("a.png", sample_png)])
    deadline = time.time() + 5
    while time.time() < deadline and t.status in ("queued", "running"):
        time.sleep(0.05)

    assert t.status == "error", f"坏输出目录必须失败收尾，实际 {t.status}"
    assert t.out_dir == ""
    assert t.error, "失败任务必须留下可读 error"
    assert any("任务异常" in line for line in t.logs), f"日志里要有异常说明：{t.logs}"
    assert t.finished, "必须写 finished（否则 queue_depth 不会归还）"
    assert pipe.remove(t.id) is True         # 结束后必须可清理


def test_pipeline_null_options_still_ends_in_error(pipe, sample_png, tmp_path):
    """P0 第二入口（已修）：``options`` 不是对象时也必须失败收尾，而不是僵尸。"""
    t = pipe.create_task("image2pdf", [], [("a.png", sample_png)])  # type: ignore[arg-type]
    deadline = time.time() + 5
    while time.time() < deadline and t.status in ("queued", "running"):
        time.sleep(0.05)
    assert t.status == "error"
    assert "AttributeError" in t.error or "list" in t.error.lower() or t.error
    assert pipe.remove(t.id) is True


def test_queue_depth_not_leaked(pipe, sample_png, tmp_path):
    """P0 副作用：坏 output_dir 的任务让 ``metrics.queue_depth`` 永久 +1。"""
    before = metrics.queue_depth
    bad = _blocked_output_dir(tmp_path)
    t = pipe.create_task("image2pdf", {"output_dir": str(bad)}, [("a.png", sample_png)])
    deadline = time.time() + 3
    while time.time() < deadline and t.status in ("queued", "running"):
        time.sleep(0.05)
    after = metrics.queue_depth
    for _ in range(5):                       # 不因取样时机抖动
        time.sleep(0.05)
        assert metrics.queue_depth == after
    assert after == before, (
        f"queue_depth 泄漏：{before} → {after}（任务 {t.id} 卡在 {t.status}）"
    )

