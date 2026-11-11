"""adapter 契约：包内 ``adapter.py`` 必须提供的入口形状 + 跨进程数据结构转换。

契约（host_api=1）
------------------
``adapter.py`` 里由 manifest 的 ``entry`` 指定一个函数：:

    def create(ctx: dict) -> Engine

``ctx`` 字段：``root``（包目录）、``manifest``（清单 dict）、``params``（清单 params）、
``facts``（主机事实 dict）。返回值需满足：

    .name: str                     # 展示用，如 "rapidocr-v3(dml)"
    .device: str                   # "cpu" / "gpu:0" / "gpu:amd:7800XT"
    .warmup() -> None              # 可选
    .run(frame: PIL.Image, use_cls: bool = True) -> list[Line]

``Line``/``Word`` 由 ``app.core.ocr.base`` 定义；跨进程时用本模块的
``line_to_dict``/``line_from_dict`` 转换。
"""
from __future__ import annotations

from typing import Any

import numpy as np

PROTOCOL_VERSION = "1"


# ---------------------------------------------------------------- 数据转换


def line_to_dict(line) -> dict:
    return {
        "text": str(line.text),
        "score": float(line.score),
        "box": np.asarray(line.box, dtype=np.float32).tolist(),
        "words": (
            [{"text": str(w.text), "box": np.asarray(w.box, dtype=np.float32).tolist()}
             for w in line.words]
            if getattr(line, "words", None)
            else None
        ),
    }


def line_from_dict(d: dict):
    from ..base import Line, Word

    words = None
    if d.get("words"):
        words = [
            Word(text=str(w["text"]), box=np.asarray(w["box"], dtype=np.float32))
            for w in d["words"]
        ]
    return Line(
        text=str(d["text"]),
        score=float(d["score"]),
        box=np.asarray(d["box"], dtype=np.float32),
        words=words,
    )


# ---------------------------------------------------------------- rapidocr 装配


_SECTIONS = {"Det", "Rec", "Cls", "Global", "EngineConfig"}


def _filter_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """只保留 rapidocr 认识的 ``Section.key``；包自己的私有参数（device_id/models…）剔掉。"""
    out: dict[str, Any] = {}
    for k, v in (params or {}).items():
        head, _, tail = str(k).partition(".")
        if tail and head in _SECTIONS:
            out[k] = v
    return out


def build_rapidocr(params: dict[str, Any] | None = None, sessions: dict | None = None):
    """构造 RapidOCR；``sessions`` 形如 ``{"Det": sess, "Rec": sess, "Cls": sess}``。

    为什么需要这条缝：rapidocr 的 ``params`` 走 OmegaConf，**不接受任意对象**
    （实测 ``UnsupportedValueType``），所以「用引擎包自带 onnxruntime 构建的
    InferenceSession」没法从公共参数传进去。这里只重写 ``_load_config``，
    先把 ``allow_objects`` 打开再挂会话，其余流程与官方完全一致。
    """
    from rapidocr import RapidOCR

    params = _filter_params(params)
    if not sessions:
        return RapidOCR(params=params)

    class _InjectedRapidOCR(RapidOCR):
        def __init__(self, injected: dict, p: dict | None = None):
            self._injected = injected
            super().__init__(params=p)

        def _load_config(self, config_path, p):  # noqa: ANN001
            cfg = super()._load_config(config_path, p)
            cfg._set_flag("allow_objects", True)
            for section, sess in self._injected.items():
                getattr(cfg, section).session = sess
            return cfg

    return _InjectedRapidOCR(sessions, params)


def default_params() -> dict[str, Any]:
    """与宿主 ``settings`` 对齐的 OCR 参数（包可以覆盖，但默认跟主程序一致）。"""
    from .... import settings

    return {
        "Det.limit_side_len": settings.OCR_DET_SIDE,
        "Det.limit_type": settings.OCR_DET_TYPE,
        "Rec.rec_batch_num": settings.OCR_REC_BATCH,
    }
