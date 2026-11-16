"""REST API。"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import pymupdf as fitz
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image

from .. import settings
from ..core.errors import humanize
from ..intake import intakes
from ..metrics import metrics
from ..pipeline import TARGETS, pipeline, task_fingerprint, validate_options
from ..version import APP_VERSION, BUILD_CHANNEL

router = APIRouter(prefix="/api")

_SAFE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff.() ]")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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
    return d / f"{int(time.time() * 1000)}_{_safe_name(filename)}"


def _incoming_dir() -> Path:
    """上传暂存目录：`<毫秒时间戳>_<6位随机>`。

    只用毫秒时间戳时，同毫秒并发上传（多开窗口 / 前端重试）会落进同一个
    目录互相覆盖（P2）；后缀短随机保证目录名唯一。
    """
    return settings.DATA_DIR / "incoming" / f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"


async def _save_upload(uf: UploadFile, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as fh:
        while chunk := await uf.read(1 << 20):
            fh.write(chunk)


# /api/system 用：进程级运行信息（本模块导入时间 ≈ 服务启动时间）
_PROCESS_STARTED_AT = time.strftime("%Y-%m-%d %H:%M:%S")
_PROCESS_START_TS = time.time()


@router.get("/system")
def system():
    """健康检查 + 版本可见性：界面状态栏、交付验收、排障都靠它。

    版本号唯一来源是 ``backend/app/version.py`` 的 ``APP_VERSION``（构建时还会与
    ``desktop/setup.iss`` 的 MyAppVersion 交叉校验）。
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
    # list() 快照：create_task 在事件循环线程插入 tasks，同步路由在线程池里跑，
    # 直接迭代活 dict 会撞 "dictionary changed size during iteration"
    active = sum(1 for t in list(pipeline.tasks.values()) if pipeline.is_active(t))
    if active:
        raise HTTPException(409, f"有 {active} 个任务正在进行，请等任务结束再切换引擎")
    from ..core.ocr.engine_pack.host import EngineUnavailable, UnknownEngine
    from ..core.ocr.engine_pack.host import set_active as _set

    engine_id = str((payload or {}).get("engine") or "").strip()
    if not engine_id:
        raise HTTPException(400, "engine 不能为空")
    try:
        return _set(engine_id)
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
        raise HTTPException(400, "pack_id 不能为空")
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
        raise HTTPException(404, f"没有安装任务 {job_id}") from e


@router.get("/engines/mirrors")
def engine_mirrors(package: str = "onnxruntime-directml"):
    """逐个镜像探活（排障用：国内网络下哪个源通）。"""
    from ..core.ocr.engine_pack import download

    return {"package": package, "mirrors": download.probe_mirrors(package)}


@router.post("/config")
def set_config(payload: dict):
    """写配置：output_dir 与 workers 都可选，至少给一项。"""
    body = payload or {}
    if "output_dir" in body and body.get("output_dir") is not None:
        p = body.get("output_dir")
        if not isinstance(p, str):
            raise HTTPException(400, "output_dir 必须是路径文本（例：D:\\OV输出）")
        if not p or not str(p).strip():
            raise HTTPException(400, "output_dir 不能为空")
        try:
            settings.set_output_dir(str(p))
        except Exception as e:
            raise HTTPException(400, f"输出目录不可用：{str(p).strip()}；{humanize(e)}") from e
    if "workers" in body and body.get("workers") is not None:
        try:
            settings.set_workers(body.get("workers"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    if not any(k in body and body.get(k) is not None for k in ("output_dir", "workers")):
        raise HTTPException(400, "没有可设置的项（output_dir / workers）")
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
        raise HTTPException(404, "任务不存在或还没有输出目录")
    d = Path(t.out_dir)
    if not d.exists():
        raise HTTPException(404, "输出目录不存在")
    try:
        _open_in_explorer(d)
    except Exception as e:  # noqa: BLE001 - 打不开资源管理器不该是 500 堆栈
        raise HTTPException(400, f"无法打开输出文件夹：{humanize(e)}") from e
    return {"ok": True, "path": str(d)}


@router.post("/open_output")
def open_output_dir():
    d = settings.get_output_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, f"输出目录不可用：{d}；{humanize(e)}") from e
    try:
        _open_in_explorer(d)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"无法打开输出文件夹：{humanize(e)}") from e
    return {"ok": True, "path": str(d)}


@router.post("/scan")
def scan_folder_endpoint(payload: dict):
    """扫本机目录成页流（不上传、不复制）。契约见 docs/对标与对齐/操作流对齐-云鼎兰台.md §3.1。"""
    from ..core import fs as fsmod

    body = payload or {}
    folder = body.get("folder")
    if folder is not None and not isinstance(folder, str):
        raise HTTPException(400, "folder 必须是路径文本")
    folder = str(folder or "").strip()
    if not folder:
        raise HTTPException(400, "folder 不能为空")
    try:
        return fsmod.scan_folder(folder, bool(body.get("recursive", True)))
    except FileNotFoundError as e:
        raise HTTPException(400, str(e)) from e
    except NotADirectoryError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(400, f"目录不可读：{humanize(e)}") from e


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
        raise HTTPException(400, "没有可导出的文件")
    if not isinstance(files, list):
        raise HTTPException(400, "files 必须是数组")
    mode = str(body.get("mode") or "flow").strip().lower()
    if mode not in ("flow", "meta"):
        raise HTTPException(400, "mode 只能是 flow（页流清单）或 meta（元数据）")

    def _as_int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, f"页数/大小必须是整数，收到：{value!r}") from e

    filename = _safe_name(str(body.get("filename") or "页流清单.xlsx"))
    if not filename.lower().endswith(".xlsx"):
        filename += ".xlsx"

    if mode == "meta":
        out = _tmp_path(filename)
        rows = body.get("rows")
        if rows is not None and not isinstance(rows, list):
            raise HTTPException(400, "rows 必须是数组（分件表行）")
        report.write_meta_xlsx(files, out, rows=rows, title="元数据")
        return _xlsx_response(out, filename)

    rows = []
    acc = 0
    for f in files:
        if not isinstance(f, dict):
            raise HTTPException(400, "files 的每一项必须是对象")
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


def _scan_entries(folder: str, recursive: bool) -> tuple[list[tuple[str, Path]], str]:
    """目录 → ``(任务内文件名, 绝对路径)`` 列表；同名文件自动加序号。

    目录不存在/不是目录/不可读一律转 400（历史缺陷 DEF-2：建任务与预览曾直接 500）。
    """
    from ..core import fs as fsmod

    try:
        scan = fsmod.scan_folder(folder, recursive)
    except FileNotFoundError as e:
        raise HTTPException(400, str(e)) from e
    except NotADirectoryError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(400, f"目录不可读：{humanize(e)}") from e
    if not scan["files"]:
        raise HTTPException(
            400,
            "目录里没有可处理的图像/PDF（支持 TIF/TIFF、PDF、PNG、JPG、BMP、WebP）",
        )
    seen: dict[str, int] = {}
    entries: list[tuple[str, Path]] = []
    for item in scan["files"]:
        name = item["name"]
        if name in seen:
            seen[name] += 1
            name = f"{Path(name).stem}_{seen[name]}{Path(name).suffix}"
        else:
            seen[name] = 1
        entries.append((name, Path(item["path"])))
    return entries, str(scan["folder"])


@router.post("/tasks")
async def create_task(
    files: list[UploadFile] | None = File(None),
    intake_id: str | None = Form(None),
    source_folder: str | None = Form(None),
    recursive: bool = Form(True),
    target: str = Form(...),
    options: str = Form("{}"),
):
    if target not in TARGETS:
        raise HTTPException(400, f"未知 target: {target}")
    try:
        opts = json.loads(options or "{}")
    except json.JSONDecodeError:
        raise HTTPException(400, "options 不是合法 JSON")
    if not isinstance(opts, dict):
        # 历史缺陷：options="[]"/"null" 会在 _run_task 里 AttributeError → 僵尸任务
        raise HTTPException(400, "options 必须是 JSON 对象")
    # 选项校验也放在落盘之前：非法 dpi/格式/rows 直接 400，别先收几百 MB 再失败
    try:
        validate_options(target, opts)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    # 分件表校验放在**落盘之前**：否则 400 时已上传的几百 MB 扫描件会残留在
    # data/incoming 里（P3-2）。excel 路径不存在时**不**在这里拦：让任务跑起来失败
    # 并把错误写进 Task.logs。
    if target == "split_merge":
        has_rows = bool(opts.get("rows")) or bool(str(opts.get("excel") or "").strip())
        if not has_rows:
            raise HTTPException(400, "分件表为空：请先导入或填写分件表")

    # 提交幂等（P1）：同一批次（intake_id / source_folder）+ 同参数的任务还在
    # 排队/运行中时，重复提交直接复用既有任务 —— 前端的防重复守卫一刷新就失效，
    # 这里是最后一道防线。指纹用**原始 options**；直接 multipart 上传没有稳定
    # 批次标识（每次落独立 incoming 目录），指纹为空、不参与去重。
    fingerprint = task_fingerprint(
        target,
        str(intake_id or "").strip() or str(source_folder or "").strip(),
        opts,
    )
    dup = pipeline.find_active_by_fingerprint(fingerprint)
    if dup is not None:
        return {"task_id": dup.id, "deduped": True}

    src_folder = str(source_folder or "").strip()
    if src_folder:
        # 路径式输入：直接读盘，绝不复制到 data/incoming（扫描件动辄几百 MB）
        saved, src_folder = _scan_entries(src_folder, recursive)
    elif intake_id:
        # 复用已上传页流：分件合并的标准路径（避免二次上传几百 MB 扫描件）
        it = intakes.get(intake_id)
        if it is None:
            raise HTTPException(404, "上传批次已过期，请重新选择文件")
        saved = it.saved()
        if target == "split_merge":
            # 分件合并需要「根 / 案卷目录 / 图片」结构来按案卷目录分卷；
            # 上传批次落盘根 = it.dir，传给 pipeline 后 rel/目录信息都齐全
            src_folder = str(it.dir)
    else:
        if not files:
            raise HTTPException(400, "没有文件")
        in_dir = _incoming_dir()
        saved = []
        try:
            for uf in files:
                name = _safe_name(uf.filename or "file.bin")
                dest = in_dir / name
                await _save_upload(uf, dest)
                saved.append((name, dest))
        except Exception:
            # 半途失败别留残目录
            import shutil

            shutil.rmtree(in_dir, ignore_errors=True)
            raise

    task = pipeline.create_task(target, opts, saved, source_folder=src_folder,
                                 fingerprint=fingerprint)
    return {"task_id": task.id}


@router.post("/tasks/preview")
def preview_task(payload: dict):
    """预览（dry-run）：算出将产出的分组，不写盘、不做 OCR。§3.5"""
    body = payload or {}
    target = str(body.get("target") or "")
    if target not in TARGETS:
        raise HTTPException(400, f"未知 target: {target}")
    opts = body.get("options") or {}
    if not isinstance(opts, dict):
        raise HTTPException(400, "options 必须是对象")

    src_folder = str(body.get("source_folder") or "").strip()
    iid = str(body.get("intake_id") or "").strip()
    if src_folder:
        entries, src_folder = _scan_entries(src_folder, bool(body.get("recursive", True)))
    elif iid:
        it = intakes.get(iid)
        if it is None:
            raise HTTPException(404, "上传批次已过期，请重新选择文件")
        entries = [(p.name, Path(p)) for p in it.paths]
    else:
        raise HTTPException(400, "预览需要 source_folder 或 intake_id")

    try:
        return pipeline.preview(target, opts, entries, source_folder=src_folder)
    except FileNotFoundError as e:
        raise HTTPException(400, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(400, f"预览失败：{humanize(e)}") from e


@router.get("/tasks/{tid}/log")
def task_log(tid: str):
    """导出任务运行日志（纯文本，每行 ``时间 级别 消息``）。§3.6"""
    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, "任务不存在")
    text = "\n".join(t.logs) + ("\n" if t.logs else "")
    return Response(
        content=text,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(tid + '.log')}"},
    )


# ---------------- 页流登记（Intake） ----------------

def _safe_rel(rel: str) -> str:
    """上传 rel → 安全相对路径（POSIX 分隔、禁 ``..``/盘符/绝对路径）。

    用于浏览器上传保留「案卷目录/文件名」结构：各案卷目录里的同名文件
    （``001/1.jpg`` 与 ``002/1.jpg``）落盘时不再互相覆盖。
    """
    text = str(rel or "").replace("\\", "/")
    parts = [p for p in text.split("/") if p and p not in (".", "..")]
    parts = [_safe_name(p) for p in parts]
    parts = [p for p in parts if p and p != "file.bin"]
    return "/".join(parts)


@router.post("/intake")
async def create_intake(
    files: list[UploadFile] | None = File(None),
    rels: str | None = Form(None),
):
    """上传扫描件得到页流：返回逐文件页数与总页数，供分件表实时校验。

    ``rels``：可选 JSON 字符串数组，与 ``files`` 同序，每项是该文件相对用户所选
    根目录的路径（如 ``J·JYN·5ZH3-1/001.jpg``）。给出时按相对路径落盘——这是
    「根 / 案卷目录 / 图片」树在浏览器上传模式下保住结构（同名不覆盖）的唯一途径；
    缺省时维持旧行为（全部平铺到同一目录，同名加序号）。
    """
    if not files:
        raise HTTPException(400, "没有文件")
    rel_list: list[str] | None = None
    if rels:
        try:
            parsed = json.loads(rels)
        except json.JSONDecodeError:
            raise HTTPException(400, "rels 不是合法 JSON") from None
        if not isinstance(parsed, list) or any(not isinstance(x, str) for x in parsed):
            raise HTTPException(400, "rels 必须是字符串数组")
        if len(parsed) not in (0, len(files)):
            raise HTTPException(400, "rels 与 files 数量不一致")
        rel_list = parsed or None
    in_dir = _incoming_dir()
    paths: list[Path] = []
    try:
        for i, uf in enumerate(files):
            if rel_list is not None:
                rel = _safe_rel(rel_list[i])
                dest = in_dir / rel if rel else in_dir / _safe_name(uf.filename or "file.bin")
            else:
                dest = in_dir / _safe_name(uf.filename or "file.bin")
            await _save_upload(uf, dest)
            paths.append(dest)
    except Exception as e:  # noqa: BLE001 - 上传中断：清临时目录并给中文原因
        import shutil

        shutil.rmtree(in_dir, ignore_errors=True)
        raise HTTPException(400, f"上传失败：{humanize(e)}") from e
    it = intakes.create(paths, root=in_dir)
    return it.summary()


@router.get("/intake/{iid}")
def get_intake(iid: str):
    it = intakes.get(iid)
    if it is None:
        raise HTTPException(404, "上传批次不存在或已过期")
    return it.summary()


@router.delete("/intake/{iid}")
def drop_intake(iid: str, remove_files: bool = False):
    ok = intakes.drop(iid, remove_files=remove_files)
    if not ok:
        raise HTTPException(404, "上传批次不存在")
    return {"ok": True}


@router.post("/intake/{iid}/export")
def export_intake(iid: str):
    """导出页流清单：文件名 → 页数（第 k 个文件起始页 = 前面页数之和 + 1）。

    页流顺序即上传顺序（前端可拖动），因此这里按 ``Intake.files()`` 的现有顺序累加，
    不再按文件名重排。
    """
    from ..core import report

    it = intakes.get(iid)
    if it is None:
        raise HTTPException(404, "上传批次不存在或已过期")
    rows: list[dict] = []
    cursor = 1
    for f in it.files():
        pages = max(0, int(f.get("pages") or 0))
        rows.append({
            "name": f.get("name", ""),
            "kind": f.get("kind", ""),
            "pages": pages,
            "start": cursor,
            "end": cursor + pages - 1,
            "size": f.get("size", 0),
        })
        cursor += pages
    out = _tmp_path("页流清单.xlsx")
    report.write_files_xlsx(rows, out, title="页流清单")
    return _xlsx_response(out, "页流清单.xlsx")


# ---------------- 分件表 ----------------

def _sheet_rows_of(body: dict) -> list:
    """校验并取出分件表 rows：非数组 / 元素不是对象 → 400 中文（别再 500）。"""
    rows = body.get("rows")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise HTTPException(400, "rows 必须是数组（每行一个对象）")
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise HTTPException(400, f"分件表第 {i} 行不是对象，请重新导入或填写分件表")
    return rows


def _sheet_total_of(body: dict) -> int:
    """校验 total_pages：非数字 / 负数 → 400 中文（历史缺陷：int("abc") 直接 500）。"""
    raw = body.get("total_pages")
    try:
        total = int(raw or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, f"total_pages 必须是数字，收到：{raw!r}") from None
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
        raise HTTPException(400, "volumes 必须是数组（[{name, pages}]）")
    return sheetmod.resolve_rows(
        _sheet_rows_of(body), _sheet_total_of(body), volumes=volumes
    )


@router.post("/sheet/parse")
async def sheet_parse(file: UploadFile = File(...)):
    """导入分件表 xlsx，返回规范化的行。"""
    from ..core import sheet as sheetmod

    tmp = _tmp_path(file.filename or "分件表.xlsx")
    await _save_upload(file, tmp)
    try:
        rows = sheetmod.read_sheet_xlsx(tmp)
    except Exception as e:  # noqa: BLE001 - 损坏/加密/非 xlsx 一律给中文原因
        raise HTTPException(400, f"分件表解析失败：{humanize(e)}") from e
    finally:
        tmp.unlink(missing_ok=True)
    return {"rows": rows}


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
        raise HTTPException(400, f"导出分件表失败：{humanize(e)}") from e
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
         "page_spec": "1", "title": "示例：××会议纪要", "extra": ""},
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
        raise HTTPException(404, "任务不存在")
    return t.summary()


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
        raise HTTPException(404, "任务不存在")
    rows = [
        {
            "name": fs.name,
            "kind": _file_kind(t, fs),
            "pages": fs.pages,
            "size": _file_size(t, fs),
            "status": _STATUS_CN.get(fs.status, fs.status),
            "outputs": [o["name"] for o in fs.outputs],
        }
        for fs in t.files
    ]
    filename = _safe_name(f"{tid}_清单.xlsx")
    out = _tmp_path(filename)
    report.write_files_xlsx(rows, out, title="任务清单")
    return _xlsx_response(out, filename)


@router.post("/tasks/{tid}/cancel")
def cancel_task(tid: str):
    if not pipeline.cancel(tid):
        raise HTTPException(404, "任务不存在")
    return {"ok": True}


@router.delete("/tasks/{tid}")
def delete_task(tid: str, delete_files: bool = False):
    """清理单条任务记录。delete_files=True 时连带删除输出目录与上传原件。"""
    try:
        ok = pipeline.remove(tid, delete_files=delete_files)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if not ok:
        raise HTTPException(404, "任务不存在")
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
        raise HTTPException(404, "任务不存在")
    for f in t.files:
        for o in f.outputs:
            if name is None or o["name"] == name:
                return t, f, o
    raise HTTPException(404, "未找到输出文件")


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
        raise HTTPException(404, "任务不存在")
    paths = [Path(o["path"]) for f in t.files for o in f.outputs if Path(o["path"]).exists()]
    if not paths:
        raise HTTPException(404, "没有可下载的输出")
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
        raise HTTPException(404, "文件已被清理")
    # 产物名可能带目录前缀（``<原名>/p001.png``）：下载文件名只取最后一段
    return FileResponse(p, filename=Path(o["path"]).name)


@router.get("/boxes/{tid}")
def boxes(tid: str, file: str, page: int = 0):
    t = pipeline.tasks.get(tid)
    if not t:
        raise HTTPException(404, "任务不存在")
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
        raise HTTPException(404, "文件已被清理")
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
        raise HTTPException(400, f"该输出类型不支持预览：{o['kind']}（可下载后查看）")
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - 文件被占用/损坏：给中文可操作提示
        raise HTTPException(500, f"预览失败：{humanize(e)}") from e
