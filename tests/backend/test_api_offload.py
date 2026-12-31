"""真 HTTP 回归：同步重活期间健康查询仍可用，线程池提交保持幂等。"""
from concurrent.futures import ThreadPoolExecutor, Future
import json
import socket
import threading
import time
from types import SimpleNamespace
from urllib.request import Request, urlopen

import pytest
import uvicorn
from fastapi import FastAPI

from app.api import routes
from app.core import sheet
from app.pipeline import Pipeline
from test_routes_snapshot_size import _multipart_body, post_create_task


@pytest.fixture
def http_server():
    # 独立应用不触发全局 pipeline 的 shutdown，避免污染同进程其它用例。
    app = FastAPI()
    app.include_router(routes.router)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()
        assert not thread.is_alive()


def _post(url, body, content_type):
    with urlopen(Request(url, body, {"Content-Type": content_type}), timeout=10) as response:
        return json.load(response)


@pytest.mark.parametrize("endpoint", ["tasks", "sheet/parse"])
def test_system_responds_during_slow_submission(http_server, monkeypatch, tmp_path, endpoint):
    entered = threading.Event()

    def slow(*args, **kwargs):
        entered.set()
        time.sleep(1.5)
        return ([], str(tmp_path), {}) if endpoint == "tasks" else [{"page_spec": "1-1"}]

    if endpoint == "tasks":
        monkeypatch.setattr(routes, "_scan_entries", slow)
        monkeypatch.setattr(
            routes.pipeline, "create_task", lambda *a, **k: SimpleNamespace(id="offload-test"))
        body, content_type = _multipart_body({
            "target": "image2pdf", "source_folder": str(tmp_path), "options": "{}"})
    else:
        monkeypatch.setattr(sheet, "read_sheet_xlsx", slow)
        body = (b'--offload\r\nContent-Disposition: form-data; name="file"; '
                b'filename="sheet.xlsx"\r\n\r\nplaceholder\r\n--offload--\r\n')
        content_type = "multipart/form-data; boundary=offload"
    # 预热健康查询，计时仅覆盖慢请求中的一次查询。
    with urlopen(http_server + "/api/system", timeout=5):
        pass
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(_post, http_server + "/api/" + endpoint, body, content_type)
        assert entered.wait(5)
        started = time.perf_counter()
        with urlopen(http_server + "/api/system", timeout=5) as response:
            assert response.status == 200
        elapsed = (time.perf_counter() - started) * 1000
        pending.result()
        print(f"{endpoint}: /api/system={elapsed:.1f} ms")
        assert elapsed < 300, f"{endpoint}: /api/system blocked for {elapsed:.1f} ms (limit 300 ms)"


def test_sheet_upload_diagnostics_and_original_rows(http_server, sheet_file):
    import requests

    def upload(name, content):
        return requests.post(http_server + "/api/sheet/parse", files={"file": (name, content)}, timeout=5)

    header = ["案卷级档号", "文件级档号", "页号", "题名"]
    for name, content, code in [
        ("旧表.xls", b"xls", "unsupported_extension"),
        ("坏表.xlsx", b"broken", "xlsx_unreadable"),
        ("空表.xlsx", sheet_file([header]).read_bytes(), "empty_sheet"),
        ("错列.xlsx", sheet_file([["列1", "列2", "列3"]]).read_bytes(), "ambiguous_columns"),
        ("无数据.xlsx", sheet_file([header, ["卷01"]]).read_bytes(), "no_usable_rows"),
    ]:
        response = upload(name, content)
        assert response.status_code == 400
        body = response.json()
        assert body["code"] == code and body["file"] == name
        assert body["message"] and body["hint"] and "分件表解析失败" in body["detail"]
    response = upload("导入.XLSX", sheet_file([["说明"], header, [], ["卷01", "F1", "1-1"]]).read_bytes())
    assert response.status_code == 200
    body = response.json()
    assert body["header_row"] == 2 and body["column_map"]["page_spec"] == "C"
    assert body["rows"][0]["source_row"] == 4


def test_twenty_concurrent_submissions_create_one_task(monkeypatch, tmp_path):
    pipeline = Pipeline()
    monkeypatch.setattr(routes, "pipeline", pipeline)
    monkeypatch.setattr(pipeline.orch, "submit", lambda *a: Future())
    from app.metrics import metrics

    old_queue_depth = metrics.queue_depth
    barrier = threading.Barrier(20)

    def scan(*args):
        # 强制所有请求都经过路由的首次查重，再同时进入 pipeline 最终登记。
        barrier.wait(timeout=10)
        return [("a.pdf", tmp_path / "a.pdf")], str(tmp_path), {}

    monkeypatch.setattr(routes, "_scan_entries", scan)

    def submit(_):
        return post_create_task({"target": "image2pdf", "source_folder": str(tmp_path)})

    try:
        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(submit, range(20)))
        assert len({r["task_id"] for r in results}) == 1
        assert len(pipeline.tasks) == len(pipeline._order) == 1
    finally:
        pipeline.shutdown()
        metrics.queue_depth = old_queue_depth
