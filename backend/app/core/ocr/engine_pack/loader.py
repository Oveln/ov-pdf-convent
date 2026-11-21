"""装配引擎包的运行环境：DLL 目录、``sys.path``、环境变量，然后导入 adapter。

要点
----
* Windows 上 ``os.add_dll_directory`` 的句柄必须被持有，否则目录立刻失效 ——
  统一存在 ``_DLL_HANDLES`` 里，进程内不释放。
* 同一个进程只能有**一份** ``onnxruntime``。若包要换 ORT 构建（CPU→DirectML、
  CPU→ROCm），必须走 ``isolation: process``（见 remote.py），不能用本模块的
  inline 装配。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

from .manifest import PackManifest

_DLL_HANDLES: list = []
_ACTIVATED: set[str] = set()
_SAVED_ENV: dict[str, str | None] = {}


def _add_dll_dir(path: Path) -> None:
    if not path.is_dir():
        return
    if hasattr(os, "add_dll_directory"):
        try:
            _DLL_HANDLES.append(os.add_dll_directory(str(path)))
        except OSError:
            return
    # 老式 PATH 兜底（PyInstaller/部分 DLL 只认 PATH）
    cur = os.environ.get("PATH", "")
    if str(path) not in cur.split(os.pathsep):
        os.environ["PATH"] = str(path) + os.pathsep + cur


def activate(pack: PackManifest) -> None:
    """把包的运行库接进当前进程（幂等）。"""
    key = str(pack.root)
    if key in _ACTIVATED:
        return
    for d in pack.dll_dirs:
        _add_dll_dir((pack.root / d).resolve())
    for d in pack.python_path:
        p = (pack.root / d).resolve()
        if p.is_dir() and str(p) not in sys.path:
            sys.path.insert(0, str(p))
    for k, v in pack.runtime_env.items():
        if k not in _SAVED_ENV:
            _SAVED_ENV[k] = os.environ.get(k)
        os.environ[k] = v
    importlib.invalidate_caches()
    _ACTIVATED.add(key)


def load_adapter(pack: PackManifest) -> ModuleType:
    """按 manifest 的 ``entry`` 加载包内 adapter（独立模块名，避免互相污染）。"""
    path = pack.entry_file
    if not path.is_file():
        raise FileNotFoundError(f"引擎包 {pack.id} 缺少入口 {path.name}")
    mod_name = f"ovpack_{pack.id.replace('-', '_').replace('.', '_')}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def entry_callable(pack: PackManifest):
    module = load_adapter(pack)
    fn = getattr(module, pack.entry_func, None)
    if not callable(fn):
        raise AttributeError(f"{pack.id}: adapter 没有可调用的 {pack.entry_func}()")
    return fn


def context(pack: PackManifest, extra: dict | None = None) -> dict:
    from .probe import host_facts

    ctx = {
        "root": str(pack.root),
        "manifest": {
            "id": pack.id,
            "name": pack.name,
            "version": pack.version,
            "provider": pack.provider,
            "params": pack.params,
        },
        "params": dict(pack.params),
        "facts": host_facts().as_dict(),
        "host_api": "1",
    }
    from .... import settings
    from .devices import select_device

    gpu = select_device(pack, host_facts(), settings.get_gpu_device())
    if gpu is not None:
        ctx["params"]["device_id"] = gpu.index
        ctx["gpu_device"] = gpu.as_dict()
    if extra:
        ctx.update(extra)
    return ctx
