"""系统 / 指标 / 配置端点（真发 HTTP 到 8010）。"""
from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.usefixtures("live")


# ---------------------------------------------------------------- /api/system


def test_system_fields(api, live):
    r = api.get(f"{live}/api/system", timeout=10)
    assert r.status_code == 200
    data = r.json()
    # 子集断言：1.1.0 起新增 app_version/build_channel/frozen/pid/started_at/uptime_seconds，
    # 后续还可能继续加字段；原有字段必须一直存在。
    assert {"engine_setting", "engine_ready", "device", "onnx_providers",
            "workers", "default_dpi", "engine_packs"} <= set(data)
    # 版本可见性（唯一来源 backend/app/version.py）
    assert isinstance(data["app_version"], str) and re.fullmatch(
        r"\d+\.\d+\.\d+", data["app_version"]
    ), f"app_version 格式应为 x.y.z：{data.get('app_version')!r}"
    assert isinstance(data["build_channel"], str) and data["build_channel"]
    assert isinstance(data["frozen"], bool)
    assert isinstance(data["pid"], int) and data["pid"] > 0
    assert isinstance(data["started_at"], str) and data["started_at"]
    assert isinstance(data["uptime_seconds"], (int, float))
    # 引擎设置可以是 auto / 别名（cpu、dml）/ 引擎包 id（界面切换后会变）
    assert isinstance(data["engine_setting"], str) and data["engine_setting"]
    packs = data["engine_packs"]
    assert isinstance(packs, dict) and {"setting", "chosen", "packs"} <= set(packs)
    assert any(p["id"] == "builtin-cpu" for p in packs["packs"])
    assert isinstance(data["onnx_providers"], list)
    assert data["workers"] >= 1
    assert 72 <= data["default_dpi"] <= 1200


# ---------------------------------------------------------------- /api/metrics


def test_metrics_fields(api, live):
    r = api.get(f"{live}/api/metrics", timeout=10)
    assert r.status_code == 200
    data = r.json()
    assert set(data) == {"pages_per_sec", "total_pages", "queue_depth", "cpu_percent",
                         "mem_percent", "engine", "device", "stage_avg_ms", "series"}
    assert data["total_pages"] >= 0
    assert 0 <= data["cpu_percent"] <= 100
    assert 0 <= data["mem_percent"] <= 100
    assert set(data["stage_avg_ms"]) == {"decode", "ocr", "assemble", "render"}
    assert set(data["series"]) == {"cpu", "tput"}
    assert len(data["series"]["cpu"]) <= 180
    assert all(isinstance(v, (int, float)) for v in data["stage_avg_ms"].values())


def test_metrics_queue_depth_is_int(api, live):
    # 8010 上已有僵尸任务，这里只断言类型，绝对值由 lifecycle 用例相对断言
    assert isinstance(api.get(f"{live}/api/metrics", timeout=10).json()["queue_depth"], int)


# ---------------------------------------------------------------- /api/config


def test_config_get_returns_output_dir(api, live):
    r = api.get(f"{live}/api/config", timeout=10)
    assert r.status_code == 200
    assert set(r.json()) == {"output_dir", "workers"}
    assert r.json()["output_dir"]
    assert isinstance(r.json()["workers"], int) and r.json()["workers"] >= 1


def test_config_rejects_empty_value(api, live):
    r = api.post(f"{live}/api/config", json={"output_dir": "   "}, timeout=10)
    assert r.status_code == 400
    assert "output_dir" in r.json()["detail"]


def test_config_rejects_non_object_body(api, live):
    r = api.post(f"{live}/api/config", json=[], timeout=10)
    assert r.status_code == 422          # FastAPI 请求体校验


def test_config_roundtrip_restores_original(api, live, tmp_path):
    """写-读-还原：用例结束必须把服务的输出目录改回原值。"""
    original = api.get(f"{live}/api/config", timeout=10).json()["output_dir"]
    target = tmp_path / "API配置输出"
    try:
        r = api.post(f"{live}/api/config", json={"output_dir": str(target)}, timeout=10)
        assert r.status_code == 200, r.text[:300]
        assert r.json()["output_dir"] == str(target)
        assert target.is_dir()
        assert api.get(f"{live}/api/config", timeout=10).json()["output_dir"] == str(target)
    finally:
        api.post(f"{live}/api/config", json={"output_dir": original}, timeout=10)
    assert api.get(f"{live}/api/config", timeout=10).json()["output_dir"] == original


def test_config_workers_roundtrip_restores_original(api, live):
    """并行线程数可写可读；用例结束必须把服务的设置改回原值。"""
    original = api.get(f"{live}/api/config", timeout=10).json()["workers"]
    try:
        r = api.post(f"{live}/api/config", json={"workers": 2}, timeout=10)
        assert r.status_code == 200, r.text[:300]
        assert r.json()["workers"] == 2
        assert api.get(f"{live}/api/config", timeout=10).json()["workers"] == 2
        # 越界值 400（中文 detail），且不影响已保存值
        bad = api.post(f"{live}/api/config", json={"workers": 99}, timeout=10)
        assert bad.status_code == 400
        assert api.get(f"{live}/api/config", timeout=10).json()["workers"] == 2
    finally:
        api.post(f"{live}/api/config", json={"workers": original}, timeout=10)
    assert api.get(f"{live}/api/config", timeout=10).json()["workers"] == original


def test_config_rejects_unusable_path(api, live):
    r = api.post(f"{live}/api/config", json={"output_dir": "bad\x00path"}, timeout=10)
    assert r.status_code == 400
    assert "目录不可用" in r.json()["detail"]


# ---------------------------------------------------------------- 打开目录（只测错误分支）


def test_open_folder_unknown_task_404(api, live):
    # 成功分支会调用 os.startfile 弹出资源管理器，测试里只覆盖 404
    r = api.post(f"{live}/api/tasks/nope/open_folder", timeout=10)
    assert r.status_code == 404


#: routes.py 里注册的全部操作（方法, 路径）—— 覆盖矩阵的结构性校验
EXPECTED_OPERATIONS = [
    ("get", "/api/system"),
    ("get", "/api/metrics"),
    ("get", "/api/config"),
    ("post", "/api/config"),
    ("post", "/api/tasks/{tid}/open_folder"),
    ("post", "/api/open_output"),
    ("post", "/api/scan"),
    ("post", "/api/scan/export"),
    ("post", "/api/tasks"),
    ("post", "/api/tasks/preview"),
    ("get", "/api/tasks/{tid}/log"),
    ("post", "/api/intake"),
    ("get", "/api/intake/{iid}"),
    ("delete", "/api/intake/{iid}"),
    ("post", "/api/intake/{iid}/export"),
    ("post", "/api/sheet/validate"),
    ("post", "/api/sheet/parse"),
    ("post", "/api/sheet/export"),
    ("get", "/api/sheet/template"),
    ("get", "/api/tasks"),
    ("get", "/api/tasks/{tid}"),
    ("post", "/api/tasks/{tid}/export"),
    ("post", "/api/tasks/{tid}/cancel"),
    ("delete", "/api/tasks/{tid}"),
    ("post", "/api/tasks/purge"),
    ("get", "/api/results/{tid}/{name}"),
    ("get", "/api/results/{tid}/all/all.zip"),
    ("get", "/api/boxes/{tid}"),
    ("get", "/api/preview/{tid}"),
]


def test_openapi_declares_every_route(api, live):
    r = api.get(f"{live}/openapi.json", timeout=10)
    assert r.status_code == 200
    paths = r.json()["paths"]
    missing = [(m, p) for m, p in EXPECTED_OPERATIONS if m not in paths.get(p, {})]
    assert missing == [], f"openapi 缺少端点：{missing}"
    assert len(EXPECTED_OPERATIONS) >= 25
