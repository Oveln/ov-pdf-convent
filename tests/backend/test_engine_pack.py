"""可插拔引擎包：清单 / 选择 / 装配 / 子进程 / 回退。

不依赖 GPU：GPU 侧用合成 Facts 模拟（本机是 7800XT，但 CI 可能没有），
真机性能用 ``scripts/bench_engine_pack.py`` 测，不放进单测。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from app.core.ocr import engine_pack
from app.core.ocr.engine_pack import host, loader, manifest as mf, probe, registry
from app.core.ocr.engine_pack.remote import RemoteEngine

AMD = probe.Facts(
    os_name="windows",
    arch="x64",
    python="3.12",
    gpus=[probe.Gpu("amd", "AMD Radeon RX 7800 XT", 16384)],
    ort_providers=["DmlExecutionProvider", "CPUExecutionProvider"],
)
CPU_ONLY = probe.Facts(os_name="windows", arch="x64", python="3.12", gpus=[])

DUMMY_ADAPTER = '''
import numpy as np
from PIL import Image
from app.core.ocr.base import Line, Word


class _Eng:
    name = "dummy-pack"
    device = "dummy"

    def __init__(self, ctx):
        self.ctx = ctx

    def warmup(self):
        pass

    def run(self, frame, use_cls=True):
        assert isinstance(frame, Image.Image)
        box = np.array([[0, 0], [10, 0], [10, 5], [0, 5]], dtype=np.float32)
        return [Line(text="dummy", score=0.9, box=box,
                     words=[Word(text="du", box=box)])]


def create(ctx):
    return _Eng(ctx)
'''

BROKEN_ADAPTER = '''
def create(ctx):
    raise RuntimeError("runtime 装坏了")
'''


def make_pack(
    base: Path,
    pack_id: str,
    *,
    adapter: str = DUMMY_ADAPTER,
    isolation: str = "inline",
    vendor=("amd",),
    rank: int = 200,
    runtime_dirs: tuple[str, ...] = (),
    entry: str = "adapter.py:create",
) -> Path:
    d = base / pack_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "adapter.py").write_text(adapter, encoding="utf-8")
    for rd in runtime_dirs:
        (d / rd).mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(
        json.dumps({
            "schema": 1,
            "host_api": 1,
            "id": pack_id,
            "name": pack_id,
            "version": "test",
            "provider": "dummy",
            "rank": rank,
            "isolation": isolation,
            "entry": entry,
            "targets": {"os": ["windows"], "arch": ["x64"], "vendor": list(vendor)},
            "runtime": {"python_path": list(runtime_dirs), "dll_dirs": list(runtime_dirs)},
            "files": [],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    return d


# ---------------------------------------------------------------- 清单


def test_manifest_reject_reasons(tmp_path: Path):
    d = make_pack(tmp_path, "p1")
    m = mf.load_manifest(d)
    assert m.reject_reason(AMD) == ""
    assert "仅支持" in m.reject_reason(
        probe.Facts(os_name="linux", arch="x64", python="3.12", gpus=AMD.gpus)
    )
    # 显存不足
    small = probe.Facts(os_name="windows", arch="x64", python="3.12",
                       gpus=[probe.Gpu("amd", "iGPU", 512)])
    raw = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    raw["targets"]["min_mem_mb"] = 4096
    (d / "manifest.json").write_text(json.dumps(raw), encoding="utf-8")
    assert "显存" in mf.load_manifest(d).reject_reason(small)
    # 运行时目录没装
    d2 = make_pack(tmp_path, "p2", runtime_dirs=("runtime",))
    (d2 / "runtime").rmdir()
    assert "运行时未安装" in mf.load_manifest(d2).reject_reason(AMD)


def test_manifest_missing_entry_file(tmp_path: Path):
    d = make_pack(tmp_path, "p3", entry="nope.py:create")
    assert "入口缺失" in mf.load_manifest(d).reject_reason(AMD)


def test_discover_records_broken_manifest(tmp_path: Path):
    good = make_pack(tmp_path, "good")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "manifest.json").write_text("{ not json", encoding="utf-8")
    packs, errors = registry.discover([tmp_path])
    assert [p.id for p in packs] == ["good"]
    assert errors and "JSON" in errors[0]
    assert good.is_dir()


# ---------------------------------------------------------------- 选择


def test_resolve_alias_and_ranking(tmp_path: Path):
    make_pack(tmp_path, "gpu-pack", vendor=("amd",), rank=200)
    make_pack(tmp_path, "builtin-cpu", vendor=("any",), rank=100)
    packs, _ = registry.discover([tmp_path])

    pack, _why = registry.resolve("auto", packs, AMD)
    assert pack.id == "gpu-pack"
    pack, _why = registry.resolve("cpu", packs, AMD)
    assert pack.id == "builtin-cpu"
    # 没有 GPU 的机器上自动落到 CPU 包
    pack, _why = registry.resolve("auto", packs, CPU_ONLY)
    assert pack.id == "builtin-cpu"
    with pytest.raises(registry.UnknownEngine):
        registry.resolve("missing-pack", packs, AMD)


def test_explain_flags_unusable(tmp_path: Path):
    make_pack(tmp_path, "gpu-pack", vendor=("nvidia",), rank=200)
    packs, _ = registry.discover([tmp_path])
    rows = {r["id"]: r for r in registry.explain(packs, AMD)}
    assert rows["gpu-pack"]["usable"] is False
    assert "需要" in rows["gpu-pack"]["reason"]


# ---------------------------------------------------------------- 装配


def test_loader_builds_engine(tmp_path: Path):
    d = make_pack(tmp_path, "inline-pack")
    pack = mf.load_manifest(d)
    loader.activate(pack)
    eng = loader.entry_callable(pack)(loader.context(pack))
    assert eng.name == "dummy-pack"
    lines = eng.run(_png())
    assert lines[0].text == "dummy"


def test_host_uses_pack_from_runtime_dir(tmp_path: Path, monkeypatch):
    make_pack(tmp_path, "inline-pack")
    monkeypatch.setenv("OV_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(host.settings, "ENGINE", "inline-pack")
    host.reset_cache()
    eng = engine_pack.create_engine("inline-pack")
    assert eng.pack_id == "inline-pack"
    assert eng.run(_png())[0].text == "dummy"
    host.reset_cache()


def test_host_falls_back_when_pack_broken(tmp_path: Path, monkeypatch):
    make_pack(tmp_path, "broken-pack", adapter=BROKEN_ADAPTER, rank=999)
    monkeypatch.setenv("OV_RUNTIME_DIR", str(tmp_path))
    host.reset_cache()
    eng = engine_pack.create_engine("auto")  # auto → 回退 builtin-cpu
    assert eng.pack_id == registry.BUILTIN_ID
    assert "回退" in eng.note
    host.reset_cache()


def test_host_strict_mode_raises(tmp_path: Path, monkeypatch):
    make_pack(tmp_path, "broken-pack", adapter=BROKEN_ADAPTER, rank=999)
    monkeypatch.setenv("OV_RUNTIME_DIR", str(tmp_path))
    host.reset_cache()
    with pytest.raises(Exception) as ei:
        engine_pack.create_engine("broken-pack")  # 显式指定：不许静默回退
    assert "runtime 装坏了" in str(ei.value)
    host.reset_cache()


# ---------------------------------------------------------------- 界面切换 / 配置持久化


def test_engine_setting_persists_and_keeps_output_dir(tmp_path: Path, monkeypatch):
    import app.settings as st

    monkeypatch.setattr(st, "CONFIG_FILE", tmp_path / "config.json")
    st.set_output_dir(str(tmp_path / "out1"))
    assert st.get_engine_setting() == st.ENGINE  # 没设置过 → 回落到环境变量默认

    st.set_engine_setting("builtin-cpu")
    assert st.get_engine_setting() == "builtin-cpu"

    st.set_output_dir(str(tmp_path / "out2"))  # 写 output_dir 不能把 engine 冲掉
    cfg = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert cfg["engine"] == "builtin-cpu"
    assert cfg["output_dir"].endswith("out2")


def test_set_active_switches_engine(tmp_path: Path, monkeypatch):
    import app.settings as st

    make_pack(tmp_path, "inline-pack")
    monkeypatch.setenv("OV_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(st, "CONFIG_FILE", tmp_path / "config.json")
    host.reset_cache()

    out = host.set_active("builtin-cpu")
    assert out["setting"] == "builtin-cpu"
    assert out["chosen"]["id"] == registry.BUILTIN_ID
    assert st.get_engine_setting() == "builtin-cpu"

    # 再切回 auto：能解析回自动选择
    out2 = host.set_active("auto")
    assert out2["setting"] == "auto"
    assert out2["chosen"]["id"]

    with pytest.raises(Exception):
        host.set_active("no-such-pack")
    host.reset_cache()


# ---------------------------------------------------------------- 子进程


def test_worker_protocol_over_pipe(tmp_path: Path):
    d = make_pack(tmp_path, "pipe-pack")
    import multiprocessing as mp

    from app.core.ocr.engine_pack.worker import serve

    parent, child = mp.Pipe(duplex=True)
    pack = mf.load_manifest(d)
    ctx = loader.context(pack)
    th = threading.Thread(target=serve, args=(child, ctx), daemon=True)
    th.start()

    assert parent.poll(20)
    kind, payload = parent.recv()
    assert kind == "ready" and payload["name"] == "dummy-pack"

    frame = _png()
    parent.send({"op": "run", "mode": "RGB", "size": list(frame.size),
                 "buf": frame.tobytes(), "use_cls": True})
    assert parent.poll(20)
    kind, payload = parent.recv()
    assert kind == "lines" and payload["lines"][0]["text"] == "dummy"

    parent.send({"op": "close"})
    th.join(timeout=10)
    assert not th.is_alive()


def test_remote_engine_spawn(tmp_path: Path):
    from app.core.ocr.engine_pack import remote as remote_mod

    d = make_pack(tmp_path, "proc-pack", isolation="process")
    pack = mf.load_manifest(d)
    ctx = loader.context(pack)
    orig = remote_mod.RemoteEngine.__init__

    def fast(self, p, c, timeout=180.0):  # 别让 CI 等 3 分钟
        return orig(self, p, c, timeout=45.0)

    remote_mod.RemoteEngine.__init__ = fast
    try:
        eng = RemoteEngine(pack, ctx)
        try:
            eng.warmup()
            lines = eng.run(_png())
            assert lines[0].text == "dummy"
        finally:
            eng.close()
        assert not eng.alive()
    finally:
        remote_mod.RemoteEngine.__init__ = orig


# ---------------------------------------------------------------- 真实 CPU 包


def test_builtin_cpu_engine_runs_real_ocr(backend_root: Path):
    sample = backend_root / "data" / "samples" / "sample1.png"
    if not sample.is_file():
        pytest.skip("缺少样张 sample1.png")
    host.reset_cache()
    eng = engine_pack.create_engine("cpu")
    assert eng.pack_id == registry.BUILTIN_ID
    assert eng.device == "cpu"
    lines = eng.run(_open(sample))
    assert lines, "内置 CPU 引擎没识别出任何行"
    assert any("OV" in ln.text for ln in lines)
    host.reset_cache()


def test_describe_reports_packs():
    info = engine_pack.describe()
    ids = {p["id"] for p in info["packs"]}
    assert registry.BUILTIN_ID in ids
    assert all("reason" in p and "usable" in p for p in info["packs"])


# ---------------------------------------------------------------- 工具


def _png():
    from PIL import Image

    return Image.new("RGB", (64, 32), "white")


def _open(p: Path):
    from PIL import Image

    return Image.open(p)
