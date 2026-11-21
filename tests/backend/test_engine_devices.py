"""GPU selection must affect the provider's device_id, not just its label."""
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from fastapi import HTTPException

from app import settings
from app.api import routes
from app.core.ocr.engine_pack import host, loader, probe, registry, manifest


@pytest.fixture
def devices(monkeypatch, tmp_path):
    # Identical names must remain distinguishable; DXGI indices may have gaps.
    facts = probe.Facts('windows', 'x64', '3.12', [
        probe.Gpu('amd', 'Same GPU', 4096),
        probe.Gpu('amd', 'Same GPU', 16384),
    ])
    for gpu, device_id, index in zip(facts.gpus, ['dxgi:0000000000000001', 'dxgi:0000000000000002'], [0, 2]):
        object.__setattr__(gpu, 'id', device_id)
        object.__setattr__(gpu, 'index', index)
    monkeypatch.setattr(host, 'host_facts', lambda: facts)
    monkeypatch.setattr(probe, 'host_facts', lambda: facts)
    monkeypatch.setattr(settings, 'CONFIG_FILE', tmp_path / 'config.json')
    gpu = manifest.load_manifest(settings.ROOT / 'runtimes' / 'win-x64-amd-dml')
    gpu = replace(gpu, runtime={}, files=[])
    cpu = manifest.load_manifest(settings.ROOT / 'runtimes' / 'builtin-cpu')
    monkeypatch.setattr(host, 'discover', lambda: ([cpu, gpu], []))
    return facts, gpu


def test_device_selection_persists_and_reaches_worker_context(devices):
    _, pack = devices
    settings._save_user_config({'output_dir': 'keep', 'workers': 3})
    result = host.set_active(pack.id, 'dxgi:0000000000000002')
    assert result['gpu_device'] == 'dxgi:0000000000000002'
    assert settings.get_gpu_device() == 'dxgi:0000000000000002'
    ctx = loader.context(pack)
    assert ctx['params']['device_id'] == 2
    assert ctx['gpu_device']['id'] == 'dxgi:0000000000000002'
    cfg = settings._load_user_config()
    assert cfg['output_dir'] == 'keep' and cfg['workers'] == 3
    info = host.describe()
    assert info['gpu_device'] == 'dxgi:0000000000000002'
    assert info['chosen']['device']['index'] == 2
    row = next(p for p in info['packs'] if p['id'] == pack.id)
    assert row['compatible_devices'] == ['dxgi:0000000000000001', 'dxgi:0000000000000002']


def test_auto_device_chooses_largest_compatible_card(devices):
    _, pack = devices
    host.set_active(pack.id, 'auto')
    assert loader.context(pack)['params']['device_id'] == 2
    assert host.describe()['chosen']['device']['index'] == 2


def test_missing_or_incompatible_device_does_not_change_config(devices, monkeypatch):
    facts, pack = devices
    host.set_active('cpu', 'auto')
    before = settings.CONFIG_FILE.read_bytes()
    with pytest.raises(host.EngineUnavailable, match='设备'):
        host.set_active(pack.id, 'dxgi:missing')
    small = replace(facts.gpus[1], mem_mb=512)
    facts.gpus[1] = small
    with pytest.raises(host.EngineUnavailable, match='显存'):
        host.set_active(pack.id, small.id)
    assert settings.CONFIG_FILE.read_bytes() == before


def test_cpu_ignores_disconnected_gpu_and_clears_device(devices):
    settings._save_user_config({'gpu_device': 'dxgi:removed'})
    out = host.set_active('cpu')
    assert out['gpu_device'] == 'auto'
    assert settings.get_gpu_device() == 'auto'


def test_saved_device_missing_reports_error_and_auto_runtime_falls_back(devices, monkeypatch):
    _, pack = devices
    settings._save_user_config({'engine': 'auto', 'gpu_device': 'dxgi:removed'})
    assert host.describe()['chosen']['id'] is None
    instantiated = []
    def build(p):
        # Exercise loader validation as in the actual instantiation path.
        loader.context(p)
        instantiated.append(p.id)
        return host.Engine('CPU', 'cpu')
    monkeypatch.setattr(host, '_instantiate', build)
    assert host.create_engine('auto').device == 'cpu'
    assert instantiated == ['builtin-cpu']
    with pytest.raises(host.EngineUnavailable):
        host.create_engine(pack.id)


@pytest.mark.parametrize('bad', [12, [], {}, None, ''])
def test_device_api_rejects_malformed_values_without_saving(devices, bad):
    with pytest.raises(HTTPException) as exc:
        routes.set_active_engine({'engine': 'auto', 'gpu_device': bad})
    assert exc.value.status_code == 400
    assert not settings.CONFIG_FILE.exists()


def test_dml_sessions_and_label_use_same_selected_adapter(devices, monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location('test_dml_adapter', settings.ROOT / 'runtimes/win-x64-amd-dml/adapter.py')
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    requested = []
    class Session:
        def __init__(self, path, *, sess_options, providers):
            requested.append(providers[0][1]['device_id'])
        def get_providers(self):
            return ['DmlExecutionProvider', 'CPUExecutionProvider']
    monkeypatch.setitem(sys.modules, 'onnxruntime', SimpleNamespace(
        get_available_providers=lambda: ['DmlExecutionProvider'],
        SessionOptions=SimpleNamespace, GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_ALL=1),
        InferenceSession=Session))
    monkeypatch.setattr(adapter, '_resolve_models', lambda ctx: {'Det': tmp_path / 'det.onnx', 'Rec': tmp_path / 'rec.onnx'})
    monkeypatch.setattr(adapter, 'build_rapidocr', lambda params, sessions: object())
    ctx = {'params': {'device_id': 0}, 'facts': {'gpus': [g.as_dict() for g in devices[0].gpus]}}
    eng = adapter.create(ctx)
    assert requested == [0, 0]
    assert eng.device == 'gpu:amd:Same GPU · 适配器 0'
    requested.clear()
    ctx['params']['device_id'] = 2
    assert adapter.create(ctx).device == 'gpu:amd:Same GPU · 适配器 2'
    assert requested == [2, 2]

def test_installed_legacy_adapter_label_does_not_override_selected_device(devices, monkeypatch):
    _, pack = devices
    host.set_active(pack.id, 'dxgi:0000000000000002')
    monkeypatch.setattr(host, '_build', lambda p, ctx: (
        SimpleNamespace(name='legacy-dml', device='gpu:wrong:largest', ctx=ctx), 'inline'))
    engine = host._instantiate(pack)
    assert engine.device == 'gpu:amd:Same GPU · 适配器 2'
    assert engine.impl.ctx['params']['device_id'] == 2


def test_config_write_failure_keeps_previous_engine_and_device(devices, monkeypatch):
    _, pack = devices
    host.set_active('cpu', 'auto')
    before = settings.CONFIG_FILE.read_bytes()
    def denied(source, dest):
        raise OSError('disk failure')
    monkeypatch.setattr(settings.os, 'replace', denied)
    with pytest.raises(OSError, match='disk failure'):
        host.set_active(pack.id, 'dxgi:0000000000000002')
    assert settings.CONFIG_FILE.read_bytes() == before
