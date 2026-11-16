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
    pass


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
            raise RemoteEngineError(f"{pack.id} 启动失败：{payload}")
        self.name = str(payload.get("name") or pack.id)
        self.device = str(payload.get("device") or "?")

    # ---------------- 传输 ----------------
    def _recv(self):
        if not self._conn.poll(self._timeout):
            raise RemoteEngineError(f"{self.pack.id} 子进程 {self._timeout}s 无响应")
        try:
            return self._conn.recv()
        except EOFError as exc:
            raise RemoteEngineError(f"{self.pack.id} 子进程已退出") from exc

    def _call(self, msg: dict, expect: str):
        with self._io_lock:
            try:
                self._conn.send(msg)
            except (BrokenPipeError, OSError) as exc:
                raise RemoteEngineError(f"{self.pack.id} 通道已断：{exc}") from exc
            kind, payload = self._recv()
        if kind == "error":
            raise RemoteEngineError(f"{self.pack.id}: {payload}")
        if kind != expect:
            raise RemoteEngineError(f"{self.pack.id}: 期望 {expect}，收到 {kind}")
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
