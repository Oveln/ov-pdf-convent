"""DirectML 引擎包：自带 onnxruntime-directml，走 DX12，AMD/Intel/NVIDIA 通吃。

为什么必须 ``isolation: process``：DirectML 版与 CPU 版是**同名模块**
``onnxruntime``，同一个进程只能存在一份。放进子进程后，主程序里的 CPU 版不受影响，
换包 = 换个目录，不需要重装依赖 —— 这就是 LM Studio「按 GPU 下引擎」的效果。

依赖（由 loader 完成，不在本文件里做）：
* ``runtime/`` 已在 ``sys.path[0]``，所以这里 ``import onnxruntime`` 拿到的是包内那份；
* ``runtime/``、``runtime/onnxruntime/capi`` 已进 ``os.add_dll_directory``。

打包方法见 ``backend/scripts/build_runtime_pack.py``。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PIL import Image

from app.core.ocr.base import Line
from app.core.ocr.batch import run_many as run_batch
from app.core.ocr.engine_pack.contract import build_rapidocr, default_params
from app.core.ocr.rapid_common import run_rapid

_TASK_HINTS = {"Det": "_det_", "Rec": "_rec_", "Cls": "_cls_"}


def _models_dir() -> Path:
    import rapidocr

    return Path(rapidocr.__file__).resolve().parent / "models"


def _resolve_models(ctx: dict) -> dict[str, Path]:
    """优先用清单里点名的模型，否则按文件名关键字在 rapidocr 自带模型里找。"""
    declared = ((ctx.get("params") or {}).get("models") or {})
    out: dict[str, Path] = {}
    if declared:
        for task, p in declared.items():
            fp = Path(p)
            if not fp.is_absolute():
                fp = Path(ctx["root"]) / fp
            if fp.is_file():
                out[task] = fp
        return out

    base = _models_dir()
    if not base.is_dir():
        return out
    for task, hint in _TASK_HINTS.items():
        for fp in sorted(base.glob("*.onnx")):
            if hint in fp.name.lower():
                out[task] = fp
                break
    return out


def _gpu_label(ctx: dict) -> str:
    gpus = [
        g for g in ((ctx.get("facts") or {}).get("gpus") or [])
        if g.get("vendor") in ("amd", "nvidia", "intel")
    ]
    if gpus:  # 多卡时挑显存最大的那张（集显通常 512MB）
        best = max(gpus, key=lambda g: int(g.get("mem_mb") or 0))
        return f"gpu:{best.get('vendor')}:{best.get('name', '?')}"
    return "gpu:dml"


class _DmlEngine:
    def __init__(self, ocr, name: str, device: str):
        self._ocr = ocr
        self._lock = threading.Lock()
        self.name = name
        self.device = device

    def warmup(self) -> None:
        import numpy as np

        try:
            with self._lock:
                self._ocr(np.full((64, 320, 3), 255, dtype=np.uint8), return_word_box=True)
        except Exception:  # noqa: BLE001 - 预热失败不阻断启动
            pass

    def run(self, frame: Image.Image, use_cls: bool = True) -> list[Line]:
        with self._lock:  # DirectML 同会话并发收益极低，且易抖动
            return run_rapid(self._ocr, frame, use_cls=use_cls)

    def run_many(self, frames: list[Image.Image], use_cls: bool = True) -> list[list[Line]]:
        """跨页批处理：det 逐页、cls/rec 合并（GPU 上这是主要的加速来源）。"""
        with self._lock:
            return run_batch(self._ocr, frames, use_cls=use_cls)


def create(ctx: dict):
    import onnxruntime as ort

    providers = ort.get_available_providers()
    if "DmlExecutionProvider" not in providers:
        raise RuntimeError(
            f"包内 onnxruntime 没有 DmlExecutionProvider（{providers}）；"
            "runtime/ 需放入 onnxruntime-directml 的完整包 + DirectML.dll"
        )

    params = dict(default_params())
    params.update((ctx.get("params") or {}))
    # 包私有字段 → rapidocr 参数（GPU 上把 rec batch 放大才吃得饱）
    rec_batch = (ctx.get("params") or {}).get("rec_batch_num")
    if rec_batch:
        params["Rec.rec_batch_num"] = int(rec_batch)

    device_id = int((ctx.get("params") or {}).get("device_id", 0))
    ep = [("DmlExecutionProvider", {"device_id": device_id}), "CPUExecutionProvider"]

    sessions: dict = {}
    for task, path in _resolve_models(ctx).items():
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.enable_mem_pattern = False  # DML EP 对内存模式敏感
        sess = ort.InferenceSession(str(path), sess_options=opts, providers=ep)
        got = sess.get_providers()
        if "DmlExecutionProvider" not in got:
            raise RuntimeError(f"{task} 会话未落到 DML（{got}）")
        sessions[task] = sess

    if not sessions:
        raise RuntimeError("找不到可加载的 OCR 模型（rapidocr/models 或清单 params.models）")

    ocr = build_rapidocr(params, sessions)
    tag = "+".join(sorted(sessions))
    return _DmlEngine(
        ocr,
        name=f"rapidocr-v3(dml:{tag})",
        device=_gpu_label(ctx),
    )
