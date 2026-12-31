"""REST API。"""
from __future__ import annotations

import io
import json
import logging
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import pymupdf as fitz
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.formparsers import MultiPartException
from PIL import Image

from .. import settings
from ..bus import bus
from ..core.errors import humanize
from ..core import scan_index
from ..metrics import metrics
from ..pipeline import TARGETS, pipeline, task_fingerprint, validate_options
from ..version import APP_VERSION, BUILD_CHANNEL

router = APIRouter(prefix="/api")

logger = logging.getLogger(__name__)

_SAFE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff.() ]")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: 任务被清理/刷新后的统一 404 文案（同因只说一次，四要素齐全）
_TASK_GONE = "任务不存在：可能已被清理或列表已刷新，本次没有执行操作。请刷新任务列表后再试。"


def _task_options_error_detail(error: ValueError) -> str:
    """把选项校验错误包装成面向用户的提交提示。"""
    reason = str(error).split("，收到：", 1)[0]
    reason = re.sub(r"\b(?:None|null)\b", "空值", reason)
    return f"任务选项不正确：{reason}；本次没有创建任务；请修改对应选项后重试。"


def _short_path(value: str | Path, keep: int = 2) -> str:
    """路径只给末两级：界面上长路径会把一屏文案挤爆（规范：路径只显示末两级）。"""
    parts = [p for p in Path(str(value)).parts if p and p not in ("\\", "/")]
    return str(Path(*parts[-keep:])) if parts else str(value)


#: 扫描失败的统一「影响」：两条扫描入口（/api/scan、/api/scan/pages）共用。
_SCAN_IMPACT = "本次没有扫描，清单未更新。"


def _scan_failure_detail(exc: BaseException, folder: str) -> str:
    """扫描阶段目录异常的完整四要素文案。

    ``fs.scan_folder`` 只负责「对象 + 发生了什么」（``目录不存在：…``、
    ``这不是文件夹：…``），这里按入口统一补「影响 + 下一步」；``/api/scan``
    与后台补页重试用的 ``/api/scan/pages`` 必须给出**同一份** detail。
    """
    if isinstance(exc, NotADirectoryError):
        return f"{exc}；{_SCAN_IMPACT}请选择一个文件夹（可以选磁盘根目录或网盘目录）。"
    if isinstance(exc, FileNotFoundError):
        return f"{exc}；{_SCAN_IMPACT}请确认路径是否正确，或重新选择原图像文件夹。"
    if isinstance(exc, PermissionError):
        return (f"没有权限读取目录 {_short_path(folder)}；{_SCAN_IMPACT}"
                "请换一个有权限的目录，或用管理员身份重新打开本软件。")
    if getattr(exc, "winerror", None) in (3, 123):
        return (f"无法读取目录 {_short_path(folder)}（路径无效或过长）；{_SCAN_IMPACT}"
                "请缩短路径，或确认网络盘已连接后重试。")
    return (f"无法读取目录 {_short_path(folder)}（磁盘或网络盘可能已断开）；{_SCAN_IMPACT}"
            "请确认磁盘或网络盘已连接后重试。")


def _safe_name(name: str) -> str:
    return _SAFE.sub("_", Path(name).name) or "file.bin"


def _xlsx_response(path: Path, filename: str) -> Response:
    data = path.read_bytes()
    path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type=XLSX_MIME,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


def _tmp_path(filename: str) -> Path:
    d = settings.DATA_DIR / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    # Timestamp alone is not unique under concurrent uploads/exports.
    return d / f"{int(time.time() * 1000)}_{uuid.uuid4().hex}_{_safe_name(filename)}"


# /api/system 用：进程级运行信息（本模块导入时间 ≈ 服务启动时间）
_PROCESS_STARTED_AT = time.strftime("%Y-%m-%d %H:%M:%S")
_PROCESS_START_TS = time.time()


@router.get("/system")
def system():
    """健康检查 + 版本可见性：界面状态栏、交付验收、排障都靠它。

    版本号唯一来源是 ``backend/app/version.py`` 的 ``APP_VERSION``。
    """
    try:
        import onnxruntime as ort

        ort_providers = ort.get_available_providers()
    except Exception:
        ort_providers = []
    try:
        from ..core.ocr.engine_pack import describe as describe_engines

        packs = describe_engines()
    except Exception as exc:  # noqa: BLE001 - 引擎信息不该拖垮 /api/system
        packs = {"error": f"{type(exc).__name__}: {exc}"}
    return {
        "app_version": APP_VERSION,
        "build_channel": BUILD_CHANNEL,
        "frozen": bool(getattr(sys, "frozen", False)),
        "pid": os.getpid(),
        "started_at": _PROCESS_STARTED_AT,
        "uptime_seconds": round(time.time() - _PROCESS_START_TS, 1),
        "engine_setting": settings.get_engine_setting(),
        "engine_ready": metrics.engine,
        "device": metrics.device,
        "onnx_providers": ort_providers,
        "workers": settings.get_workers(),
        "default_dpi": settings.DEFAULT_DPI,
        "engine_packs": packs,
    }


@router.get("/engines")
def engines():
    """可插拔引擎包清单：每个包是否可用、为什么不可用、当前会选谁。"""
    from ..core.ocr.engine_pack import describe

    return describe()


@router.post("/engines/active")
def set_active_engine(payload: dict):
    """界面切换引擎：验证 -> 写 config.json -> 清缓存（下一个任务生效）。

    **有排队/运行中任务时拒绝（409）**：切换会立刻销毁全部 OCR 实例（一线程一
    引擎之后是全部线程实例 + 子进程），正在识别的任务会当场断线；界面上的
    「运行中暂不能切换」只是前端守卫，刷新即失效，服务端必须兜底。
    """
    # list() 快照：create_task 在线程池里插入 tasks，其它同步路由也在线程池里跑，
    # 直接迭代活 dict 会撞 "dictionary changed size during iteration"
    active = sum(1 for t in list(pipeline.tasks.values()) if pipeline.is_active(t))
    if active:
        raise HTTPException(409, f"当前有 {active} 个任务正在进行，引擎切换没有生效。请等这些任务结束（或先停止）后再切换引擎。")
    from ..core.ocr.engine_pack.host import EngineUnavailable, UnknownEngine
    from ..core.ocr.engine_pack.host import set_active as _set

    engine_id = str((payload or {}).get("engine") or "").strip()
    if not engine_id:
        raise HTTPException(400, "没有选择识别引擎，本次没有切换引擎。请先在设置页选择一个引擎后再试。")
    gpu_device = payload.get("gpu_device")
    if "gpu_device" in payload and (not isinstance(gpu_device, str) or not gpu_device.strip()):
        raise HTTPException(400, "显卡设备（gpu_device）只能是 auto 或有效的设备标识，本次没有切换引擎。请在设置页重新选择显卡设备。")
    try:
        return _set(engine_id, gpu_device.strip() if gpu_device is not None else None)
    except (UnknownEngine, EngineUnavailable) as e:
        raise HTTPException(400, str(e)) from e


@router.get("/metrics")
def get_metrics():
    return metrics.snapshot()


@router.get("/config")
def get_config():
    return {"output_dir": str(settings.get_output_dir()), "workers": settings.get_workers()}


@router.post("/engines/install")
def install_engine(payload: dict):
    """后台安装引擎包运行库（国内镜像优先）。立即返回 job_id，进度查下面的接口。"""
    from ..core.ocr.engine_pack import installer

    body = payload or {}
    pack_id = str(body.get("pack_id") or "").strip()
    if not pack_id:
        raise HTTPException(400, "没有指定要安装的引擎包，本次没有开始安装。请在引擎页重新选择引擎包后重试。")
    try:
        job_id = installer.start(
            pack_id,
            package=(body.get("package") or None),
            version=(body.get("version") or None),
            mirror=(body.get("mirror") or None),
            whl=(body.get("whl") or None),
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    return {"job_id": job_id, "pack_id": pack_id}


@router.get("/engines/install/{job_id}")
def engine_install_status(job_id: str):
    from ..core.ocr.engine_pack import installer

    try:
        return installer.status(job_id)
    except KeyError as e:
        raise HTTPException(404, f"找不到安装任务 {job_id}：可能已经结束或被清理，本次没有取到进度。请回引擎页重新查看安装状态。") from e


@router.get("/engines/mirrors")
def engine_mirrors(package: str = "onnxruntime-directml"):
    """逐个镜像探活（排障用：国内网络下哪个源通）。"""
    from ..core.ocr.engine_pack import download

    return {"package": package, "mirrors": download.probe_mirrors(package)}


@router.post("/config")
def set_config(payload: dict):
    """写配置：output_dir 与 workers 都可选，至少给一项。"""
    body = payload or {}
    if body.get("workers") is not None:
        try:
            settings.validate_workers(body["workers"])
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    if "output_dir" in body and body.get("output_dir") is not None:
        p = body.get("output_dir")
        if not isinstance(p, str):
            raise HTTPException(400, "输出文件夹（output_dir）必须是路径文本，本次没有保存。请重新选择文件夹（例：D:\\OV输出）后重试。")
        if not p or not str(p).strip():
            raise HTTPException(400, "输出文件夹（output_dir）不能为空，本次没有保存。请选择一个用来存放输出的文件夹后重试。")
        try:
            settings.set_output_dir(str(p))
        except Exception as e:
            raise HTTPException(400, f"输出目录不可用：{_short_path(p)}；本次没有保存。{humanize(e)}；请确认该文件夹存在且有写入权限后重试。") from e
    if "workers" in body and body.get("workers") is not None:
        try:
            settings.set_workers(body.get("workers"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    if not any(k in body and body.get(k) is not None for k in ("output_dir", "workers")):
        raise HTTPException(400, "请求里没有可保存的设置（output_dir / workers），本次没有修改任何设置。请修改输出文件夹或并行线程数后重试。")
    return {"output_dir": str(settings.get_output_dir()), "workers": settings.get_workers()}


def _open_in_explorer(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


@router.post("/tasks/{tid}/open_folder")
def open_task_folder(tid: str):
    t = pipeline.tasks.get(tid)
    if not t or not t.out_dir:
        raise HTTPException(404, "任务不存在或还没有输出目录：本次没有打开文件夹。请刷新任务列表后重试。")
    d = Path(t.out_dir)
    if not d.exists():
        raise HTTPException(404, "输出文件夹已不存在：可能被移动或删除，本次没有打开。请重新设置输出文件夹或重新运行任务。")
    try:
        _open_in_explorer(d)
    except Exception as e:  # noqa: BLE001 - 打不开资源管理器不该是 500 堆栈
        raise HTTPException(400, f"无法打开输出文件夹：{humanize(e)}；本次没有打开资源管理器。请手动打开输出目录查看结果。") from e
    return {"ok": True, "path": str(d)}


@router.post("/open_output")
def open_output_dir():
    d = settings.get_output_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, f"输出目录不可用：{_short_path(d)}；本次没有打开。{humanize(e)}；请确认该文件夹存在且有写入权限后重试。") from e
    try:
        _open_in_explorer(d)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"无法打开输出文件夹：{humanize(e)}；本次没有打开资源管理器。请手动打开输出目录查看结果。") from e
    return {"ok": True, "path": str(d)}


@router.post("/scan")
def scan_folder_endpoint(payload: dict):
    """扫本机目录成页流（不上传、不复制）。契约见 docs/对标与对齐/操作流对齐-云鼎兰台.md §3.1。

    ``defer_pages=true``（分件合并页的「秒开」）：返回的 PDF/TIFF ``pages`` 为
    ``null`` 并带 ``pages_pending/pending_count``，页数由后台线程补齐，逐批以
    WebSocket 事件 ``scan_progress``（``{folder, files:[{path,pages}]}``）推送，
    直到补完。默认 volume_lazy 仅枚举，既不读页数缓存也不启动补页；
    显式 legacy（或关闭 OV_DECLARED_PLAN）保留原补页协议。

    不能在线程启动前复制响应：小目录的补页事件可能先于 HTTP 响应到达，
    前端尚无该目录快照而丢弃事件，随后旧副本会让 pending 永远为真。
    先短暂等待补页，再复制 live scan，让快速完成的页数直接随响应返回。
    """
    from ..core import fs as fsmod

    body = payload or {}
    folder = body.get("folder")
    if folder is not None and not isinstance(folder, str):
        raise HTTPException(400, "folder 必须是路径文本")
    folder = str(folder or "").strip()
    if not folder:
        raise HTTPException(400, "folder 不能为空")
    from ..core.declared import enabled
    policy = str(body.get("page_policy") or "volume_lazy") if enabled() else "legacy"
    defer = bool(body.get("defer_pages", False))
    try:
        # Enumerate without counting first so cached, unchanged files can be reused
        # for both deferred and synchronous scans.
        extra = {"index_large": True} if body.get("index_large") is True else {}
        scan = fsmod.scan_folder(folder, bool(body.get("recursive", True)),
                                  defer_pages=True, page_policy=policy, **extra)
    except fsmod.NeedsIndex:
        try:
            return scan_index.start(Path(folder).expanduser()).page()
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(400, _scan_failure_detail(e, folder)) from e
    folder = str(Path(scan["folder"]).resolve())
    scan["generation"] = _next_scan_generation(folder)
    if policy == "volume_lazy":
        scan["count_scheduled"] = False
        return scan
    _prefill_scan_from_cache(scan)
    if not defer and scan.get("pages_pending"):
        pending = [f for f in scan["files"] if f["pages"] is None]
        fsmod.fill_pages_from_snapshot(pending, None)
        _cache_batch(folder, pending)
        scan["pending_count"] = sum(f["pages"] is None for f in scan["files"])
        scan["pages_pending"] = bool(scan["pending_count"])
        scan["page_basis"] = "pending" if scan["pages_pending"] else "measured"
        scan["total_pages"] = sum(int(f["pages"]) for f in scan["files"] if f["pages"] is not None)
        # Preserve folder aggregates for callers of the non-deferred endpoint.
        scan["folders"] = fsmod.group_by_dir(scan["files"], Path(folder).resolve())
    if scan.get("pages_pending") and not any(f.get("page_basis") in ("error", "unstable") for f in scan["files"]):
        thread = _spawn_page_fill(scan, fsmod)
        if thread is not None:
            thread.join(_PAGE_FILL_JOIN_S)
        # 等待后才从 live scan 复制；超时后线程继续改原字典，不影响序列化。
        return {**scan, "files": [dict(f) for f in scan["files"]]}
    return scan


@router.get("/scan/index/{key}")
def index_page(key: str, offset: int = 0, view: str = "folders"):
    scan = scan_index.get(key)
    if not scan:
        raise HTTPException(404, "扫描索引已过期，请重新扫描。")
    if not 0 <= offset <= scan_index.MAX_FILES or view not in ("folders", "files"):
        raise HTTPException(400, "扫描分页参数无效。")
    return scan.page(offset, view)


@router.delete("/scan/index/{key}")
def stop_index(key: str):
    scan = scan_index.get(key)
    if scan:
        scan.stop.set()
    return {"cancelled": True}


@router.get("/scan/index/{key}/export")
def export_index(key: str):
    from contextlib import closing
    from starlette.background import BackgroundTask

    scan = scan_index.get(key)
    if not scan or scan.state != "ready" or scan.stop.is_set():
        raise HTTPException(400, "扫描不完整或索引过期，请重新扫描。")
    out = _tmp_path(f"{uuid.uuid4().hex}.xlsx")
    with closing(scan.connect()) as db:
        rows = db.execute("SELECT rel,size,ns,pages FROM files ORDER BY rowid")
        scan_index.write_list(out, rows, lambda: False)
    return FileResponse(out, media_type=XLSX_MIME, filename="页流清单.xlsx",
                        background=BackgroundTask(out.unlink, missing_ok=True))


#: 同一目录只允许一个后台补页线程（重复 POST /api/scan 同目录不叠加线程）。
#: 值是该线程**共享的待补队列**（文件 dict 列表，含后续扫描并入的新文件），
#: dict 兼作「线程还活着」标记；为空且线程已取完才退出。
_page_fill_lock = threading.Lock()
_page_fill_active: dict[str, list] = {}
_page_fill_latest_scan: dict[str, dict] = {}
_page_fill_inflight: dict[str, set[str]] = {}
#: Cross-directory backpressure: at most two active page-fill threads, no queue.
#: Saturated scans remain pending and can be retried by a subsequent scan.
_PAGE_FILL_MAX_THREADS = 2
_page_fill_slots = threading.BoundedSemaphore(_PAGE_FILL_MAX_THREADS)
_PAGE_CACHE_DIRS = 8
_PAGE_CACHE_TOTAL = 200_000
_page_cache: dict[str, dict[str, tuple[int, int, int, int, int]]] = {}
_page_cache_lock = threading.RLock()
_scan_generation: dict[str, int] = {}
_latest_scan_generation: dict[str, int] = {}


def _next_scan_generation(folder: str) -> int:
    with _page_fill_lock:
        value = _scan_generation.get(folder, 0) + 1
        _scan_generation[folder] = value
        _latest_scan_generation[folder] = value
        return value


def _file_signature(f: dict) -> tuple[int, int, int, int]:
    from ..core.fs import signature
    return signature(f["path"])


def _cache_batch(folder: str, files: list[dict]) -> None:
    with _page_cache_lock:
        entries = _page_cache.setdefault(folder, {})
        for f in files:
            sig = f.get("count_signature")
            if f.get("pages") is None:
                entries.pop(str(Path(f["path"])), None)
                continue
            if sig is not None:
                entries[str(Path(f["path"]))] = (*sig, int(f["pages"]))
        while len(_page_cache) > _PAGE_CACHE_DIRS:
            _page_cache.pop(next(iter(_page_cache)))
        while sum(map(len, _page_cache.values())) > _PAGE_CACHE_TOTAL:
            key = next(iter(_page_cache))
            _page_cache[key].pop(next(iter(_page_cache[key])))
            if not _page_cache[key]:
                _page_cache.pop(key)


def _prefill_scan_from_cache(scan: dict) -> None:
    folder = str(Path(scan["folder"]).resolve())
    with _page_cache_lock:
        entries = _page_cache.get(folder, {})
        for f in scan["files"]:
            cached = entries.get(str(Path(f["path"])))
            if cached and f.get("pages") is None:
                try:
                    signature = _file_signature(f)
                except OSError:
                    continue
                if cached[:4] == signature:
                    f["pages"] = cached[4]
                    f["page_basis"] = "measured"
    missing = sum(f.get("pages") is None for f in scan["files"])
    scan["pending_count"] = missing
    scan["pages_pending"] = bool(missing)
    scan["page_basis"] = "pending" if missing else "measured"
    scan["total_pages"] = sum(int(f["pages"]) for f in scan["files"]
                              if f.get("pages") is not None)


@router.get("/scan/pages")
def scan_pages_endpoint(folder: str, page_policy: str = "legacy"):
    from ..core.declared import enabled
    root = str(Path(folder).expanduser().resolve())
    known: dict[str, int] = {}
    complete = True
    from ..core import fs as fsmod
    try:
        current = fsmod.scan_folder(root, defer_pages=True)
    except OSError as e:
        raise HTTPException(400, _scan_failure_detail(e, root)) from e
    if enabled() and page_policy == "volume_lazy":
        return {"folder": root, "pages": {}, "complete": current["complete"], "scheduled": False}
    with _page_cache_lock:
        entries = _page_cache.get(root, {})
        for f in current["files"]:
            if f.get("pages") is not None:
                continue
            cached = entries.get(str(Path(f["path"])))
            try:
                signature = _file_signature(f)
            except OSError:
                complete = False
                continue
            if cached and cached[:4] == signature:
                known[str(Path(f["path"]))] = cached[4]
            else:
                complete = False
    return {"folder": root, "pages": known, "complete": complete}
#: 每批文件数：万级目录一次事件塞几万条会把 WS 帧撑爆，64 条一批（JSON 数十
#: KB）在弱机上可即时处理。模块常量便于测试注入小批验证分批行为。
_PAGE_FILL_BATCH = 64
#: 给小目录补页一个短窗口，避免 WS 事件先于 HTTP 快照被前端丢弃；
#: 大目录最多等 0.25 秒，仍以 pending 响应和后续事件增量更新。
_PAGE_FILL_JOIN_S = 0.25


def _spawn_page_fill(scan: dict, fsmod) -> threading.Thread | None:
    """后台线程补齐 ``pages=None`` 的 PDF/TIFF 页数，逐批推 ``scan_progress``。

    批大小 ``_PAGE_FILL_BATCH``（64）：万级目录一次事件塞几万条会把 WS 帧
    撑爆，前端也要能增量消费；64 条一批（JSON 数十 KB）在弱机上可即时处理。
    全程只动 ``scan`` 原始字典，路由在短暂 join 后才复制 HTTP 响应。
    返回新启动的线程；并入已有队列时返回 None，由原线程继续处理。

    去重语义：同目录重复请求**并入**在跑线程的队列，而不是直接丢弃——两次
    扫描之间新增的 PDF/TIFF 不在旧线程的初始列表里，直接 return 会让这些
    文件永远数不到页（终态一到前端按非 null 求和 → 总页数偏小）。
    """
    folder = str(scan["folder"])
    with _page_fill_lock:
        queue = _page_fill_active.get(folder)
        if queue is not None:
            _page_fill_latest_scan[folder] = scan
            # 并入本次扫描里尚未数页、且旧线程还没接手的文件
            queued_paths = {f["path"] for f in queue}
            queued_paths.update(_page_fill_inflight.get(folder, set()))
            fresh = [f for f in scan["files"]
                     if f["pages"] is None and f["path"] not in queued_paths]
            queue.extend(fresh)
            queue_generation = scan.get("generation")
            if queue_generation is not None:
                _latest_scan_generation[folder] = max(
                    _latest_scan_generation.get(folder, 0), int(queue_generation))
            return
        # 不为每个目录裸起线程；满载时保持 pending，由下一次扫描重试。
        if not _page_fill_slots.acquire(blocking=False):
            logger.warning("后台补页达到全局并发上限，目录 %s 保持 pages_pending", folder)
            return None
        queue = [f for f in scan["files"] if f["pages"] is None]
        _page_fill_active[folder] = queue
        _page_fill_latest_scan[folder] = scan
        _page_fill_inflight[folder] = set()

    def _run() -> None:
        try:
            batch = _PAGE_FILL_BATCH
            while True:
                # 锁内一次做完「取批 / 看空 / 并入新文件」：并入线程在
                # _spawn_page_fill 里也要拿同一把锁，所以队列刚空就并发并入
                # 的文件不会落进「取空→break」的窗口（曾在此处漏数新文件，
                # 线程退出后文件永远 pages=None，总数偏小）。
                with _page_fill_lock:
                    chunk = queue[:batch]
                    del queue[:batch]
                    _page_fill_inflight[folder].update(f["path"] for f in chunk)
                if chunk:
                    fsmod.fill_pages_from_snapshot(chunk, None)
                    counts = [f["pages"] for f in chunk]
                    done = []
                    for f, n in zip(chunk, counts):
                        f["pages"] = n
                        done.append({"path": f["path"], "pages": n})
                    _cache_batch(folder, chunk)
                    with _page_fill_lock:
                        latest = _page_fill_latest_scan.get(folder)
                        if latest:
                            done_by_path = {f["path"]: f["pages"] for f in chunk}
                            for target in latest["files"]:
                                if target["path"] in done_by_path:
                                    source = next(f for f in chunk if f["path"] == target["path"])
                                    try:
                                        stable = source.get("count_signature") == _file_signature(target)
                                    except OSError:
                                        stable = False
                                    target["pages"] = done_by_path[target["path"]] if stable else None
                                    target["page_basis"] = source.get("page_basis") if stable else "unstable"
                        _page_fill_inflight.get(folder, set()).difference_update(
                            f["path"] for f in chunk)
                    if done:
                        with _page_fill_lock:
                            generation = _latest_scan_generation.get(
                                folder, scan.get("generation", 0))
                        bus.publish("scan_progress", {
                            "folder": folder, "files": done,
                            "generation": generation,
                        })
                    continue
                # 原子关闭此队列并摘除共享字典。此后新扫描会建立新队列，不会
                # 并入一个已检查为空、正准备退出的线程。
                with _page_fill_lock:
                    if queue:
                        continue    # 刚刚又有文件并入，回头接着数
                    terminal_scan = _page_fill_latest_scan.get(folder, scan)
                    terminal_generation = terminal_scan.get("generation", scan.get("generation", 0))
                    if _page_fill_active.get(folder) is queue:
                        _page_fill_active.pop(folder, None)
                        _page_fill_latest_scan.pop(folder, None)
                        _page_fill_inflight.pop(folder, None)
                # 终态前核对：若仍有未知页数，保持 pending；下次扫描另起线程补齐。
                _cache_batch(folder, [f for f in terminal_scan["files"] if f["pages"] is not None])
                missing = [f["path"] for f in terminal_scan["files"] if f["pages"] is None]
                if missing:
                    logger.warning(
                        "后台补页结束，目录 %s 仍有 %d 个文件未数到页（保持 pages_pending）：%s…",
                        folder, len(missing), missing[:5])
                    return
                terminal_scan["pages_pending"] = False
                terminal_scan["page_basis"] = "measured"
                terminal_scan["pending_count"] = 0
                terminal_scan["total_pages"] = sum(int(f["pages"]) for f in terminal_scan["files"]
                                          if f["pages"] is not None)
                bus.publish("scan_progress", {"folder": folder, "files": [],
                                               "total_pages": terminal_scan["total_pages"],
                                               "generation": terminal_generation,
                                               "missing": 0})
                return  # terminal
        except Exception:  # noqa: BLE001 - 补页失败不该崩线程；pages_pending 保持 true，
            # 「开始」保持禁用（fail-closed）；记日志方便排查，用户重选目录全量扫描兜底
            logger.exception("后台补页线程异常（目录 %s，保持 pages_pending）", folder)
        finally:
            # 正常路径上面锁内已 pop（之后若已有新线程登记，identity 不匹配、
            # 绝不能误删它）；异常路径在这里兜底弹出，别让「还活着」标记
            # 泄漏导致后续请求永远并入死队列。
            with _page_fill_lock:
                if _page_fill_active.get(folder) is queue:
                    _page_fill_active.pop(folder, None)
                    _page_fill_latest_scan.pop(folder, None)
                    _page_fill_inflight.pop(folder, None)
            _page_fill_slots.release()

    thread = threading.Thread(target=_run, name="scan-defer-pages", daemon=True)
    try:
        thread.start()
    except BaseException:
        with _page_fill_lock:
            if _page_fill_active.get(folder) is queue:
                _page_fill_active.pop(folder, None)
                _page_fill_latest_scan.pop(folder, None)
                _page_fill_inflight.pop(folder, None)
        _page_fill_slots.release()
        raise
    return thread


@router.post("/scan/export")
def scan_export(payload: dict):
    """把扫描结果导成 xlsx（前端面板的「导出清单 / 导出元数据」）。

    请求体：``{"files": [{name, rel?, kind, pages, size}], "filename": "...", "mode": "flow"|"meta", "rows": [...]}``

    - ``mode="flow"``（缺省）：页流清单 —— 起止页按顺序累加（第 k 个文件
      ``start = 前面页数之和 + 1``）；
    - ``mode="meta"``：元数据 —— 按 ``rel`` 的一级目录（案卷目录）分组，给出
      卷内起止页；``rows``（分件表）给定时追加「分件表」工作表。
      扫描完成即可导出，**不必等转换**。
    """
    from ..core import report

    body = payload or {}
    files = body.get("files") or []
    if not files:
        raise HTTPException(400, "没有可导出的文件：本次没有生成清单。请先扫描目录或导入分件表后再导出。")
    if not isinstance(files, list):
        raise HTTPException(400, "文件清单（files）必须是数组，本次没有生成清单。请重新扫描目录后再导出。")
    mode = str(body.get("mode") or "flow").strip().lower()
    if mode not in ("flow", "meta"):
        raise HTTPException(400, "清单模式（mode）只能是 flow（页流清单）或 meta（元数据），本次没有生成清单。请重新选择导出内容。")

    def _as_int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, f"页数/大小必须是整数（收到：{value!r}），本次没有生成清单。请检查清单里的页数与大小后重新导出。") from e

    filename = _safe_name(str(body.get("filename") or "页流清单.xlsx"))
    if not filename.lower().endswith(".xlsx"):
        filename += ".xlsx"

    if mode == "meta":
        out = _tmp_path(filename)
        rows = body.get("rows")
        if rows is not None and not isinstance(rows, list):
            raise HTTPException(400, "分件表行（rows）必须是数组，本次没有生成清单。请重新导入分件表后再导出。")
        report.write_meta_xlsx(files, out, rows=rows, title="元数据")
        return _xlsx_response(out, filename)

    rows = []
    acc = 0
    for f in files:
        if not isinstance(f, dict):
            raise HTTPException(400, "文件清单的每一项必须是对象，本次没有生成清单。请重新扫描目录后再导出。")
        pages = _as_int(f.get("pages"))
        start = f.get("start")
        end = f.get("end")
        if start is None:
            start = acc + 1
        if end is None:
            end = start + pages - 1 if pages > 0 else start
        acc = max(acc, _as_int(end))
        rows.append({
            "name": f.get("name") or "",
            "kind": f.get("kind") or "",
            "pages": pages,
            "start": start,
            "end": end,
            "size": _as_int(f.get("size")),
            "status": f.get("status") or "",
        })
    out = _tmp_path(filename)
    report.write_files_xlsx(rows, out, title="页流清单")
    return _xlsx_response(out, filename)


def _parse_snapshot(payload) -> list[dict] | None:
    """校验前端快照（``[{path,size,mtime,pages}, ...]``）→ list[dict] 或 None。

    结构不合预期**不报错**（快照是性能优化，不是契约）：整份丢弃 → 全部现场
    数页，行为退回旧路径；单条坏项在 ``fs.fill_pages_from_snapshot`` 的复核里
    被当作不匹配、单文件重数。
    """
    if payload is None:
        return None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, list):
        return None
    return [item for item in payload if isinstance(item, dict)] or None


def _scan_entries(
    folder: str,
    recursive: bool,
    snapshot: list[dict] | None = None,
    page_policy: str = "legacy",
) -> tuple[list[tuple[str, Path]], str, dict[str, dict]]:
    """目录 → ``(任务内文件名, 绝对路径)`` 列表 + 逐文件元数据；同名文件自动加序号。

    目录不存在/不是目录/不可读一律转 400（历史缺陷 DEF-2：建任务与预览曾直接 500）。

    ``snapshot``（可选，来自前端的扫描结果快照）：先用 ``defer_pages`` 扫描拿到
    大小/mtime（枚举零开文件），再 ``fs.fill_pages_from_snapshot`` 服务端复核——
    size+mtime 一致的 PDF/TIFF 直接复用快照页数**不开文件**，不一致/缺项的只对
    该文件现场数页。快照为空时行为与旧实现完全一致（全部现场数页）。
    返回的 meta：``{任务内文件名: {pages, size, rel}}``，交给 ``create_task``
    存进 ``FileState``，运行期规划/导出/skip_existing 全部复用，不再重复数页。
    """
    from ..core import fs as fsmod

    try:
        scan = fsmod.scan_folder(folder, recursive, defer_pages=True, page_policy=page_policy)
    except FileNotFoundError as e:
        raise HTTPException(400, "源目录不存在：无法建立文件清单；本次没有创建任务；请确认磁盘已连接并重新选择目录。") from e
    except NotADirectoryError as e:
        raise HTTPException(400, "源路径不是目录：无法建立文件清单；本次没有创建任务；请选择包含图像或 PDF 的文件夹后重试。") from e
    except OSError as e:
        raise HTTPException(400, "源目录不可读：无法建立文件清单；本次没有创建任务；请确认目录访问权限和磁盘连接后重试。") from e
    page_policy = scan.get("page_policy", page_policy)
    if not scan.get("complete", True):
        reason = "文件数量超过扫描上限" if scan.get("truncated") else "目录不可读：" + "；".join(d["path"] for d in scan["skipped_dirs"])
        raise HTTPException(400, "扫描不完整：" + reason + "；本次没有创建任务，请调整目录或权限后重试。")
    files = scan["files"]
    if not files:
        raise HTTPException(
            400,
            "源目录里没有可处理的图像/PDF：本次没有创建任务；请放入 TIF/TIFF、PDF、PNG、JPG、BMP 或 WebP 文件后重试。",
        )
    if page_policy != "volume_lazy":
        fsmod.fill_pages_from_snapshot(files, snapshot)
        failed = [f["name"] for f in files if f["pages"] is None]
        if failed:
            raise HTTPException(400, "文件损坏或计数期间发生变化，已隔离：" + "、".join(failed) + "；本次没有创建任务。请修复或删除这些文件后重新提交。")
    source_names = [str(item["name"]) for item in files]
    reserved_names = set(source_names)
    used_names: set[str] = set()
    duplicate_counts: dict[str, int] = {}
    entries: list[tuple[str, Path]] = []
    meta: dict[str, dict] = {}
    for item in files:
        original_name = str(item["name"])
        name = original_name
        if name in used_names:
            duplicate_counts[original_name] = duplicate_counts.get(original_name, 1) + 1
            number = duplicate_counts[original_name]
            stem, suffix = Path(original_name).stem, Path(original_name).suffix
            candidate = f"{stem}_{number}{suffix}"
            while candidate in used_names or candidate in reserved_names:
                number += 1
                candidate = f"{stem}_{number}{suffix}"
            duplicate_counts[original_name] = number
            name = candidate
        used_names.add(name)
        entries.append((name, Path(item["path"])))
        meta[name] = {
            "pages": int(item["pages"] or 0),
            "page_basis": item.get("page_basis", "pending"),
            "size": int(item["size"] or 0),
            "rel": str(item.get("rel") or ""),
        }
    return entries, str(scan["folder"]), meta


#: multipart 单个字段的字节上限。FastAPI 声明的 ``Form`` 参数走
#: ``request.form()``，Starlette ``MultiPartParser.max_part_size`` 默认 1 MiB——
#: 前端把整份扫描快照（约 133 B/文件）塞进 ``snapshot`` 字段回传，8000 个文件的
#: 目录 ≈ 1.04 MB 直接爆 ``Part exceeded maximum size of 1024KB``（1.3.2 阻断）。
#: 这里显式解析并放宽到 64 MiB（约 50 万文件条目），超出按 400 拒绝。
_MAX_FORM_PART_SIZE = 64 * 1024 * 1024

#: 与 FastAPI/Starlette 一致的 bool 字面量集合（大小写不敏感）。
_FORM_TRUE = {"true", "1", "on", "yes"}
_FORM_FALSE = {"false", "0", "off", "no"}


def _form_bool(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    s = value.strip().lower()
    if s in _FORM_TRUE:
        return True
    if s in _FORM_FALSE:
        return False
    # 保留 422 参数错误语义，提示用户重新选择子目录选项。
    raise HTTPException(
        422, "任务的子目录选项不正确：本次没有创建任务；请重新选择是否包含子目录后重试。")


@router.post("/tasks")
async def create_task(request: Request):
    """建任务：``source_folder`` 指向本机目录，直接读盘、不复制。

    请求体是 multipart form：``source_folder / recursive / target / options /
    snapshot``（不再用 ``Form()`` 声明参数——那条路走 ``request.form()`` 不带上
    限，大快照直接被 Starlette 的 1 MiB 单字段上限打回，见
    :data:`_MAX_FORM_PART_SIZE`）。

    ``snapshot``（可选，JSON 数组 ``[{path,size,mtime,pages}]``）：前端扫描结果
    快照。服务端按 size+mtime 复核（见 :func:`_scan_entries`），一致的文件复用
    页数不再打开文件——「选目录已数过页 → 提交不再重扫」；不带快照的旧调用
    行为不变。缺 target / recursive 非法 / 文本字段被传成文件 → 422；
    未知 target → 400。
    """
    try:
        form = await request.form(max_part_size=_MAX_FORM_PART_SIZE)
    except MultiPartException:
        raise HTTPException(
            400,
            "提交的文件清单过大：本次没有创建任务。请减少单次提交的文件数量"
            f"（单个表单字段上限 {_MAX_FORM_PART_SIZE // (1024 * 1024)} MiB）后重试。",
        ) from None

    return await run_in_threadpool(_create_task_sync, form)


def _create_task_sync(form: FormData) -> dict:
    """表单解析后的同步提交整段离开事件循环，扫描和登记都可能读盘。"""
    def _field(name: str, default: str | None = None) -> str | None:
        value = form.get(name)
        if value is None:
            return default
        if hasattr(value, "read"):  # UploadFile：文本字段被当文件上传
            raise HTTPException(
                422, "任务提交参数应为文本却收到了文件：本次没有创建任务；请重新选择转换方向、源目录和选项后重试。")
        return str(value)

    source_folder = _field("source_folder")
    recursive = _form_bool(_field("recursive"), True)
    target = _field("target")
    options = _field("options", "{}") or "{}"
    snapshot = _field("snapshot")
    if target is None:
        raise HTTPException(
            422, "任务缺少转换方向：本次没有创建任务；请选择转换方向后重试。")
    if target not in TARGETS:
        raise HTTPException(400, "任务转换方向不受支持：本次没有创建任务；请在界面重新选择转换方向后重试。")
    try:
        opts = json.loads(options or "{}")
    except json.JSONDecodeError:
        raise HTTPException(400, "任务选项不是合法 JSON：本次没有创建任务；请重新设置转换选项后重试。")
    if not isinstance(opts, dict):
        # 历史缺陷：options="[]"/"null" 会在 _run_task 里 AttributeError → 僵尸任务
        raise HTTPException(400, "任务选项必须是 JSON 对象：本次没有创建任务；请重新设置转换选项后重试。")
    # 选项校验放在扫目录之前：非法 dpi/格式/rows 直接 400，别建出注定失败的任务
    try:
        validate_options(target, opts)
    except ValueError as e:
        raise HTTPException(400, _task_options_error_detail(e)) from e

    # 分件表为空在建任务前拦下。excel 路径不存在时**不**在这里拦：让任务跑起来失败
    # 并把错误写进 Task.logs。
    if target == "split_merge":
        has_rows = bool(opts.get("rows")) or bool(str(opts.get("excel") or "").strip())
        if not has_rows:
            raise HTTPException(400, "分件表为空：本次没有创建任务；请先导入或填写分件表后重试。")

    src_folder = str(source_folder or "").strip()
    if not src_folder:
        raise HTTPException(400, "任务源目录为空：本次没有创建任务；请先选择要处理的文件夹后重试。")

    # 提交幂等（P1）：同一源目录 + 同参数的任务还在排队/运行中时，重复提交直接
    # 复用既有任务 —— 前端的防重复守卫一刷新就失效，这里是最后一道防线。
    # 指纹用**原始 options**，键序不同、值相同也算同一份提交。
    scan_id = _field("scan_id")
    index = None
    if scan_id:
        index = scan_index.get(scan_id)
        if not index or index.state != "ready" or not index.count or index.stop.is_set():
            raise HTTPException(400, "扫描未完成、已取消或已过期，请重新扫描。")
        if (target != "direct_merge" or not recursive or snapshot
                or Path(src_folder).expanduser().resolve() != index.root):
            raise HTTPException(400, "扫描索引仅支持原来源目录的直接合并。")
        src_folder = str(index.root)
    fingerprint = task_fingerprint(target, src_folder, opts)
    dup = pipeline.find_active_by_fingerprint(fingerprint)
    if dup is not None:
        return {"task_id": dup.id, "deduped": True}

    opts.pop("_declared_plan", None)  # 只接受服务端重算的声明与绑定
    from ..core.declared import enabled
    if enabled() and target == "split_merge" and opts.get("page_policy") == "volume_lazy":
        opts["declared_plan_enabled"] = True
    else:
        opts.pop("page_policy", None)
    # 路径式输入：直接读盘，不复制文件（扫描件动辄几百 MB）。
    # 前端快照存在时：服务端复核 size+mtime，页数一致就不重开文件。
    if index:
        task = pipeline.create_task(target, opts, [], source_folder=src_folder,
                                    fingerprint=fingerprint, scan_index=index)
        return {"task_id": task.id}
    saved, src_folder, file_meta = _scan_entries(
        src_folder, recursive, _parse_snapshot(snapshot), opts.get("page_policy", "legacy"))
    if opts.get("page_policy") == "volume_lazy":
        from ..core.sheet import validation_problems
        from ..pipeline import plan_split
        try:
            planned = plan_split(saved, opts, Path(opts.get("output_dir") or "."), 0, Path(src_folder))
            if not planned["resolved"]["ok"]:
                problems = validation_problems(planned["resolved"], opts.get("rows") or [])
                details = "、".join(p["message"] for p in problems[:3])
                raise ValueError(f"分件表校验未通过，本次没有创建任务。{details} 请修正后重新提交。")
            opts["_declared_plan"] = planned["declared"]
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    task = pipeline.create_task(target, opts, saved, source_folder=src_folder,
                                fingerprint=fingerprint, file_meta=file_meta)
    return {"task_id": task.id}


@router.post("/tasks/preview")
def preview_task(payload: dict):
    """预览（dry-run）：算出将产出的分组，不写盘、不做 OCR。§3.5"""
    body = payload or {}
    target = str(body.get("target") or "")
    if target not in TARGETS:
        raise HTTPException(400, f"转换方向无法识别（收到的值：{target}）：本次没有生成预览。请在界面重新选择转换方向后重试。")
    opts = body.get("options") or {}
    if not isinstance(opts, dict):
        raise HTTPException(400, "任务选项必须是 JSON 对象：本次没有生成预览。请重新设置转换选项后重试。")

    src_folder = str(body.get("source_folder") or "").strip()
    if not src_folder:
        raise HTTPException(400, "预览需要源文件夹（source_folder）：本次没有生成预览。请先选择要处理的文件夹后重试。")
    opts = dict(opts)
    opts.pop("_declared_plan", None)
    snapshot = _parse_snapshot(body.get("snapshot"))
    entries, src_folder, file_meta = _scan_entries(
        src_folder, bool(body.get("recursive", True)), snapshot,
        opts.get("page_policy", "legacy") if os.environ.get("OV_DECLARED_PLAN", "1") != "0" else "legacy")

    # 任务快照里已有页数：预览直接复用，不再逐文件数页
    pages = {str(path): int(file_meta[name]["pages"]) for name, path in entries
             if file_meta.get(name, {}).get("pages")}
    try:
        return pipeline.preview(target, opts, entries, source_folder=src_folder,
                                pages=pages or None)
    except FileNotFoundError as e:
        raise HTTPException(400, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(400, f"预览失败：{humanize(e)}；本次没有生成预览。请确认源目录可读后重试。") from e


@router.get("/tasks/{tid}/log")
def task_log(tid: str):
    """导出任务运行日志（纯文本，每行 ``时间 级别 消息``）。§3.6"""
    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, "任务不存在：可能已被清理或列表已刷新，本次没有导出日志。请刷新任务列表后再试。")
    text = "\n".join(t.logs) + ("\n" if t.logs else "")
    return Response(
        content=text,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(tid + '.log')}"},
    )


# ---------------- 分件表 ----------------

def _sheet_rows_of(body: dict) -> list:
    """校验并取出分件表 rows：非数组 / 元素不是对象 → 400 中文（别再 500）。"""
    rows = body.get("rows")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise HTTPException(400, "分件表行（rows）必须是数组，每行一个对象，本次没有校验分件表。请重新导入分件表后重试。")
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise HTTPException(400, f"分件表第 {i} 行不是对象，本次没有校验分件表。请重新导入或填写分件表后重试。")
    return rows


def _sheet_total_of(body: dict) -> int:
    """校验 total_pages：非数字 / 负数 → 400 中文（历史缺陷：int("abc") 直接 500）。"""
    raw = body.get("total_pages")
    try:
        total = int(raw or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, f"总页数（total_pages）必须是数字（收到：{raw!r}），本次没有校验分件表。请重新导入或填写分件表后重试。") from None
    return max(0, total)


@router.post("/sheet/validate")
def sheet_validate(payload: dict):
    """回填起止页/页数/问题码，并给出空洞与重叠区间。

    ``volumes``：可选 ``[{name, pages}]``（当前扫描到的案卷目录与页数，按页流顺序）。
    给出时按「案卷目录实际页数」逐卷对账：目录页数不足 → 该卷行标 ``volume_page_out``
    且 ``ok=false``；返回体新增 ``mode``（页号模式）与 ``volumes``（逐卷对账明细）。
    """
    from ..core import sheet as sheetmod

    body = payload or {}
    volumes = body.get("volumes")
    if volumes is not None and not isinstance(volumes, list):
        raise HTTPException(400, "案卷列表（volumes）必须是数组（[{name, pages}]），本次没有校验分件表。请重新扫描目录后重试。")
    from ..core.declared import enabled, derive_declared_volumes
    rows = _sheet_rows_of(body)
    declared = None
    if enabled() and body.get("declared") is not None:
        declared = derive_declared_volumes(rows, volumes or [], "volume")
    result = sheetmod.resolve_rows(
        rows, _sheet_total_of(body), volumes=volumes,
        declared=declared, page_basis=body.get("page_basis", "measured")
    )
    result["problems"] = sheetmod.validation_problems(result, rows)
    return result


@router.post("/sheet/parse")
async def sheet_parse(file: UploadFile = File(...)):
    """导入分件表 xlsx，返回规范化的行。"""
    return await run_in_threadpool(_sheet_parse_sync, file)


def _sheet_parse_sync(file: UploadFile) -> dict | Response:
    """保留旧客户端读取的 detail 字符串，另附可供界面定位的字段。"""
    from fastapi.responses import JSONResponse
    from ..core import sheet as sheetmod

    filename = Path((file.filename or "分件表.xlsx").replace("\\", "/")).name

    def error(code: str, message: str, hint: str) -> JSONResponse:
        return JSONResponse(status_code=400, content={
            "detail": f"分件表解析失败（{filename}）。{message}本次没有导入任何行。{hint}",
            "code": code, "message": message, "hint": hint, "file": filename,
        })

    if Path(filename).suffix.lower() != ".xlsx":
        return error("unsupported_extension", "当前只支持 .xlsx 格式。",
                     "请在 Excel 中另存为 .xlsx 工作簿后重新导入。")
    tmp = _tmp_path(f"{uuid.uuid4().hex}.xlsx")
    diagnostics = {}
    try:
        with tmp.open("wb") as dest:
            while chunk := file.file.read(1 << 20):
                dest.write(chunk)
        rows = sheetmod.read_sheet_xlsx(tmp, diagnostics=diagnostics)
    except sheetmod.AmbiguousColumnsError as exc:
        return error("ambiguous_columns", str(exc), "请按分件表模板填写表头，保留“页号”列。")
    except PermissionError:
        return error("permission_denied", "没有权限读写导入文件。", "请检查文件和临时目录的访问权限。")
    except Exception:  # 读取器对损坏的 ZIP、XML 和加密工作簿抛出不同类型的异常
        logger.warning("分件表解析失败：%s", filename, exc_info=True)
        return error("xlsx_unreadable", "无法读取工作簿内容。",
                     "请用 Excel 打开文件，若有密码请先解除保护，再另存为新的 .xlsx 文件。")
    finally:
        tmp.unlink(missing_ok=True)
    if not rows:
        return error("empty_sheet", "第一个工作表没有可导入的数据行。",
                     "请将分件数据放在第一个工作表的表头下方。")
    if not any(row.get("page_spec") or row.get("file_no") for row in rows):
        return error("no_usable_rows", "没有找到包含页号或文件级档号的数据行。",
                     "请核对首个工作表是否使用了分件表模板。")
    return {"rows": rows, **diagnostics}


@router.post("/sheet/export")
def sheet_export(payload: dict):
    """导出分件表 / 卷内目录 xlsx。"""
    from ..core import sheet as sheetmod

    body = payload or {}
    rows = _sheet_rows_of(body)
    total = _sheet_total_of(body)
    columns = str(body.get("columns") or "sheet")
    if columns not in ("sheet", "catalog"):
        columns = "sheet"
    filename = _safe_name(str(body.get("filename") or "分件表.xlsx"))
    if not filename.lower().endswith(".xlsx"):
        filename += ".xlsx"
    out = _tmp_path(filename)
    try:
        sheetmod.write_sheet_xlsx(rows, out, total_pages=total, columns=columns)
    except Exception as e:  # noqa: BLE001
        out.unlink(missing_ok=True)
        raise HTTPException(400, f"导出分件表失败：{humanize(e)}；本次没有生成文件。请检查分件表内容后重试。") from e
    return _xlsx_response(out, filename)


@router.post("/sheet/summary")
def sheet_summary(payload: dict):
    """导出件数页数汇总 xlsx（两工作表；导入分件表后即可导出，不等扫描/合并）。

    纯统计：不扫描源目录、不打开源图像、不读 DATA_DIR；只按分件表行 + 可选
    的 ``total_pages`` / ``volumes`` 调用 ``sheet.resolve_rows``。
    """
    from ..core import sheet as sheetmod

    body = payload or {}
    rows = _sheet_rows_of(body)
    meaningful = [
        row for row in rows
        if any(str(row.get(name) or "").strip() for name in sheetmod.POSITIONAL_FIELDS)
    ]
    if not meaningful:
        raise HTTPException(
            400, "分件表为空：本次没有导出；请先导入或填写分件表后重试。")
    total = _sheet_total_of(body)
    volumes = body.get("volumes")
    if volumes is not None and not isinstance(volumes, list):
        raise HTTPException(
            400, "案卷列表（volumes）必须是数组（[{name, pages}]），"
                 "本次没有导出分件统计。请重新扫描目录后重试。")
    mode = str(body.get("mode") or "auto")
    filename = _safe_name(str(body.get("filename") or "分件统计.xlsx"))
    if not filename.lower().endswith(".xlsx"):
        filename += ".xlsx"
    out = _tmp_path(filename)
    try:
        sheetmod.write_summary_xlsx(
            rows, out, total_pages=total, mode=mode, volumes=volumes)
    except Exception as e:  # noqa: BLE001
        out.unlink(missing_ok=True)
        raise HTTPException(
            400, f"导出件数页数汇总失败：{humanize(e)}；本次没有生成文件。"
                 "请检查分件表页号后重试。") from e
    return _xlsx_response(out, filename)


@router.get("/sheet/template")
def sheet_template():
    """下载空白分件表模板（列结构同客户既有模板）。"""
    from ..core import sheet as sheetmod

    rows = [
        {"volume_no": "001-002-0001", "file_no": "001-002-0001-001",
         "page_spec": "1", "title": "示例：关于××的通知", "extra": ""},
        {"volume_no": "001-002-0001", "file_no": "001-002-0001-002",
         "page_spec": "4-10", "title": "示例：××工作报告", "extra": ""},
        {"volume_no": "001-002-0002", "file_no": "001-002-0002-001",
         "page_spec": "1-1", "title": "示例：××会议纪要", "extra": ""},
    ]
    out = _tmp_path("分件表模板.xlsx")
    sheetmod.write_sheet_xlsx(rows, out, total_pages=0, columns="sheet")
    return _xlsx_response(out, "分件表模板.xlsx")


@router.get("/tasks")
def list_tasks():
    return pipeline.list_summaries()


@router.get("/tasks/{tid}")
def get_task(tid: str):
    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, _TASK_GONE)
    return t.summary(include_failures=True)


#: 任务清单的状态列用中文（FileState.status 是英文枚举）
_STATUS_CN = {
    "done": "已完成",
    "error": "失败",
    "running": "进行中",
    "queued": "排队中",
    "cancelled": "已取消",
    "pending": "等待",
    "skipped": "已跳过",
}


def _file_kind(t, fs) -> str:
    """类型列：优先取原件扩展名（分件合并的件名不是路径，退化为输出类型）。"""
    src = t.paths.get(fs.name)
    if src:
        ext = Path(src).suffix.lower().lstrip(".")
        if ext:
            return ext
    return str(fs.outputs[0].get("kind", "")) if fs.outputs else ""


def _file_size(t, fs) -> int:
    """大小列（字节）：原件还在就量原件；分件合并的「件」没有原件，改量产出 PDF。"""
    src = t.paths.get(fs.name)
    if src:
        try:
            return Path(src).stat().st_size
        except OSError:
            return 0
    for o in fs.outputs:
        try:
            return Path(o["path"]).stat().st_size
        except (OSError, KeyError):
            continue
    return 0


@router.post("/tasks/{tid}/export")
def export_task(tid: str):
    """导出任务清单：逐文件给出页数、中文状态与输出文件名（输出多于一份用 ``、`` 连接）。"""
    from ..core import report

    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, _TASK_GONE)
    rows = [
        {
            "name": fs.name,
            "kind": _file_kind(t, fs),
            "pages": fs.pages,
            "size": _file_size(t, fs),
            "status": _STATUS_CN.get(fs.status, fs.status),
            "outputs": [o["name"] for o in fs.outputs],
            "error": fs.error,
            "hint": fs.hint,
        }
        for fs in t.files
    ]
    filename = _safe_name(f"{tid}_清单.xlsx")
    out = _tmp_path(filename)
    report.write_files_xlsx(rows, out, title="任务清单")
    return _xlsx_response(out, filename)


@router.post("/tasks/{tid}/failures/export")
def export_volume_failures(tid: str):
    """导出失败卷汇总：任务详情「打开失败汇总」按钮使用同一份数据。"""
    from ..core import report

    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, _TASK_GONE)
    if not t.volume_failures:
        raise HTTPException(400, "本任务没有失败卷，本次没有生成汇总文件。请直接查看任务详情里的逐件状态。")
    filename = _safe_name(f"{tid}_失败卷汇总.xlsx")
    out = _tmp_path(filename)
    report.write_volume_failures_xlsx(t.volume_failures, out)
    return _xlsx_response(out, filename)


@router.post("/tasks/{tid}/cancel")
def cancel_task(tid: str):
    if not pipeline.cancel(tid):
        raise HTTPException(404, _TASK_GONE)
    return {"ok": True}


@router.delete("/tasks/{tid}")
def delete_task(tid: str, delete_files: bool = False):
    """清理单条任务记录。delete_files=True 时连带删除本流水线自建的输出目录。"""
    try:
        ok = pipeline.remove(tid, delete_files=delete_files)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if not ok:
        raise HTTPException(404, _TASK_GONE)
    return {"ok": True, "removed": [tid], "delete_files": delete_files}


@router.post("/tasks/purge")
def purge_tasks(payload: dict | None = None):
    """一键清理全部已结束任务（进行中的保留），返回被清掉的 id 列表。"""
    body = payload or {}
    delete_files = bool(body.get("delete_files", False))
    removed = pipeline.purge_finished(delete_files=delete_files)
    return {"ok": True, "removed": removed, "count": len(removed), "delete_files": delete_files}


def _find_output(tid: str, name: str | None):
    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, _TASK_GONE)
    for f in t.files:
        for o in f.outputs:
            if name is None or o["name"] == name:
                return t, f, o
    raise HTTPException(404, f"任务 {tid} 里没有这个输出文件（{name or '未指定文件名'}）：可能已被清理，本次没有取到文件。请在任务详情重新选择输出后重试。")


def _gc_tmp_zips(max_age_seconds: float = 24 * 3600) -> None:
    """清掉 data/tmp 里超过一天的下载打包残留（下载中途断开就不会永久堆积）。"""
    d = settings.DATA_DIR / "tmp"
    try:
        stale = [p for p in d.glob("*.zip")
                 if (time.time() - p.stat().st_mtime) > max_age_seconds]
    except OSError:
        return
    for p in stale:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


@router.get("/results/{tid}/all/all.zip")
def download_all(tid: str):
    """一键打包：任务全部输出打成一个 zip。

    zip 写到 data/tmp（同 `_xlsx_response` 的做法）而不是用户输出目录：写进
    输出目录会永久残留，连点两次还会互相截断（P3）。文件名带任务 id + 随机短缀，
    并发下载互不覆写；残留由 `_gc_tmp_zips` 每次调用时兜底清理。
    """
    import zipfile

    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, _TASK_GONE)
    paths = [Path(o["path"]) for f in t.files for o in f.outputs if Path(o["path"]).exists()]
    if not paths:
        raise HTTPException(404, "这个任务还没有生成可下载的输出：本次没有打包。请等任务跑完或先查看任务详情的逐件状态。")
    # 分件合并按案卷分目录、逐页出图按源文件分文件夹：打包时保留相对路径，避免同名互相覆盖
    root = Path(t.out_dir) if t.out_dir else paths[0].parent
    _gc_tmp_zips()
    zip_path = _tmp_path(f"{tid}_{uuid.uuid4().hex[:6]}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths:
            try:
                # zip 内一律用 /（Windows 的 \ 在 zip 里不是目录分隔符，解压会变成一个怪名字）
                arc = p.relative_to(root).as_posix()
            except ValueError:
                arc = p.name
            zf.write(p, arcname=arc)
    return FileResponse(zip_path, filename=f"{tid}_outputs.zip")


# 注意：本路由必须定义在 ``/results/{tid}/all/all.zip`` **之后** —— ``{name:path}`` 会
# 吞掉多段路径（逐页出图的产物名是 ``<原文件名>/p001.png`` 这种带目录的名字，1.2.0 起）。
@router.get("/results/{tid}/{name:path}")
def download(tid: str, name: str):
    _t, _f, o = _find_output(tid, name)
    p = Path(o["path"])
    if not p.exists():
        raise HTTPException(404, "文件已被清理：可能被手动删除或输出目录被移动，本次没有下载到文件。请重新运行任务生成该输出。")
    # 产物名可能带目录前缀（``<原名>/p001.png``）：下载文件名只取最后一段
    return FileResponse(p, filename=Path(o["path"]).name)


@router.get("/boxes/{tid}")
def boxes(tid: str, file: str, page: int = 0):
    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, _TASK_GONE)
    items = [b for b in t.boxes.get(file, []) if b.get("page") == page]
    if not items:
        # 批量路径的高亮框已落盘为 <产物目录>/_boxes/<产物名>.json（不驻留内存），按需读回
        for f in t.files:
            for o in f.outputs:
                if o["name"] == file:
                    sidecar = Path(o["path"]).parent / "_boxes" / f"{file}.json"
                    if sidecar.is_file():
                        try:
                            all_boxes = json.loads(sidecar.read_text(encoding="utf-8"))
                            items = [b for b in all_boxes if b.get("page") == page]
                        except Exception:
                            items = []
                    break
            if items:
                break
    # 页数取自任务行（分件合并里一件一行，页数即该件页数），免去每次开 PDF
    page_count = next((f.pages for f in t.files if file in [o["name"] for o in f.outputs]), 0)
    return {"file": file, "page": page, "page_count": page_count, "lines": items}


@router.get("/preview/{tid}")
def preview(tid: str, file: str | None = None, page: int = 0, dpi: int = 120):
    t, _f, o = _find_output(tid, file)
    p = Path(o["path"])
    if not p.exists():
        raise HTTPException(404, "文件已被清理：可能被手动删除或输出目录被移动，本次没有下载到文件。请重新运行任务生成该输出。")
    try:
        if o["kind"] == "pdf":
            doc = fitz.open(str(p))
            try:
                pg = doc[max(0, min(page, doc.page_count - 1))]
                pix = pg.get_pixmap(dpi=max(48, min(dpi, 200)), colorspace=fitz.csRGB, alpha=False)
                return Response(pix.tobytes("png"), media_type="image/png")
            finally:
                doc.close()
        if o["kind"] in ("png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp"):
            img = Image.open(p)
            img.thumbnail((1400, 1400))
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return Response(buf.getvalue(), media_type="image/png")
        raise HTTPException(400, f"该输出类型（{o['kind']}）不支持在软件内预览，本次没有显示图像。请下载后在系统中查看。")
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - 文件被占用/损坏：给中文可操作提示
        raise HTTPException(500, f"预览失败：{humanize(e)}；本次没有显示图像。请确认文件未被占用，或下载后用系统查看。") from e
