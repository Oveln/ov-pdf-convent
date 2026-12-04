"""引擎宿主：对外唯一入口。

流程：``设置/参数 → 探测主机 → 扫描引擎包 → 评分选中 → 装配（inline/子进程）
→ 失败则回退 builtin-cpu``。回退是硬要求：装错一个 GPU 包不能把转换功能拖死。
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from .... import settings
from .manifest import ManifestError
from .probe import host_facts
from .registry import BUILTIN_ID, UnknownEngine, discover, explain, resolve

log = logging.getLogger("ov.engine_pack")

_LOCK = threading.Lock()
_CACHE: dict[str, "Engine"] = {}


from .devices import DeviceUnavailable as EngineUnavailable, select_device


@dataclass
class Engine:
    """对流水线暴露的引擎对象：字段名与旧 ``OnnxRapidEngine`` 兼容。"""

    name: str
    device: str
    pack_id: str = BUILTIN_ID
    provider: str = "cpu"
    isolation: str = "inline"
    note: str = ""
    impl: Any = None
    last_ms: float = 0.0
    batch_pages: int = 1
    meta: dict = field(default_factory=dict)

    def warmup(self) -> None:
        fn = getattr(self.impl, "warmup", None)
        if callable(fn):
            fn()

    def run(self, frame, use_cls: bool = True):
        return self.impl.run(frame, use_cls=use_cls)

    def run_many(self, frames, use_cls: bool = True):
        """批量识别；引擎包没实现 ``run_many`` 时退化为逐页（语义完全一致）。"""
        fn = getattr(self.impl, "run_many", None)
        if callable(fn):
            return fn(frames, use_cls=use_cls)
        return [self.impl.run(fr, use_cls=use_cls) for fr in frames]


def _build(pack, ctx: dict) -> tuple[Any, str]:
    from . import loader
    from .remote import RemoteEngine, isolation_disabled

    if pack.isolation == "process" and not isolation_disabled():
        return RemoteEngine(pack, ctx), "process"
    loader.activate(pack)
    fn = loader.entry_callable(pack)
    return fn(ctx), "inline"


def _instantiate(pack) -> Engine:
    from . import loader

    ctx = loader.context(pack)
    impl, iso = _build(pack, ctx)
    device = str(getattr(impl, "device", "?"))
    gpu = ctx.get("gpu_device")
    if gpu and pack.provider in ("dml", "dml_gpu"):
        # Installed adapters predate device selection and may report the largest card.
        # DirectML receives this exact DXGI index through ctx.params.device_id.
        device = f"gpu:{gpu['vendor']}:{gpu['name']} · 适配器 {gpu['index']}"
    # 显式环境变量（>0）优先于包内声明，便于运维/bench 覆盖
    batch_pages = int(settings.OCR_BATCH_PAGES or 0) or int(pack.params.get("batch_pages") or 1)
    return Engine(
        name=str(getattr(impl, "name", pack.id)),
        device=device,
        pack_id=pack.id,
        provider=pack.provider,
        isolation=iso,
        note=pack.notes,
        impl=impl,
        batch_pages=max(1, batch_pages),
    )


def create_engine(name: str | None = None) -> Engine:
    """按 ``OV_ENGINE``/显式名称挑引擎。

    策略：``auto`` 失败**静默回退** builtin-cpu（用户不该因为没装 GPU 包而用不了软件）；
    显式指定某个包/别名时失败**直接抛**，别让 benchmark 或排障被「其实跑的是 CPU」骗了。
    """
    wanted = (name if name is not None else settings.get_engine_setting()) or "auto"
    strict = wanted.strip().lower() not in ("", "auto", "gpu")
    facts = host_facts()
    packs, errors = discover()
    for e in errors:
        log.warning("引擎包加载失败：%s", e)
    if not packs:
        raise EngineUnavailable(
            "找不到任何引擎包（连内置 CPU 引擎都没有）：本次没有开始识别。"
            "请重新安装软件以恢复内置引擎包。"
        )

    try:
        pack, reason = resolve(wanted, packs, facts)
        log.info("引擎包选中 %s（%s）", pack.id, reason)
        return _instantiate(pack)
    except (UnknownEngine, ManifestError, EngineUnavailable) as exc:
        if strict:
            raise
        log.warning("引擎选择失败（%s），回退 %s", exc, BUILTIN_ID)
        failure = str(exc)
    except Exception as exc:  # noqa: BLE001 - 任何加载期异常都要能回退
        if strict:
            raise EngineUnavailable(
                f"引擎加载出错（{type(exc).__name__}: {exc}）：本次没有开始识别。"
                f"请重新选择引擎后重试；反复出错请重新安装软件。"
            ) from exc
        log.warning("引擎装配异常（%s: %s），回退 %s", type(exc).__name__, exc, BUILTIN_ID)
        failure = f"{type(exc).__name__}: {exc}"

    for p in packs:
        if p.id == BUILTIN_ID and not p.reject_reason(facts):
            eng = _instantiate(p)
            eng.note = f"回退：{failure}"
            return eng
    raise EngineUnavailable(
        f"所有引擎都启动失败（最近一次：{failure}）：本次没有开始识别。"
        f"请重新安装引擎包后重试。"
    )


def get_engine(name: str | None = None) -> Engine:
    """惰性单例（流水线用）。"""
    key = f"{name or settings.get_engine_setting()}:{settings.get_gpu_device()}"
    with _LOCK:
        eng = _CACHE.get(key)
        if eng is None:
            eng = create_engine(name)
            _CACHE[key] = eng
        return eng


def reset_cache() -> None:
    """测试/换包后清缓存，并关掉子进程引擎。"""
    with _LOCK:
        for eng in _CACHE.values():
            close = getattr(eng.impl, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
        _CACHE.clear()


def set_active(engine_id: str, gpu_device: str | None = None) -> dict:
    """界面里切换引擎：先验证能用，再落盘 ``config.json``，最后清缓存让下一次任务生效。"""
    wanted = (engine_id or "auto").strip() or "auto"
    facts = host_facts()
    packs, _errors = discover()
    pack, reason = resolve(wanted, packs, facts)  # 不可用会抛，界面能显示原因
    device_setting = settings.get_gpu_device() if gpu_device is None else gpu_device
    if pack.provider == "cpu":
        device_setting = "auto"
    gpu = select_device(pack, facts, device_setting)
    saved = settings.set_engine_selection(wanted, device_setting)
    reset_cache()
    try:  # 流水线手里的引擎实例也要放开，否则要等重启
        from ....pipeline import pipeline as _pipeline

        _pipeline.reset_engine()
    except Exception:  # noqa: BLE001 - 纯界面操作，别因为流水线没起来就失败
        pass
    return {
        "setting": saved,
        "gpu_device": device_setting,
        "chosen": {"id": pack.id, "reason": reason, "device": gpu.as_dict() if gpu else None},
        "note": "已切换；下一个任务使用新引擎（正在跑的任务不受影响）",
    }


def list_engines() -> list[dict]:
    packs, errors = discover()
    rows = explain(packs, host_facts())
    for row in rows:
        row["errors"] = errors
    return rows


def describe() -> dict:
    """给 ``/api/system``、``GET /api/engines`` 用：主机事实 + 包可用性 + 当前选中/已加载。"""
    from ....metrics import metrics

    facts = host_facts()
    packs, errors = discover()
    setting = settings.get_engine_setting()
    chosen = None
    try:
        pack, reason = resolve(setting, packs, facts)
        gpu = select_device(pack, facts, settings.get_gpu_device())
        chosen = {"id": pack.id, "reason": reason, "device": gpu.as_dict() if gpu else None}
    except Exception as exc:  # noqa: BLE001
        chosen = {"id": None, "reason": str(exc)}
    return {
        "setting": setting,
        "gpu_device": settings.get_gpu_device(),
        "facts": facts.as_dict(),
        "chosen": chosen,
        "engaged": {
            "name": metrics.engine or "",
            "device": metrics.device or "",
        },
        "packs": explain(packs, facts),
        "errors": errors,
    }
