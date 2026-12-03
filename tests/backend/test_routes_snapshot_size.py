"""POST /api/tasks 的 multipart 解析回归（taskflow #10）。

背景（1.3.2 阻断缺陷）：路由原来用 ``Form()`` 声明参数，FastAPI 那条路调用
``request.form()`` **不带上限**，Starlette ``MultiPartParser.max_part_size``
默认 1 MiB——前端把整份扫描快照（约 133 B/文件）塞进 ``snapshot`` 字段回传，
8000 个文件的目录 ≈ 1.04 MB 直接抛
``Part exceeded maximum size of 1024KB.``。

修复：路由改为收 ``Request`` 后显式 ``await request.form(max_part_size=64 MiB)``。
本文件用**手工构造的 multipart 请求体**（不经 TestClient/httpx）直调路由：
真走 Starlette 的 multipart 解析器，才能覆盖上限分支；同时断言大快照仍走
``fs.fill_pages_from_snapshot`` 复核、页数零读盘。
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from app import pipeline
from app.api import routes
from app.core import archive, fs


# ---------------------------------------------------------------- 请求构造


def _multipart_body(fields: dict[str, str],
                    boundary: str = "ovtask10bound") -> tuple[bytes, str]:
    """fields -> (multipart 请求体字节, Content-Type 头)。"""
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n'
            f"\r\n{value}\r\n".encode("utf-8"))
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _form_request(body: bytes, content_type: str):
    """带 multipart 请求体的 starlette Request（receive 一次性给全 body）。"""
    from starlette.requests import Request

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": "POST",
        "path": "/api/tasks",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", content_type.encode("utf-8"))],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 80),
    }
    return Request(scope, receive)


def post_create_task(fields: dict[str, str]):
    """按前端的方式（multipart 字段）直调 POST /api/tasks 路由函数。"""
    body, content_type = _multipart_body(fields)
    return asyncio.run(routes.create_task(_form_request(body, content_type)))


def _expect_http(fields: dict[str, str], status: int, contains: str) -> str:
    """断言请求得到 status，返回 detail 文案。"""
    import fastapi

    try:
        post_create_task(fields)
    except fastapi.HTTPException as e:
        assert e.status_code == status, e.status_code
        assert contains in str(e.detail), e.detail
        return str(e.detail)
    raise AssertionError(f"预期 {status}，但请求成功了")


class _FakeFuture:
    """orch.submit 的替身：任务不会被真跑（复用 test_page_count_reuse 的做法）。"""

    def add_done_callback(self, cb) -> None:  # noqa: ANN001
        pass

    def exception(self):  # noqa: ANN201
        return None


@pytest.fixture
def no_run(monkeypatch):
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


def _make_pdf(path, pages: int) -> None:
    import pymupdf as fitz

    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=72, height=36).insert_text(
            fitz.Point(5, 20), f"p{i}", fontsize=9)
    doc.save(str(path))
    doc.close()


@pytest.fixture
def src_dir(tmp_path, sample_png):
    d = tmp_path / "src"
    d.mkdir()
    _make_pdf(d / "doc.pdf", 3)
    shutil.copy(sample_png, d / "img.png")
    return d


def _snapshot_str(src_dir, pad_entries: int = 0) -> str:
    """真实文件的快照 + pad_entries 条长路径填充条目（模拟 8000+ 文件的大目录）。"""
    scan = fs.scan_folder(src_dir)
    items = [{"path": f["path"], "size": f["size"], "mtime": f["mtime"],
              "pages": int(f["pages"])} for f in scan["files"]]
    # 填充条目：≥120 字符的 Windows 绝对路径，fill_pages_from_snapshot 找不到
    # 对应文件时按失配处理，不影响真实条目复核。
    filler = [{"path": f"D:\\深\\目录\\{'很长的中间路径' * 8}\\第{i:05d}号扫描件.pdf",
               "size": i, "mtime": 1700000000.0 + i, "pages": 1}
              for i in range(pad_entries)]
    return json.dumps(items + filler)


# ---------------------------------------------------------------- 主回归


def test_large_snapshot_over_1mib_still_accepted(tmp_path, src_dir, no_run,
                                                 page_calls):
    """快照 JSON > 1 MiB（旧上限）→ 仍 200，且服务端走快照复核、零读盘。

    填充 20000 条 ≥120 字符路径：JSON 远超 Starlette 默认的 1024KB 单字段
    上限（1.3.2 的复现路径），但在 64 MiB 新上限之内。
    """
    snapshot = _snapshot_str(src_dir, pad_entries=20000)
    page_calls.clear()                           # 快照构建本身要数页，清掉再复核
    assert len(snapshot) > 3 * 1024 * 1024, len(snapshot)

    fields = {
        "source_folder": str(src_dir),
        "recursive": "true",
        "target": "direct_merge",
        "options": json.dumps({"output_format": "pdf", "auto_rotate": False,
                               "output_dir": str(tmp_path / "out")}),
        "snapshot": snapshot,
    }
    r = post_create_task(fields)
    task_id = r["task_id"]
    t = pipeline.pipeline.tasks[task_id]
    assert {f.name: f.pages for f in t.files} == {"doc.pdf": 3, "img.png": 1}
    # 快照复核命中：archive.page_count 一次都没被调（页数全来自快照）
    assert page_calls == []


def test_small_snapshot_still_accepted(tmp_path, src_dir, no_run, page_calls):
    """小快照（< 1 MiB）的旧路径不变。"""
    fields = {
        "source_folder": str(src_dir),
        "recursive": "true",
        "target": "direct_merge",
        "options": json.dumps({"output_dir": str(tmp_path / "out")}),
        "snapshot": _snapshot_str(src_dir),
    }
    page_calls.clear()                           # 快照构建本身要数页，清掉再复核
    r = post_create_task(fields)
    t = pipeline.pipeline.tasks[r["task_id"]]
    assert {f.name: f.pages for f in t.files} == {"doc.pdf": 3, "img.png": 1}
    assert page_calls == []


def test_no_snapshot_still_counts_pages(tmp_path, src_dir, no_run, page_calls):
    """不带快照的旧路径不变：服务端现场数页。"""
    fields = {
        "source_folder": str(src_dir),
        "target": "direct_merge",
        "options": json.dumps({"output_dir": str(tmp_path / "out")}),
    }
    r = post_create_task(fields)
    t = pipeline.pipeline.tasks[r["task_id"]]
    assert {f.name: f.pages for f in t.files} == {"doc.pdf": 3, "img.png": 1}
    assert page_calls == [str(src_dir / "doc.pdf")]   # PNG 页数恒 1，不开文件


# ---------------------------------------------------------------- 参数语义


def _base_fields(tmp_path, src_dir, **over):
    fields = {
        "source_folder": str(src_dir),
        "recursive": "true",
        "target": "direct_merge",
        "options": json.dumps({"output_dir": str(tmp_path / "out")}),
    }
    fields.update(over)
    return fields


def test_recursive_various_spellings(tmp_path, src_dir, no_run):
    """recursive 接受 true/false/1/0/on/off/yes/no（大小写不敏感），缺省 True。

    语义断言：src/sub/extra.pdf 只在 recursive 为真值集合时被扫进来。
    """
    (src_dir / "sub").mkdir()
    _make_pdf(src_dir / "sub" / "extra.pdf", 1)
    seen: set[str] = set()
    for i, value in enumerate(["false", "False", "0", "off", "OFF", "no"]):
        fields = _base_fields(tmp_path, src_dir, recursive=value,
                              options=json.dumps(
                                  {"output_dir": str(tmp_path / f"out{i}")}))
        r = post_create_task(fields)
        names = {f.name for f in pipeline.pipeline.tasks[r["task_id"]].files}
        assert "extra.pdf" not in names, (value, names)
        seen |= names
    assert seen == {"doc.pdf", "img.png"}

    for i, value in enumerate(["true", "TRUE", "1", "on", "yes"], start=10):
        fields = _base_fields(tmp_path, src_dir, recursive=value,
                              options=json.dumps(
                                  {"output_dir": str(tmp_path / f"out{i}")}))
        r = post_create_task(fields)
        names = {f.name for f in pipeline.pipeline.tasks[r["task_id"]].files}
        assert "extra.pdf" in names, (value, names)

    # 缺省（不带 recursive 字段）→ True
    fields = _base_fields(tmp_path, src_dir,
                          options=json.dumps(
                              {"output_dir": str(tmp_path / "out-default")}))
    r = post_create_task(fields)
    names = {f.name for f in pipeline.pipeline.tasks[r["task_id"]].files}
    assert "extra.pdf" in names


def test_missing_target_422_same_as_fastapi_path(tmp_path, src_dir):
    """缺 target → 422，文案与 base 的 RequestValidationError 中文化逐字一致。

    （契约保持：``test_api_tasks_lifecycle.test_create_task_missing_target_422``
    依赖 422，不得改成 400。）
    """
    detail = _expect_http(
        {k: v for k, v in _base_fields(tmp_path, src_dir).items()
         if k != "target"},
        422, "请求参数不正确：target（缺少必填项）。请检查后重试。")
    assert detail == "请求参数不正确：target（缺少必填项）。请检查后重试。"


def test_unknown_target_still_400(tmp_path, src_dir):
    _expect_http(_base_fields(tmp_path, src_dir, target=""), 400, "未知 target")
    _expect_http(_base_fields(tmp_path, src_dir, target="bogus"), 400,
                 "未知 target")


def test_invalid_recursive_422(tmp_path, src_dir):
    """recursive 传非法值（如 abc）→ 422（应为 true/false），不静默回落 True。"""
    detail = _expect_http(
        _base_fields(tmp_path, src_dir, recursive="abc"),
        422, "请求参数不正确：recursive（应为 true/false）。请检查后重试。")
    assert detail == "请求参数不正确：recursive（应为 true/false）。请检查后重试。"


def test_text_field_sent_as_file_422(tmp_path, src_dir):
    """文本字段被当文件上传（multipart filename 部分）→ 422，不泄露内部表示。"""
    import fastapi

    body_parts = []
    boundary = "ovtask10file"
    body_parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; '
        f'name="target"; filename="t.txt"\r\n\r\nimage2pdf\r\n'.encode("utf-8"))
    body_parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(body_parts)
    request = _form_request(body, f"multipart/form-data; boundary={boundary}")
    with pytest.raises(fastapi.HTTPException) as ei:
        asyncio.run(routes.create_task(request))
    assert ei.value.status_code == 422
    assert "请求参数不正确：target（应为文本）。请检查后重试。" == ei.value.detail


def test_oversized_part_returns_chinese_400(tmp_path, src_dir, monkeypatch):
    """单字段超上限 → 400 且 detail 是中文文案（不透传解析器英文原文）。

    构造真 64 MiB 太慢：把 ``routes._MAX_FORM_PART_SIZE`` 注入成 1 KB，
    走同一个 ``MultiPartException`` 分支。
    """
    monkeypatch.setattr(routes, "_MAX_FORM_PART_SIZE", 1024)
    detail = _expect_http(_base_fields(tmp_path, src_dir, snapshot="x" * 4096),
                          400, "提交的文件清单过大")
    assert "提交的文件清单过大" in detail
