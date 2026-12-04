"""``app.api.routes`` 内部纯函数：文件名安全化、清单列取值、输出查找。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app import pipeline as pl
from app.api import routes
from app.pipeline import FileState, Task


@pytest.fixture
def inject():
    """把合成任务塞进模块级 pipeline.tasks，用例结束移除（不影响真实任务）。"""
    made: list[str] = []

    def add(task: Task) -> Task:
        pl.pipeline.tasks[task.id] = task
        pl.pipeline._order.append(task.id)
        made.append(task.id)
        return task

    try:
        yield add
    finally:
        for tid in made:
            pl.pipeline.tasks.pop(tid, None)
            try:
                pl.pipeline._order.remove(tid)
            except ValueError:
                pass


# ---------------------------------------------------------------- _safe_name


@pytest.mark.parametrize("raw,expected", [
    ("a.png", "a.png"),
    ("C:\\dir\\a.png", "a.png"),
    ("../../etc/passwd", "passwd"),
    ("a:b?.png", "b_.png"),          # WindowsPath 把 "a:" 当盘符 → name 只剩 "b?.png"
    ("中文 名称(1).pdf", "中文 名称(1).pdf"),
    ("", "file.bin"),
])
def test_safe_name(raw, expected):
    assert routes._safe_name(raw) == expected


# ---------------------------------------------------------------- 清单列取值


def test_file_kind_prefers_source_extension(inject, tmp_path):
    t = inject(Task(id="k1", target="image2pdf", options={}))
    t.paths["a.PNG"] = str(tmp_path / "a.PNG")
    fs = FileState(name="a.PNG", outputs=[{"name": "a.pdf", "path": "", "kind": "pdf"}])
    assert routes._file_kind(t, fs) == "png"


def test_file_kind_falls_back_to_output_kind(inject):
    t = inject(Task(id="k2", target="split_merge", options={}))
    fs = FileState(name="V1-001", outputs=[{"name": "V1-001.pdf", "path": "", "kind": "pdf"}])
    assert routes._file_kind(t, fs) == "pdf"


def test_file_kind_empty_when_nothing_known(inject):
    t = inject(Task(id="k3", target="split_merge", options={}))
    assert routes._file_kind(t, FileState(name="件001")) == ""


def test_file_size_from_source(inject, tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x" * 1234)
    t = inject(Task(id="s1", target="image2pdf", options={}))
    t.paths["a.png"] = str(src)
    assert routes._file_size(t, FileState(name="a.png")) == 1234


def test_file_size_falls_back_to_output(inject, tmp_path):
    out = tmp_path / "a.pdf"
    out.write_bytes(b"y" * 99)
    t = inject(Task(id="s2", target="split_merge", options={}))
    fs = FileState(name="件", outputs=[{"name": "a.pdf", "path": str(out), "kind": "pdf"}])
    assert routes._file_size(t, fs) == 99


def test_file_size_zero_when_paths_missing(inject, tmp_path):
    t = inject(Task(id="s3", target="image2pdf", options={}))
    t.paths["gone.png"] = str(tmp_path / "gone.png")
    fs = FileState(name="gone.png",
                   outputs=[{"name": "gone.pdf", "path": str(tmp_path / "gone.pdf"), "kind": "pdf"}])
    assert routes._file_size(t, fs) == 0


# ---------------------------------------------------------------- _find_output


def test_find_output_by_name(inject):
    t = inject(Task(id="f1", target="image2pdf", options={}))
    t.files = [FileState(name="a", outputs=[{"name": "a.pdf", "path": "p1", "kind": "pdf"}]),
               FileState(name="b", outputs=[{"name": "b.pdf", "path": "p2", "kind": "pdf"}])]
    got_t, got_f, got_o = routes._find_output("f1", "b.pdf")
    assert got_t is t and got_f.name == "b" and got_o["path"] == "p2"


def test_find_output_none_returns_first(inject):
    t = inject(Task(id="f2", target="image2pdf", options={}))
    t.files = [FileState(name="a", outputs=[{"name": "a.pdf", "path": "p1", "kind": "pdf"}])]
    assert routes._find_output("f2", None)[2]["name"] == "a.pdf"


def test_find_output_unknown_name_404(inject):
    t = inject(Task(id="f3", target="image2pdf", options={}))
    t.files = [FileState(name="a", outputs=[{"name": "a.pdf", "path": "p1", "kind": "pdf"}])]
    with pytest.raises(HTTPException) as ei:
        routes._find_output("f3", "zzz.pdf")
    assert ei.value.status_code == 404 and "没有这个输出文件" in ei.value.detail
    assert "zzz.pdf" in ei.value.detail and "请" in ei.value.detail


def test_find_output_unknown_task_404():
    with pytest.raises(HTTPException) as ei:
        routes._find_output("missing", None)
    assert ei.value.status_code == 404 and "任务不存在" in ei.value.detail


# ---------------------------------------------------------------- 状态列


def test_status_cn_covers_every_pipeline_file_state():
    """RESULTS.md P3：任务清单导出会漏掉 ``skipped``（跳过合并）—— 状态列显示英文。"""
    assert {"pending", "running", "done", "error", "cancelled", "skipped"} <= set(routes._STATUS_CN)


def test_status_cn_unknown_status_passthrough():
    assert routes._STATUS_CN.get("whatever", "whatever") == "whatever"
