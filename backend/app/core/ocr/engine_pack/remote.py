"""把 ``isolation: process`` 的引擎包包成普通引擎对象（``.name/.device/.run``）。

父进程只做两件事：把帧丢过去、把 Line 收回来。这样 DirectML/ROCm/CUDA 版
运行时可以和主程序里的 CPU 版 onnxruntime 同时存在，互不打架。
"""
from __future__ import annotations

import multiprocessing as mp
import os
import threading
from typing import Any

from .contract import line_from_dict
from .manifest import PackManifest


class RemoteEngineError(RuntimeError):
    """Remote transport/runtime failure, annotated by its source for safe fallback."""

    def __init__(self, message: str, *, remote_runtime_error: bool = False):
        super().__init__(message)
        self.remote_runtime_error = remote_runtime_error


class RemoteEngine:
    """在子进程里跑一个引擎包。"""

    def __init__(self, pack: PackManifest, ctx: dict[str, Any], timeout: float = 180.0):
        self.pack = pack
        self._timeout = timeout
        self._io_lock = threading.Lock()  # Pipe 不保证多线程安全（调用方保证一个实例只归一个线程用）
        self._mp = mp.get_context("spawn")
        parent, child = self._mp.Pipe(duplex=True)
        self._conn = parent
        from .worker import serve

        self._proc = self._mp.Process(
            target=serve,
            args=(child, ctx),
            name=f"ovpack-{pack.id}",
            daemon=True,
        )
        self._proc.start()
        child.close()
        kind, payload = self._recv()
        if kind != "ready":
            self.close()
            raise RemoteEngineError(
                f"识别引擎 {pack.id} 启动失败：{payload}；本次没有识别任何页。"
                f"请在引擎页重新安装该引擎包后重试。"
            )
        self.name = str(payload.get("name") or pack.id)
        self.device = str(payload.get("device") or "?")

    # ---------------- 传输 ----------------
    def _recv(self):
        if not self._conn.poll(self._timeout):
            raise RemoteEngineError(
                f"识别引擎 {self.pack.id} 的子进程 {self._timeout} 秒无响应：本次这一页没有识别结果。"
                f"请重试；反复无响应请换一个引擎或重新安装引擎包。"
            )
        try:
            return self._conn.recv()
        except EOFError as exc:
            raise RemoteEngineError(
                f"识别引擎 {self.pack.id} 的子进程已退出：本次没有拿到识别结果。"
                f"请在引擎页重新启动引擎后重试。"
            ) from exc

    def _call(self, msg: dict, expect: str):
        with self._io_lock:
            try:
                self._conn.send(msg)
            except (BrokenPipeError, OSError) as exc:
                raise RemoteEngineError(
                    f"识别引擎 {self.pack.id} 的通道已断开：本次识别已停止。"
                    f"请在引擎页重新启动引擎后重试（技术信息：{exc}）。",
                    remote_runtime_error=msg.get("op") in ("run", "run_many"),
                ) from exc
            try:
                kind, payload = self._recv()
            except (RemoteEngineError, OSError) as exc:
                if msg.get("op") not in ("run", "run_many"):
                    raise
                raise RemoteEngineError(
                    f"识别引擎 {self.pack.id} 执行 OCR 时远程进程失效：{exc}",
                    remote_runtime_error=True,
                ) from exc
        if kind == "error":
            # Worker marks errors raised by engine.run/run_many explicitly. Errors while
            # decoding the transferred frame or serializing OCR output stay non-fallback.
            if isinstance(payload, dict):
                detail = str(payload.get("error") or payload)
                is_ocr_runtime_error = payload.get("stage") == "ocr"
            else:  # tolerate error strings from older workers without broad fallback
                detail = str(payload)
                is_ocr_runtime_error = False
            raise RemoteEngineError(
                f"识别引擎 {self.pack.id} 返回错误：{detail}；本次这一页没有识别结果。"
                f"请查看任务日志中的详细信息后重试。",
                remote_runtime_error=(
                    msg.get("op") in ("run", "run_many") and is_ocr_runtime_error
                ),
            )
        if kind != expect:
            raise RemoteEngineError(
                f"识别引擎 {self.pack.id} 返回了无法识别的数据（期望 {expect}，收到 {kind}）："
                f"本次这一页没有识别结果。请重新安装引擎包后重试。"
            )
        return payload

    # ---------------- 引擎协议 ----------------
    def warmup(self) -> None:
        self._call({"op": "warmup"}, "ok")

    def run(self, frame, use_cls: bool = True):
        if frame.mode not in ("RGB", "L"):
            frame = frame.convert("RGB")
        w, h = frame.size
        payload = self._call(
            {
                "op": "run",
                "mode": frame.mode,
                "size": [w, h],
                "buf": frame.tobytes(),
                "use_cls": bool(use_cls),
            },
            "lines",
        )
        self.last_ms = float(payload.get("ms") or 0.0)
        return [line_from_dict(d) for d in payload["lines"]]

    def run_many(self, frames, use_cls: bool = True):
        """批量识别：一批帧一次走完 Pipe，子进程里做跨页批处理。"""
        if not frames:
            return []
        payload_frames = []
        for fr in frames:
            if fr.mode not in ("RGB", "L"):
                fr = fr.convert("RGB")
            w, h = fr.size
            payload_frames.append({"mode": fr.mode, "size": [w, h], "buf": fr.tobytes()})
        payload = self._call(
            {"op": "run_many", "frames": payload_frames, "use_cls": bool(use_cls)},
            "lines_many",
        )
        self.last_ms = float(payload.get("ms") or 0.0)
        return [[line_from_dict(d) for d in page] for page in payload["pages"]]

    # ---------------- 生命周期 ----------------
    def alive(self) -> bool:
        return self._proc.is_alive()

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        conn = getattr(self, "_conn", None)
        if conn is not None:
            try:
                conn.send({"op": "close"})
            except Exception:  # noqa: BLE001
                pass
        if proc is not None:
            proc.join(timeout=3)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=2)
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def __del__(self):  # 保证不留孤儿进程
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def isolation_disabled() -> bool:
    """``OV_ENGINE_ISOLATION=inline`` 可强制同进程装配（调试/测试用）。"""
    return os.environ.get("OV_ENGINE_ISOLATION", "").strip().lower() == "inline"
