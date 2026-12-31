"""子进程侧的引擎包宿主：加载一个包、建引擎、按消息处理请求。

为什么必须能进子进程：同一个进程只能加载**一份** onnxruntime。CPU 版
（onnxruntime）与 DirectML 版（onnxruntime-directml）、ROCm 版互为同名模块，
谁先导入谁赢。要让「换个 GPU 就换套运行时」成立，只有两条路：
① 启动时决定，永不切换；② 每个运行时各占一个进程 —— 这里走 ②，
与 llama.cpp 的 ``ggml-vulkan.dll`` / ``ggml-rocm.dll`` 按后端动态装载是同一思路。
"""
from __future__ import annotations

import time
import traceback
from pathlib import Path
from typing import Any

from .contract import line_to_dict
from .loader import activate, context as make_context, entry_callable
from .manifest import load_manifest


def serve(conn, ctx: dict[str, Any] | None = None) -> None:
    """进程入口：``conn`` 是 ``multiprocessing.Pipe(duplex=True)`` 的一端。"""
    engine = None
    try:
        root = Path((ctx or {}).get("root") or "")
        pack = load_manifest(root)
        activate(pack)
        call_ctx = ctx if ctx and "manifest" in ctx else make_context(pack)
        engine = entry_callable(pack)(call_ctx)
        conn.send(("ready", {
            "name": getattr(engine, "name", pack.id),
            "device": getattr(engine, "device", "?"),
            "pack": pack.id,
        }))
    except Exception as exc:  # noqa: BLE001 - 任何失败都要回传给父进程
        conn.send(("error", f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=6)}"))
        return

    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        op = str(msg.get("op") or "")
        if op == "close":
            break
        try:
            if op == "warmup":
                if hasattr(engine, "warmup"):
                    engine.warmup()
                conn.send(("ok", None))
            elif op == "run":
                t0 = time.perf_counter()
                from PIL import Image

                w, h = msg["size"]
                frame = Image.frombytes(msg.get("mode", "RGB"), (w, h), msg["buf"])
                try:
                    lines = engine.run(frame, use_cls=bool(msg.get("use_cls", True)))
                except Exception as exc:  # noqa: BLE001 - tag only actual OCR runtime failures
                    conn.send(("error", {
                        "stage": "ocr_io" if isinstance(exc, OSError) else "ocr",
                        "error": f"{type(exc).__name__}: {exc}",
                    }))
                    continue
                conn.send(("lines", {
                    "ms": (time.perf_counter() - t0) * 1000.0,
                    "lines": [line_to_dict(x) for x in lines],
                }))
            elif op == "run_many":
                t0 = time.perf_counter()
                from PIL import Image

                frames = [
                    Image.frombytes(f.get("mode", "RGB"), tuple(f["size"]), f["buf"])
                    for f in msg.get("frames") or []
                ]
                use_cls = bool(msg.get("use_cls", True))
                fn = getattr(engine, "run_many", None)
                try:
                    pages = (
                        fn(frames, use_cls=use_cls)
                        if callable(fn)
                        else [engine.run(fr, use_cls=use_cls) for fr in frames]
                    )
                except Exception as exc:  # noqa: BLE001 - tag only actual OCR runtime failures
                    conn.send(("error", {
                        "stage": "ocr_io" if isinstance(exc, OSError) else "ocr",
                        "error": f"{type(exc).__name__}: {exc}",
                    }))
                    continue
                conn.send(("lines_many", {
                    "ms": (time.perf_counter() - t0) * 1000.0,
                    "pages": [[line_to_dict(x) for x in page] for page in pages],
                }))
            elif op == "ping":
                conn.send(("ok", "pong"))
            else:
                conn.send(("error", f"未知操作 {op!r}"))
        except Exception as exc:  # noqa: BLE001
            conn.send(("error", f"{type(exc).__name__}: {exc}"))

    try:
        conn.close()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":  # 允许手工冒烟：python -m app.core.ocr.engine_pack.worker
    raise SystemExit("由 engine_pack.remote 启动，不单独运行")
