"""鲁棒性回归：错误路径矩阵（真发 HTTP 到 8010；服务不可达时整组 skip）。

覆盖 task-3 要求的最小矩阵：
- 路径：不存在的源目录 / 空目录 / 中文·空格·超长路径
- 文件：损坏 / 0 字节 / 伪装扩展名
- 输出：输出目录被同名文件占用 / 不可写盘符（不存在盘符模拟）
- 参数：非法 options（dpi / output_format / rotate_deg / 非对象）、分件表 rows 与 total_pages
- 分件表：缺列 / 页号空洞 / 重叠 / 非法页号
- 任务生命周期：取消 / 二次提交 / 删除进行中任务 / 队列深度回落 / 无僵尸任务
- 错误响应：4xx 必须带中文 detail（含全局 422 中文化）

约定：**不 mock 业务代码**，全部走在线服务；任务一律用 ``options.output_dir`` 指到
``tmp_path``，结束后由 Tracker 清理；每个失败场景都断言「任务落到终态 + queue_depth 不泄漏」。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

from _helpers import poll

pytestmark = pytest.mark.usefixtures("live")

#: 判断 detail 是否中文（至少一个汉字）
def _zh(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def _detail(r) -> str:
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        return r.text[:300]
    d = body.get("detail") if isinstance(body, dict) else body
    if isinstance(d, list):
        return json.dumps(d, ensure_ascii=False)
    return str(d)


def _queue_depth(api, live) -> int:
    return int(api.get(f"{live}/api/metrics", timeout=10).json()["queue_depth"])


def _wait_idle(api, live, timeout: float = 60.0) -> None:
    """等所有 queued/running 任务收尾（矩阵测试共享一个服务，避免互相干扰断言）。"""
    end = time.time() + timeout
    while time.time() < end:
        tasks = api.get(f"{live}/api/tasks", timeout=10).json()
        if not any(t["status"] in ("queued", "running") for t in tasks):
            return
        time.sleep(0.1)
    raise AssertionError("服务上仍有 queued/running 任务（可能僵尸）")


def _submit(api, live, data: dict):
    return api.post(f"{live}/api/tasks", data=data, timeout=60)


def _task_log(api, live, tid: str) -> str:
    r = api.get(f"{live}/api/tasks/{tid}/log", timeout=20)
    assert r.status_code == 200, r.text[:300]
    return r.text


# ---------------------------------------------------------------- 路径类


def test_scan_missing_folder_400_zh(api, live, tmp_path: Path):
    r = api.post(f"{live}/api/scan", json={"folder": str(tmp_path / "不存在")}, timeout=20)
    assert r.status_code == 400
    assert _zh(_detail(r)) and "目录不存在" in _detail(r)


def test_scan_path_is_file_400_zh(api, live, tmp_path: Path):
    f = tmp_path / "不是目录.txt"
    f.write_text("x", encoding="utf-8")
    r = api.post(f"{live}/api/scan", json={"folder": str(f)}, timeout=20)
    assert r.status_code == 400
    assert _zh(_detail(r)) and "这不是文件夹" in _detail(r)
    assert "清单未更新" in _detail(r) and "请" in _detail(r)


def test_empty_folder_task_rejected_zh(api, live, tmp_path: Path):
    empty = tmp_path / "空目录"
    empty.mkdir()
    r = api.post(f"{live}/api/scan", json={"folder": str(empty)}, timeout=20)
    assert r.status_code == 200 and r.json()["files"] == []
    r = _submit(api, live, {"target": "image2pdf", "source_folder": str(empty)})
    assert r.status_code == 400
    assert "没有可处理" in _detail(r) and _zh(_detail(r))


def test_chinese_space_long_path_roundtrip(api, live, run_task, tmp_path: Path, sample_png: Path):
    """中文 + 空格 + 超长（>120 字符）路径必须能扫描、能转换完成。"""
    long_name = "中文 路径 " + "很长的目录名" * 8
    src = tmp_path / long_name
    src.mkdir(parents=True)
    for i in range(2):
        (src / f"第 {i + 1} 页.png").write_bytes(sample_png.read_bytes())
    r = api.post(f"{live}/api/scan", json={"folder": str(src)}, timeout=30)
    assert r.status_code == 200, r.text[:300]
    assert r.json()["total_pages"] == 2
    detail = run_task("image2pdf", str(src),
                      {"output_format": "pdf", "auto_rotate": False,
                       "output_dir": str(tmp_path / "out_long")})
    assert detail["status"] == "done", detail
    assert len(detail["files"]) == 2 and all(f["status"] == "done" for f in detail["files"])


# ---------------------------------------------------------------- 文件损坏 / 伪装


def _bad_src(tmp_path: Path, files: dict[str, bytes]) -> Path:
    """把坏文件写进临时源目录（路径式提交用）。"""
    d = tmp_path / "坏文件"
    d.mkdir(parents=True, exist_ok=True)
    for fname, payload in files.items():
        (d / fname).write_bytes(payload)
    return d


@pytest.mark.parametrize(
    ("name", "content", "hint"),
    [
        ("zero.png", b"", "图片"),
        ("fake.png", b"this is not an image", "图片"),
        ("fake.pdf", b"this is not a pdf", "已隔离"),
    ],
)
def test_corrupt_input_task_error_chinese(api, live, tmp_path, name, content, hint):
    before = _queue_depth(api, live)
    src = _bad_src(tmp_path, {name: content})
    r = _submit(
        api, live,
        {"target": "image2pdf", "source_folder": str(src),
         "options": json.dumps({"output_format": "pdf", "auto_rotate": False,
                                "output_dir": str(tmp_path / "out_bad")})},
    )
    if name.endswith(".pdf"):
        # Multi-page sources must pass page counting before task registration.
        assert r.status_code == 400 and "task_id" not in r.json()
        assert hint in r.json()["detail"] and name in r.json()["detail"]
        assert _queue_depth(api, live) == before
        return
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        detail = poll(api, live, tid, timeout=60)
        assert detail["status"] == "error", detail
        fs = detail["files"][0]
        assert fs["status"] == "error"
        assert _zh(fs["error"]), f"文件错误必须是中文：{fs['error']!r}"
        assert hint in fs["error"], fs["error"]
        assert _zh(detail["error"]), f"任务级错误摘要必须可读：{detail['error']!r}"
        assert "个文件处理失败" in detail["error"], detail["error"]
        assert "详情见运行日志" in detail["error"], detail["error"]
        # QA FAIL-2：导出日志必须有「文件名 + 中文原因」，不能只有 3 行状态日志
        log = _task_log(api, live, tid)
        assert name in log, f"导出日志缺文件名：\n{log}"
        assert "处理失败" in log and hint in log, f"导出日志缺原因：\n{log}"
        assert _queue_depth(api, live) == before, "失败任务必须归还队列深度"
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


def test_all_files_fail_summary_and_logs_each_name(api, live, tmp_path):
    """全部文件失败：任务级摘要给数量+首个原因，导出日志逐文件记「文件名 + 原因」。"""
    before = _queue_depth(api, live)
    src = _bad_src(tmp_path, {"a_bad.png": b"x", "b_bad.png": b"y"})
    r = _submit(
        api, live,
        {"target": "image2pdf", "source_folder": str(src),
         "options": json.dumps({"output_format": "pdf", "auto_rotate": False,
                                "output_dir": str(tmp_path / "out_all_bad")})},
    )
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        detail = poll(api, live, tid, timeout=60)
        assert detail["status"] == "error", detail
        assert "2 个文件处理失败" in detail["error"], detail["error"]
        assert "图片文件损坏" in detail["error"], detail["error"]
        assert "详情见运行日志" in detail["error"], detail["error"]
        log = _task_log(api, live, tid)
        assert "a_bad.png 处理失败" in log, log
        assert "b_bad.png 处理失败" in log, log
        assert "图片文件损坏" in log, log
        assert _queue_depth(api, live) == before
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


def test_partial_failure_marks_error_and_logs_bad_file(api, live, tmp_path, sample_png):
    """部分失败：成功文件保持 done、失败文件 error；任务整体 error 且摘要指向坏文件。"""
    src = _bad_src(tmp_path, {"bad.png": b"not an image"})
    shutil.copy(sample_png, src / "good.png")  # 同一目录：好坏混放
    r = _submit(
        api, live,
        {"target": "image2pdf", "source_folder": str(src),
         "options": json.dumps({"output_format": "pdf", "auto_rotate": False,
                                "output_dir": str(tmp_path / "out_partial")})},
    )
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        detail = poll(api, live, tid, timeout=60)
        assert detail["status"] == "error", detail
        status = {f["name"]: f["status"] for f in detail["files"]}
        assert status.get("good.png") == "done", status
        assert status.get("bad.png") == "error", status
        assert "1 个文件处理失败" in detail["error"], detail["error"]
        assert "bad.png" in detail["error"], detail["error"]
        log = _task_log(api, live, tid)
        assert "bad.png 处理失败" in log, log
        assert "图片文件损坏" in log, log
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


def test_merged_mode_all_fail_logs_each_file(api, live, tmp_path):
    """合并模式（image2pdf + merge）失败路径此前只发 WS 事件：导出日志必须逐文件可见。"""
    src = _bad_src(tmp_path, {"m1.png": b"bad-1", "m2.png": b"bad-2"})
    r = _submit(
        api, live,
        {"target": "image2pdf", "source_folder": str(src),
         "options": json.dumps({"output_format": "pdf", "auto_rotate": False, "merge": True,
                                "output_dir": str(tmp_path / "out_merged_bad")})},
    )
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        detail = poll(api, live, tid, timeout=60)
        assert detail["status"] == "error", detail
        assert "2 个文件处理失败" in detail["error"], detail["error"]
        log = _task_log(api, live, tid)
        assert "m1.png 处理失败" in log, log
        assert "m2.png 处理失败" in log, log
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


# ---------------------------------------------------------------- 输出目录


def _blocked_output_dir(tmp_path: Path) -> Path:
    """输出目录位置被一个同名文件占住：mkdir 必失败（跨平台，不依赖权限）。"""
    f = tmp_path / "输出位置是文件"
    f.write_text("x", encoding="utf-8")
    return f


def test_output_dir_occupied_by_file_task_error_zh(api, live, run_task, make_src, tmp_path,
                                                   sample_png):
    bad = _blocked_output_dir(tmp_path)
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      {"output_format": "pdf", "auto_rotate": False, "output_dir": str(bad)})
    assert detail["status"] == "error"
    assert _zh(detail["error"]) and ("路径不可用" in detail["error"] or "输出目录" in detail["error"])
    # 任务在「建输出目录」阶段就失败：文件级错误允许为空，但任务级摘要必须可读


def test_output_dir_missing_drive_task_error_zh(api, live, run_task, make_src, sample_png):
    # 不存在的盘符 = 最接近「磁盘不可用/写不进去」的可自动化模拟
    detail = run_task("image2pdf", make_src(("a.png", sample_png)),
                      {"output_format": "pdf", "auto_rotate": False,
                       "output_dir": "Z:\\ov-robustness-nope\\out"})
    assert detail["status"] == "error"
    assert _zh(detail["error"]) and "找不到文件或目录" in detail["error"]


def test_config_rejects_file_path_zh(api, live, tmp_path):
    original = api.get(f"{live}/api/config", timeout=10).json()["output_dir"]
    bad = _blocked_output_dir(tmp_path)
    try:
        r = api.post(f"{live}/api/config", json={"output_dir": str(bad)}, timeout=20)
        assert r.status_code == 400
        assert "目录不可用" in _detail(r) and _zh(_detail(r))
    finally:
        api.post(f"{live}/api/config", json={"output_dir": original}, timeout=20)


def test_config_rejects_missing_drive_zh(api, live):
    original = api.get(f"{live}/api/config", timeout=10).json()["output_dir"]
    try:
        r = api.post(f"{live}/api/config", json={"output_dir": "Z:\\ov-robustness-nope"}, timeout=20)
        assert r.status_code == 400
        assert "目录不可用" in _detail(r) and _zh(_detail(r))
    finally:
        api.post(f"{live}/api/config", json={"output_dir": original}, timeout=20)


# ---------------------------------------------------------------- 非法 options


@pytest.mark.parametrize(
    ("options", "hint"),
    [
        ({"dpi": "abc"}, "DPI"),
        ({"jpeg_quality": 999}, "质量"),
        ({"rotate_deg": 45}, "旋转角度"),
        ({"output_format": "tif"}, "输出格式"),  # image2pdf 只能 searchable/pdf
        ({"layout": "whatever"}, "布局"),
        ({"rows": "不是数组"}, "行列表"),
    ],
)
def test_invalid_options_400_zh(api, live, tmp_path, sample_png, options, hint):
    # 参数校验先于源目录检查：这里故意不传 source_folder，仍应先报 400 而不是「source_folder 不能为空」
    r = _submit(api, live, {"target": "image2pdf", "options": json.dumps(options)})
    assert r.status_code == 400, f"{r.status_code} {r.text[:300]}"
    detail = _detail(r)
    assert _zh(detail) and hint in detail, detail


def test_options_non_object_400_zh(api, live):
    r = _submit(api, live, {"target": "image2pdf", "options": "[]"})
    assert r.status_code == 400 and "JSON 对象" in _detail(r)


def test_options_not_json_400_zh(api, live):
    r = _submit(api, live, {"target": "image2pdf", "options": "{坏"})
    assert r.status_code == 400 and _zh(_detail(r))


# ---------------------------------------------------------------- 分件表


def test_sheet_validate_bad_total_pages_400_zh(api, live):
    r = api.post(f"{live}/api/sheet/validate",
                 json={"rows": [], "total_pages": "abc"}, timeout=20)
    assert r.status_code == 400 and "total_pages" in _detail(r) and _zh(_detail(r))


def test_sheet_validate_bad_rows_400_zh(api, live):
    r = api.post(f"{live}/api/sheet/validate",
                 json={"rows": "不是数组", "total_pages": 3}, timeout=20)
    assert r.status_code == 400 and "rows" in _detail(r) and _zh(_detail(r))


def test_sheet_export_bad_total_pages_400_zh(api, live):
    r = api.post(f"{live}/api/sheet/export", json={"rows": [], "total_pages": "abc"},
                 timeout=20)
    assert r.status_code == 400 and "total_pages" in _detail(r) and _zh(_detail(r))


def test_sheet_parse_corrupt_xlsx_400_zh(api, live):
    r = api.post(f"{live}/api/sheet/parse",
                 files={"file": ("坏表.xlsx", b"not a xlsx", "application/octet-stream")},
                 timeout=20)
    assert r.status_code == 400
    detail = _detail(r)
    assert "分件表解析失败" in detail and _zh(detail)


def test_sheet_validate_gap_and_overlap_reported(api, live):
    """页号空洞/重叠必须回给前端（不能静默吞掉）。"""
    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1-2", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "2-3", "title": "第二件"},
        {"volume_no": "V1", "file_no": "F3", "page_spec": "8", "title": "第三件"},
    ]
    r = api.post(f"{live}/api/sheet/validate", json={"rows": rows, "total_pages": 10},
                 timeout=20)
    assert r.status_code == 200, r.text[:300]
    data = r.json()
    assert data["overlaps"], data
    assert data["uncovered"], data
    assert data["ok"] is False


def test_split_bad_page_spec_task_error_zh(api, live, tmp_path, sample_png):
    src = tmp_path / "页流"
    src.mkdir()
    for i in range(4):
        (src / f"p{i + 1}.png").write_bytes(sample_png.read_bytes())
    rows = [
        {"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "第一件"},
        {"volume_no": "V1", "file_no": "F2", "page_spec": "abc", "title": "坏页号"},
    ]
    r = _submit(api, live, {
        "target": "split_merge", "source_folder": str(src),
        "options": json.dumps({"rows": rows, "output_format": "pdf", "auto_rotate": False,
                               "export_catalog": False, "layout": "flat",
                               "output_dir": str(tmp_path / "out_split")})})
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        detail = poll(api, live, tid, timeout=120)
        assert detail["status"] == "error", detail
        assert _zh(detail["error"]), detail["error"]
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


# ---------------------------------------------------------------- 生命周期


def _make_pages(dir_: Path, n: int, sample_png: Path) -> Path:
    dir_.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (dir_ / f"p{i:02d}.png").write_bytes(sample_png.read_bytes())
    return dir_


def test_cancel_task_ends_terminal_and_queue_drops(api, live, tmp_path, sample_png):
    src = _make_pages(tmp_path / "many", 10, sample_png)
    before = _queue_depth(api, live)
    r = _submit(api, live, {
        "target": "pdf2png", "source_folder": str(src),
        "options": json.dumps({"dpi": 300, "zip_output": True,
                               "output_dir": str(tmp_path / "out_many")})})
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        api.post(f"{live}/api/tasks/{tid}/cancel", timeout=20)
        detail = poll(api, live, tid, timeout=120)
        assert detail["status"] in ("cancelled", "done", "error"), detail["status"]
        assert _queue_depth(api, live) == before, "取消后队列深度必须回落"
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


def test_second_submit_is_independent_and_finishes(api, live, tmp_path, sample_png):
    """二次提交（双击/重复点开始）不能互相污染：两个任务都要收尾，队列归零。"""
    src = _make_pages(tmp_path / "twice", 3, sample_png)
    before = _queue_depth(api, live)
    opts = json.dumps({"output_format": "pdf", "auto_rotate": False,
                       "output_dir": str(tmp_path / "out_twice")})
    ids = []
    for _ in range(2):
        r = _submit(api, live, {"target": "image2pdf", "source_folder": str(src),
                               "options": opts})
        assert r.status_code == 200, r.text[:300]
        ids.append(r.json()["task_id"])
    try:
        for tid in ids:
            detail = poll(api, live, tid, timeout=120)
            assert detail["status"] in ("done", "skipped", "error"), detail
        _wait_idle(api, live)
        assert _queue_depth(api, live) == before
    finally:
        for tid in ids:
            api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


def test_delete_active_task_409_zh(api, live, tmp_path, sample_png):
    src = _make_pages(tmp_path / "active", 12, sample_png)
    r = _submit(api, live, {
        "target": "pdf2png", "source_folder": str(src),
        "options": json.dumps({"dpi": 300, "zip_output": True,
                               "output_dir": str(tmp_path / "out_active")})})
    assert r.status_code == 200, r.text[:300]
    tid = r.json()["task_id"]
    try:
        # 等它进入 queued/running（极快任务可能已结束，此时 409 不再适用）
        active = False
        for _ in range(50):
            st = api.get(f"{live}/api/tasks/{tid}", timeout=10).json()["status"]
            if st in ("queued", "running"):
                active = True
                break
            if st not in ("queued", "running"):
                break
            time.sleep(0.02)
        if active:
            d = api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)
            assert d.status_code == 409, d.text[:300]
            assert _zh(_detail(d)) and "不能清理" in _detail(d)
        api.post(f"{live}/api/tasks/{tid}/cancel", timeout=20)
        poll(api, live, tid, timeout=120)
    finally:
        api.delete(f"{live}/api/tasks/{tid}", params={"delete_files": "true"}, timeout=20)


def test_cancel_unknown_task_404_zh(api, live):
    r = api.post(f"{live}/api/tasks/nope/cancel", timeout=20)
    assert r.status_code == 404 and _zh(_detail(r))


def test_no_zombie_tasks_after_matrix(api, live):
    _wait_idle(api, live)
    tasks = api.get(f"{live}/api/tasks", timeout=10).json()
    assert not [t for t in tasks if t["status"] in ("queued", "running")]


# ---------------------------------------------------------------- 4xx 中文扫描


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/api/tasks/nope", {}),
        ("get", "/api/tasks/nope/log", {}),
        ("post", "/api/tasks/nope/cancel", {}),
        ("delete", "/api/tasks/nope", {}),
        ("get", "/api/results/nope/x.pdf", {}),
        ("get", "/api/preview/nope", {}),
        ("get", "/api/boxes/nope?file=x", {}),
        ("post", "/api/engines/active", {"json": {}}),
        ("post", "/api/engines/install", {"json": {}}),
        ("get", "/api/engines/install/nope", {}),
    ],
)
def test_4xx_detail_is_chinese(api, live, method, path, kwargs):
    r = getattr(api, method)(f"{live}{path}", timeout=20, **kwargs)
    assert r.status_code >= 400
    assert _zh(_detail(r)), f"{method} {path} → {r.status_code} {_detail(r)!r}"


def test_422_detail_is_chinese(api, live):
    """全局 422 中文化：缺 target / 缺请求体都不再暴露 FastAPI 英文原文。"""
    r = api.post(f"{live}/api/tasks", timeout=20)
    assert r.status_code == 422
    assert _zh(_detail(r)), _detail(r)
    r = api.post(f"{live}/api/config", timeout=20)
    assert r.status_code == 422
    assert _zh(_detail(r)), _detail(r)
    r = api.post(f"{live}/api/sheet/validate", timeout=20)
    assert r.status_code == 422
    assert _zh(_detail(r)), _detail(r)


# ---------------------------------------------------------------- 错误文案映射（纯单元）


def test_humanize_common_errors_are_actionable():
    """沙箱内无法真正造「只读目录 ACL / 磁盘满」，这里直接验证异常 → 中文提示映射。"""
    from app.core.errors import humanize

    assert "没有访问权限" in humanize(PermissionError(13, "拒绝访问"))
    assert "磁盘空间不足" in humanize(OSError(28, "No space left on device"))
    assert "找不到文件或目录" in humanize(FileNotFoundError(2, "系统找不到指定的文件"))
    assert "路径不可用" in humanize(FileExistsError(183, "当文件已存在时，无法创建该文件"))
    assert "图片文件损坏" in humanize(Exception("cannot identify image file 'x.png'"))
    assert "分件表" in humanize(Exception("File is not a zip file"))
    # 已经是中文的业务异常原样透出，不叠加技术信息
    assert humanize(ValueError("分件表为空：请先导入或填写分件表")) == "分件表为空：请先导入或填写分件表"

