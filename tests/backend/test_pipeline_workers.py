# -*- coding: utf-8 -*-
"""并行 Worker 池：按件并行度，默认 4；每线程独占一个 OCR 引擎实例。

背景（2026-11-16 开工）：分件合并 / 直接合并原本是单线程逐页「读帧 → 识别 →
OCR → 包装」全部串在一条链上，CPU 与 GPU 都跑不满，万件级批量受限于单件耗时。

- 并行度由 workers 控制：data/config.json > OV_WORKERS 环境变量 > 默认 4；
  分件合并按「件」、直接合并按「组」、通用转换按「文件」并行；
- 一线程一引擎：DML/ONNX 会话被多线程并发喂数时输入会串，rapidocr 的
  update_params 也是实例级共享态，所以每个 worker 线程各持一个引擎实例；
  原来的全局 _ocr_lock 与单引擎实例随之删除；
- 旧的 CPU_WORKERS（6 线程 CPU 池）一并删除，统一到可调的 worker 池。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from _helpers import sheet_row

from app import pipeline as pl
from app import settings
from app.pipeline import Pipeline, Task


@pytest.fixture
def pipe():
    p = Pipeline()
    try:
        yield p
    finally:
        p.shutdown()


@pytest.fixture
def isolated_config(monkeypatch, tmp_path):
    """workers 配置读写落到私有 config.json，且不读 OV_WORKERS 环境变量。"""
    monkeypatch.setattr(settings, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.delenv("OV_WORKERS", raising=False)
    return tmp_path / "config.json"


def _wait(t: Task, timeout: float = 30.0) -> Task:
    deadline = time.time() + timeout
    while time.time() < deadline and t.status in ("queued", "running"):
        time.sleep(0.05)
    return t


# ---------------------------------------------------------------- 并行度配置


def test_workers_default_4(isolated_config):
    assert settings.get_workers() == 4


def test_workers_env_override(isolated_config, monkeypatch):
    monkeypatch.setenv("OV_WORKERS", "2")
    assert settings.get_workers() == 2
    # 非法值一律回退默认，不能把服务拖死
    monkeypatch.setenv("OV_WORKERS", "abc")
    assert settings.get_workers() == 4


def test_set_workers_persists_and_validates(isolated_config):
    assert settings.set_workers(6) == 6
    assert settings.get_workers() == 6
    for bad in (0, 17, -1):
        with pytest.raises(ValueError):
            settings.set_workers(bad)


def test_set_workers_rejects_fractional_float(isolated_config):
    """小数不能静默截断（4.9 → 4 会让用户以为设置生效了）。"""
    with pytest.raises(ValueError):
        settings.set_workers(4.5)
    assert settings.set_workers(4.0) == 4


def test_user_config_beats_env(isolated_config, monkeypatch):
    monkeypatch.setenv("OV_WORKERS", "2")
    settings.set_workers(8)
    assert settings.get_workers() == 8


# ---------------------------------------------------------------- 一线程一引擎


class _FakeEngine:
    """真实引擎的关闭标记替身（避免单测真的加载 rapidocr）。"""

    made: list["_FakeEngine"] = []

    def __init__(self) -> None:
        self.n = len(type(self).made)
        self.name = f"fake-{self.n}"
        self.device = "cpu"
        self.batch_pages = 1
        self.closed = False
        type(self).made.append(self)

    def warmup(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_engine_factory(monkeypatch):
    """把 create_engine 换成 _FakeEngine，并清空实例登记表（便于断言）。"""
    from app.core.ocr import factory as ocr_factory

    _FakeEngine.made = []
    monkeypatch.setattr(ocr_factory, "create_engine", lambda name: _FakeEngine())
    return _FakeEngine


def test_engine_instance_per_thread(pipe, fake_engine_factory):
    """不同线程拿到的必须是不同引擎实例；同线程内复用同一个。"""
    engines: dict[int, object] = {}

    def worker():
        engines[threading.get_ident()] = pipe.engine()

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5)
    assert len({id(e) for e in engines.values()}) == 3, "每线程应有独立引擎"

    main1 = pipe.engine()
    assert pipe.engine() is main1, "同线程应复用同一实例"
    # 3 个 worker 线程各一个 + 主线程一个
    assert len(fake_engine_factory.made) == 4


def test_reset_engine_closes_every_instance(pipe, fake_engine_factory):
    """重置时关闭全部实例（含子进程）。"""
    engines: list = []

    def worker():
        engines.append(pipe.engine())

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5)
    pipe.engine()  # 主线程实例
    assert len(fake_engine_factory.made) == 3

    pipe.reset_engine()
    assert all(e.closed for e in fake_engine_factory.made), "重置时应关闭全部实例"


# ---------------------------------------------------------------- worker 池生命周期


def _run_simple_task(pipe, out: Path) -> Task:
    """跑一个最小 image2pdf 任务（不 OCR），用于驱动「任务开跑前换池」。"""
    src = out.parent / (out.name + "_src")
    src.mkdir(parents=True, exist_ok=True)
    png = _white_png(src / "a.png")
    t = pipe.create_task(
        "image2pdf",
        {"output_format": "pdf", "auto_rotate": False, "output_dir": str(out)},
        [("a.png", png)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    return t


def test_worker_pool_resizes_between_tasks(pipe, isolated_config, tmp_path):
    """B1 回归：「并行线程数」改完，**下一个任务**就要用新尺寸（不是重启才生效）。

    历史缺陷：换池判定写在 `_worker_pool()` 里，但它的三个调用点全在任务体内
    （`_active >= 1`），于是「有空才换池」永远不成立 —— 只有进程内第一个任务
    建池时生效过。所以这条**必须走真实任务路径**，直接调私有方法测不出来。
    """
    settings.set_workers(2)
    _run_simple_task(pipe, tmp_path / "t1")
    assert pipe._pool_size == 2

    settings.set_workers(5)
    _run_simple_task(pipe, tmp_path / "t2")
    assert pipe._pool_size == 5, "改并行度后下一个任务应换池"


def test_pool_kept_while_task_active(pipe, isolated_config):
    """任务进行中不改池（旧线程还握着引擎与文件句柄）。"""
    pool1 = pipe._worker_pool()
    settings.set_workers(8)
    pipe._active = 1
    try:
        assert pipe._worker_pool() is pool1
        pipe._sync_pool_for_task()      # 有任务在跑时不校准
        assert pipe._worker_pool() is pool1
    finally:
        pipe._active = 0


# ---------------------------------------------------------------- 按件并行跑通


def _white_png(path: Path, size: tuple[int, int] = (40, 30)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, "white").save(path)
    return path


def test_split_merge_parallel_all_items(pipe, isolated_config, tmp_path):
    """2 卷 × 每卷 2 件：按件并行后每件产物、案卷合并、目录导出均齐全。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in range(1, 5):
        _white_png(src / f"{i:02d}.png")
    rows = [
        sheet_row("V1", "F1", "1", "通知一"),
        sheet_row("V1", "F2", "2", "通知二"),
        sheet_row("V2", "F3", "3", "要一"),
        sheet_row("V2", "F4", "4", "要二"),
    ]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "merge_volume": True, "export_catalog": True, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in range(1, 5)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert all(f.status == "done" for f in t.files)
    # 缺省命名模板 = 件号（catalog.DEFAULT_NAME_PATTERN）
    for vol, names in (("V1", ("F1", "F2")), ("V2", ("F3", "F4"))):
        for name in names:
            assert (out / vol / f"{name}.pdf").is_file(), f"缺少件产物 {name}"
        assert (out / vol / f"{vol}_案卷.pdf").is_file(), f"缺少案卷合并 {vol}"
    assert (out / "_卷内目录.xlsx").is_file()
    assert (out / "_分件清单.xlsx").is_file()
    assert t.archive is not None
    assert t.archive["volumes"] == 2
    assert t.archive["items"] == 4


def test_split_merge_duplicate_titles_get_unique_paths(pipe, isolated_config, tmp_path):
    """同卷同题名 + 显式 {title} → 输出路径在内存预解析阶段就去重，不会写到同一份。"""
    settings.set_workers(3)
    src = tmp_path / "src"
    for i in range(1, 3):
        _white_png(src / f"{i:02d}.png")
    rows = [
        sheet_row("V1", "F1", "1", "同名件"),
        sheet_row("V1", "F2", "2", "同名件"),
    ]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "name_pattern": "{title}",
         "skip_existing": False, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in range(1, 3)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    produced = sorted(p.name for p in (out / "V1").glob("*.pdf"))
    assert produced == ["同名件.pdf", "同名件_2.pdf"]


def test_split_merge_cancel_mid_run(pipe, isolated_config, tmp_path, monkeypatch):
    """取消必须真的发生在「件跑到一半」：进行中的件不产出正式产物、不留 .part。

    做法：把流式组装器包一层，第一页交出来就通知测试线程并卡住 —— 这样
    「取消」一定落在组装中途，而不是任务还没开始/已经结束的模糊区间。
    """
    settings.set_workers(1)  # 单 worker：同一时刻只有一件在跑，时序确定
    src = tmp_path / "src"
    for i in range(1, 9):
        _white_png(src / f"{i:02d}.png", size=(300, 400))

    started = threading.Event()
    release = threading.Event()
    real_assemble = pl._assemble_output_stream

    def slow_assemble(pages, dpi, quality, out_path, **kw):
        it = iter(pages)
        first = next(it)          # 取到第一页 = 件确实开始组装了
        started.set()
        release.wait(timeout=30)

        def chain():
            yield first
            yield from it

        return real_assemble(chain(), dpi, quality, out_path, **kw)

    monkeypatch.setattr(pl, "_assemble_output_stream", slow_assemble)

    # 每件 2 页：取消必须落在「第 1 页已交、第 2 页还没取」之间 ——
    # 单页件在取出该页后就没有下一个取消检查点了，会正常完成（那是合理行为）
    rows = [
        sheet_row("V1", "F1", "1-2", "件1"),
        sheet_row("V1", "F2", "3-4", "件2"),
        sheet_row("V1", "F3", "5-6", "件3"),
        sheet_row("V1", "F4", "7-8", "件4"),
    ]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in range(1, 9)],
        source_folder=str(src),
    )
    assert started.wait(timeout=30), "件没有进入组装阶段，取消时序无法验证"
    pipe.cancel(t.id)             # 此刻件正卡在组装中途
    release.set()                 # 放行：后续取页会因 cancelled 抛 _Cancelled
    _wait(t, timeout=30.0)

    assert t.status == "cancelled", f"中途取消应判定为 cancelled，实际 {t.status}"
    assert not list(out.rglob("*.pdf")), "被取消的件不应产出正式产物"
    assert not list(out.rglob("*.part")), "取消后不应残留 .part 半成品"


def test_split_merge_uses_multiple_worker_threads(pipe, isolated_config, tmp_path, monkeypatch):
    """并行的可证伪证据：件真的被分派到**多个** worker 线程同时处理。

    用一个 3 方 barrier 卡住前 3 件：只有池子里真的有 3 条线程同时跑，barrier
    才会放行；串行实现会超时（BrokenBarrierError → 件失败 → 断言不通过）。
    """
    settings.set_workers(3)
    src = tmp_path / "src"
    n = 6
    for i in range(1, n + 1):
        _white_png(src / f"{i:02d}.png")

    idents: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(3, timeout=20)
    real_item = Pipeline._split_merge_item

    def probe(self, t, job, streams, dpi, quality, need_ocr, ext):
        with lock:
            idents.append(threading.get_ident())
        barrier.wait()  # 3 件必须在同一时刻并行推进
        return real_item(self, t, job, streams, dpi, quality, need_ocr, ext)

    monkeypatch.setattr(Pipeline, "_split_merge_item", probe)

    rows = [sheet_row("V1", f"F{i}", str(i), f"件{i}") for i in range(1, n + 1)]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in range(1, n + 1)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, [f.error for f in t.files])
    assert len(set(idents)) >= 3, f"件只落到 {len(set(idents))} 条线程上，没有真正并行"


def test_split_merge_overwrite_keeps_both_duplicates(pipe, isolated_config, tmp_path):
    """覆盖模式 + 同批同名两件（显式 {title}）：绝不能并发写同一路径。

    历史缺陷：`overwrite` 分支只登记不换名，两个 job 拿到同一 target —— PDF 会共用
    同一个 `.part`，TIF 更是直接 `open(...,"wb")` 交错写同一文件。
    """
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in (1, 2):
        _white_png(src / f"{i:02d}.png")
    rows = [
        sheet_row("V1", "F1", "1", "同名件"),
        sheet_row("V1", "F2", "2", "同名件"),
    ]
    out = tmp_path / "out"
    (out / "V1").mkdir(parents=True, exist_ok=True)
    (out / "V1" / "同名件.pdf").write_bytes(b"old")  # 盘上已存在 → 走覆盖分支
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "name_pattern": "{title}",
         "overwrite": True, "skip_existing": False, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in (1, 2)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    produced = sorted(p.name for p in (out / "V1").glob("*.pdf"))
    assert produced == ["同名件.pdf", "同名件_2.pdf"], f"两件必须各自成文件：{produced}"
    for name in produced:
        assert (out / "V1" / name).stat().st_size > 100, f"{name} 疑似是旧残骸/未写完"


def test_split_merge_default_pattern_duplicate_file_no_unique_paths(
    pipe, isolated_config, tmp_path,
):
    """缺省模板下同卷重复件号：串行预解析分配 _2，两件都不覆盖。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in (1, 2):
        _white_png(src / f"{i:02d}.png")
    rows = [sheet_row("V1", "F1", "1", "题一"), sheet_row("V1", "F1", "2", "题二")]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "skip_existing": False, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in (1, 2)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert all(f.status == "done" for f in t.files)
    produced = sorted(p.name for p in (out / "V1").glob("*.pdf"))
    assert produced == ["F1.pdf", "F1_2.pdf"]
    assert all((out / "V1" / n).stat().st_size > 100 for n in produced)
    assert t.archive is not None and t.archive["items"] == 2 and t.archive["pages"] == 2


def test_split_merge_default_pattern_empty_file_no_named_unnamed(
    pipe, isolated_config, tmp_path,
):
    """缺省模板 + 空件号：沿用服务端既有兜底「未命名」，两件靠 _2 去重，页数不丢。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in (1, 2):
        _white_png(src / f"{i:02d}.png")
    rows = [sheet_row("V1", "", "1", "题一"), sheet_row("V1", " ", "2", "题二")]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "skip_existing": False, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in (1, 2)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert all(f.status == "done" for f in t.files)
    produced = sorted(p.name for p in (out / "V1").glob("*.pdf"))
    assert produced == ["未命名.pdf", "未命名_2.pdf"]
    assert t.archive is not None and t.archive["items"] == 2 and t.archive["pages"] == 2


def test_split_merge_default_pattern_sanitized_collision(pipe, isolated_config, tmp_path):
    """不同件号安全化后同名（A/B 与 A:B 都变成 A_B）：同目录仍分配不同路径。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in (1, 2):
        _white_png(src / f"{i:02d}.png")
    rows = [sheet_row("V1", "A/B", "1", "题一"), sheet_row("V1", "A:B", "2", "题二")]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "skip_existing": False, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in (1, 2)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    produced = sorted(p.name for p in (out / "V1").glob("*.pdf"))
    assert produced == ["A_B.pdf", "A_B_2.pdf"]


def test_split_merge_default_pattern_case_only_collision(pipe, isolated_config, tmp_path):
    """件号只差大小写（ABC / abc）：Windows 同一路径 → 第二件按既有规则加 _2。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in (1, 2):
        _white_png(src / f"{i:02d}.png")
    rows = [sheet_row("V1", "ABC", "1", "题一"), sheet_row("V1", "abc", "2", "题二")]
    out = tmp_path / "out"
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "skip_existing": False, "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in (1, 2)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    produced = sorted(p.name.lower() for p in (out / "V1").glob("*.pdf"))
    assert produced == ["abc.pdf", "abc_2.pdf"]
    assert t.archive is not None and t.archive["items"] == 2


def test_split_merge_default_pattern_skip_existing_not_overwritten(
    pipe, isolated_config, tmp_path,
):
    """缺省模板下盘上已有 F1.pdf：skip_existing 命中跳过，旧文件内容不被覆盖。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    for i in (1, 2):
        _white_png(src / f"{i:02d}.png")
    rows = [sheet_row("V1", "F1", "1", "题一"), sheet_row("V1", "F2", "2", "题二")]
    out = tmp_path / "out"
    (out / "V1").mkdir(parents=True, exist_ok=True)
    (out / "V1" / "F1.pdf").write_bytes(b"old")
    t = pipe.create_task(
        "split_merge",
        {"rows": rows, "output_format": "pdf", "auto_rotate": False,
         "output_dir": str(out)},
        [(f"{i:02d}.png", src / f"{i:02d}.png") for i in (1, 2)],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert [f.status for f in t.files] == ["skipped", "done"]
    assert (out / "V1" / "F1.pdf").read_bytes() == b"old"
    assert (out / "V1" / "F2.pdf").is_file()


def test_direct_merge_parallel_groups(pipe, isolated_config, tmp_path):
    """直接合并按「组」（末层目录）并行：每个目录各成一份 PDF。"""
    settings.set_workers(2)
    src = tmp_path / "src"
    _white_png(src / "卷A" / "1.png")
    _white_png(src / "卷A" / "2.png")
    _white_png(src / "卷B" / "1.png")
    out = tmp_path / "out"
    t = pipe.create_task(
        "direct_merge",
        {"output_format": "pdf", "auto_rotate": False, "output_dir": str(out)},
        [("a1.png", src / "卷A" / "1.png"),
         ("a2.png", src / "卷A" / "2.png"),
         ("b1.png", src / "卷B" / "1.png")],
        source_folder=str(src),
    )
    _wait(t)
    assert t.status == "done", (t.status, t.error, t.logs[-3:])
    assert all(f.status == "done" for f in t.files)
    assert (out / "卷A.pdf").is_file()
    assert (out / "卷B.pdf").is_file()
    assert t.archive is not None


# ---------------------------------------------------------------- OCR 内存降级


class _DmlFallbackEngine:
    """首个 OCR 运行出错的 DML 替身；后续任务页必须复用 builtin-cpu。"""

    failure_message = "ONNXRuntimeError: bad allocation"
    fail_barrier: threading.Barrier | None = None

    def __init__(self, *, dml: bool, fail: bool = True):
        self.provider = "dml" if dml else "cpu"
        self.pack_id = "rapidocr-amd-dml" if dml else "builtin-cpu"
        self.name = "fake-dml" if dml else "fake-cpu"
        self.device = "gpu:amd:test" if dml else "cpu"
        self.batch_pages = 1
        self.closed = False
        self.dml = dml
        self.fail = fail
        self.calls = 0
        self.fail_barrier = type(self).fail_barrier if dml else None

    def warmup(self):
        pass

    def close(self):
        self.closed = True

    def run(self, frame, use_cls: bool = True):
        self.calls += 1
        if self.dml and self.fail:
            if self.fail_barrier is not None:
                self.fail_barrier.wait(timeout=10)
            if "UnicodeDecodeError" in self.failure_message:
                from app.core.ocr.engine_pack.remote import RemoteEngineError

                raise RemoteEngineError(
                    self.failure_message, remote_runtime_error=True
                )
            raise RuntimeError(self.failure_message)
        return []

    def run_many(self, frames, use_cls: bool = True):
        return [self.run(frame, use_cls=use_cls) for frame in frames]


@pytest.mark.parametrize(
    ("failure_message", "expected_reason"),
    [
        ("ONNXRuntimeError: bad allocation", "bad allocation"),
        ("UnicodeDecodeError: invalid continuation byte", "unicodedecodeerror"),
    ],
)
def test_direct_merge_dml_ocr_falls_back_retries_page_and_finishes(
    pipe, isolated_config, monkeypatch, tmp_path, failure_message, expected_reason,
):
    """OCR bad allocation 重试当前页并完成输出；后续页不再新建 DML。"""
    from app.core.ocr import factory as ocr_factory

    settings.set_workers(1)
    made: list[_DmlFallbackEngine] = []

    def create(name=None):
        engine = _DmlFallbackEngine(dml=name != "builtin-cpu")
        if engine.dml:
            engine.failure_message = failure_message
        made.append(engine)
        return engine

    monkeypatch.setattr(ocr_factory, "create_engine", create)
    src = tmp_path / "src"
    _white_png(src / "卷A" / "1.png")
    _white_png(src / "卷A" / "2.png")
    out = tmp_path / "out"
    task = pipe.create_task(
        "direct_merge",
        {"output_format": "searchable", "auto_rotate": False, "output_dir": str(out)},
        [("1.png", src / "卷A" / "1.png"), ("2.png", src / "卷A" / "2.png")],
        source_folder=str(src),
    )

    _wait(task)

    assert task.status == "done", (task.status, task.error, task.logs[-5:])
    assert all(item.status == "done" and item.pages_done == 2 for item in task.files)
    assert (out / "卷A.pdf").is_file()
    assert task.ocr_fallback is True
    assert task.ocr_fallback_count == 1
    assert expected_reason in task.ocr_fallback_reason.lower()
    assert any(
        "DirectML→builtin-cpu" in line and expected_reason in line.lower()
        for line in task.logs
    )
    assert len(made) == 2  # one DML + one CPU, never a per-page DML recreation
    assert made[0].calls == 1 and made[0].closed
    assert made[1].calls == 2


def test_dml_batch_allocation_error_retries_each_page_on_cpu(
    pipe, monkeypatch,
):
    """DML 批调用分配失败后，CPU 逐页重试批内全部页面。"""
    from app.core.ocr import factory as ocr_factory

    made: list[_DmlFallbackEngine] = []

    def create(name=None):
        engine = _DmlFallbackEngine(dml=name != "builtin-cpu")
        engine.batch_pages = 3
        made.append(engine)
        return engine

    monkeypatch.setattr(ocr_factory, "create_engine", create)
    task = Task(id="batch", target="image2pdf", options={}, status="running")
    frames = [Image.new("RGB", (24, 18), "white") for _ in range(3)]

    try:
        lines, _elapsed = pipe._ocr_frames(frames, [0, 0, 0], task)
    finally:
        for frame in frames:
            frame.close()

    assert lines == [[], [], []]
    assert task.ocr_fallback is True
    assert len(made) == 2
    assert made[0].calls == 1 and made[0].closed
    assert made[1].calls == 3


def test_parallel_groups_fallback_to_cpu_without_cross_thread_engine_replacement(
    pipe, isolated_config, monkeypatch, tmp_path,
):
    """多个 worker 同时遇到 DML 错误时各自隔离替换，并完成所有组。"""
    from app.core.ocr import factory as ocr_factory

    settings.set_workers(2)
    _DmlFallbackEngine.fail_barrier = threading.Barrier(2)
    made: list[_DmlFallbackEngine] = []

    def create(name=None):
        engine = _DmlFallbackEngine(dml=name != "builtin-cpu")
        made.append(engine)
        return engine

    monkeypatch.setattr(ocr_factory, "create_engine", create)
    src = tmp_path / "src"
    _white_png(src / "卷A" / "1.png")
    _white_png(src / "卷B" / "1.png")
    out = tmp_path / "out"
    task = pipe.create_task(
        "direct_merge",
        {"output_format": "searchable", "auto_rotate": False, "output_dir": str(out)},
        [("a.png", src / "卷A" / "1.png"), ("b.png", src / "卷B" / "1.png")],
        source_folder=str(src),
    )

    try:
        _wait(task)
    finally:
        _DmlFallbackEngine.fail_barrier = None

    assert task.status == "done", (task.status, task.error, task.logs[-5:])
    assert all(file.status == "done" for file in task.files)
    assert all((out / f"卷{volume}.pdf").is_file() for volume in ("A", "B"))
    assert task.ocr_fallback is True
    assert task.ocr_fallback_count == 2
    assert len(made) == 4  # 每线程一个 DML 替换为自己的 CPU；不关别的线程实例
    assert all(engine.closed for engine in made if engine.dml)
    assert all(engine.calls == 1 for engine in made if not engine.dml)


def test_fallback_does_not_close_another_threads_active_dml_engine(
    pipe, monkeypatch,
):
    """另一个 worker 降级时，不得关闭仍在执行 OCR 的线程专属 DML 引擎。"""
    from app.core.ocr import factory as ocr_factory

    started = threading.Event()
    release = threading.Event()
    worker_ready = threading.Event()
    made_cpu: list[_DmlFallbackEngine] = []
    thread_result: list[object] = []

    class _BlockingDml:
        provider = "dml"
        pack_id = "rapidocr-amd-dml"
        name = "blocking-dml"
        device = "gpu:amd:test"

        def __init__(self):
            self.closed = False

        def run(self, frame, use_cls: bool = True):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("test did not release OCR worker")
            return []

        def close(self):
            self.closed = True

    def create(name=None):
        engine = _DmlFallbackEngine(dml=False)
        made_cpu.append(engine)
        return engine

    monkeypatch.setattr(ocr_factory, "create_engine", create)
    task = Task(id="thread-isolation", target="direct_merge", options={}, status="running")
    frame = Image.new("RGB", (20, 16), "white")
    slow = _BlockingDml()

    def active_worker():
        with pipe._engine_lock:
            pipe._engines[threading.get_ident()] = slow
        worker_ready.set()
        try:
            thread_result.append(
                pipe._ocr_call(task, lambda eng: eng.run(frame), "并发隔离测试")
            )
        except Exception as exc:  # capture thread failures for the parent assertion
            thread_result.append(exc)

    worker = threading.Thread(target=active_worker)
    worker.start()
    try:
        assert worker_ready.wait(timeout=5)
        assert started.wait(timeout=5)
        failing = _DmlFallbackEngine(dml=True)
        with pipe._engine_lock:
            pipe._engines[threading.get_ident()] = failing
        assert pipe._ocr_call(task, lambda eng: eng.run(frame), "触发降级测试") == []
        assert slow.closed is False
    finally:
        release.set()
        worker.join(timeout=5)
        frame.close()

    assert not worker.is_alive()
    assert thread_result == [[]]
    assert slow.closed is False
    assert failing.closed is True
    assert len(made_cpu) == 1


def test_source_decode_error_does_not_start_ocr_fallback(
    pipe, isolated_config, monkeypatch, tmp_path,
):
    """取源页时出错直接失败，不能误判为 DML OCR 故障。"""
    from app.core import archive
    from app.core.ocr import factory as ocr_factory

    settings.set_workers(1)
    made: list[_DmlFallbackEngine] = []

    def create(name=None):
        engine = _DmlFallbackEngine(dml=True)
        made.append(engine)
        return engine

    def fail_decode(self, page):
        raise OSError("source image decode failed")

    monkeypatch.setattr(ocr_factory, "create_engine", create)
    monkeypatch.setattr(archive.PageStream, "frame", fail_decode)
    src = tmp_path / "src"
    _white_png(src / "卷A" / "1.png")
    task = pipe.create_task(
        "direct_merge",
        {"output_format": "searchable", "auto_rotate": False,
         "output_dir": str(tmp_path / "out")},
        [("1.png", src / "卷A" / "1.png")],
        source_folder=str(src),
    )

    _wait(task)

    assert task.status == "error"
    assert "source image decode failed" in task.files[0].error.lower()
    assert task.ocr_fallback is False
    assert made == []


def test_remote_runtime_errors_are_marked_only_for_ocr_calls():
    """Remote DML runtime errors (including UnicodeDecodeError text) are safe to fallback."""
    from types import SimpleNamespace

    from app.core.ocr.engine_pack.remote import RemoteEngine, RemoteEngineError
    from app.pipeline import _is_dml_ocr_fallback_error

    class _Conn:
        def send(self, _message):
            pass

    remote = object.__new__(RemoteEngine)
    remote._io_lock = threading.Lock()
    remote._conn = _Conn()
    remote.pack = SimpleNamespace(id="rapidocr-amd-dml")
    remote._recv = lambda: (
        "error",
        {"stage": "ocr", "error": "UnicodeDecodeError: invalid continuation byte"},
    )

    with pytest.raises(RemoteEngineError) as run_error:
        remote._call({"op": "run"}, "lines")
    assert run_error.value.remote_runtime_error is True
    assert _is_dml_ocr_fallback_error(run_error.value) is True

    with pytest.raises(RemoteEngineError) as warmup_error:
        remote._call({"op": "warmup"}, "ok")
    assert warmup_error.value.remote_runtime_error is False

    remote._recv = lambda: ("error", {"stage": "frame_decode", "error": "bad bytes"})
    with pytest.raises(RemoteEngineError) as decode_error:
        remote._call({"op": "run"}, "lines")
    assert decode_error.value.remote_runtime_error is False
    assert _is_dml_ocr_fallback_error(decode_error.value) is False

    remote._recv = lambda: ("error", {"stage": "ocr_io", "error": "disk full"})
    with pytest.raises(RemoteEngineError) as io_error:
        remote._call({"op": "run"}, "lines")
    assert io_error.value.remote_runtime_error is False
    assert _is_dml_ocr_fallback_error(io_error.value) is False

    allocation_during_frame_decode = RemoteEngineError(
        "bad allocation while decoding frame", remote_runtime_error=False
    )
    assert _is_dml_ocr_fallback_error(allocation_during_frame_decode) is False


def test_non_ocr_write_error_is_not_swallowed_by_ocr_fallback(
    pipe, isolated_config, monkeypatch, tmp_path,
):
    """PDF 写盘异常仍使组失败，不应创建 CPU 引擎来掩盖错误。"""
    from app.core import searchable
    from app.core.ocr import factory as ocr_factory

    settings.set_workers(1)
    made: list[_DmlFallbackEngine] = []

    def create(name=None):
        engine = _DmlFallbackEngine(dml=name != "builtin-cpu", fail=False)
        made.append(engine)
        return engine

    def fail_write(pages, *args, **kwargs):
        list(pages)  # Ensure OCR ran before the simulated PDF disk failure.
        raise OSError("disk is full")

    monkeypatch.setattr(ocr_factory, "create_engine", create)
    monkeypatch.setattr(searchable, "build_searchable_pdf_iter", fail_write)
    src = tmp_path / "src"
    _white_png(src / "卷A" / "1.png")
    out = tmp_path / "out"
    task = pipe.create_task(
        "direct_merge",
        {"output_format": "searchable", "auto_rotate": False, "output_dir": str(out)},
        [("1.png", src / "卷A" / "1.png")],
        source_folder=str(src),
    )

    _wait(task)

    assert task.status == "error"
    assert "disk is full" in task.files[0].error.lower()
    assert task.ocr_fallback is False
    assert len(made) == 1 and made[0].calls == 1


# ---------------------------------------------------------------- 引擎切换守卫


def test_engine_switch_rejected_while_task_active(pipe, isolated_config, monkeypatch):
    """有任务在跑时切引擎 → 409（会关掉在用线程实例，含子进程）。"""
    from fastapi import HTTPException

    from app.api import routes

    t = Task(id="run1", target="image2pdf", options={}, status="running")
    monkeypatch.setattr(routes.pipeline, "tasks", {"run1": t})
    with pytest.raises(HTTPException) as ei:
        routes.set_active_engine({"engine": "builtin-cpu"})
    assert ei.value.status_code == 409
    assert "正在进行" in str(ei.value.detail)

    # 任务结束后放行（引擎未安装时 400，但不再是被守卫拦的 409）
    t.status = "done"
    res = None
    try:
        res = routes.set_active_engine({"engine": settings.get_engine_setting()})
    except HTTPException as e:  # 测试机可能没装该包：只要不是 409
        assert e.status_code != 409
    if res is not None:
        assert res["setting"] == settings.get_engine_setting()
