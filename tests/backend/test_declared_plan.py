"""任务12 B：声明规划、零内容读取与扫描审计回归。"""
import asyncio
import json
import shutil

import pytest
from fastapi import HTTPException
from starlette.datastructures import FormData

from app import pipeline
from app.api import routes
from app.core import archive, declared, fs, sheet
from test_page_count_reuse import _make_pdf, _stub_submit


@pytest.fixture(autouse=True)
def isolated_pipeline(monkeypatch):
    from app.metrics import metrics
    monkeypatch.setenv("OV_DECLARED_PLAN", "1")
    instance = pipeline.Pipeline()
    old_depth = metrics.queue_depth
    monkeypatch.setattr(pipeline, "pipeline", instance)
    monkeypatch.setattr(routes, "pipeline", instance)
    yield
    metrics.queue_depth = old_depth
    instance.shutdown()


def row(volume="卷01", spec="1-3", file_no="件1"):
    return {"volume_no": volume, "file_no": file_no, "page_spec": spec, "title": "样张"}


def test_declared_closed_and_inferred_binding():
    result = declared.derive_declared_volumes([row(spec="1"), row(spec="2-3", file_no="件2")], ["扫描01"], "volume")
    assert result["ok"]
    assert result["volumes"][0]["declared_pages"] == 3
    assert result["volumes"][0]["binding"] == "inferred"
    result = declared.derive_declared_volumes([row(" Ａ０１ ")], ["a01"], "volume")
    assert result["ok"] and result["volumes"][0]["binding"] == "name"


@pytest.mark.parametrize("rows,dirs,needle", [
    ([row(spec="3")], ["卷01"], "末件页号未写成闭区间"),
    ([row()], [], "卷01"),
    ([row()], ["扫描01", "档案01"], "唯一绑定"),
    ([row()], ["目录02"], "目录02"),
    ([row(spec="2-3")], ["卷01"], "空洞"),
    ([row(spec="1-2"), row(spec="2-3", file_no="件2")], ["卷01"], "重叠"),
    ([row("A", "1-1"), row("B", "1-1"), row("A", "1-1")], ["A", "B"], "重复"),
])
def test_declared_blocks_invalid_without_order_fallback(rows, dirs, needle):
    plan = declared.derive_declared_volumes(rows, dirs, "volume")
    assert not plan["ok"]
    assert needle in "；".join(plan["blocked"])


def test_unknown_tail_does_not_create_zero_page_or_cross_volume_errors():
    rows = [row("A", "1"), row("B", "1-3", "件2")]
    result = routes.sheet_validate({"rows": rows, "declared": rows,
        "volumes": [{"name": name, "pages": None} for name in ("A", "B")]})
    assert not result["can_submit"] and result["declared_pages"] is None
    assert result["volumes"][0]["actual_pages"] is None
    assert result["rows"][0]["end"] == 0
    assert result["problems"][0]["code"] == "declaration_incomplete"
    assert result["overlaps"] == [] and not result["blocking_issues"]
    assert len(result["warnings"]) == 1 and "1-1" in result["warnings"][0]
    assert "实测 0" not in str(result) and "未加载页流" not in str(result)


def test_declared_validation_retains_real_structure_errors():
    rows = [row("A", "1-2"), row("A", "2-4")]
    result = routes.sheet_validate({"rows": rows, "declared": rows, "volumes": [{"name": "A"}]})
    assert not result["can_submit"]
    assert {"dup_file_no", "overlap"} <= set(result["blocking_issues"])
    assert result["overlaps"] == [[2, 2]]
    assert "第 2 页" in result["blocked"][0]


def test_shadow_declared_matches_sample_measurements(tmp_path, sample_png):
    rows = []
    for i in range(1, 4):
        folder = tmp_path / f"卷{i:02}"
        folder.mkdir()
        shutil.copy(sample_png, folder / "1.png")
        _make_pdf(folder / "2.pdf", i + 1)
        rows.append(row(folder.name, f"1-{i+2}", f"件{i}"))
    scan = fs.scan_folder(tmp_path, page_policy="volume_lazy")
    plan = declared.derive_declared_volumes(rows, [f"卷{i:02}" for i in range(1, 4)], "volume")
    assert plan["ok"]
    for volume in plan["volumes"]:
        actual = [archive.page_count_info(p) for p in (tmp_path / volume["dir"]).iterdir()]
        assert all(v["ok"] for v in actual)
        assert volume["declared_pages"] == sum(v["pages"] for v in actual)
    assert scan["total_pages"] is None and scan["page_basis"] == "pending"


def test_scan_validate_preview_submit_never_open_pdf(tmp_path, monkeypatch):
    folder = tmp_path / "卷01"
    folder.mkdir()
    for i in range(25):
        (folder / f"{i}.pdf").write_bytes(b"unopened")
    def forbidden(*args, **kwargs):
        pytest.fail("规划阶段不得打开 PDF")
    monkeypatch.setattr(archive, "page_count", forbidden)
    monkeypatch.setattr(archive.fitz, "open", forbidden)
    _stub_submit(monkeypatch)
    scan = routes.scan_folder_endpoint({"folder": str(tmp_path)})
    assert scan["count_scheduled"] is False
    assert scan["files"][0]["pages"] is None
    rows = [row(spec="1-25")]
    validation = routes.sheet_validate({"rows": rows, "total_pages": 0,
        "volumes": [{"name": "卷01", "pages": 0}], "declared": rows})
    assert validation["ok"] and validation["can_submit"] and not validation["verified"]
    assert validation["advisory"] == "待实测"
    options = {"rows": rows, "page_policy": "volume_lazy"}
    preview = routes.preview_task({"target": "split_merge", "source_folder": str(tmp_path), "options": options})
    assert preview["provisional"] and preview["declared_total_pages"] == 25
    assert preview["total_pages"] is None and preview["page_basis"] == "declared"
    result = routes._create_task_sync(FormData({"target": "split_merge", "source_folder": str(tmp_path), "options": json.dumps(options)}))
    task = pipeline.pipeline.tasks[result["task_id"]]
    assert all(f.pages == 0 and f.page_basis == "pending" for f in task.files)
    assert routes.scan_pages_endpoint(str(tmp_path), "volume_lazy")["scheduled"] is False


def test_aud01_replace_while_counting_never_cached(tmp_path, monkeypatch):
    pdf = tmp_path / "source.pdf"
    _make_pdf(pdf, 2)
    scan = fs.scan_folder(tmp_path, defer_pages=True)
    def replace(path):
        pdf.unlink()
        _make_pdf(pdf, 5)
        return 2
    monkeypatch.setattr(archive, "page_count", replace)
    fs.fill_pages_from_snapshot(scan["files"], None)
    item = scan["files"][0]
    assert item["pages"] is None and item["page_basis"] == "unstable"
    routes._cache_batch(str(tmp_path), scan["files"])
    assert str(pdf) not in routes._page_cache[str(tmp_path)]


def test_aud02_truncated_pdf_is_unknown_and_isolated(tmp_path):
    pdf = tmp_path / "broken.pdf"
    _make_pdf(pdf, 3)
    data = pdf.read_bytes()
    pdf.write_bytes(data[:len(data) // 2])
    info = archive.page_count_info(pdf)
    assert not info["ok"] and info["pages"] is None
    with pytest.raises(archive.ArchiveError):
        archive.page_count(pdf)
    scan = fs.scan_folder(tmp_path)
    assert scan["files"][0]["pages"] is None
    with pytest.raises(HTTPException, match="隔离"):
        routes._scan_entries(str(tmp_path), True)


def test_aud04_truncated_scan_rejects_http_task(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from test_routes_snapshot_size import _multipart_body
    app = FastAPI()
    app.include_router(routes.router)
    for i in range(3):
        (tmp_path / f"{i}.png").write_bytes(b"png")
    monkeypatch.setattr(fs, "MAX_FILES", 2)
    scan = fs.scan_folder(tmp_path, page_policy="volume_lazy")
    assert scan["truncated"] and not scan["complete"]
    body, content_type = _multipart_body({"target": "direct_merge", "source_folder": str(tmp_path)})
    sent = []
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "POST", "scheme": "http", "path": "/api/tasks", "raw_path": b"/api/tasks",
             "query_string": b"", "root_path": "", "headers": [(b"content-type", content_type.encode())],
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8013)}
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}
    async def send(message):
        sent.append(message)
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 400
    response = json.loads(b"".join(m.get("body", b"") for m in sent))
    assert "扫描不完整" in response["detail"]


def test_aud04_unreadable_directory_is_reported(tmp_path, monkeypatch):
    denied = tmp_path / "无权限"
    denied.mkdir()
    real = fs.os.scandir
    def scandir(path):
        if str(path) == str(denied):
            raise PermissionError("拒绝访问")
        return real(path)
    monkeypatch.setattr(fs.os, "scandir", scandir)
    scan = fs.scan_folder(tmp_path, page_policy="volume_lazy")
    assert not scan["complete"]
    assert scan["skipped_dirs"] == [{"path": str(denied), "reason": "拒绝访问"}]


def test_aud08_every_batch_has_generation(tmp_path, monkeypatch):
    for i in range(3):
        (tmp_path / f"{i}.pdf").write_bytes(b"pdf")
    monkeypatch.setattr(fs, "_count_pages", lambda paths: [2] * len(paths))
    monkeypatch.setattr(routes, "_PAGE_FILL_BATCH", 1)
    events = []
    monkeypatch.setattr(routes.bus, "publish", lambda kind, data: events.append(data))
    scan = fs.scan_folder(tmp_path, defer_pages=True)
    scan["generation"] = 17
    thread = routes._spawn_page_fill(scan, fs)
    thread.join(5)
    assert not thread.is_alive()
    assert len([e for e in events if e["files"]]) == 3
    assert all(e["generation"] == 17 for e in events)


def test_declared_switch_off_restores_measured_validation(tmp_path, monkeypatch):
    _make_pdf(tmp_path / "test.pdf", 3)
    monkeypatch.setenv("OV_DECLARED_PLAN", "0")
    result = routes.scan_folder_endpoint({"folder": str(tmp_path)})
    assert result["page_policy"] == "legacy" and result["total_pages"] == 3
    entries, root, meta = routes._scan_entries(str(tmp_path), True, page_policy="volume_lazy")
    assert meta["test.pdf"]["pages"] == 3 and meta["test.pdf"]["page_basis"] == "measured"
    validation = sheet.resolve_rows([row(spec="1-4")], 3, declared={"ok": True, "volumes": []})
    assert "end_gt_total" in validation["blocking_issues"]
    assert validation["page_basis"] == "measured"


def test_gap_location_consistent_in_validate_preview_and_submit(tmp_path):
    folder = tmp_path / "卷01"
    folder.mkdir()
    (folder / "a.pdf").write_bytes(b"unopened")
    rows = [dict(row(spec="2-3"), source_row=7)]
    result = routes.sheet_validate({"rows": rows, "volumes": [{"name": "卷01"}], "declared": True})
    problem, = result["problems"]
    assert problem["code"] == "uncovered" and problem["source_row"] == 7
    options = {"rows": rows, "page_policy": "volume_lazy"}
    payload = {"target": "split_merge", "source_folder": str(tmp_path), "options": options}
    with pytest.raises(HTTPException) as preview:
        routes.preview_task(payload)
    with pytest.raises(HTTPException) as submit:
        routes._create_task_sync(FormData({**payload, "options": json.dumps(options)}))
    for message in (problem["message"], preview.value.detail, submit.value.detail):
        assert "卷01" in message and "Excel 第 7 行" in message and "第 1 页没有分件覆盖" in message


def test_pending_validation_defers_actual_bound_checks():
    result = sheet.resolve_rows([row(spec="9-12")], 3, page_basis="pending")
    assert "end_gt_total" not in result["blocking_issues"]
    assert "start_gt_total" not in result["blocking_issues"]
    assert result["rows"][0]["advisory"] == "待实测"


@pytest.mark.parametrize("rows,needle", [
    ([row("不存在02")], "不存在02"),
    ([row(spec="1-1"), row(spec="2-3")], "文件级档号重复"),
])
def test_submit_repeats_binding_and_structure_validation(tmp_path, monkeypatch, rows, needle):
    folder = tmp_path / "目录01"
    folder.mkdir()
    (folder / "a.pdf").write_bytes(b"unopened")
    _stub_submit(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        routes._create_task_sync(FormData({"target": "split_merge", "source_folder": str(tmp_path),
            "options": json.dumps({"rows": rows, "page_policy": "volume_lazy"})}))
    assert caught.value.status_code == 400 and needle in caught.value.detail
    assert not routes.pipeline.tasks


def test_direct_declared_plan_does_not_count(tmp_path, monkeypatch):
    path = tmp_path / "卷01" / "a.pdf"
    plan = declared.derive_declared_volumes([row()], ["卷01"], "volume")
    monkeypatch.setattr(pipeline, "_page_count", lambda p: pytest.fail("隐式数页"))
    groups = pipeline.plan_direct_groups([("a.pdf", path)], tmp_path, {}, tmp_path / "out", declared=plan)
    assert groups[0]["pages"] == 3


def test_execution_transition_rejects_declaration_mismatch(tmp_path):
    path = tmp_path / "卷01" / "a.pdf"
    with pytest.raises(ValueError, match="声明 3 页，实测 2 页"):
        pipeline.plan_split([("a.pdf", path)], {"rows": [row()], "page_policy": "volume_lazy"},
                            tmp_path / "out", 2, tmp_path, counts={str(path): 2})


def test_8000_lazy_files_never_open_content(tmp_path, monkeypatch):
    folder = tmp_path / "卷01"
    folder.mkdir()
    for i in range(8000):
        (folder / f"{i}.pdf").touch()
    monkeypatch.setattr(archive.fitz, "open", lambda *a, **k: pytest.fail("读取 PDF 内容"))
    monkeypatch.setattr(fs, "_count_pages", lambda *a: pytest.fail("隐式数页"))
    scan = routes.scan_folder_endpoint({"folder": str(tmp_path)})
    assert scan["complete"] and len(scan["files"]) == 8000
    assert scan["total_pages"] is None and scan["count_scheduled"] is False
    assert all(f["pages"] is None and f["page_basis"] == "pending" for f in scan["files"])
