"""Electron-owned FastAPI sidecar. Port and stdin belong exclusively to its parent."""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
from pathlib import Path
import socket
import sys
import threading

_JOB = None


def contain_process_tree():
    """Windows closes the job on process death, including surviving engine children."""
    global _JOB
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    _JOB = kernel.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not _JOB or not kernel.SetInformationJobObject(_JOB, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not kernel.AssignProcessToJobObject(_JOB, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())


def cleanup_children():
    import psutil
    children = psutil.Process().children(recursive=True)
    for child in reversed(children):
        try:
            child.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(children, timeout=2)
    for child in alive:
        try:
            child.kill()
        except psutil.Error:
            pass


def start_parent_guard(loop, state, finished):
    """Watch stdin before importing native runtimes; startup EOF cannot leave an orphan."""
    def force_exit():
        if sys.platform != "win32":
            try:
                import signal
                if os.getpgrp() == os.getpid():
                    os.killpg(os.getpgrp(), signal.SIGKILL)
            except OSError:
                pass
        os._exit(0)

    stdin_fd = sys.stdin.fileno()
    if sys.platform == "win32":
        # Blocking CRT stdin reads can deadlock native DLL initialization (NumPy/OpenBLAS).
        # Probe the pipe first, then read only bytes already present.
        import msvcrt
        from ctypes import wintypes
        pipe_handle = msvcrt.get_osfhandle(stdin_fd)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        kernel.PeekNamedPipe.restype = wintypes.BOOL

    def watch():
        buffered = b""
        try:
            while not finished.is_set():
                if sys.platform == "win32":
                    available = wintypes.DWORD()
                    if not kernel.PeekNamedPipe(pipe_handle, None, 0, None, ctypes.byref(available), None):
                        break
                    if not available.value:
                        finished.wait(0.05)
                        continue
                    chunk = os.read(stdin_fd, min(available.value, 4096))
                else:
                    import select
                    if not select.select([stdin_fd], [], [], 0.05)[0]:
                        continue
                    chunk = os.read(stdin_fd, 4096)
                if not chunk:
                    break
                buffered += chunk
                if any(line.strip() == b"shutdown" for line in buffered.split(b"\n")[:-1]):
                    break
                buffered = buffered.rsplit(b"\n", 1)[-1][-4096:]
            if finished.is_set():
                return
        finally:
            server = state.get("server")
            if server is None:
                force_exit()
            try:
                loop.call_soon_threadsafe(setattr, server, "should_exit", True)
            except RuntimeError:
                force_exit()
            if not finished.wait(5):
                force_exit()

    threading.Thread(target=watch, name="electron-parent-watch", daemon=True).start()


async def serve():
    token = os.environ.get("OV_DESKTOP_TOKEN", "")
    if len(token) < 64 or not os.environ.get("OV_DATA_DIR"):
        raise RuntimeError("Electron 后端必须由桌面主进程启动（缺少会话或独立数据目录）")
    root = Path(__file__).resolve().parents[1]
    if getattr(sys, "frozen", False):
        bundle = Path(sys._MEIPASS)
        os.environ.setdefault("OV_FRONTEND_DIST", str(bundle / "web"))
    else:
        sys.path.insert(0, str(root / "backend"))
    contain_process_tree()
    loop = asyncio.get_running_loop()
    parent_state = {}
    finished = threading.Event()
    start_parent_guard(loop, parent_state, finished)
    import uvicorn
    from app.main import app
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def health(request):
        return JSONResponse({"ready": True, "protocol": 1, "pid": os.getpid()})

    app.router.routes.insert(0, Route("/__desktop/health", health))
    frontend = Path(os.environ["OV_FRONTEND_DIST"])
    if not (frontend / "index.html").is_file():
        raise RuntimeError("前端构建缺失，请先执行 pnpm --dir frontend build：" + str(frontend))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # Keep ownership from bind to uvicorn; no free-port check race, never reuse 8010.
    while True:
        sock.bind(("127.0.0.1", 0))
        if sock.getsockname()[1] != 8010:
            break
        sock.close()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, access_log=False, log_level="info", timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    parent_state["server"] = server
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("后端未完成启动")
            await asyncio.sleep(0.02)
        # Middleware captured its token during ASGI lifespan initialization. Do not pass it to engines.
        os.environ.pop("OV_DESKTOP_TOKEN", None)
        print("OV_DESKTOP_READY " + json.dumps({"host": "127.0.0.1", "port": sock.getsockname()[1], "pid": os.getpid(), "protocol": 1}), flush=True)
        await task
    finally:
        sock.close()
        try:
            cleanup_children()
        finally:
            finished.set()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    try:
        asyncio.run(serve())
    except Exception:
        logging.exception("Electron 专属后端启动/运行失败")
        raise SystemExit(1)
