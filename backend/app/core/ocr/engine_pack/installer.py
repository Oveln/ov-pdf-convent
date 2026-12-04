"""引擎包安装任务：后台线程跑下载/解包，前端和 CLI 都能查进度。

不用 asyncio：下载是 IO 阻塞 + requests，放线程里最简单，也便于被 uvicorn
的线程池 / 子进程共用的同一套代码调用。
"""
from __future__ import annotations

import shutil
import threading
import time
import uuid
from pathlib import Path

from .... import settings
from . import download
from .manifest import load_manifest

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}


def _publish(payload: dict) -> None:
    try:
        from ....bus import bus

        bus.publish("engine_install", payload)
    except Exception:  # noqa: BLE001 - 事件总线的失败不影响安装
        pass


def _log(job: dict, level: str, msg: str) -> None:
    job["log"].append({"t": time.strftime("%H:%M:%S"), "level": level, "msg": msg})
    job["log"] = job["log"][-200:]
    _publish({"job": job["id"], "state": job["state"], "pct": job["pct"], "msg": msg})


def target_dir(pack_id: str, refresh: bool = True) -> Path:
    """安装目标：用户目录优先。

    ``refresh=True`` 时把内置骨架里的 ``manifest.json`` / ``adapter.py`` 重新同步过去
    —— 运行库（runtime/）由用户下载、可以自己换，但**适配器代码属于主程序版本**，
    升级软件后必须跟着升级，否则会出现「新宿主 + 旧 adapter」的诡异问题。
    """
    user = settings.RUNTIME_DIR / pack_id
    # 内置骨架的位置：随程序分发的 runtimes/（冻结后在 _MEIPASS 下）
    skeleton_dirs = [settings.ROOT / "runtimes" / pack_id, settings.RUNTIME_DIR / pack_id]
    src = next(
        (d for d in skeleton_dirs if d != user and (d / "manifest.json").is_file()),
        None,
    )
    if src is None and not (user / "manifest.json").is_file():
        raise FileNotFoundError(
            f"没有引擎包 {pack_id}（连内置骨架都没有）：本次没有准备安装目录。"
            f"请确认软件安装完整后重新安装软件。"
        )
    user.mkdir(parents=True, exist_ok=True)
    if src is not None and refresh:
        for name in ("manifest.json", "adapter.py"):
            if (src / name).is_file():
                shutil.copy2(src / name, user / name)
        if (user / "runtime").is_dir():
            # 换了 manifest 就丢了 files[]（sha256），按现有运行库重算一遍
            from . import packbuild

            packbuild.rewrite_manifest(user)
    return user


def start(
    pack_id: str,
    *,
    package: str | None = None,
    version: str | None = None,
    mirror: str | None = None,
    whl: str | None = None,
) -> str:
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "pack_id": pack_id,
        "state": "running",
        "pct": 0.0,
        "msg": "准备",
        "started": time.time(),
        "finished": None,
        "result": None,
        "error": None,
        "log": [],
    }
    with _LOCK:
        _JOBS[job_id] = job

    def on_progress(stage: str, pct: float, msg: str) -> None:
        job["pct"] = round(float(pct), 1)
        job["msg"] = f"[{stage}] {msg}"
        _log(job, "info", job["msg"])

    def run() -> None:
        try:
            pack_dir = target_dir(pack_id)
            pack = load_manifest(pack_dir)
            pkg = package or str(pack.download.get("package") or "onnxruntime-directml")
            _log(job, "info", f"目标目录 {pack_dir}")
            info = download.install(
                pack_dir,
                package=pkg,
                version=version,
                mirrors=(mirror,) if mirror else None,
                whl=Path(whl) if whl else None,
                on_progress=on_progress,
            )
            job.update(state="done", result=info, pct=100.0, msg="安装完成")
            _log(job, "info", f"完成：{info['files']} 个文件 / {info['bytes'] / 1048576:.1f} MiB")
            from .host import reset_cache

            reset_cache()
        except Exception as exc:  # noqa: BLE001
            job.update(
                state="failed",
                error=f"引擎包 {pack_id} 安装失败：{exc}；本次没有装好，识别仍用原来的引擎。"
                      f"请检查网络与磁盘空间后重试。",
                msg="安装失败",
            )
            _log(job, "error", f"{type(exc).__name__}: {exc}")
        finally:
            job["finished"] = time.time()
            _publish({"job": job["id"], "state": job["state"], "pct": job["pct"], "msg": job["msg"]})

    threading.Thread(target=run, name=f"ovpack-install-{pack_id}", daemon=True).start()
    return job_id


def status(job_id: str) -> dict:
    with _LOCK:
        job = _JOBS.get(job_id)
    if job is None:
        raise KeyError(job_id)
    return dict(job)
