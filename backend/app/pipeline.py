"""任务流水线：worker 池按件/组/文件并行，一线程一引擎；事件广播 + 指标采集。"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from . import settings
from .bus import bus
from .core import orient
from .core.scan_index import Scan
from .core import raster
from .core import readers as frame_readers
from .core import render as pdfrender
from .core import searchable
from .core.errors import humanize
from .metrics import metrics

TARGETS = (
    "split_merge",  # 档案分件合并（按分件表切片 → 逐件双层 PDF → 按案卷归档）
    "direct_merge",  # 直接合并（按图像文件夹结构 → 每个末层目录一份双层 PDF）
    "image2pdf",
    "pdf2png",
    "pdf2jpg",
    "pdf2tiff",
    "tiff2png",
    "png2tiff",
)
_MERGE_STEM = "合并文档"
_ACTIVE = ("queued", "running")
#: 每个任务在内存里保留的日志行数上限（导出日志时取末尾这些行）
MAX_LOGS = 2000
#: 允许任务判为「完成」的文件状态（skipped = 跳过合并文件）
_SKIP_OK = ("done", "skipped")
# 本流水线自建的输出子目录名：<日期>_<时间>_<任务前缀>
_TASK_OUT_RE = re.compile(r"^\d{8}_\d{6}_[0-9a-f]{6}$")
#: 判向：两个候选的原始识别分差小于它就不转（关掉 cls 后正立≈0.99 / 颠倒≈0.63）
ORIENT_MIN_SCORE_DIFF = 0.08
#: C 阶段开关：默认按卷惰性计数；显式 =0/false/off 回退 B 阶段全库页流。
_LAZY_VOLUME_ENV = "OV_LAZY_VOLUME_COUNT"
#: 失败卷类型 → 给用户看的处理建议（写失败汇总/任务提示都复用）
_VOLUME_KIND_ADVICE = {
    "short": "核对分件表声明页数与扫描件，补齐缺页后重做该卷",
    "extra": "核对是否多扫或错拼了文件，修正声明或源文件后重做该卷",
    "corrupt": "检查源文件能否正常打开，替换损坏文件后重做该卷",
    "source_changed": "源文件在校验后发生变化，确认文件已冻结后重新扫描并重做该卷",
    "binding": "按目录名重新绑定案卷，确认分件表与目录一致后重做该卷",
    "execution_error": "查看任务日志定位失败件，修复后重做该卷",
}


def _lazy_volume_enabled() -> bool:
    """逐卷惰性执行开关（独立函数便于测试 monkeypatch，避免跨用例污染环境变量）。"""
    return os.environ.get(_LAZY_VOLUME_ENV, "1").strip().lower() not in ("0", "false", "off")


def _volume_failure(
    volume_id: int,
    volume: str,
    reason: str,
    kind: str,
    *,
    declared_pages: int | None = None,
    actual_pages: int | None = None,
    stage: str = "count",
    affected_item_ids: list[str] | None = None,
    files: list[str] | None = None,
    hint: str | None = None,
) -> dict:
    """一条失败卷记录：对外字段固定，前端/失败汇总/日志共用同一份结构。

    ``hint`` 是给用户看的「下一步」（可选）：前端有它就在原因下面显示一行小字，
    失败汇总导出到「处理建议」列。``reason`` 保持「对象 + 发生了什么 + 影响」。
    """
    ids = [str(x) for x in (affected_item_ids or [])]
    return {
        "volume_id": int(volume_id),
        "volume": str(volume or f"卷{volume_id}"),
        "reason": str(reason or "未知原因"),
        "hint": str(hint if hint is not None else _VOLUME_KIND_ADVICE.get(kind, "")),
        "kind": kind,
        "declared_pages": declared_pages,
        "actual_pages": actual_pages,
        "stage": stage,
        "affected_item_ids": ids,
        "files": [str(x) for x in (files or [])],
    }


def _file_evt(t: Task, fs: "FileState") -> dict:
    """单件增量事件（``file_update``）：只带这一件的状态，不重建全量 summary。

    10000 件级别的批量里，每件都发全量 ``t.summary()`` 会构建上万次 10000 行的
    大列表（单次约 10MB 级对象），且 bus 队列（上限 2000 条）在慢消费者面前会
    驻留 GB 级引用 —— 增量事件把每条消息降到几百字节。
    """
    return {
        "task_id": t.id,
        "name": fs.name,
        "status": fs.status,
        "pages": fs.pages,
        "page_basis": fs.page_basis,
        "pages_done": fs.pages_done,
        "outputs": [o["name"] for o in fs.outputs],
        "stage_ms": {k: round(v, 1) for k, v in fs.stage_ms.items()},
        "error": fs.error,
        "hint": fs.hint,
    }


def _boxes_sidecar(out_pdf: Path, boxes: list) -> None:
    """识别高亮框落盘（``<产物目录>/_boxes/<产物名>.json``），不在内存里常驻。

    ``/api/boxes`` 按需读盘；写失败只记影响预览高亮，不影响产物本身。
    """
    if not boxes:
        return
    try:
        d = out_pdf.parent / "_boxes"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{out_pdf.name}.json").write_text(
            json.dumps(boxes, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001 - 高亮框只是预览辅助，失败不碰任务状态
        pass


def _log(t: Task, level: str, msg: str) -> None:
    """给任务追加一行日志（``HH:MM:SS 级别 消息``），超过上限保留末尾，并广播到前端。"""
    line = f"{time.strftime('%H:%M:%S')} {level.upper():7s} {msg}"
    t.logs.append(line)
    if len(t.logs) > MAX_LOGS:
        del t.logs[: len(t.logs) - MAX_LOGS]
    bus.publish("log", {"task_id": t.id, "level": level, "msg": msg})


def _is_dml_engine(eng) -> bool:
    """识别 DML 包；只依据引擎元数据，不把普通 CPU OCR 错误触发成降级。"""
    provider = str(getattr(eng, "provider", "")).strip().lower()
    pack_id = str(getattr(eng, "pack_id", "")).strip().lower()
    return provider in ("dml", "dml_gpu") or pack_id.endswith("-amd-dml")


def _is_dml_ocr_fallback_error(exc: Exception) -> bool:
    """DML OCR 调用内允许降级的故障；函数仅由 OCR 调用异常处理器调用。"""
    # RemoteEngineError explicitly marks whether the subprocess failed while running
    # OCR. Do not let a frame-decode/transport-payload allocation message bypass that
    # stage boundary via the generic allocation-text matching below.
    remote_runtime_error = getattr(exc, "remote_runtime_error", None)
    if remote_runtime_error is not None:
        return bool(remote_runtime_error)
    message = f"{type(exc).__name__}: {exc}".lower().replace("_", " ").replace("-", " ")
    allocation_terms = (
        "bad allocation", "bad alloc", "out of memory", "memory allocation",
        "allocation failed", "allocation failure", "alloc failed",
        "failed to allocate", "unable to allocate", "cannot allocate",
        "could not allocate", "resource exhausted", "resources exhausted",
        "resource exhaustion", "insufficient memory", "not enough memory",
    )
    return (
        isinstance(exc, (MemoryError, UnicodeDecodeError))
        or any(term in message for term in allocation_terms)
        or bool(getattr(exc, "remote_runtime_error", False))
    )


def _exception_summary(exc: Exception, limit: int = 240) -> str:
    """适合普通任务日志的单行异常摘要，不包含远程 traceback。"""
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _print_trace_exc() -> None:
    """把当前异常堆栈打到 stderr，但**绝不允许它反过来影响任务**。

    受限环境（服务方式启动、stdout/stderr 管道被关闭、日志句柄失效）里
    ``traceback.print_exc()`` 自己会抛 ``OSError [Errno 22]``/``ValueError``；
    那会把真正的中文失败原因覆盖成「读写文件失败」，用户反而看不到原因。
    """
    try:
        traceback.print_exc()
    except Exception:  # noqa: BLE001 - 打印堆栈失败不影响任务错误处理
        pass


def _out_status(path: Path, options: dict) -> str:
    """预览用：目标文件已存在时给 skip / overwrite，否则 new。"""
    if not path.exists():
        return "new"
    if bool(options.get("overwrite", False)):
        return "overwrite"
    return "skip" if bool(options.get("skip_existing", True)) else "new"


#: 输出格式 → (是否做 OCR, 扩展名)；缺省 searchable 保持旧行为。
#: 见 docs/对标与对齐/操作流对齐-云鼎兰台.md §6.0。
_OUTPUT_FORMATS: dict[str, tuple[bool, str]] = {
    "searchable": (True, ".pdf"),  # 双层 PDF：图像层 + 不可见文本层
    "pdf": (False, ".pdf"),        # 普通 PDF：只有图像层（跳过 OCR）
    "tif": (False, ".tif"),        # 多页 TIF：全黑白 G4、否则 LZW（跳过 OCR）
}


def _output_format(options: dict) -> tuple[str, bool, str]:
    """规范化 ``options["output_format"]`` → ``(格式, 是否做 OCR, 扩展名)``。"""
    fmt = str(options.get("output_format") or "searchable").strip().lower()
    if fmt not in _OUTPUT_FORMATS:
        fmt = "searchable"
    needs_ocr, ext = _OUTPUT_FORMATS[fmt]
    return fmt, needs_ocr, ext


#: 目标允许的产物格式（分件/直接合并支持 TIF；图像→PDF 只有两种 PDF）
_FORMATS_BY_TARGET: dict[str, tuple[str, ...]] = {
    "split_merge": ("searchable", "pdf", "tif"),
    "direct_merge": ("searchable", "pdf", "tif"),
    "image2pdf": ("searchable", "pdf"),
}


def _opt_int(options: dict, key: str, label: str, lo: int, hi: int) -> None:
    """校验整型选项：非数字 / 超范围都转成中文 ValueError（路由层 → 400）。

    文案只写「对象 + 收到什么 + 允许范围」；「本次没有创建任务 + 怎么改」由
    路由层的 ``_task_options_error_detail`` 统一补，同一原因不重复说两遍。
    """
    if key not in options or options[key] is None:
        return
    raw = options[key]
    if isinstance(raw, bool):  # JSON true/false 不当数字用
        raise ValueError(f"{label} 必须是数字，不能是布尔值")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label} 必须是 {lo}–{hi} 之间的数字（收到：{raw!r}）") from None
    if val < lo or val > hi:
        raise ValueError(f"{label} 应在 {lo}–{hi} 之间（收到：{val}）")


def validate_options(target: str, options: dict) -> dict:
    """建任务 / 预览前的选项校验（中文报错，供路由层转 HTTP 400）。

    **只校验不改值**：合法选项原样返回，避免影响已有调用方与测试。
    历史行为：非法 ``dpi`` 会等到任务开跑才在 worker 里抛 ``ValueError``，
    前端只看到「任务失败」且错误是英文堆栈；这里在收文件/落盘之前就拦掉。
    """
    if not isinstance(options, dict):
        raise ValueError("任务选项必须是 JSON 对象")
    opts = options

    _opt_int(opts, "dpi", "DPI", 72, 600)
    _opt_int(opts, "jpeg_quality", "JPEG 质量", 50, 95)
    _opt_int(opts, "rotate_deg", "旋转角度", 0, 270)
    raw_deg = opts.get("rotate_deg")
    if raw_deg is not None and str(raw_deg).strip() not in ("0", "90", "180", "270"):
        raise ValueError("旋转角度只能是 0 / 90 / 180 / 270 度")

    if "output_format" in opts and opts["output_format"] is not None:
        fmt = str(opts["output_format"]).strip().lower()
        allowed = _FORMATS_BY_TARGET.get(target)
        if allowed and fmt not in allowed:
            labels = {"searchable": "双层PDF（可搜索）", "pdf": "普通PDF（仅图像）", "tif": "多页TIF"}
            allow_text = " / ".join(labels.get(x, x) for x in allowed)
            raise ValueError(f"当前选择的输出格式不受支持（本方向可选：{allow_text}）")

    if "layout" in opts and opts["layout"] is not None:
        if str(opts["layout"]) not in ("by_volume", "flat"):
            raise ValueError(f"布局只能是按案卷或平铺（收到：{opts['layout']!r}）")

    if "page_sep" in opts and opts["page_sep"] is not None:
        if not isinstance(opts["page_sep"], str) or not opts["page_sep"].strip():
            raise ValueError("终止页号分隔符不能为空（默认用 - 分隔起止页）")

    if "name_pattern" in opts and opts["name_pattern"] is not None:
        pattern = opts["name_pattern"]
        if not isinstance(pattern, str):
            raise ValueError("命名模板必须是文本，例如 {file_no}_{title}")
        if "/" in pattern or "\\" in pattern:
            raise ValueError("命名模板中不能包含路径分隔符（\\ 或 /）")

    if "rows" in opts and opts["rows"] is not None:
        rows = opts["rows"]
        if not isinstance(rows, list):
            raise ValueError("分件表的行列表必须是数组（每行一个对象）")
        for i, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ValueError(f"分件表第 {i} 行不是对象，应是一行分件记录")

    if "columns" in opts and opts["columns"] is not None:
        cols = opts["columns"]
        if not isinstance(cols, dict):
            raise ValueError("分件表列位置设置必须是对象（例如 {\"volume_no\": 1}）")
        for key, label in (
            ("volume_no", "案卷级档号列"),
            ("file_no", "文件级档号列"),
            ("page_spec", "页号列"),
            ("title", "题名列"),
            ("extra", "自定义列"),
        ):
            if key not in cols or cols[key] is None:
                continue
            if isinstance(cols[key], bool):
                raise ValueError(f"分件表{label}必须是数字（0 表示自动识别），收到：{cols[key]!r}")
            try:
                int(cols[key])
            except (TypeError, ValueError):
                raise ValueError(f"分件表{label}必须是数字（0 表示自动识别），收到：{cols[key]!r}") from None

    if "excel" in opts and opts["excel"] is not None:
        excel = opts["excel"]
        if not isinstance(excel, str):
            raise ValueError("Excel 分件表路径必须是文本")
        if excel.strip() and Path(excel.strip()).suffix.lower() not in (".xlsx", ".xls"):
            raise ValueError("Excel 分件表必须是 .xlsx 或 .xls 文件")

    if "output_dir" in opts and opts["output_dir"] is not None:
        out = opts["output_dir"]
        if not isinstance(out, str):
            raise ValueError("输出目录必须是路径文本")
        if out.strip() and any(ch in out for ch in "\x00"):
            raise ValueError("输出目录包含无法识别的字符（如 \\x00）")

    return opts



def _rel_dir(d: Path, root: Path | None) -> str:
    """目录相对 ``root`` 的路径文本；不在其下返回空串（= 平铺）。"""
    if root is None:
        return ""
    try:
        rel = d.relative_to(root)
    except ValueError:
        return ""
    text = str(rel)
    return "" if text == "." else text


def _page_count(path: Path) -> int:
    """只数页（规划/预览用），不解码像素。"""
    from .core import archive

    return archive.page_count(path)


def _declared_for(entries, source_root, options):
    from .core.declared import enabled, directories_for, derive_declared_volumes
    if not enabled() or options.get("page_policy") != "volume_lazy":
        return None
    if options.get("_declared_plan") is not None:
        return options["_declared_plan"]
    return derive_declared_volumes(load_sheet_rows(options),
                                   directories_for(entries, source_root), "volume")


def _counts_for(entries: list[tuple[str, Path]],
                counts: Mapping[str, int] | None) -> int:
    """entries 的总页数：优先任务快照（``counts``：绝对路径文本 → 页数），
    缺项才现场数页。**页数的唯一计数入口是快照构建处**（路由层扫描/复核），
    规划阶段原则上不再读盘；未传快照的旧调用方保持旧 fallback。"""
    total = 0
    for _name, p in entries:
        v = counts.get(str(p)) if counts is not None else None
        total += v if v is not None else _page_count(p)
    return total


def plan_direct_groups(
    entries: list[tuple[str, Path]],
    source_root: Path | None,
    options: dict,
    out_root: Path,
    counts: Mapping[str, int] | None = None,
    declared: dict | None = None,
) -> list[dict]:
    """规划直接合并分组（预览与真跑共用，保证两者一致）。

    落盘规则见 docs/对标与对齐/操作流对齐-云鼎兰台.md §6.1：**保留父级相对路径，末层目录名
    直接当文件名**（不再套一层同名文件夹）。

    - 源 ``A/项目01/001-002-0001/*.png``（source_root=A）→ ``out/项目01/001-002-0001.pdf``
    - 源 ``A/001-002-0001/*.png`` → ``out/001-002-0001.pdf``
    - 文件直接放在 source_root 下（rel 为空）→ 名字取 source_root 目录名，落 out 根
    - ``prefix_folders`` → 名字 = 相对路径各级目录名用 ``connect_char`` 拼接，位置不变
    - ``keep_structure=false`` → 全部平铺到 out 根

    ``counts``：可选的任务快照（绝对路径文本 → 页数），传了就不再逐文件数页。
    """
    from .core import catalog
    from .core.declared import enabled
    if not enabled():
        declared = None
    lazy = enabled() and options.get("page_policy") == "volume_lazy"

    keep_structure = bool(options.get("keep_structure", True))
    prefix_folders = bool(options.get("prefix_folders", False))
    connect = str(options.get("connect_char") or "_")
    _fmt, _needs_ocr, ext = _output_format(options)

    buckets: dict[str, list[tuple[str, Path]]] = {}
    for name, p in entries:
        buckets.setdefault(str(p.parent), []).append((name, p))

    groups: list[dict] = []
    for dir_str, items in buckets.items():
        d = Path(dir_str)
        rel = _rel_dir(d, source_root)
        parts = [x for x in rel.replace("\\", "/").split("/") if x]
        if prefix_folders:
            stem = connect.join(parts) if parts else d.name
        else:
            stem = parts[-1] if parts else d.name
        name = catalog.safe_filename(stem or d.name or "合并文档")
        # 父级相对路径：末层目录已被同名文件取代，只保留它上面的层级
        parent = out_root
        if keep_structure and len(parts) > 1:
            parent = out_root.joinpath(*parts[:-1])
        groups.append({
            "name": name,
            "dir": d,
            "rel": rel,
            "parent": "" if parent == out_root else str(Path(*parts[:-1])),
            "items": items,
            "pages": (next((v.get("declared_pages") for v in declared["volumes"]
                            if v.get("dir") == d.name), None) if declared is not None
                      else (None if lazy else _counts_for(items, counts))),
            "out_path": parent / f"{name}{ext}",
        })
    return groups


def load_sheet_rows(options: dict) -> list[dict]:
    """取分件表行：``options["rows"]`` 优先，为空时才读 ``options["excel"]``（xlsx 路径）。

    桌面模式的分件表路径由原生对话框选，只能服务端读盘；浏览器模式与行内编辑走
    ``rows``。``columns``（1 基列号）对 excel 读出的行同样生效；文件不存在抛
    ``FileNotFoundError``（任务失败并在 ``Task.logs`` 留明确错误，不 500 崩）。

    ``page_sep``（StopPageChar）不是 ``-`` 时，先把页号文本里的分隔符统一成 ``-``，
    再交给 ``sheet.resolve_rows`` 解析。
    """
    from .core import sheet

    excel = str(options.get("excel") or options.get("sheet_path") or "").strip()
    rows = [dict(r) for r in (options.get("rows") or []) if isinstance(r, dict)]
    if not rows and excel:
        # 桌面模式：分件表路径由原生对话框选，只能服务端读盘；columns 列号同样生效
        columns = options.get("columns") if isinstance(options.get("columns"), dict) else None
        path = Path(excel)
        if not path.is_file():
            raise FileNotFoundError(f"分件表不存在：{path}")
        rows = sheet.read_sheet_xlsx(path, columns=columns)
    sep = str(options.get("page_sep") or "").strip()
    if sep and sep not in "-–—~至到":
        for r in rows:
            r["page_spec"] = str(r.get("page_spec") or "").replace(sep, "-")
    return rows


def _sheet_volume_groups(rows_raw: list[dict]) -> list[tuple[str, int, int]]:
    """分件表按「连续相同 volume_no」切卷 → ``[(案卷级档号, 表引用最大页, 行数)]``。

    「表引用最大页」取显式区间终点与单值起始页的最大值（单值行的终点要靠本卷
    页数推，不能参与对账，否则会把旧算法的猜测当成真需求）。
    """
    from .core import sheet

    groups: list[list] = []
    for row in rows_raw or []:
        vol = str(row.get("volume_no") or "").strip()
        start, end = sheet.parse_page_spec(row.get("page_spec"))
        need = max(int(start or 0), int(end or 0))
        if groups and groups[-1][0] == vol:
            groups[-1][1] = max(groups[-1][1], need)
            groups[-1][2] += 1
        else:
            groups.append([vol, need, 1])
    return [(str(g[0]), int(g[1]), int(g[2])) for g in groups]


def plan_split(
    entries: list[tuple[str, Path]],
    options: dict,
    out_root: Path,
    total_pages: int,
    source_root: Path | None = None,
    counts: Mapping[str, int] | None = None,
    declared: dict | None = None,
) -> dict:
    """规划分件合并（预览与真跑共用）：分件表行 → 件；扩展名随 output_format。

    「根 / 案卷目录 / 图片」树（每个文件都在一级子目录里）且分件表是**卷内页码**
    时，按目录分卷：每卷页数以目录实际页数为权威，页号在**本卷目录内**切片，
    并逐卷对账（目录页数 < 表引用页 → error，任务 fail-closed；卷尾多出的页只 warn）。

    ``counts``：可选任务快照（绝对路径文本 → 页数），传给卷流构建，避免再读盘数页。

    返回 ``{groups, rows, resolved, mode, volumes, warnings, volume_plan}``；
    ``plan_split_groups`` 是只取 ``groups`` 的兼容包装。
    """
    from .core import catalog, sheet
    from .core import volumes as volumes_mod

    rows_raw = load_sheet_rows(options)
    if not rows_raw:
        raise ValueError("分件表为空：请先导入或填写分件表")

    from .core.declared import enabled
    declared = (declared or _declared_for(entries, source_root, options)) if enabled() else None
    volume_plan = None
    volume_warnings = []
    if declared is not None:
        if not declared["ok"]:
            validation = sheet.resolve_rows(rows_raw, 0, mode="volume", declared=declared)
            problems = sheet.validation_problems(validation, rows_raw)
            details = "；".join(p["message"] for p in problems[:3]) or "请核对案卷级档号、页号连续性和目录绑定"
            raise ValueError(f"分件表校验未通过，本次没有生成结果。{details} 请修正后重试。")
        streams = volumes_mod.build_volume_streams(entries, source_root, counts={}, count_missing=False)
        if not streams:
            raise ValueError("声明规划需要案卷子目录")
        by_name = {stream.name: stream for stream in streams}
        bindings = {}
        for v in declared["volumes"]:
            stream = by_name[v["dir"]]
            stream.pages = v["declared_pages"]
            bindings[v["name"]] = volumes_mod.VolumeBinding(v["name"], stream,
                v["declared_pages"], matched_by=v["binding"])
        volume_plan = volumes_mod.VolumePlan(streams, bindings, volumes=declared["volumes"],
                                            total_pages=sum(v["declared_pages"] for v in declared["volumes"]))
        resolved = sheet.resolve_rows(rows_raw, 0, mode="volume", declared=declared)
        if counts and all(counts.get(str(p), 0) > 0 for _n, p in entries):
            # B 阶段执行仍走现有全库页流，必须使用实测坐标；C 阶段改逐卷激活。
            names = {v["dir"]: v["name"] for v in declared["volumes"]}
            actual_spans = []
            for stream in streams:
                actual = sum(counts[str(p)] for _n, p in stream.entries)
                binding = next((v for v in declared["volumes"] if v["dir"] == stream.name), None)
                if binding and actual != binding["declared_pages"]:
                    raise ValueError(f"案卷 {binding['name']} 声明 {binding['declared_pages']} 页，实测 {actual} 页，已隔离")
                actual_spans.append({"name": names.get(stream.name, stream.name), "pages": actual})
            resolved = sheet.resolve_rows(rows_raw, sum(v["pages"] for v in actual_spans),
                                          mode="volume", volumes=actual_spans)

    else:
        # 先判定页号模式（只看表）：卷内页码 → 再尝试按目录分卷
        first = sheet.resolve_rows(rows_raw, total_pages)
        volume_plan = None
        volume_list: list[dict] | None = None
        volume_warnings: list[str] = []
        if first["mode"] == sheet.MODE_VOLUME:
            streams = volumes_mod.build_volume_streams(entries, source_root, counts=counts)
            if streams:
                volume_plan = volumes_mod.bind_volumes(
                    _sheet_volume_groups(rows_raw), streams
                )
                volume_list = [
                    {"name": s.name, "pages": s.pages} for s in volume_plan.streams
                ]
                volume_warnings.extend(volume_plan.warnings)
                if volume_plan.errors:
                    raise ValueError(
                        "分件表与案卷目录对不上：" + "；".join(volume_plan.errors[:5])
                        + ("…" if len(volume_plan.errors) > 5 else "")
                    )

        resolved = sheet.resolve_rows(
            rows_raw,
            volume_plan.total_pages if volume_plan is not None else total_pages,
            mode=first["mode"],
            volumes=volume_list,
        )
    rows = [sheet.SheetRow.from_dict(r) for r in resolved["rows"]]

    pattern = str(options.get("name_pattern") or catalog.DEFAULT_NAME_PATTERN)
    layout = str(options.get("layout") or "by_volume")
    if not bool(options.get("keep_structure", True)):
        layout = "flat"
    prefix_folders = bool(options.get("prefix_folders", False))
    connect = str(options.get("connect_char") or "_")
    _fmt, _needs_ocr, ext = _output_format(options)

    groups: list[dict] = []
    for row in rows:
        stem = catalog.render_name(pattern, row)
        if prefix_folders and row.volume_no:
            stem = f"{catalog.safe_filename(row.volume_no)}{connect}{stem}"
        sub = out_root / catalog.safe_filename(row.volume_no) if (
            layout == "by_volume" and row.volume_no
        ) else out_root
        groups.append({
            "name": stem,
            "volume_no": row.volume_no,
            "file_no": row.file_no,
            "title": row.title,
            "start": row.start,
            "end": row.end,
            "g_start": row.g_start,
            "g_end": row.g_end,
            "pages": max(0, row.pages),
            "out_path": sub / f"{stem}{ext}",
            "issues": list(row.issues),
            "page_basis": resolved.get("page_basis", "measured"),
        })
    return {
        "groups": groups,
        "rows": rows,
        "resolved": resolved,
        "mode": resolved["mode"],
        "volumes": resolved.get("volumes") or [],
        "warnings": list(resolved.get("warnings") or []) + volume_warnings,
        "volume_plan": volume_plan,
        "declared": declared,
        "provisional": declared is not None,
        "declared_total_pages": resolved.get("declared_total_pages"),
    }


def plan_split_groups(
    entries: list[tuple[str, Path]],
    options: dict,
    out_root: Path,
    total_pages: int,
    source_root: Path | None = None,
) -> list[dict]:
    """规划分件合并的输出（兼容包装：只返回件列表；预览/真跑用 ``plan_split``）。"""
    return plan_split(entries, options, out_root, total_pages, source_root)["groups"]


#: 通用转换方向 → 产物扩展名（png2tiff → .tiff）；见 plan_convert_groups。
_CONVERT_EXT: dict[str, str] = {
    "image2pdf": ".pdf",
    "pdf2png": ".png",
    "pdf2jpg": ".jpg",
    "pdf2tiff": ".tiff",
    "tiff2png": ".png",
    "png2tiff": ".tiff",
}
#: 逐页出图的方向：多页源可打成一个 ``<stem>.<ext>.zip``（``zip_output`` 选项）
_CONVERT_ZIP_DIRS = ("pdf2png", "pdf2jpg", "tiff2png")


def _zip_output(options: dict) -> bool:
    """逐页出图是否打 zip：默认 False = 一个源文件一个同名文件夹（``<stem>/p001.<ext>``）。"""
    return bool(options.get("zip_output", False))


def _page_dir(out_dir: Path, stem: str) -> Path:
    """逐页出图的产物文件夹：一个源文件一个同名文件夹（1.2.0 起的默认落盘方式）。

    与分件合并「一件/一卷一个名字、不再套文件名前缀」对称：``<输出目录>/<原名>/
    p001.png``、``p002.png``…，而不是把原名拼成每页文件的前缀。
    """
    d = out_dir / stem
    d.mkdir(parents=True, exist_ok=True)
    return d


def _convert_out_dir(
    out_root: Path, rel: str, options: dict
) -> Path:
    """通用转换的落盘目录：``out/<源相对目录>``；``keep_structure=false`` 时平铺。"""
    if not rel or not bool(options.get("keep_structure", True)):
        return out_root
    parts = [x for x in rel.replace("\\", "/").split("/") if x]
    return out_root.joinpath(*parts) if parts else out_root


def _convert_out_path(
    target: str, out_root: Path, rel: str, stem: str, pages: int, options: dict
) -> Path:
    """单个输入的产物路径（预览、跳过判定、真跑共用同一套命名）。

    逐页出图方向（``_CONVERT_ZIP_DIRS``）：

    - ``zip_output=True``：多页源出 ``<stem>.<ext>.zip``（单页源仍是一张 ``<stem>.<ext>``）；
    - 默认（False）：每个源文件一个同名文件夹，取第一页 ``<stem>/p001.<ext>`` 作代表路径
      （预览显示与跳过判定用）。
    """
    ext = _CONVERT_EXT.get(target, "")
    base = _convert_out_dir(out_root, rel, options)
    if target in _CONVERT_ZIP_DIRS:
        if _zip_output(options):
            if pages > 1:
                return base / f"{stem}{ext}.zip"
            return base / f"{stem}{ext}"
        return base / stem / f"p001{ext}"
    return base / f"{stem}{ext}"


def plan_convert_groups(
    target: str,
    entries: list[tuple[str, Path]],
    options: dict,
    out_root: Path,
    source_root: Path | None = None,
    counts: Mapping[str, int] | None = None,
) -> list[dict]:
    """规划通用转换的产物（预览与真跑共用，§6.1）。

    落盘规则：``out/<源相对目录>/<原文件名>.<新扩展名>`` —— 目录与文件名都保持原样，
    只换扩展名；``keep_structure=false`` 时全部平铺到 out 根。逐页出图方向（PDF→PNG/JPG、
    多页 TIFF→PNG）：默认一个源文件一个同名文件夹 ``<原文件名>/p001.<ext>``…（不再是
    ``<原文件名>_p001.<ext>`` 这种「文件名当前缀」）；``zip_output=True`` 多页源打成一个
    ``<原文件名>.<ext>.zip``（内含 ``<原文件名>/p001.<ext>``…），单页源仍是一张
    ``<原文件名>.<ext>``。``image2pdf + merge`` 是整批合成一份，名字取源目录名

    ``counts``：可选的任务快照（绝对路径文本 → 页数），传了就不再逐文件数页。
    """
    if target == "image2pdf" and bool(options.get("merge")):
        from .core import catalog

        name = catalog.safe_filename(source_root.name) if source_root is not None else ""
        name = name or _MERGE_STEM
        pages = _counts_for(entries, counts)
        return [{
            "name": name,
            "stem": name,
            "rel": "",
            "pages": pages,
            "files": len(entries),
            "out_path": out_root / f"{name}.pdf",
        }]

    # stem 去重与 _run_task 同规则：键 = (有效相对目录, 原名)。
    # keep_structure=false 时全部平铺，不同目录的同名文件必须在这里就分到 _2，
    # 否则会互相覆盖（预览与真跑都靠这条键）。
    keep = bool(options.get("keep_structure", True))
    seen: dict[tuple[str, str], int] = {}
    groups: list[dict] = []
    for name, p in entries:
        rel_raw = _rel_dir(p.parent, source_root)
        rel = rel_raw if keep else ""
        stem = p.stem
        key = (rel, stem)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            stem = f"{stem}_{seen[key]}"
        v = counts.get(str(p)) if counts is not None else None
        pages = v if v is not None else _page_count(p)
        groups.append({
            "name": name,
            "stem": stem,
            "rel": rel,
            "pages": pages,
            "files": 1,
            "out_path": _convert_out_path(target, out_root, rel, stem, pages, options),
        })
    return groups


def _natural_key(s: str) -> list:
    """文件名自然排序：1,2,10 不会变成 1,10,2。"""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


class _Cancelled(Exception):
    """页流生成器在「件中途取消」时抛出的内部控制流异常（不走常规错误路径）。"""


def _raise_if_cancelled(t: "Task") -> None:
    if t.cancelled:
        raise _Cancelled()


def _assemble_output_stream(
    pages,
    dpi: int,
    quality: int,
    out_path: Path,
    *,
    title: str = "",
    need_ocr: bool = True,
    cancel_check=None,
) -> int:
    """按 ``output_format`` 流式组装产物：``pages`` 逐页产出 ``(帧, 行, 角度)``。

    组装器边要页边写页，任何时刻只驻留一页像素 + 一页编码字节（方案 A）；
    返回写入页数。中途取消（``_Cancelled``）不产出文件 —— 流式写走 ``.part``
    临时文件，原子替换发生在全部页写完之后。
    """
    from .core import raster, searchable

    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if need_ocr:
        searchable.build_searchable_pdf_iter(
            pages, dpi, quality, out_path,
            meta={"title": title or out_path.stem, "producer": "ov-pdf-convert"},
            cancel_check=cancel_check,
        )
        return 0  # 页数由调用方统计（生成器计数），此处仅兼容签名
    if suffix in (".tif", ".tiff"):
        return raster.save_tiff_stream((fr for fr, _l, _d in pages), out_path, dpi)
    searchable.build_image_pdf_iter(
        ((fr, _d) for fr, _l, _d in pages), dpi, quality, out_path,
        meta={"title": title or out_path.stem, "producer": "ov-pdf-convert"},
        cancel_check=cancel_check,
    )
    return 0


#: 跨任务输出路径预占：两个任务同时写同一目标名时，后到者改用 _2/_3
_GLOBAL_CLAIM_LOCK = threading.Lock()
_GLOBAL_CLAIMS: set[str] = set()


def _claim_path(claimed: set[str], target: Path) -> None:
    claimed.add(str(target).lower())


def _path_taken(claimed: set[str], target: Path) -> bool:
    return str(target).lower() in claimed


def _unique_claimed(target: Path, claimed: set[str]) -> Path:
    """给一个「基准名已被占用」的目标找空闲的 `_2/_3…` 名字并登记。

    :func:`app.core.archive.unique_path` 只看磁盘；件级并行预解析时同批前面的
    件还没落盘，必须叠加内存占用表，否则两件会拿到同一路径互踩。
    """
    stem, suffix, parent = target.stem, target.suffix, target.parent
    for i in range(2, 1000):
        cand = parent / f"{stem}_{i}{suffix}"
        if not _path_taken(claimed, cand) and not cand.exists():
            _claim_path(claimed, cand)
            return cand
    raise ValueError(
        f"同名产物过多，无法为 {target.name} 找到可用文件名（已试到 _{999}）"
    )


def _dedup_target(target: Path, claimed: set[str]) -> Path:
    """挑一个不与「盘上已存在 / 本次运行已占用」冲突的名字并登记。"""
    if not _path_taken(claimed, target) and not target.exists():
        _claim_path(claimed, target)
        return target
    return _unique_claimed(target, claimed)


class _WorkerStreams:
    """件级并行的线程专属页流：每个 worker 一个 PageStream（句柄不跨线程共享）。

    页数计数（counts）由主线程数好后共享 —— 否则每个 worker 初始化时都要把
    全部文件开一遍数页数，万件级批量下是纯重复成本。
    """

    def __init__(self, paths: list[Path], dpi: int, counts: list[int]) -> None:
        self._paths = list(paths)
        self._dpi = dpi
        self._counts = list(counts)
        self._lk = threading.Lock()
        self._map: dict[int, object] = {}

    def get(self):
        from .core import archive

        ident = threading.get_ident()
        with self._lk:
            stream = self._map.get(ident)
            if stream is None:
                stream = archive.PageStream(self._paths, self._dpi, counts=self._counts)
                self._map[ident] = stream
            return stream

    def close(self) -> None:
        with self._lk:
            streams = list(self._map.values())
            self._map.clear()
        for s in streams:
            try:
                s.close()
            except Exception:  # noqa: BLE001 - 收尾关不掉不该炸任务
                pass


class _VolumeFrameCursor:
    """把单读者顺序帧流包装成「按卷内 1 基页号取帧」。

    HDD 单读者路径按件页号顺序消费；件与件之间允许空洞（跳过未引用页），
    但已经越过的页不能回头取。跨文件边界由读者按路径顺序自然衔接。
    """

    def __init__(self, frames) -> None:
        self._it = iter(frames)
        self._next_page = 1

    def frame(self, page1: int) -> object:
        if page1 < self._next_page:
            raise ValueError(
                f"单读者页序回退：已经读到第 {self._next_page} 页，又请求第 {page1} 页"
            )
        while self._next_page < page1:
            try:
                _path, _index, frame = next(self._it)
            except StopIteration as exc:
                raise ValueError(
                    f"单读者提前结束：缺少第 {self._next_page} 页"
                ) from exc
            frame.close()
            self._next_page += 1
        try:
            _path, _index, frame = next(self._it)
        except StopIteration as exc:
            raise ValueError(f"单读者提前结束：缺少第 {page1} 页") from exc
        self._next_page = page1 + 1
        return frame


class _StageMs(dict):
    """逐阶段耗时小字典：写加锁、读拿快照。

    任务在多个 worker 里跑，`/api/tasks` 每 0.5 秒就读一次 summary；直接迭代一个
    正在被 worker 写入的 dict 会抛 `RuntimeError: dictionary changed size during
    iteration`（1015 文件的批处理上必现）。这里把读操作改成快照即可。
    """

    def __init__(self) -> None:
        super().__init__()
        self._lk = threading.Lock()

    def __setitem__(self, key, value) -> None:  # type: ignore[override]
        with self._lk:
            super().__setitem__(key, value)

    def items(self):  # type: ignore[override]
        with self._lk:
            return list(super().items())

    def get(self, key, default=None):  # type: ignore[override]
        with self._lk:
            return super().get(key, default)


@dataclass
class FileState:
    name: str
    status: str = "pending"  # pending|running|done|error|cancelled
    pages: int = 0
    pages_done: int = 0
    stage_ms: dict = field(default_factory=_StageMs)
    outputs: list = field(default_factory=list)  # {name, path, kind}
    error: str = ""
    hint: str = ""  # 失败时的「下一步」建议（可选；前端在 error 下显示第二行小字）
    size: int = 0  # 源文件字节数（create_task 由任务快照传入，规划/复核不再读盘）
    page_basis: str = "measured"
    rel: str = ""  # 源相对目录（与 Task.rel 同源，随文件状态走，便于逐文件呈现）


@dataclass
class Task:
    id: str
    target: str
    options: dict
    paths: dict = field(default_factory=dict)  # filename -> src path
    files: list = field(default_factory=list)
    engine_name: str = ""
    status: str = "queued"  # queued|running|done|error|cancelled
    created: float = field(default_factory=time.time)
    finished: float = 0.0
    error: str = ""
    hint: str = ""  # 任务级失败时的「下一步」建议（可选；error 仍是字符串，兼容旧前端）
    cancelled: bool = False
    boxes: dict = field(default_factory=dict)  # filename -> [{page,x0..y1,text,score}]
    stems: dict = field(default_factory=dict)  # filename -> 输出去重 stem
    out_dir: str = ""  # 结果落盘目录（用户可见的输出文件夹）
    archive: dict | None = None  # 分件合并统计 {volumes, items, pages, skipped}
    source_folder: str = ""  # 路径式输入的原图像文件夹（不复制、不删除）
    rel: dict = field(default_factory=dict)  # 任务内文件名 -> 源相对目录（""=源根）
    logs: list = field(default_factory=list)  # "HH:MM:SS 级别 消息"，上限 MAX_LOGS
    fingerprint: str = ""  # 提交幂等指纹（target+源标识+原始 options），仅排队/运行中去重用
    out_root: str = ""  # 提交时刻固化的输出根目录：排队期间改配置不影响本任务落盘位置
    volumes: list = field(default_factory=list)  # 按卷执行状态（C 阶段逐卷对账）
    volume_failures: list = field(default_factory=list)  # 失败卷汇总（见设计 §2.3）
    result: str = ""  # success|partial|failed（取消仍看 status=cancelled）
    storage: dict = field(default_factory=dict)  # 介质画像 {kind,seek_penalty,source}
    readers: dict = field(default_factory=dict)  # {mode:"single"|"parallel",concurrency:N}
    claimed: list = field(default_factory=list)  # 跨任务预占的输出路径（AUD-06 同目标）
    scan_index: Scan | None = None
    # Appended to preserve the positional constructor order of existing Task fields.
    ocr_fallback_count: int = 0  # 当前任务中降级到 CPU 的线程引擎数
    ocr_fallback: bool = False
    ocr_fallback_reason: str = ""
    _ocr_fallback_lock: threading.Lock = field(
        default_factory=threading.Lock, repr=False, compare=False
    )

    def summary(self, include_failures: bool = False) -> dict:
        return {
            "id": self.id,
            "target": self.target,
            "status": self.status,
            "engine": self.engine_name or metrics.engine,
            "ocr_fallback": self.ocr_fallback,
            "ocr_fallback_count": self.ocr_fallback_count,
            "ocr_fallback_reason": self.ocr_fallback_reason,
            "files": [
                {
                    "name": f.name,
                    "status": f.status,
                    "pages": f.pages,
                    "page_basis": f.page_basis,
                    "pages_done": f.pages_done,
                    "outputs": [o["name"] for o in f.outputs],
                    "stage_ms": {k: round(v, 1) for k, v in f.stage_ms.items()},
                    "error": f.error,
                    "hint": f.hint,
                }
                for f in self.files
            ],
            "pages_done": sum(f.pages_done for f in self.files),
            "pages_total": sum(f.pages for f in self.files),
            "created": self.created,
            "finished": self.finished,
            "error": self.error,
            "hint": self.hint,
            "out_dir": self.out_dir,
            "archive": self.archive,
            "logs": len(self.logs),  # 只给条数，完整日志走 /api/tasks/{tid}/log
            "source_folder": self.source_folder,
            "result": self.result,
            "storage": dict(self.storage),
            "readers": dict(self.readers),
            "volume_failure_count": len(self.volume_failures),
            # 列表只给计数；任务详情显式 include_failures=True 才带完整结构
            "volume_failures": list(self.volume_failures) if include_failures else [],
        }


def task_fingerprint(target: str, source_key: str, options: dict) -> str:
    """提交幂等指纹：target + 源标识（source_folder）+ 原始 options。

    `options` 用**提交进来的原始 dict**（校验/规范化之前），按排序键序列化 ——
    键序不同、值相同也算同一份提交。源标识为空时返回空串：空指纹不参与去重，
    避免把「不同来源的同名批次」误判成重复提交。
    """
    if not source_key:
        return ""
    try:
        payload = json.dumps(options if isinstance(options, dict) else {},
                             sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return ""
    return f"{target}|{source_key}|{payload}"


class Pipeline:
    """任务编排：orch 池跑任务生命周期，worker 池按件/组/文件并行干活。

    并行度 = `settings.get_workers()`（默认 4，界面可调）；空闲时改设置即换池，
    任务进行中沿用旧池。**一线程一引擎**：每个 worker 线程自己的 OCR 引擎实例
    （DML/ONNX 会话不可并发共享，rapidocr 参数也是实例态），绝不加锁共享。
    """

    def __init__(self) -> None:
        self.orch = ThreadPoolExecutor(max_workers=3, thread_name_prefix="orch")
        self._pool: ThreadPoolExecutor | None = None
        self._pool_size = 0
        self._pool_lock = threading.Lock()
        # 提交线程并发时，最终查重与登记必须原子完成；不复用工作池/引擎锁。
        self._submission_lock = threading.Lock()
        self._active = 0  # 进行中任务数：换池只允许在 0 时发生
        self._engines: dict[int, object] = {}  # 线程 ident -> 引擎实例
        self._engine_lock = threading.Lock()
        self.tasks: dict[str, Task] = {}
        self._order: list[str] = []

    # ---------- 引擎 ----------
    def engine(self):
        """当前线程的引擎实例（**一线程一引擎**，绝不跨线程共享）。

        DML/ONNX 会话被多线程并发喂数时输入会串，rapidocr 的 `update_params`
        也是实例级共享态 —— 并行 worker 各持一个实例才是安全的；主线程与编排
        线程同样按线程取实例。实例在 `reset_engine` / 换池时统一关闭。
        """
        ident = threading.get_ident()
        with self._engine_lock:
            eng = self._engines.get(ident)
            if eng is None:
                from .core.ocr.factory import create_engine

                eng = create_engine(settings.get_engine_setting())
                eng.warmup()
                self._engines[ident] = eng
                metrics.engine = eng.name
                metrics.device = eng.device
                bus.publish("engine_ready", {"engine": eng.name, "device": eng.device})
            return eng

    def reset_engine(self) -> None:
        """界面切换引擎后调用：关掉**全部**线程实例（含子进程），下次使用重新装配。

        安全前提：路由层（/api/engines/active）对「有排队/运行中任务」的切换
        返回 409 —— 一线程一引擎之后这里会关掉在用的实例，必须等任务空闲。
        """
        self._release_thread_engines()
        metrics.engine = "-"
        metrics.device = "-"

    @staticmethod
    def _close_engine(eng) -> None:
        for target in (eng, getattr(eng, "impl", None)):
            close = getattr(target, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - 关不掉不拦切换
                    pass

    def _release_thread_engines(self) -> None:
        """关掉全部线程引擎（只在换池 / 无任务 / 显式重置时调用，此刻无人用它们）。"""
        with self._engine_lock:
            engines = list(self._engines.values())
            self._engines.clear()
        for eng in engines:
            self._close_engine(eng)

    # ---------- worker 池 ----------
    def _worker_pool(self) -> ThreadPoolExecutor:
        """件/组/文件级并行的执行池（惰性创建）。

        **注意：这里不会换池。** 调用点全在 `_run_body` 内部，此刻 `_active`
        恒 >= 1，换池会把仍在用池/引擎的线程甩掉；尺寸变化统一由
        :meth:`_sync_pool_for_task` 在任务开跑前（`_active == 0`）落地。
        """
        with self._pool_lock:
            if self._pool is None:
                n = settings.get_workers()
                self._pool = ThreadPoolExecutor(max_workers=n, thread_name_prefix="item")
                self._pool_size = n
            return self._pool

    def _sync_pool_for_task(self) -> None:
        """任务开跑前校准池尺寸：只有在「确实没有任务在跑」时才换池。

        必须在 `_active += 1` **之前**调用 —— `_worker_pool()` 的三个调用点都在
        任务体内（`_active >= 1`），历史实现把换池判定放在那里，导致并行度
        设置永远不生效（只有进程内第一个任务建池时用了一次）。
        """
        with self._pool_lock:
            if self._active:  # 还有别的任务在跑：本轮沿用旧池，等它收尾后再校准
                return
            n = settings.get_workers()
            if self._pool is not None and self._pool_size == n:
                return
            old = self._pool
            self._pool = ThreadPoolExecutor(max_workers=n, thread_name_prefix="item")
            self._pool_size = n
        if old is not None:
            # 此刻应处于空闲：等在跑的收尾再放掉旧线程，然后用它们的引擎也不留
            old.shutdown(wait=True)
            self._release_thread_engines()

    def shutdown(self) -> None:
        """释放线程池与全部引擎实例（测试收尾 / 进程退出用）。"""
        with self._pool_lock:
            pool, self._pool = self._pool, None
            self._pool_size = 0
        if pool is not None:
            pool.shutdown(wait=False)
        self.orch.shutdown(wait=False)
        self._release_thread_engines()

    # ---------- 任务生命周期 ----------
    def create_task(
        self,
        target: str,
        options: dict,
        saved: list[tuple[str, Path]],
        source_folder: str = "",
        fingerprint: str = "",
        file_meta: dict[str, dict] | None = None,
        scan_index: Scan | None = None,
    ) -> Task:
        """建任务。``saved`` 是 ``(任务内文件名, 绝对路径)``；路径式输入不会复制文件。

        带 ``source_folder`` 时按源相对目录填 ``t.rel``（通用转换要保持目录结构）。
        ``fingerprint``：提交幂等指纹；路由层已查过一次，这里再查一次是为了关掉
        「并发双击」在检查与登记之间的竞态窗口 —— 命中时直接复用既有任务。
        ``file_meta``：可选的任务快照 ``{文件名: {pages,size,rel}}``，来自路由层
        扫描结果（页数已在扫描/复核时算好）——不传则 FileState.pages 留 0，
        各 worker 沿用旧 fallback。**这是页数的唯一计数入口之一（另一处是
        路由层的快照复核），规划阶段不再各自读盘数页。**
        """
        with self._submission_lock:
            if fingerprint:
                dup = self.find_active_by_fingerprint(fingerprint)
                if dup is not None:
                    return dup
            options = validate_options(target, options) if isinstance(options, dict) else options
            tid = uuid.uuid4().hex[:12]
            # 输出根在**提交时刻**固化：排队期间用户改配置目录，本任务仍落提交时的根
            t = Task(id=tid, target=target, options=options, source_folder=source_folder,
                     fingerprint=fingerprint, out_root=str(settings.get_output_dir()))
            root = Path(source_folder) if source_folder else None
            meta = file_meta or {}
            if scan_index is not None:
                t.scan_index = scan_index
                t.files.append(FileState(name=f"直接合并（{scan_index.groups} 个目录）",
                                         pages=scan_index.pages))
            for name, p in saved:
                t.paths[name] = str(p)
                m = meta.get(name) or {}
                t.files.append(FileState(
                    name=name,
                    pages=int(m.get("pages") or 0),
                    page_basis=str(m.get("page_basis") or "measured"),
                    size=int(m.get("size") or 0),
                    rel=str(m.get("rel") or ""),
                ))
                t.rel[name] = _rel_dir(Path(p).parent, root)
            self.tasks[tid] = t
            self._order.append(tid)
            metrics.queue_depth += 1
            _log(t, "info", f"任务创建 target={target}，输入 {scan_index.count if scan_index else len(saved)} 个文件"
                            + (f"，源目录 {source_folder}" if source_folder else ""))
            bus.publish("task_update", t.summary())
            fut = self.orch.submit(self._run_task, t)
            # 兜底：线程池会吞掉未捕获异常，这里保证「任务一定会收尾」（状态/队列/事件）
            fut.add_done_callback(lambda f, task=t: self._on_task_future_done(f, task))
            return t

    def find_active_by_fingerprint(self, fingerprint: str) -> Task | None:
        """按指纹找排队/运行中的同参任务（提交幂等去重）；终态任务不参与。"""
        if not fingerprint:
            return None
        for tid in self._order:
            t = self.tasks.get(tid)
            if t is not None and t.status in _ACTIVE and t.fingerprint == fingerprint:
                return t
        return None

    def _on_task_future_done(self, fut, t: Task) -> None:
        """``_run_task`` 自身万一抛异常时的最后一道保险（幂等，正常路径不会重复收尾）。"""
        if t.finished:
            return
        exc: BaseException | None = None
        try:
            exc = fut.exception()
        except BaseException as e:  # noqa: BLE001 - CancelledError 等
            exc = e
        t.error = humanize(exc) if exc is not None else (t.error or "任务异常结束")
        if exc is not None and not t.hint:
            t.hint = "按上面的原因修正后重新提交任务；反复失败请在任务队列导出日志并发给技术支持。"
        _log(t, "error", f"任务异常：{t.error}")
        if t.status in _ACTIVE:
            t.status = "cancelled" if t.cancelled else "error"
        self._finish_task(t)

    def cancel(self, tid: str) -> bool:
        t = self.tasks.get(tid)
        if not t:
            return False
        if t.finished:  # 已结束的任务没有可取消的东西
            return True
        t.cancelled = True
        bus.publish("task_update", t.summary())
        return True

    def list_summaries(self) -> list[dict]:
        return [self.tasks[tid].summary() for tid in reversed(self._order) if tid in self.tasks]

    # ---------- 记录清理 ----------
    @staticmethod
    def is_active(t: Task) -> bool:
        return t.status in _ACTIVE

    def remove(self, tid: str, delete_files: bool = False) -> bool:
        """清掉一条已结束任务的记录；delete_files=True 时连带清临时原件与输出目录。"""
        t = self.tasks.get(tid)
        if t is None:
            return False
        if self.is_active(t):
            raise ValueError("任务仍在进行，不能清理")
        self.tasks.pop(tid, None)
        try:
            self._order.remove(tid)
        except ValueError:
            pass
        if delete_files:
            self._delete_task_files(t)
        return True

    def purge_finished(self, delete_files: bool = False) -> list[str]:
        """批量清理所有已结束（done / error / cancelled）任务，进行中的一律保留。"""
        removed = [
            tid for tid in list(self._order)
            if (t := self.tasks.get(tid)) is not None and not self.is_active(t)
        ]
        for tid in removed:
            self.remove(tid, delete_files=delete_files)
        return removed

    def _delete_task_files(self, t: Task) -> None:
        """只删本流水线自建的产物目录，不碰用户其他文件。

        路径式输入的原件在用户目录里，任何情况下都不删；产物目录名不是本流水线
        的命名格式（用户自选输出目录）时同样跳过。
        """
        if not t.out_dir:
            return
        d = Path(t.out_dir)
        # 输出目录名不是本流水线的命名格式就跳过，避免把用户输出根目录整个删掉
        if _TASK_OUT_RE.match(d.name):
            shutil.rmtree(d, ignore_errors=True)

    def _run_task(self, t: Task) -> None:
        """任务入口：**无论发生什么**都要收尾（状态 / finished / queue_depth / 事件）。

        历史缺陷（U-01）：``out_dir.mkdir`` 等步骤原先在 ``try`` 之外，抛异常后
        线程池静默吞掉，任务永远停在 ``running`` 且删不掉、队列深度泄漏。
        """
        t.status = "running"
        # 先校准池尺寸再登记 active：换池只允许在「确实空闲」时发生
        self._sync_pool_for_task()
        with self._pool_lock:
            self._active += 1
        try:
            self._run_body(t)
            if t.files and all(f.status in _SKIP_OK for f in t.files):
                # 全部文件已完整产出（done/skipped）：收尾阶段才到的取消是迟到票，
                # 结果是完整的就按 done 收尾（含目录/清单/元数据导出），不整批改判
                t.status = "done"
            elif t.cancelled:
                t.status = "cancelled"
            else:
                t.status = "error"
        except Exception as e:  # noqa: BLE001 - 任何异常都必须落到任务状态里
            t.error = humanize(e)
            t.hint = "按上面的原因修正后重新提交任务；反复失败请在任务队列导出日志并发给技术支持。"
            _log(t, "error", f"任务异常：{t.error}")
            t.status = "cancelled" if t.cancelled else "error"
        finally:
            # 结果口径：有产出（完成/跳过）才可能 partial；一件都没成即 failed。
            # 取消仍由 status 表达，result 只回答「产出了多少」。
            produced = any(f.status in _SKIP_OK for f in t.files)
            if t.scan_index is not None:
                produced = produced or bool((t.archive or {}).get("items"))
                if t.status in ("error", "cancelled"):
                    t.files[0].status = t.status
                    t.files[0].error = t.error or t.files[0].error
            if t.status == "done" and not t.volume_failures:
                t.result = "success"
            elif produced:
                t.result = "partial"
            else:
                t.result = "failed"
            with self._pool_lock:
                self._active -= 1
            self._finish_task(t)

    def _finish_task(self, t: Task) -> None:
        """收尾（幂等）：``_run_task`` 与 future 兜底回调都可能走到这里。

        失败任务在 ``t.error`` 为空时补一条**可读摘要**（第一个失败文件的中文原因），
        任务队列行因此不必点开日志就能看出失败原因。
        """
        if t.finished:
            return
        t.finished = time.time()
        t.scan_index = None
        # 任务收尾即释放识别框缓存：批量路径已改为落盘 sidecar，
        # 这里兜底清掉 image2pdf / merged 等仍留在内存里的框（任务结束后无人再读）
        t.boxes.clear()
        metrics.queue_depth = max(0, metrics.queue_depth - 1)
        done = sum(1 for f in t.files if f.status == "done")
        skipped = sum(1 for f in t.files if f.status == "skipped")
        if t.status == "error" and not t.error:
            bad = [f for f in t.files if f.status == "error"]
            if bad:
                first = bad[0]
                reason = first.error or "未知原因"
                t.error = (
                    f"{len(bad)} 个文件处理失败：{first.name} {reason}；详情见运行日志。"
                )
                t.hint = "按失败原因修复这些文件后重新提交任务；其余失败件见任务详情。"
            else:
                t.error = "任务失败：没有生成任何输出文件；详情见运行日志。"
                t.hint = "请检查源目录与输出目录后重试；详情见任务日志。"
        if t.volume_failures:
            if t.status == "done":
                t.status = "error"  # 卷级失败不能被全部件的 done 掩盖
                t.result = "partial"
            vols = "、".join(str(v.get("volume") or v.get("volume_id")) for v in t.volume_failures[:5])
            if len(t.volume_failures) > 5:
                vols += "…"
            note = f"{len(t.volume_failures)} 卷失败：{vols}；失败卷未写任何产物，详见失败卷汇总。"
            t.error = f"{t.error}；{note}" if t.error else note
            if not t.hint:
                t.hint = "打开失败卷汇总，按「处理建议」列修复后重做这些卷。"
            _log(t, "error", note)
            self._write_volume_failure_report(t)
        _log(t, "info", f"任务结束：{t.status}（完成 {done} 跳过 {skipped} 共 {len(t.files)}）")
        if t.claimed:
            with _GLOBAL_CLAIM_LOCK:
                for key in t.claimed:
                    _GLOBAL_CLAIMS.discard(key)
            t.claimed.clear()
        bus.publish("task_update", t.summary())

    def _write_volume_failure_report(self, t: Task) -> None:
        """任务结束自动落 ``_失败卷汇总.xlsx``；写不出时任务里必须看得见。"""
        if not t.volume_failures or not t.out_dir:
            return
        from .core import report

        out = Path(t.out_dir) / "_失败卷汇总.xlsx"
        try:
            report.write_volume_failures_xlsx(t.volume_failures, out)
        except Exception as e:  # noqa: BLE001 - 汇总失败不能静默
            msg = (
                f"失败卷汇总写出失败：{humanize(e)}；本次没有生成汇总文件。"
                f"失败卷明细仍可在任务详情查看。"
            )
            _log(t, "error", msg)
            t.error = f"{t.error}；{msg}" if t.error else msg
        else:
            _log(t, "info", f"失败卷汇总已写出：{out}")

    def _run_body(self, t: Task) -> None:
        # 路径式工作流可指定「合并后存储文件夹」；缺省仍用带时间戳的任务子目录，
        # 保证旧行为一字不变（也保证 skip_existing 在指定目录下可跨批次生效）。
        custom = str(t.options.get("output_dir") or "").strip()
        if custom:
            out_dir = Path(custom)
        else:
            # 用提交时刻固化在 t.out_root 的根，不再开跑才读全局配置 —— 否则
            # 排队期间用户改了输出目录，整批会落到新根下（P1）
            out_root = Path(t.out_root) if t.out_root else settings.get_output_dir()
            out_dir = out_root / f"{time.strftime('%Y%m%d_%H%M%S')}_{t.id[:6]}"
        out_dir.mkdir(parents=True, exist_ok=True)
        t.out_dir = str(out_dir)
        # 输出 stem 去重：sample1.png 与 sample1.jpg 同批时避免同名覆盖。
        # 去重键带 rel（源相对目录）：不同目录下的 p01.png 各自保留原名，
        # 这样「保持源目录结构 + 原文件名」才不会被误改成 p01_2；
        # keep_structure=false 时全部平铺，键里不再带 rel —— 否则同名文件会互相覆盖。
        # （分件合并 / 直接合并的命名由档号与文件夹决定，不走这条）
        if t.target not in ("split_merge", "direct_merge"):
            keep = bool(t.options.get("keep_structure", True))
            seen: dict[tuple[str, str], int] = {}
            for f in t.files:
                s = Path(t.paths[f.name]).stem
                key = (t.rel.get(f.name, "") if keep else "", s)
                if key in seen:
                    seen[key] += 1
                    t.stems[f.name] = f"{s}_{seen[key]}"
                else:
                    seen[key] = 1
                    t.stems[f.name] = s
        count = t.scan_index.count if t.scan_index else len(t.files)
        _log(t, "info", f"开始处理：{count} 个输入文件，输出目录 {out_dir}")
        bus.publish("task_update", t.summary())
        if t.target == "split_merge":
            # C 阶段默认按卷惰性执行；显式关闭开关或未走声明规划时回退 B 阶段全库页流
            if _lazy_volume_enabled() and t.options.get("page_policy") == "volume_lazy":
                self._run_split_merge_by_volume(t, out_dir)
            else:
                self._run_split_merge(t, out_dir)
        elif t.target == "direct_merge":
            if t.scan_index is not None:
                self._run_indexed_direct(t, out_dir, t.scan_index)
            else:
                self._run_direct_merge(t, out_dir)
        elif t.target == "image2pdf" and t.options.get("merge"):
            self._run_merged(t)
        else:
            pool = self._worker_pool()
            futs = [pool.submit(self._safe_file, t, f) for f in t.files]
            for fu in futs:
                fu.result()

    # ---------- 预览（dry-run，不写盘、不做 OCR） ----------
    def preview(
        self,
        target: str,
        options: dict,
        entries: list[tuple[str, Path]],
        source_folder: str = "",
        pages: Mapping[str, int] | None = None,
    ) -> dict:
        """算出将会产出什么，供「预览」按钮使用；与真跑共用同一套分组函数。

        ``pages``：可选任务快照（绝对路径文本 → 页数，来自路由层扫描/复核），
        传入后规划阶段不再逐文件数页；未传沿用旧 fallback（现场数页）。
        """
        opts = validate_options(target, dict(options or {}))
        explicit = str(opts.get("output_dir") or "").strip()
        # 预览是一次性调用，读「此刻」的输出根即可，无需像任务那样在提交时固化
        # （排队期间改目录只影响之后的预览，不影响已排队任务的落盘位置）
        out_root = Path(explicit) if explicit else settings.get_output_dir()
        declared = _declared_for(entries, Path(source_folder) if source_folder else None, opts)
        if declared is not None:
            total_pages = sum(v.get("declared_pages") or 0 for v in declared["volumes"])
        elif pages is not None:
            total_pages = 0
            for _n, p in entries:
                v = pages.get(str(p))
                total_pages += v if v is not None else _page_count(p)
        else:
            total_pages = sum(_page_count(p) for _n, p in entries)
        warnings: list[str] = []
        if not entries:
            warnings.append("没有可处理的图像/PDF")

        if target == "direct_merge":
            planned = plan_direct_groups(
                entries, Path(source_folder) if source_folder else None, opts, out_root,
                counts=pages, declared=declared,
            )
            groups = [
                {
                    "name": g["name"],
                    "volume_no": g["name"],
                    "file_no": "",
                    "pages": g["pages"],
                    "files": len(g["items"]),
                    "out_path": str(g["out_path"]),
                    "status": _out_status(g["out_path"], opts),
                    "issues": [],
                }
                for g in planned
            ]
        elif target == "split_merge":
            planned = plan_split(
                entries, opts, out_root, total_pages,
                Path(source_folder) if source_folder else None,
                counts=pages, declared=declared,
            )
            groups = [
                {
                    "name": g["name"],
                    "volume_no": g.get("volume_no", ""),
                    "file_no": g.get("file_no", ""),
                    "pages": g["pages"],
                    "g_start": g.get("g_start", 0),
                    "g_end": g.get("g_end", 0),
                    "files": len(g["items"]) if "items" in g else 1,
                    "out_path": str(g["out_path"]),
                    "status": _out_status(g["out_path"], opts),
                    "issues": list(g.get("issues") or []),
                }
                for g in planned["groups"]
            ]
            warnings.extend(planned.get("warnings") or [])
        else:
            # 通用转换：一个输入文件（或 merge 时的整批）一条
            planned = plan_convert_groups(
                target, entries, opts, out_root,
                Path(source_folder) if source_folder else None,
                counts=pages,
            )
            groups = [
                {
                    "name": g["name"],
                    "volume_no": "",
                    "file_no": g["stem"],
                    "pages": g["pages"],
                    "files": int(g.get("files") or 1),
                    "out_path": str(g["out_path"]),
                    "status": _out_status(g["out_path"], opts),
                    "issues": [],
                }
                for g in planned
            ]

        seen: dict[str, int] = {}
        for g in groups:
            key = g["out_path"].lower()
            seen[key] = seen.get(key, 0) + 1
        for path, count in seen.items():
            if count > 1:
                warnings.append(f"输出重名 {count} 次：{Path(path).name}（真跑会自动加 _2 后缀）")

        skipped = sum(1 for g in groups if g["status"] == "skip")
        result = {
            "groups": groups,
            "total_groups": len(groups),
            "total_pages": total_pages,
            "skipped": skipped,
            "warnings": warnings,
            "out_root": str(out_root),
            "output_dir_explicit": bool(explicit),
        }
        if target == "split_merge":
            # 分件合并补充：页号模式 + 逐卷对账（预览与校验同一套口径）
            result["provisional"] = planned.get("provisional", False)
            result["declared_total_pages"] = planned.get("declared_total_pages")
            result["page_basis"] = "declared" if planned.get("provisional") else "measured"
            if planned.get("provisional"):
                result["total_pages"] = None
            result["mode"] = planned.get("mode", "global")
            result["volumes"] = planned.get("volumes") or []
        return result

    # ---------- 分件合并 ----------
    def _run_split_merge(self, t: Task, out_dir: Path) -> None:
        """按分件表把页流切成一件件，逐件生成产物，可选按案卷合并。

        契约见 docs/设计/分件合并设计.md §1.5、docs/对标与对齐/操作流对齐-云鼎兰台.md §3.4/§6.0。
        内存安全：用 PageStream 按需取页，一次只驻留一件的像素，200 页批量也不会
        爆内存。``output_format`` 决定产物（双层 PDF / 仅图像 PDF / 多页 TIF），
        非 ``searchable`` 时**完全不调用 OCR**。

        分卷（2026-11-13 起）：源是「根 / 案卷目录 / 图片」树且分件表是卷内页码时，
        卷边界以**案卷目录实际页数**为准（plan_split → volumes.bind_volumes），页号
        在本卷目录内切片；目录页数不足 / 找不到目录 → ValueError fail-closed（任务
        失败、不写任何产物）。扁平结构维持旧逻辑。
        """
        # 按需导入：只有分件合并路径需要 openpyxl（sheet 模块依赖它）
        from .core import archive, catalog, report, sheet

        opts = t.options
        dpi = int(opts.get("dpi", settings.DEFAULT_DPI))
        quality = int(opts.get("jpeg_quality", settings.JPEG_QUALITY))
        layout = str(opts.get("layout") or "by_volume")
        if not bool(opts.get("keep_structure", True)):
            layout = "flat"  # 不保持结构 = 平铺
        merge_volume = bool(opts.get("merge_volume", False))
        pattern = str(opts.get("name_pattern") or catalog.DEFAULT_NAME_PATTERN)
        export_catalog = bool(opts.get("export_catalog", True))
        export_meta = bool(opts.get("export_meta", False))
        prefix_folders = bool(opts.get("prefix_folders", False))
        connect = str(opts.get("connect_char") or "_")
        skip_existing = bool(opts.get("skip_existing", True))
        overwrite = bool(opts.get("overwrite", False))
        fmt, need_ocr, ext = _output_format(opts)

        rows_raw = load_sheet_rows(opts)
        if not rows_raw:
            raise ValueError("分件表为空：请先导入或填写分件表")

        paths = [Path(t.paths[f.name]) for f in t.files if f.name in t.paths]
        # 任务快照（FileState.pages，来自路由层扫描/复核）：页流/卷流直接复用页数，
        # 不再逐文件读盘数页（页数=0 的文件按旧 fallback 现场数）
        counts = {str(Path(t.paths[f.name])): f.pages
                  for f in t.files if f.name in t.paths and f.pages > 0}
        stream = archive.PageStream(paths, dpi, counts=counts or None)
        counts = dict(zip(map(str, paths), stream._counts))
        try:
            planned = plan_split(
                [(f.name, Path(t.paths[f.name])) for f in t.files if f.name in t.paths],
                opts, out_dir, stream.total,
                Path(t.source_folder) if t.source_folder else None,
                counts=counts or None,
            )
            resolved = planned["resolved"]
            rows = planned["rows"]
            volume_mode = planned["volume_plan"] is not None
            _log(
                t, "info",
                f"分件表 {len(rows)} 行 / 页流 {stream.total} 页 / 页号模式 {resolved['mode']}"
                + ("（按案卷目录分卷）" if volume_mode else ""),
            )
            _log(
                t, "info",
                f"输出格式 {fmt}（{'做' if need_ocr else '跳过'} OCR）→ *{ext}",
            )
            if not resolved.get("ok", True):
                detail = "；".join(resolved.get("warnings") or []) or (
                    f"空洞 {resolved['uncovered']} 重叠 {resolved['overlaps']}"
                )
                if volume_mode:
                    # 按案卷目录分卷时校验失败 = 目录页数对不上：切片必然出错，
                    # 宁可整任务失败也不能静默产出错误 PDF（fail-closed）
                    raise ValueError(f"分件表与案卷目录对不上：{detail}")
                _log(t, "warn", f"分件表校验未通过：{detail}")
            for w in planned.get("warnings") or []:
                _log(t, "warn", w)
            # 任务行改为「件」：前端能逐件看进度、逐件下载
            t.files = [
                FileState(name=(r.file_no or f"件{i + 1:03d}"), pages=max(0, r.pages))
                for i, r in enumerate(rows)
            ]
            bus.publish("task_update", t.summary())

            by_volume: dict[str, list[tuple[str, Path]]] = {}
            rows_by_volume: dict[str, list[dict]] = {}
            orient_pages = 0
            done_items = 0
            done_pages = 0
            skipped = 0
            # ---- 串行预解析（主线程）：按行序定目标路径与跳过/去重 ----
            # 存在性与同名去重必须串行判定（并行 unique_path 会互踩）；「本次运行
            # 已占用」（claimed）的名字视同已存在，语义与原逐件串行完全一致。
            jobs: list[dict] = []
            claimed: set[str] = set()
            for idx, (row, fs) in enumerate(zip(rows, t.files), 1):
                if t.cancelled:
                    fs.status = "cancelled"
                    continue
                # 实际切片用全局扫描页号（volume 模式下 start/end 是卷内页码）
                gs = row.g_start or row.start
                ge = row.g_end or row.end
                if gs < 1 or ge < gs or row.pages <= 0:
                    fs.status = "error"
                    fs.error = f"页号无效：{row.page_spec or '空'}"
                    _log(t, "error", f"[{idx}/{len(rows)}] {fs.name} 页号无效：{row.page_spec or '空'}")
                    bus.publish("file_update", _file_evt(t, fs))
                    continue
                if ge > stream.total:
                    fs.status = "error"
                    fs.error = f"页号超出总页数 {stream.total}"
                    _log(t, "error", f"[{idx}/{len(rows)}] {fs.name} 页号超出总页数 {stream.total}")
                    bus.publish("file_update", _file_evt(t, fs))
                    continue
                stem = catalog.render_name(pattern, row)
                if prefix_folders and row.volume_no:
                    stem = f"{catalog.safe_filename(row.volume_no)}{connect}{stem}"
                sub = out_dir
                if layout == "by_volume" and row.volume_no:
                    sub = out_dir / catalog.safe_filename(row.volume_no)
                target = sub / f"{stem}{ext}"
                # 存在性策略：覆盖 > 跳过（仅对盘上已存在）> 去重后缀。
                # 关键：同一任务里两件绝不能拿到同一路径 —— 并行下会并发写同一个
                # .part / 同一个 TIF（后者无临时文件保护，必然字节交错），
                # 所以「本次运行已占用」（claimed）一律走 `_2` 去重，与「覆盖」无关。
                if target.exists() and overwrite:
                    # 「覆盖」= 允许覆盖盘上旧文件；但同批已占用时必须换名，
                    # 否则两个 job 并发写同一个 .part / 同一个 TIF（后者无保护）
                    if _path_taken(claimed, target):
                        target = _unique_claimed(target, claimed)
                    else:
                        _claim_path(claimed, target)
                elif target.exists() and skip_existing:
                    fs.status = "skipped"
                    skipped += 1
                    _log(t, "info", f"[{idx}/{len(rows)}] 跳过（已存在）{target.name}")
                    bus.publish("file_update", _file_evt(t, fs))
                    continue
                else:
                    target = _dedup_target(target, claimed)
                jobs.append({
                    "idx": idx, "n": len(rows), "row": row, "fs": fs,
                    "gs": gs, "ge": ge, "stem": stem, "target": target,
                })

            # ---- 并行执行（worker 池）：一件一个 job，件内仍是流式逐页 ----
            outcomes: dict[int, dict] = {}
            if jobs:
                pool = self._worker_pool()
                streams = _WorkerStreams(paths, dpi, stream._counts)  # noqa: SLF001
                first_exc: BaseException | None = None
                try:
                    futs = [pool.submit(self._split_merge_item, t, job, streams,
                                        dpi, quality, need_ocr, ext)
                            for job in jobs]
                    for fu in futs:  # 按提交序收结果；件内异常已被兜住
                        try:
                            res = fu.result()
                        except BaseException as exc:  # noqa: BLE001 - 收完再抛
                            first_exc = first_exc or exc
                            continue
                        if res is not None:
                            outcomes[res["idx"]] = res
                finally:
                    # 必须先让还在跑的 job 收敛再关流：否则会把别的 worker 正在用的
                    # PageStream 当场关掉，一批本来能成功的件变 error
                    streams.close()
                if first_exc is not None:
                    raise first_exc

            # ---- 行序合并：书签/清单顺序与串行结果一致 ----
            for job in jobs:
                res = outcomes.get(job["idx"])
                if res is None or res.get("status") != "done":
                    continue
                row = job["row"]
                target = res["target"]
                by_volume.setdefault(row.volume_no, []).append((res["title"], target))
                rows_by_volume.setdefault(row.volume_no, []).append({
                    "name": row.file_no or res["stem"],
                    "kind": ext.lstrip("."),
                    "pages": row.pages,
                    "start": job["gs"],
                    "end": job["ge"],
                    "size": res["size"],
                    "outputs": [target.name],
                })
                done_items += 1
                done_pages += res["pages"]
                orient_pages += res["orient"]

            if t.cancelled and any(f.status not in _SKIP_OK for f in t.files):
                return  # 真有文件因取消未完成才跳过收尾；全部 done/skipped 时照常导出

            # 按案卷合并成一份（带件级书签）；单件的卷没有合并意义，跳过。
            # TIF 产物不是 PDF，无法合并，直接说明并跳过。
            if merge_volume and ext != ".pdf":
                _log(t, "warn", "多页 TIF 输出不支持案卷合并，已跳过")
            elif merge_volume:
                for vol, items in by_volume.items():
                    if len(items) < 2:
                        continue
                    sub = out_dir
                    if layout == "by_volume" and vol:
                        sub = out_dir / catalog.safe_filename(vol)
                    label = catalog.safe_filename(vol or "未分卷")
                    target = sub / f"{label}_案卷.pdf"
                    if target.exists() and overwrite:
                        pass
                    elif target.exists() and skip_existing:
                        _log(t, "info", f"跳过案卷合并（已存在）{target.name}")
                        continue
                    elif target.exists():
                        target = archive.unique_path(target)
                    try:
                        archive.merge_volume_pdfs(items, target, title=vol)
                        _log(t, "info", f"案卷合并 {vol or '未分卷'}（{len(items)} 件）→ {target.name}")
                    except Exception as e:
                        _log(t, "error", f"案卷合并失败 {vol}: {e}")

            # 目录导出：卷内目录 + 分件清单（失败不影响已产出的 PDF）
            if export_catalog:
                try:
                    sheet.write_sheet_xlsx(
                        rows, out_dir / "_卷内目录.xlsx",
                        total_pages=stream.total, columns="catalog",
                    )
                    sheet.write_sheet_xlsx(
                        rows, out_dir / "_分件清单.xlsx",
                        total_pages=stream.total, columns="sheet",
                    )
                    _log(t, "info", "目录导出完成：_卷内目录.xlsx / _分件清单.xlsx")
                except Exception as e:
                    _log(t, "error", f"目录导出失败: {e}")

            # 元数据：每个案卷目录一份（参考软件「转化生成元数据(文件夹)」）
            if export_meta:
                for vol, meta_rows in rows_by_volume.items():
                    sub = out_dir
                    if layout == "by_volume" and vol:
                        sub = out_dir / catalog.safe_filename(vol)
                    try:
                        report.write_files_xlsx(meta_rows, sub / "_元数据.xlsx", title="元数据")
                        _log(t, "info", f"元数据 {vol or '未分卷'} → {sub.name}/_元数据.xlsx")
                    except Exception as e:
                        _log(t, "error", f"元数据导出失败 {vol}: {e}")

            t.archive = {
                "volumes": len([v for v in by_volume if v]),
                "items": done_items,
                "pages": done_pages,
                "skipped": skipped,
                "rotated": orient_pages,
            }
        finally:
            stream.close()

    def _reserve_output(self, t: Task, target: Path, claimed: set[str], *,
                        allow_existing: bool = False) -> Path:
        """跨任务预占输出路径；同名并发任务至少有一个自动改 ``_2``。

        ``claimed`` 仍是任务内占用表；这里再叠加进程级全局表，避免两个任务
        同时看到「目标不存在」而都写同一路径（AUD-06：只修 .part 仍会互相覆盖）。
        """
        with _GLOBAL_CLAIM_LOCK:
            candidate = target
            for i in range(1, 1000):
                key = str(candidate).lower()
                if (
                    key not in _GLOBAL_CLAIMS
                    and not _path_taken(claimed, candidate)
                    and (allow_existing or not candidate.exists())
                ):
                    _GLOBAL_CLAIMS.add(key)
                    t.claimed.append(key)
                    _claim_path(claimed, candidate)
                    return candidate
                candidate = target.with_name(f"{target.stem}_{i + 1}{target.suffix}")
        raise ValueError(
            f"同名产物过多，无法为 {target.name} 找到可用文件名（已试到 _{999}）"
        )

    # ---------- 按卷惰性执行（C 阶段） ----------
    @staticmethod
    def _page_problem(path: Path, reason: str) -> str:
        """计页失败的可读原因：保留中文业务原因，英文底层异常不外泄。"""
        text = str(reason or "").strip()
        if not re.search(r"[\u4e00-\u9fff]", text):
            text = "文件损坏或受保护，无法可靠计页"
        return f"{Path(path).name}：{text}"

    @staticmethod
    def _volume_source_state(stream) -> tuple[dict | None, str]:
        """计数前取本卷源文件签名；任一文件不可读则整卷失败。"""
        state: dict[str, tuple[int, int]] = {}
        for name, path in stream.entries:
            try:
                st = Path(path).stat()
            except OSError as e:
                return None, f"{Path(path).name}：无法读取（{humanize(e)}）"
            state[name] = (int(st.st_size), int(st.st_mtime_ns))
        return state, ""

    def _count_volume_pages(self, stream, before: dict | None):
        """单读者按路径顺序严格数本卷；计数前后签名不一致即拒绝。"""
        from .core import archive

        counts: dict[str, int] = {}
        after: dict[str, tuple[int, int]] = {}
        pages = 0
        for name, path in stream.entries:
            info = archive.page_count_info(Path(path))
            if not info.get("ok"):
                return None, None, ("corrupt", self._page_problem(Path(path), info.get("reason", "")))
            try:
                st = Path(path).stat()
            except OSError:
                return None, None, ("corrupt", f"{Path(path).name}：计数后无法读取")
            sig = (int(st.st_size), int(st.st_mtime_ns))
            if before is not None and before.get(name) != sig:
                return None, None, (
                    "source_changed",
                    f"{Path(path).name}：计数前后文件发生变化，无法确认本卷内容",
                )
            after[name] = sig
            counts[str(path)] = int(info["pages"])
            pages += int(info["pages"])
        return counts, pages, None

    def _run_split_merge_by_volume(self, t: Task, out_dir: Path) -> None:
        """逐卷惰性执行：本卷计数 → 对账 → 切片 → 合卷/元数据，卷间失败隔离。

        与 B 阶段全库页流的关键差异：不构造覆盖全库的 ``PageStream``，未执行卷不占
        全局页号；只有本卷计数与分件表声明一致才产出。失败卷写 ``volume_failures``，
        其它卷继续；``g_start/g_end`` 按已成功卷实际页数累计。
        """
        from .core import archive, catalog
        from .core import report

        opts = t.options
        dpi = int(opts.get("dpi", settings.DEFAULT_DPI))
        quality = int(opts.get("jpeg_quality", settings.JPEG_QUALITY))
        layout = str(opts.get("layout") or "by_volume")
        skip_existing = bool(opts.get("skip_existing", True))
        overwrite = bool(opts.get("overwrite", False))
        merge_volume = bool(opts.get("merge_volume", False))
        export_catalog = bool(opts.get("export_catalog", False))
        export_meta = bool(opts.get("export_meta", False))
        fmt, need_ocr, ext = _output_format(opts)

        rows_raw = load_sheet_rows(opts)
        if not rows_raw:
            raise ValueError("分件表为空：本次没有合并任何案卷。请先导入或填写分件表后重新提交。")
        root = Path(t.source_folder).resolve() if t.source_folder else None
        if root is None:
            raise ValueError("任务缺少源文件夹：按卷合并需要从扫描目录提交，本次没有处理任何文件。"
                             "请回分件页重新选择源目录后提交。")
        entries = [(f.name, Path(t.paths[f.name])) for f in t.files if f.name in t.paths]
        if not entries:
            raise ValueError("任务里没有可处理的扫描件：本次没有合并任何案卷。请重新扫描目录后提交。")

        # 介质探测：源和输出都探测，任一未知/机械盘都走保守单读者。
        from .core import storage as storage_mod

        src_profile = storage_mod.detect_storage(root)
        dst_profile = storage_mod.detect_storage(out_dir)
        kinds = {src_profile.kind, dst_profile.kind}
        if kinds == {"ssd"}:
            storage_kind = "ssd"
        elif "hdd" in kinds:
            storage_kind = "hdd"
        else:
            storage_kind = "unknown"
        source = src_profile.source if src_profile.source == dst_profile.source else "mixed"
        storage_seek = storage_kind != "ssd"
        reader_mode = "parallel" if storage_kind == "ssd" else "single"
        reader_concurrency = settings.get_workers() if reader_mode == "parallel" else 1
        t.storage = {
            "kind": storage_kind,
            "seek_penalty": storage_seek,
            "source": source,
        }
        t.readers = {"mode": reader_mode, "concurrency": reader_concurrency}
        label = {"hdd": "机械盘", "ssd": "固态盘"}.get(
            storage_kind, "介质未知（按机械盘保守处理）"
        )
        if reader_mode == "single":
            _log(t, "info", f"源目录位于{label}，按单读者顺序读取（并发 1）")
        else:
            _log(t, "info", f"源目录位于{label}，按并行读取（并发 {reader_concurrency}）")

        declared = _declared_for(entries, root, opts)
        if declared is None:
            raise ValueError("分件表缺少可用的声明页数：本次没有合并任何案卷。请重新扫描目录、"
                             "让分件表带上每卷页数后重新提交。")
        if not declared.get("ok"):
            raise ValueError("分件表声明有误，本次没有合并任何案卷："
                             + "；".join(declared.get("blocked") or [])
                             + "。请按上面的原因修正分件表后重新提交。")

        planned = plan_split(entries, opts, out_dir, 0, root, counts=None, declared=declared)
        if not planned["resolved"]["ok"]:
            from .core.sheet import issue_text

            raise ValueError("分件表与案卷目录对不上，本次没有合并任何案卷："
                             + "；".join(issue_text(x) for x in
                                        (planned["resolved"].get("blocking_issues")
                                         or ["分件表校验未通过"]))
                             + "。请核对目录与分件表后重新提交。")
        rows, groups = planned["rows"], planned["groups"]
        volume_plan = planned["volume_plan"]
        if volume_plan is None:
            raise ValueError("分件表里没有案卷目录结构：本次没有合并任何案卷。"
                             "请选择按案卷布局、并在源目录下按卷建子目录后重新提交。")

        rows_by_volume: dict[str, list[tuple[int, object, dict]]] = {}
        for idx, (row, group) in enumerate(zip(rows, groups)):
            rows_by_volume.setdefault(row.volume_no, []).append((idx, row, group))

        # 任务行 = 分件表的件（与旧路径一致）；件名保持档号优先
        t.files = [
            FileState(name=row.file_no or f"件{i + 1:03d}", pages=max(0, row.pages),
                      page_basis="declared")
            for i, row in enumerate(rows)
        ]
        t.volumes = []
        t.volume_failures = []
        t.rel = {}
        streams_by_dir = {stream.name: stream for stream in volume_plan.streams}
        _log(
            t, "info",
            f"按卷执行：{len(declared['volumes'])} 卷，输出格式 {fmt}"
            f"（{'做' if need_ocr else '跳过'} OCR）→ *{ext}",
        )
        bus.publish("task_update", t.summary())

        claimed: set[str] = set()
        success_pages = 0
        success_volumes = 0
        done_items = 0
        skipped = 0
        orient_pages = 0

        def fail(
            entry: dict,
            kind: str,
            reason: str,
            *,
            actual: int | None = None,
            stage: str = "count",
            item_ids: list[int] | None = None,
            files: list[str] | None = None,
        ) -> None:
            """把一个卷整体标记失败：该卷件全部置错（已完成件保留），记录并广播。"""
            entry.update(status="failed", kind=kind, reason=reason)
            if actual is not None:
                entry["actual_pages"] = actual
            ids = list(item_ids or [])
            affected = [t.files[i].name for i in ids]
            for i in ids:
                fs = t.files[i]
                if fs.status not in _SKIP_OK:
                    fs.status = "error"
                    fs.error = reason
                    fs.hint = _VOLUME_KIND_ADVICE.get(kind, "")
            failure = _volume_failure(
                entry["volume_id"], entry["volume"], reason, kind,
                declared_pages=entry["declared_pages"], actual_pages=entry.get("actual_pages"),
                stage=stage, affected_item_ids=affected, files=files,
            )
            t.volume_failures.append(failure)
            _log(t, "error", f"卷 {entry['volume']} 失败：{reason}")
            bus.publish("task_update", t.summary())

        for volume_id, vinfo in enumerate(declared["volumes"], start=1):
            if t.cancelled:
                break
            name = str(vinfo["name"])
            stream = streams_by_dir.get(str(vinfo.get("dir")))
            item_rows = rows_by_volume.get(name, [])
            item_ids = [i for i, _row, _g in item_rows]
            declared_pages = int(vinfo.get("declared_pages") or 0)
            entry = {
                "volume_id": volume_id,
                "volume": name,
                "declared_pages": declared_pages,
                "actual_pages": None,
                "status": "running",
                "items": len(item_rows),
                "pages_start": None,
                "pages_end": None,
                "reason": "",
                "kind": "",
            }
            t.volumes.append(entry)

            if stream is None:
                fail(entry, "binding",
                     f"案卷「{name}」：磁盘上没有对应目录，本卷没有合并。"
                     f"请确认目录名与分件表案卷号一致后重做该卷。",
                     item_ids=item_ids)
                continue
            files = [Path(p).name for _n, p in stream.entries]
            before, err = self._volume_source_state(stream)
            if err:
                fail(entry, "corrupt",
                     f"本卷源文件无法读取：{err}；本卷没有合并。"
                     f"请检查这些文件能否正常打开后重做该卷。",
                     item_ids=item_ids, files=files)
                continue
            counts, actual, problem = self._count_volume_pages(stream, before)
            if problem:
                kind, reason = problem
                fail(entry, kind, f"本卷计数失败：{reason}；本卷没有合并。请按上面的原因处理后重做该卷。",
                     item_ids=item_ids, files=files)
                continue
            entry["actual_pages"] = actual
            if actual != declared_pages:
                kind = "short" if actual < declared_pages else "extra"
                reason = (f"案卷「{name}」：声明 {declared_pages} 页，实测 {actual} 页，"
                          f"{'少' if actual < declared_pages else '多'} {abs(actual - declared_pages)} 页；"
                          f"该卷没有生成卷 PDF。")
                fail(entry, kind, reason, actual=actual, item_ids=item_ids, files=files)
                continue

            # ---- 本卷件级切片（只在本卷页流坐标系内取页） ----
            jobs: list[dict] = []
            for idx, row, group in item_rows:
                fs = t.files[idx]
                gs, ge = int(row.start or 0), int(row.end or 0)
                if gs < 1 or ge < gs or ge > actual:
                    fail(entry, "binding",
                         f"件「{fs.name}」：页号 {gs}-{ge} 超出本卷实测 {actual} 页，本卷没有合并。"
                         f"请核对分件表页号后重做该卷。",
                         actual=actual, stage="plan", item_ids=item_ids, files=files)
                    jobs = []
                    break
                target = Path(group["out_path"])
                if target.exists() and skip_existing and not overwrite:
                    fs.status = "skipped"
                    fs.pages_done = 0
                    skipped += 1
                    _log(t, "info", f"[{name}] 跳过（已存在）{target.name}")
                    bus.publish("file_update", _file_evt(t, fs))
                    continue
                target = self._reserve_output(
                    t, target, claimed,
                    allow_existing=bool(target.exists() and overwrite),
                )
                jobs.append({
                    "row": row, "fs": fs, "idx": idx, "n": len(rows),
                    "gs": gs, "ge": ge, "stem": group["name"],
                    "target": target, "need_ocr": need_ocr,
                })
            if entry["status"] == "failed":
                continue
            if not jobs:
                # 全部件已跳过：卷本身已对账通过，仍推进全局页号
                entry.update(status="done", pages_start=success_pages + 1,
                             pages_end=success_pages + actual)
                success_pages += actual
                success_volumes += 1
                continue

            results: list[dict] = []
            if reader_mode == "single":
                # HDD/未知：同一时刻只有一个源读者，件 writer 顺序消费有界帧队列。
                volume_paths = [p for _n, p in stream.entries]
                try:
                    with frame_readers.BoundedFrameReader(
                        volume_paths, dpi=dpi,
                        cancel_check=lambda: t.cancelled,
                    ) as reader:
                        cursor = _VolumeFrameCursor(reader)
                        for job in sorted(jobs, key=lambda j: int(j["gs"])):
                            if t.cancelled:
                                results.append({"idx": job["idx"], "status": "cancelled"})
                                break
                            results.append(self._split_merge_item(
                                t, job, None, dpi, quality, need_ocr, ext,
                                reader=cursor,
                            ))
                except Exception as e:  # noqa: BLE001 - 卷级执行异常不能拖垮其它卷
                    fail(entry, "execution_error",
                         f"本卷执行失败：{humanize(e)}；本卷件级产物可能不完整。"
                         f"请查看日志修正后重做该卷。",
                         actual=actual, stage="items", item_ids=item_ids, files=files)
                    continue
            else:
                volume_streams = _WorkerStreams(
                    [p for _n, p in stream.entries], dpi,
                    [counts[str(p)] for _n, p in stream.entries],
                )
                try:
                    futures = [
                        self._worker_pool().submit(
                            self._split_merge_item, t, job, volume_streams,
                            dpi, quality, need_ocr, ext,
                        )
                        for job in jobs
                    ]
                    for fu in futures:
                        results.append(fu.result())
                except Exception as e:  # noqa: BLE001 - 卷级执行异常不能拖垮其它卷
                    fail(entry, "execution_error",
                         f"本卷执行失败：{humanize(e)}；本卷件级产物可能不完整。"
                         f"请查看日志修正后重做该卷。",
                         actual=actual, stage="items", item_ids=item_ids, files=files)
                    continue
                finally:
                    volume_streams.close()

            orient_pages += sum(int(r.get("orient") or 0) for r in results)
            bad = [r for r in results if r.get("status") not in (set(_SKIP_OK) | {"cancelled"})]
            cancelled = any(r.get("status") == "cancelled" for r in results)
            if cancelled and t.cancelled:
                entry.update(status="cancelled", actual_pages=actual)
                break
            if bad:
                first = bad[0]
                fs = t.files[int(first.get("idx", 0))]
                fail(entry, "execution_error",
                     f"本卷 {len(bad)} 件失败：{fs.name} {fs.error or '产出失败'}；"
                     f"该卷没有生成卷 PDF。请先修复这些件后重做该卷。",
                     actual=actual, stage="items", item_ids=item_ids, files=files)
                continue

            # 案卷合并：失败要进 volume_failures，不能只写日志（AUD-13）
            if merge_volume:
                items: list[tuple[str, Path]] = []
                for i, _row, _g in item_rows:
                    fs = t.files[i]
                    if fs.status != "done" or not fs.outputs:
                        continue
                    out_path = Path(str(fs.outputs[-1].get("path") or ""))
                    if out_path.exists():
                        items.append((fs.name, out_path))
                if items:
                    sub = out_dir
                    if layout == "by_volume" and name:
                        sub = out_dir / catalog.safe_filename(name)
                    label = catalog.safe_filename(name or "未分卷")
                    target = sub / f"{label}_案卷.pdf"
                    if target.exists() and overwrite:
                        pass
                    elif target.exists() and skip_existing:
                        _log(t, "info", f"跳过案卷合并（已存在）{target.name}")
                    else:
                        if target.exists():
                            target = archive.unique_path(target)
                        try:
                            archive.merge_volume_pdfs(items, target, title=name)
                            _log(t, "info", f"案卷合并 {name}（{len(items)} 件）→ {target.name}")
                        except Exception as e:  # noqa: BLE001
                            fail(entry, "execution_error",
                                 f"案卷合并失败：{humanize(e)}；本卷件级 PDF 已保留，卷 PDF 没有生成。"
                                 f"请检查输出盘空间与文件占用后重做该卷。",
                                 actual=actual, stage="merge", item_ids=item_ids, files=files)
                            continue

            if export_meta:
                sub = out_dir
                if layout == "by_volume" and name:
                    sub = out_dir / catalog.safe_filename(name)
                meta_rows = [
                    {"name": f.name, "pages": f.pages, "status": f.status,
                     "outputs": [o["name"] for o in f.outputs]}
                    for i, _row, _g in item_rows for f in [t.files[i]]
                ]
                try:
                    report.write_files_xlsx(meta_rows, sub / "_元数据.xlsx", title="元数据")
                    _log(t, "info", f"元数据 {name} → {sub.name}/_元数据.xlsx")
                except Exception as e:  # noqa: BLE001
                    fail(entry, "execution_error",
                         f"元数据导出失败：{humanize(e)}；本卷件级产物已保留，_元数据.xlsx 没有生成。"
                         f"请确认输出盘可写后重做该卷。", actual=actual,
                         stage="meta", item_ids=item_ids, files=files)
                    continue

            # 只有本卷件、合卷、元数据全部成功，才推进全局页号并计入成功卷
            done_items += sum(1 for r in results if r.get("status") == "done")
            entry.update(status="done", pages_start=success_pages + 1,
                         pages_end=success_pages + actual)
            success_pages += actual
            success_volumes += 1

        if export_catalog and not t.cancelled:
            try:
                from .core import sheet as sheetmod

                sheetmod.write_sheet_xlsx(
                    rows, out_dir / "_卷内目录.xlsx",
                    total_pages=success_pages, columns="catalog",
                )
                sheetmod.write_sheet_xlsx(
                    rows, out_dir / "_分件清单.xlsx",
                    total_pages=success_pages, columns="sheet",
                )
                _log(t, "info", "目录导出完成：_卷内目录.xlsx / _分件清单.xlsx")
            except Exception as e:  # noqa: BLE001
                reason = (f"目录导出失败：{humanize(e)}；件级产物已保留，"
                          f"_卷内目录.xlsx 与 _分件清单.xlsx 没有生成。请确认输出盘可写后重新导出。")
                t.error = reason
                t.hint = "输出盘可写后，在任务队列重新导出目录；件级结果不受影响。"
                _log(t, "error", reason)
                t.volume_failures.append(_volume_failure(
                    0, "任务级输出", reason, "execution_error", stage="catalog",
                    files=["_卷内目录.xlsx", "_分件清单.xlsx"],
                ))

        t.archive = {
            "volumes": success_volumes,
            "items": done_items,
            "pages": success_pages,
            "skipped": skipped,
            "rotated": orient_pages,
            "failed_volumes": len([v for v in t.volume_failures if int(v.get("volume_id") or 0) > 0]),
        }
        _log(t, "info",
             f"按卷执行结束：成功 {success_volumes} 卷 / 失败 {len(t.volume_failures)} 卷"
             f"；产出 {done_items} 件，跳过 {skipped} 件")

    def _split_merge_item(self, t: Task, job: dict, streams: _WorkerStreams | None,
                          dpi: int, quality: int, need_ocr: bool, ext: str,
                          *, reader: _VolumeFrameCursor | None = None) -> dict:
        """单件处理：线程专属页流或 HDD 单读者 → 判向 → OCR → 流式组装。

        并行路径使用线程专属 PageStream（文件句柄不跨线程共享）；HDD 路径由
        卷级 ``BoundedFrameReader`` 顺序供帧，``reader`` 按卷内 1 基页号消费。
        两条路径的判向/OCR/编码语义完全一致。
        """
        row, fs = job["row"], job["fs"]
        idx, n = job["idx"], job["n"]
        gs, ge, stem, target = job["gs"], job["ge"], job["stem"], job["target"]
        if t.cancelled:  # 排队期间任务已被取消：不再取帧
            fs.status = "cancelled"
            bus.publish("file_update", _file_evt(t, fs))
            return {"idx": idx, "status": "cancelled"}
        fs.status = "running"
        bus.publish("file_update", _file_evt(t, fs))
        t0 = time.perf_counter()
        boxes: list = []
        stat = {"pages": 0, "orient": 0}
        stream = streams.get() if streams is not None else None

        def _item_pages():
            """逐页惰性供给（方案 A）：取页 → 判向 → OCR → 立即交给组装器。

            任何时刻内存只驻留一页像素 + 一页编码字节；取消以 `_Cancelled`
            控制流异常上抛，组装器不会写盘。
            """
            pidx = 0
            for p in range(gs, ge + 1):
                if t.cancelled:
                    raise _Cancelled()
                if reader is not None:
                    fr = reader.frame(p)
                else:
                    assert stream is not None
                    fr = stream.frame(p - 1)
                fr, _deg = self._orient_frame(
                    fr, t, f"[{idx}/{n}] {fs.name} 第 {p} 页 OCR"
                )
                if _deg:
                    stat["orient"] += 1
                stat["pages"] += 1
                fs.pages_done = pidx + 1
                pidx += 1
                if not need_ocr:
                    yield fr, [], 0  # 普通 PDF / 多页 TIF：完全不调用 OCR
                    continue
                page_lines, _ms = self._ocr_oriented(
                    fr, _deg, t=t, context=f"[{idx}/{n}] {fs.name} 第 {p} 页 OCR"
                )
                for b in self._boxes_from_lines(page_lines, fr, _deg):
                    b["page"] = pidx - 1
                    boxes.append(b)
                yield fr, page_lines, _deg

        status = "error"
        try:
            _assemble_output_stream(
                _item_pages(), dpi, quality, target,
                title=row.title or stem, need_ocr=need_ocr,
                cancel_check=lambda: _raise_if_cancelled(t),
            )
            status = "done"
        except _Cancelled:
            status = "cancelled"
        except Exception as e:  # noqa: BLE001 - 单件失败不影响其它件
            fs.error = humanize(e)
            _log(t, "error", f"[{idx}/{n}] {fs.name} 失败：{fs.error}")
            _print_trace_exc()
        fs.status = status
        res = {"idx": idx, "status": status, "pages": stat["pages"],
               "orient": stat["orient"], "title": row.title or stem,
               "stem": stem, "target": target, "size": 0}
        if status == "done":
            fs.stage_ms["ocr" if need_ocr else "assemble"] = (
                (time.perf_counter() - t0) * 1000.0
            )
            fs.outputs.append({
                "name": target.name, "path": str(target), "kind": ext.lstrip("."),
            })
            if need_ocr:
                # 高亮框落盘（/api/boxes 按需读盘），不在内存里逐件常驻
                _boxes_sidecar(target, boxes)
            res["size"] = target.stat().st_size if target.exists() else 0
            _log(t, "info",
                 f"[{idx}/{n}] {row.file_no or stem} 页 {gs}-{ge} → {target.name}")
        boxes.clear()
        bus.publish("file_update", _file_evt(t, fs))
        return res

    # ---------- 直接合并 ----------
    def _run_indexed_direct(self, t: Task, out_dir: Path, index: Scan) -> None:
        """One summary, one active group and one open source at a time."""
        from .core.scan_index import IndexedStream, write_list

        opts = t.options
        _, ocr, ext = _output_format(opts)
        progress = t.files[0]
        progress.status = "running"
        stats = t.archive = dict(volumes=index.groups, items=0, pages=0, skipped=0, rotated=0)
        claimed: set[str] = set()
        written: set[str] = set()
        next_suffix: dict[str, int] = {}
        errors = 0
        last = 0.0
        dpi = int(opts.get("dpi", settings.DEFAULT_DPI))
        quality = int(opts.get("jpeg_quality", settings.JPEG_QUALITY))
        with closing(index.connect()) as db:
            if not index.verify(db, lambda: t.cancelled):
                progress.status = "cancelled"
                return
            for i, (parent, n, pages, first) in enumerate(db.execute(
                "SELECT parent,n,pages,first FROM folders ORDER BY first"
            ), 1):
                if t.cancelled:
                    progress.status = "cancelled"
                    return
                # Reuse the planner's output naming with one representative path.
                rel = db.execute("SELECT rel FROM files WHERE rowid=?", (first,)).fetchone()[0]
                path = index.root / rel
                group = plan_direct_groups([(path.name, path)], index.root, opts, out_dir,
                                           counts={str(path): pages})[0]
                target = group["out_path"]
                overwrite = opts.get("overwrite", False)
                # Assign stable names even for skipped outputs. Otherwise a retry
                # after producing A/foo.pdf can silently skip B/foo_2.pdf too.
                base = str(target).lower()
                ordinal = next_suffix.get(base, 1)
                original = target
                while True:
                    if ordinal > 1:
                        target = original.with_name(f"{original.stem}_{ordinal}{original.suffix}")
                    ordinal += 1
                    if not _path_taken(claimed, target):
                        break
                next_suffix[base] = ordinal
                if target.exists() and opts.get("skip_existing", True) and not overwrite:
                    _claim_path(claimed, target)
                    stats["skipped"] += 1
                else:
                    target = self._reserve_output(t, target, claimed, allow_existing=overwrite)
                    fs = FileState(name=group["name"], pages=pages)
                    stream = IndexedStream(index, index.rows(db, parent), dpi, pages)
                    job = dict(idx=i, n=index.groups, g=group, fs=fs, target=target, count=n,
                               stream=stream, progress=progress, offset=progress.pages_done)
                    result = self._direct_merge_group(t, job, dpi, quality, ocr, ext)
                    if result["status"] == "cancelled":
                        progress.status = "cancelled"
                        return
                    progress.pages_done = job["offset"]
                    if result["status"] == "done":
                        stats["items"] += 1
                        stats["pages"] += result["pages"]
                        stats["rotated"] += result["orient"]
                    else:
                        errors += 1
                        progress.error = progress.error or fs.error
                progress.pages_done += pages
                if opts.get("export_meta") and not t.cancelled:
                    meta = target.parent / "_元数据.xlsx"
                    if str(meta).lower() in written:
                        meta = target.parent / f"_{target.stem}_元数据.xlsx"
                        if str(meta).lower() in written:
                            meta = target.parent / f"_{target.stem}_{i}_元数据.xlsx"
                    written.add(str(meta).lower())
                    write_list(meta, index.rows(db, parent), lambda: t.cancelled, title="元数据")
                if time.monotonic() - last >= 0.5:
                    last = time.monotonic()
                    bus.publish("file_update", _file_evt(t, progress))
        progress.status = "cancelled" if t.cancelled else ("error" if errors else "done")
        if errors:
            t.error = f"{errors} 个目录合并失败：{progress.error}"

    def _run_direct_merge(self, t: Task, out_dir: Path) -> None:
        """直接合并：同一目录的文件合成一份双层 PDF（末层目录名 = 完全档号）。

        契约见 docs/对标与对齐/操作流对齐-云鼎兰台.md §3.3。任务行**一组一行**（name = 档号），
        前端表格显示「序号｜档号｜页号｜状态」，逐文件信息只进 ``_元数据.xlsx`` 与日志。
        每组单独一条 PageStream 按需取页；``skip_existing`` 命中时不发 OCR。
        """
        from .core import report

        opts = t.options
        dpi = int(opts.get("dpi", settings.DEFAULT_DPI))
        quality = int(opts.get("jpeg_quality", settings.JPEG_QUALITY))
        skip_existing = bool(opts.get("skip_existing", True))
        overwrite = bool(opts.get("overwrite", False))
        export_meta = bool(opts.get("export_meta", False))
        fmt, need_ocr, ext = _output_format(opts)

        entries = [(f.name, Path(t.paths[f.name])) for f in t.files if f.name in t.paths]
        if not entries:
            raise ValueError("直接合并需要页流文件")
        root = Path(t.source_folder) if t.source_folder else None
        # 任务快照（FileState.pages，来自路由层扫描/复核）：规划与取页流都复用页数，
        # 不再逐文件读盘数页（页数=0 的文件按旧 fallback 现场数）
        counts = {str(Path(t.paths[f.name])): f.pages
                  for f in t.files if f.name in t.paths and f.pages > 0}
        planned = plan_direct_groups(entries, root, opts, out_dir, counts=counts or None)
        # 一组一行：档号 + 组内总页数（一文件一行会把界面炸成几十行）
        t.files = [FileState(name=g["name"], pages=g["pages"]) for g in planned]
        _log(
            t, "info",
            f"直接合并：{len(entries)} 个文件 → {len(planned)} 组"
            f"；输出格式 {fmt}（{'做' if need_ocr else '跳过'} OCR）→ *{ext}",
        )
        bus.publish("task_update", t.summary())

        # ---- 串行预解析（主线程）：组目标路径与跳过/去重按组序判定 ----
        # claimed 含本次运行已占用的名字，语义与原逐组串行一致（并行会互踩）。
        orient_pages = 0
        done = 0
        done_pages = 0
        skipped = 0
        jobs: list[dict] = []
        claimed: set[str] = set()
        for idx, (g, fs) in enumerate(zip(planned, t.files), 1):
            if t.cancelled:
                fs.status = "cancelled"
                continue
            target = Path(g["out_path"])
            # 存在性策略：覆盖 > 跳过（仅对盘上已存在）> 去重后缀。
            # 「本次运行已占用」不走「跳过」——文件此刻还不存在，跳过会少产出；
            # 也不能复用同一路径，否则两个 job 并发写同一份产物。
            if target.exists() and skip_existing and not overwrite:
                fs.status = "skipped"
                skipped += 1
                _log(t, "info", f"[{idx}/{len(planned)}] 跳过（已存在）{target.name}")
                bus.publish("file_update", _file_evt(t, fs))
                continue
            target = self._reserve_output(
                t, target, claimed,
                allow_existing=bool(target.exists() and overwrite),
            )
            jobs.append({"idx": idx, "n": len(planned), "g": g, "fs": fs, "target": target,
                         "counts": counts or None})

        # ---- 并行执行（worker 池）：一组一个 job，组内仍是流式逐页 ----
        outcomes: dict[int, dict] = {}
        if jobs:
            pool = self._worker_pool()
            first_exc: BaseException | None = None
            futs = [pool.submit(self._direct_merge_group, t, job, dpi, quality, need_ocr, ext)
                    for job in jobs]
            for fu in futs:  # 组内异常已被兜住，这里只收结果（收干净再抛）
                try:
                    res = fu.result()
                except BaseException as exc:  # noqa: BLE001
                    first_exc = first_exc or exc
                    continue
                if res is not None:
                    outcomes[res["idx"]] = res
            if first_exc is not None:
                raise first_exc
            for job in jobs:
                res = outcomes.get(job["idx"])
                if res is None or res.get("status") != "done":
                    continue
                done += 1
                done_pages += res["pages"]
                orient_pages += res["orient"]

        if t.cancelled and any(f.status not in _SKIP_OK for f in t.files):
            return  # 真有文件因取消未完成才跳过收尾；全部 done/skipped 时照常导出

        if export_meta:
            written: set[str] = set()
            for g in planned:
                parent = Path(g["out_path"]).parent
                meta_path = parent / "_元数据.xlsx"
                if str(meta_path).lower() in written:
                    meta_path = parent / f"_{g['name']}_元数据.xlsx"
                written.add(str(meta_path).lower())
                rows: list[dict] = []
                cursor = 1
                for name, p in g["items"]:
                    # 页数来自任务快照（counts），缺项才现场数页
                    v = counts.get(str(p)) if counts else None
                    pages = v if v is not None else _page_count(p)
                    try:
                        size = p.stat().st_size
                    except OSError:
                        size = 0
                    rows.append({
                        "name": name,
                        "kind": p.suffix.lower().lstrip("."),
                        "pages": pages,
                        "start": cursor,
                        "end": cursor + pages - 1,
                        "size": size,
                    })
                    cursor += pages
                try:
                    meta_path.parent.mkdir(parents=True, exist_ok=True)
                    report.write_files_xlsx(rows, meta_path, title="元数据")
                except Exception as e:  # noqa: BLE001 - 导出失败不能只写日志（AUD-13）
                    reason = f"元数据导出失败：{humanize(e)}；件级产物已保留"
                    _log(t, "error", f"{reason}（{meta_path.name}）")
                    t.error = f"{t.error}；{reason}" if t.error else reason
                    t.volume_failures.append(_volume_failure(
                        0, "任务级输出", reason, "execution_error",
                        stage="meta", files=[meta_path.name],
                    ))
            _log(t, "info", f"元数据导出 {len(planned)} 份（每个分组目录一份）")

        t.archive = {
            "volumes": len(planned),
            "items": done,
            "pages": done_pages,
            "skipped": skipped,
            "rotated": orient_pages,
        }

    def _direct_merge_group(self, t: Task, job: dict, dpi: int, quality: int,
                            need_ocr: bool, ext: str) -> dict:
        """worker 池里的单组处理（直接合并）：独立页流 → 判向 → OCR → 组装。

        每组自己的文件集，页流在 worker 内创建，天然不与他人共享句柄。
        """
        from .core import archive

        g, fs = job["g"], job["fs"]
        idx, n = job["idx"], job["n"]
        target = Path(job["target"])
        aggregate = job.get("progress")
        if t.cancelled:  # 排队期间任务已被取消：不再取帧
            fs.status = "cancelled"
            if aggregate is None:
                bus.publish("file_update", _file_evt(t, fs))
            return {"idx": idx, "status": "cancelled"}
        fs.status = "running"
        if aggregate is None:
            bus.publish("file_update", _file_evt(t, fs))
        t0 = time.perf_counter()
        boxes: list = []
        stat = {"pages": 0, "orient": 0}
        stream = job.get("stream") or archive.PageStream(
            [p for _n, p in g["items"]], dpi, counts=job.get("counts"))

        def _group_pages():
            """逐组惰性供给（方案 A）：边取页边交给组装器，不攒整组像素。"""
            pidx = 0
            last_event = time.monotonic()
            for p in range(1, stream.total + 1):
                if t.cancelled:
                    raise _Cancelled()
                fr = stream.frame(p - 1)
                fr, _deg = self._orient_frame(
                    fr, t, f"[{idx}/{n}] {g['name']} 第 {p} 页 OCR"
                )
                if _deg:
                    stat["orient"] += 1
                stat["pages"] += 1
                fs.pages_done = p
                if aggregate is not None:
                    aggregate.pages_done = job["offset"] + p
                    if time.monotonic() - last_event >= 0.5:
                        bus.publish("file_update", _file_evt(t, aggregate))
                        last_event = time.monotonic()
                pidx += 1
                if not need_ocr:
                    yield fr, [], 0
                    continue
                page_lines, _ms = self._ocr_oriented(
                    fr, _deg, t=t, context=f"[{idx}/{n}] {g['name']} 第 {p} 页 OCR"
                )
                # Indexed tasks expose aggregate progress only. The searchable
                # text still goes into the PDF; avoid a second full OCR box list.
                if aggregate is None:
                    for b in self._boxes_from_lines(page_lines, fr, _deg):
                        b["page"] = pidx - 1
                        boxes.append(b)
                yield fr, page_lines, _deg

        status = "error"
        try:
            try:
                _assemble_output_stream(
                    _group_pages(), dpi, quality, target,
                    title=g["name"], need_ocr=need_ocr,
                )
                status = "done"
            except _Cancelled:
                status = "cancelled"  # 取消不产出文件（.part 未落到正式名）
            except Exception as e:  # noqa: BLE001 - 单组失败不影响其它组
                fs.error = humanize(e)
                _log(t, "error", f"[{idx}/{n}] {g['name']} 失败：{e}")
                _print_trace_exc()
        finally:
            stream.close()
        fs.status = status
        res = {"idx": idx, "status": status, "pages": stat["pages"], "orient": stat["orient"]}
        if status == "done":
            fs.stage_ms["ocr" if need_ocr else "assemble"] = (
                (time.perf_counter() - t0) * 1000.0
            )
            fs.outputs.append({
                "name": target.name, "path": str(target), "kind": ext.lstrip("."),
            })
            if need_ocr:
                # 高亮框落盘（/api/boxes 按需读盘），不在内存里逐组常驻
                _boxes_sidecar(target, boxes)
            _log(t, "info",
                 f"[{idx}/{n}] {g['name']}（{job.get('count', len(g['items']))} 文件 / "
                 f"{stat['pages']} 页）→ {target.name}")
        boxes.clear()
        if aggregate is None:
            bus.publish("file_update", _file_evt(t, fs))
        return res

    def _run_merged(self, t: Task) -> None:
        """image2pdf + merge：全部文件按文件名自然排序，合成一个多页 PDF（格式随 output_format）。

        方案 A 流式：逐文件解码 → 逐页惰性交给组装器，不再把整批像素攒进
        ``all_frames``（10000 张级别的批量曾因此整批驻留数十 GB）。单文件解码
        仍按 ``raster.read_frames`` 现行为（一个文件的页一次性读出）。
        """
        out_dir = Path(t.out_dir) if t.out_dir else settings.DATA_DIR / t.id / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        dpi = int(t.options.get("dpi", settings.DEFAULT_DPI))
        quality = int(t.options.get("jpeg_quality", settings.JPEG_QUALITY))
        _fmt, need_ocr, _ext = _output_format(t.options)
        files = sorted(t.files, key=lambda f: _natural_key(f.name))

        boxes: list = []
        total_pages = 0
        failed = False

        def _merged_pages():
            """逐文件逐页惰性供给；单文件失败只丢该文件，不中断整批（旧行为）。"""
            nonlocal total_pages, failed
            for f in files:
                if t.cancelled:
                    f.status = "cancelled"
                    continue
                f.status = "running"
                bus.publish("file_update", _file_evt(t, f))
                try:
                    src = Path(t.paths[f.name])
                    t0 = time.perf_counter()
                    frames = raster.read_frames(src, max_frames=None)
                    decode_ms = (time.perf_counter() - t0) * 1000.0
                    self._ensure_complete_frames(src, len(frames), f)
                    f.pages = len(frames)
                    metrics.add_pages(len(frames), "decode", decode_ms / max(len(frames), 1))
                    f.stage_ms["decode"] = decode_ms
                    degs: list[int] = []
                    for i, fr in enumerate(frames):
                        fr2, deg = self._orient_frame(
                            fr, t, f"{f.name} 第 {i + 1} 页 OCR"
                        )
                        frames[i] = fr2
                        degs.append(deg)
                    if any(degs):
                        f.stage_ms["orient_pages"] = float(sum(1 for d in degs if d))
                    ocr_ms = 0.0
                    lines_all: list = []
                    if need_ocr:
                        lines_all, ocr_ms = self._ocr_frames(frames, degs, t)
                        f.stage_ms["ocr"] = ocr_ms
                    for i, fr in enumerate(frames):
                        if t.cancelled:
                            raise _Cancelled()
                        f.pages_done = i + 1
                        lines = lines_all[i] if need_ocr else []
                        for b in self._boxes_from_lines(lines, fr, degs[i]):
                            b["page"] = total_pages
                            boxes.append(b)
                        total_pages += 1
                        yield fr, lines, degs[i]
                except _Cancelled:
                    raise
                except Exception as e:
                    f.status = "error"
                    f.error = humanize(e)
                    failed = True
                    # 同 _safe_file：写进任务日志，导出日志才能看到「文件名 + 中文原因」
                    _log(t, "error", f"{f.name} 处理失败：{f.error}")
                    _print_trace_exc()
                    continue
                # 走到这里 = 本文件全部页已成功交给组装器：迟到的取消不改判单件
                # 状态，任务级 cancelled 与否由 _run_task 按整体文件状态判定
                f.status = "done"
                bus.publish("file_update", _file_evt(t, f))

        # 合并产物的题名/文件名：取源目录名（§6.1）
        name = _MERGE_STEM
        if t.source_folder:
            from .core import catalog

            name = catalog.safe_filename(Path(t.source_folder).name) or _MERGE_STEM
        out = out_dir / f"{name}.pdf"
        if not t.ocr_fallback:
            t.engine_name = metrics.engine
        t0 = time.perf_counter()
        try:
            if need_ocr:
                searchable.build_searchable_pdf_iter(
                    _merged_pages(), dpi, quality, out,
                    meta={"title": name, "producer": "ov-pdf-convert"},
                    cancel_check=lambda: _raise_if_cancelled(t),
                )
            else:
                searchable.build_image_pdf_iter(
                    ((fr, deg) for fr, _l, deg in _merged_pages()),
                    dpi, quality, out,
                    meta={"title": name, "producer": "ov-pdf-convert"},
                    cancel_check=lambda: _raise_if_cancelled(t),
                )
        except _Cancelled:
            return  # 组装器未写正式产物（.part 机制），直接收尾
        except ValueError:
            # 一页都没成功（全部输入文件失败）时组装器会抛「没有可写入的页」。
            # 这条异常会盖掉任务级「N 个文件处理失败：<首个原因>」的汇总，
            # 让用户只看到一句笼统的话；此处吞掉并走统一收尾，保留逐文件原因。
            if total_pages:
                raise  # 有成功页却组装失败：真异常，照常上抛
            return
        if total_pages == 0:
            return  # 没有任何成功页（旧 `not all_frames` 语义）
        assemble_ms = (time.perf_counter() - t0) * 1000.0
        metrics.add_pages(total_pages, "assemble", assemble_ms / max(total_pages, 1))
        if need_ocr:
            # 高亮框落盘（/api/boxes 按需读盘），不在内存里常驻
            _boxes_sidecar(out, boxes)
            boxes.clear()
        # 合并产物挂在第一个文件上展示
        files[0].outputs.append({"name": out.name, "path": str(out), "kind": "pdf"})
        files[0].stage_ms["assemble"] = assemble_ms
        _ = failed  # 状态汇总由 _run_task 统一判定（含 error 文件）

    def _safe_file(self, t: Task, f: FileState) -> None:
        if t.cancelled:
            f.status = "cancelled"
            return
        # 跳过已存在：与合并页同语义（勾了「覆盖」则优先覆盖）
        if bool(t.options.get("skip_existing", False)) and not bool(t.options.get("overwrite", False)):
            src = Path(t.paths[f.name])
            out_root = Path(t.out_dir) if t.out_dir else settings.DATA_DIR / t.id / "out"
            rel = t.rel.get(f.name, "")
            stem = t.stems.get(f.name) or src.stem
            # 页数优先用任务快照（FileState.pages，路由层扫描/复核时已数好）；
            # 没快照（pages=0）才现场数页，保持旧 fallback
            try:
                pages = f.pages if f.pages > 0 else _page_count(src)
            except Exception:
                pages = 0
            out = _convert_out_path(t.target, out_root, rel, stem, pages, t.options)
            if out.exists():
                f.status = "skipped"
                f.pages = pages
                f.pages_done = pages
                _log(t, "info", f"跳过（已存在）：{out.name}")
                bus.publish("task_update", t.summary())
                return
        f.status = "running"
        bus.publish("task_update", t.summary())
        try:
            self._dispatch(t, f)
        except _Cancelled:
            f.status = "cancelled"
            bus.publish("task_update", t.summary())
            return
        except Exception as e:
            f.status = "error"
            f.error = humanize(e)
            # 必须写进 t.logs：导出日志（/api/tasks/{tid}/log）里要能看到「文件名 + 中文原因」，
            # 只发 WebSocket 事件的话任务结束、页面刷新后日志里就没有失败原因了（QA FAIL-2）。
            _log(t, "error", f"{f.name} 处理失败：{f.error}")
            _print_trace_exc()
            bus.publish("task_update", t.summary())
            return
        # dispatch 正常返回且落了产物 = 文件已完整写出：迟到的取消不改判；
        # 只有 dispatch 因取消提前返回（无产物，如 _image2pdf 的 OCR 中途取消）
        # 才记 cancelled —— 任务级状态仍由 _run_task 统一判定。
        f.status = "cancelled" if (t.cancelled and not f.outputs) else "done"
        bus.publish("task_update", t.summary())

    # ---------- 分发 ----------
    def _dispatch(self, t: Task, f: FileState) -> None:
        src = Path(t.paths[f.name])
        out_dir = Path(t.out_dir) if t.out_dir else settings.DATA_DIR / t.id / "out"
        # 通用转换保持源目录结构：out/<源相对目录>/<原名换扩展名>（§6.1）
        out_dir = _convert_out_dir(out_dir, t.rel.get(f.name, ""), t.options)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = t.stems.get(f.name) or src.stem
        if t.target == "image2pdf":
            self._image2pdf(t, f, src, out_dir, stem)
        elif t.target == "pdf2png":
            self._pdf2images(t, f, src, out_dir, stem, "png")
        elif t.target == "pdf2jpg":
            self._pdf2images(t, f, src, out_dir, stem, "jpg")
        elif t.target == "pdf2tiff":
            self._pdf2images(t, f, src, out_dir, stem, "tiff")
        elif t.target == "tiff2png":
            self._frames2png(t, f, src, out_dir, stem)
        elif t.target == "png2tiff":
            self._frames2tiff(t, f, src, out_dir, stem)
        else:
            raise ValueError(f"未知转换方向: {t.target}")

        # ---------- 方向 ----------
    def _create_cpu_ocr_engine(self):
        """Create a warmed CPU OCR engine, closing it if initialization fails."""
        from .core.ocr.factory import create_engine

        cpu = create_engine("builtin-cpu")
        try:
            cpu.warmup()
        except Exception:
            self._close_engine(cpu)
            raise
        return cpu

    def _switch_task_thread_to_cpu(self, t: Task, eng, context: str,
                                   cause: Exception | None = None):
        """只替换当前线程的 DML 引擎；任务标记使其它线程在下次 OCR 前跟进。"""
        ident = threading.get_ident()
        with t._ocr_fallback_lock:
            t.ocr_fallback = True
            if cause is not None and not t.ocr_fallback_reason:
                t.ocr_fallback_reason = _exception_summary(cause)

            with self._engine_lock:
                current = self._engines.get(ident, eng)
                if current is not None and not _is_dml_engine(current):
                    return current
                # The failed DML call has returned on this thread; remove and close only
                # its own engine before warming CPU. A failed CPU warmup must not leave
                # the broken remote process registered for a later task.
                self._engines.pop(ident, None)
            if current is not None:
                self._close_engine(current)

            cpu = self._create_cpu_ocr_engine()
            with self._engine_lock:
                self._engines[ident] = cpu

            t.ocr_fallback_count += 1
            t.engine_name = cpu.name
            metrics.engine = cpu.name
            metrics.device = cpu.device
            reason = _exception_summary(cause) if cause is not None else (
                t.ocr_fallback_reason or "任务中的其他 worker 已触发降级"
            )
            _log(
                t, "warning",
                f"{context} DirectML→builtin-cpu 降级，关闭当前线程 DML 引擎；"
                f"本次 OCR 页会重试/后续复用 CPU；原因：{reason}",
            )
            return cpu

    def _ocr_call(self, t: Task | None, call, context: str):
        """只包住真正的 OCR 调用：DML 运行错误可降级，最多在 CPU 重试一次。"""
        if t is not None and t.ocr_fallback:
            with self._engine_lock:
                current = self._engines.get(threading.get_ident())
            # 尚未拿过引擎的线程直接以 CPU 起步；不能为一个未使用过的线程
            # 增加一次降级计数，也不需要先创建再关掉 DML。
            if current is None:
                eng = self._create_cpu_ocr_engine()
                with self._engine_lock:
                    self._engines[threading.get_ident()] = eng
                t.engine_name = eng.name
                metrics.engine = eng.name
                metrics.device = eng.device
            elif _is_dml_engine(current):
                eng = self._switch_task_thread_to_cpu(t, current, context)
            else:
                eng = current
        else:
            eng = self.engine()
        try:
            return call(eng)
        except Exception as exc:
            if t is None or not _is_dml_engine(eng) or not _is_dml_ocr_fallback_error(exc):
                raise
            cpu = self._switch_task_thread_to_cpu(t, eng, context, exc)
            return call(cpu)  # 单次 CPU 重试；失败原样交给调用方

    def _ocr_quick(self, frame, use_cls: bool = True, t: Task | None = None,
                   context: str = "方向判定"):
        """判向用的轻量 OCR：本线程引擎，但**不计**指标（避免污染吞吐统计）。

        ``use_cls=False`` 关掉 180° 分类器，用于「哪个候选是正立」的投票。
        """
        return self._ocr_call(t, lambda eng: eng.run(frame, use_cls=use_cls), context)

    def _orient_frame(self, frame, t: Task | None = None, ocr_context: str = "OCR"):
        """人工兜底旋转 + 判「文字方向」，返回 ``(frame_out, deg_text)``。

        ``frame_out`` 只在**人工 ``rotate_deg``** 时被旋转（那是用户明确要求改产物方向）；
        自动判向**不动帧** —— 产物页面与源文件保持一致，``deg_text`` 交给
        流式组装器（:func:`app.core.searchable.build_searchable_pdf_iter`）去把
        文字层转正后映射回原图真实位置。

        两级判定（见 :mod:`app.core.orient`）：先看**条带厚度变异系数**
        （:func:`app.core.orient.looks_sideways`，纯 numpy，几毫秒），可疑时再拿
        缩略图试转 90/270 各跑一次 OCR，取识别质量高的角度 —— 90 与 270
        只靠投影分不出来，必须让 OCR 投票。``options["auto_rotate"]`` 默认开。
        """
        deg_manual = 0
        if t is not None:
            try:
                deg_manual = int(t.options.get("rotate_deg") or 0) % 360
            except (TypeError, ValueError):
                deg_manual = 0
            if deg_manual not in (0, 90, 180, 270):
                deg_manual = 0
        if deg_manual:  # 人工指定优先：先把图转到位再判
            frame = orient.rotate_cw(frame, deg_manual)
        if t is not None and not bool(t.options.get("auto_rotate", True)):
            return frame, 0
        sideways, ev = orient.looks_sideways(frame)
        if not sideways:  # 便宜的预筛：绝大多数页在这里就结束
            return frame, 0
        small = orient.downscale(frame)
        # 真判据：OCR 框是「扁而宽」（横排）还是「高而窄」（竖排）。
        # 只看投影会把「窄栏排版」的正常页误判成侧躺（考卷里有 24 页中招）。
        if t is None:
            base_lines = self._ocr_quick(small)
        else:
            base_lines = self._ocr_quick(
                small, t=t, context=f"{ocr_context} 判向基准"
            )
        if (len(base_lines) < orient.MIN_BOXES
                or orient.vertical_ratio(base_lines) < orient.VERTICAL_BOX_RATIO):
            return frame, 0
        cands: list[tuple[int, float, float, int]] = []   # (deg, 识别质量, 左缘分, 行数)
        # 关键：投票时必须关掉 180° 分类器。分类器会把「上下颠倒」的候选也逐行翻正，
        # 两个候选的识别分就都一样了（实测 0.996 vs 0.987），判向失去判据。
        # 关掉之后正立候选 ≈0.99、颠倒候选 ≈0.63，区分度足够。
        for deg in (90, 270):
            rotated = orient.rotate_cw(small, deg)
            if t is None:
                lines = self._ocr_quick(rotated, use_cls=False)
            else:
                lines = self._ocr_quick(
                    rotated, use_cls=False, t=t,
                    context=f"{ocr_context} 判向 {deg}° 候选",
                )
            cands.append((deg, orient.text_score(lines), orient.align_score(lines), len(lines)))
        usable = [c for c in cands if c[3] >= 2] or cands
        pick = max(usable, key=lambda c: (round(c[1], 3), c[3]))
        best_deg, best_score = pick[0], pick[1]
        # 两个候选分不开时宁可不转（误转会把文字层整体转 180°）
        if len(usable) == 2 and abs(usable[0][1] - usable[1][1]) < ORIENT_MIN_SCORE_DIFF:
            best_deg, best_score = 0, 0.0
        if not best_deg or best_score <= 0:
            return frame, 0
        if t is not None:
            _log(t, "info",
                 f"侧躺转正 {best_deg}°（竖排框 {orient.vertical_ratio(base_lines):.2f}，"
                 f"空白列比 {ev['col_blank']} / 行比 {ev['row_blank']}，"
                 f"cv_y {ev['cv_y']} / cv_x {ev['cv_x']}，"
                 f"识别分 {[round(c[1], 3) for c in cands]}，行数 {[c[3] for c in cands]}）")
        return frame, best_deg

    def _ocr_oriented(self, frame, deg: int, t: Task | None = None,
                      context: str = "OCR"):
        """把图顺时针转 ``deg`` 再 OCR（只为识别，帧本身不改）。"""
        return self._ocr_page(
            orient.rotate_cw(frame, deg) if deg else frame, t=t, context=context
        )

    @staticmethod
    def _boxes_from_lines(lines, frame, deg: int) -> list[dict]:
        """OCR 行 → 归一化高亮框；``deg`` 非 0 时先映射回原图坐标。"""
        W, H = frame.size
        out: list[dict] = []
        for ln in lines:
            xs = [float(q[0]) for q in ln.box]
            ys = [float(q[1]) for q in ln.box]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            if deg:
                x0, y0, x1, y1 = orient.unrotate_box((x0, y0, x1, y1), deg, (W, H))
            out.append({
                "x0": x0 / W, "y0": y0 / H, "x1": x1 / W, "y1": y1 / H,
                "text": ln.text, "score": round(ln.score, 4),
            })
        return out

    # ---------- 各转换路径 ----------
    def _ocr_page(self, frame, t: Task | None = None, context: str = "OCR"):
        """对已解码页面执行 OCR；失败降级边界严格限制在引擎调用周围。"""
        t0 = time.perf_counter()
        lines = self._ocr_call(t, lambda eng: eng.run(frame), context)
        ms = (time.perf_counter() - t0) * 1000.0
        metrics.add_pages(1, "ocr", ms)
        return lines, ms

    def _ocr_batch_pages(self, t: Task | None = None) -> int:
        """一次送几页：引擎包声明 > ``OV_OCR_BATCH_PAGES`` > 1（逐页，旧行为）。"""
        with self._engine_lock:
            eng = self._engines.get(threading.get_ident())
        if eng is None and t is not None and t.ocr_fallback:
            eng = self._create_cpu_ocr_engine()
            with self._engine_lock:
                self._engines[threading.get_ident()] = eng
            t.engine_name = eng.name
            metrics.engine = eng.name
            metrics.device = eng.device
        elif eng is None:
            eng = self.engine()
        n = int(getattr(eng, "batch_pages", 0) or 0)
        if n <= 0:
            n = int(settings.OCR_BATCH_PAGES or 0)
        return max(1, n)

    def _ocr_frames(self, frames, degs, t: Task | None = None):
        """成批识别（``frames`` 已判向、未旋转）。

        返回 ``(逐页 lines, 总耗时 ms)``。批量大小 1 时与 ``_ocr_oriented`` 逐页等价；
        批量 >1 时 det 仍逐页、cls/rec 合并成大批次（GPU 才有活干）。如果 DML
        批调用失败，整批在 CPU 上按页重试；解码和 PDF 写盘都不在降级异常边界内。
        """
        size = self._ocr_batch_pages(t)
        out: list[list] = []
        total_ms = 0.0
        i = 0
        while i < len(frames):
            if t is not None and t.cancelled:
                break
            part = frames[i:i + size]
            part_degs = degs[i:i + size]
            oriented = [
                orient.rotate_cw(fr, d) if d else fr for fr, d in zip(part, part_degs)
            ]

            def _run_batch(eng, frames=oriented):
                # CPU fallback uses bounded one-page calls so retry cannot recreate
                # the same oversized batch that exhausted the DML engine.
                if t is not None and t.ocr_fallback:
                    return [eng.run(fr) for fr in frames]
                try:
                    return eng.run_many(frames)
                except AttributeError:  # 老引擎只有逐页接口
                    return [eng.run(fr) for fr in frames]

            t0 = time.perf_counter()
            got = self._ocr_call(
                t, _run_batch, f"{t.target if t else 'OCR'} 第 {i + 1}-{i + len(part)} 页 OCR"
            )
            total_ms += (time.perf_counter() - t0) * 1000.0
            out.extend(got)
            i += size
        metrics.add_pages(len(out), "ocr", total_ms / max(len(out), 1))
        return out, total_ms

    def _ensure_complete_frames(self, src: Path, got: int, f: FileState) -> None:
        """全量转换的页数自检：读出帧数必须等于任务快照/可计页数（AUD-05）。"""
        from .core import archive

        expected = int(f.pages or 0)
        if expected <= 0:
            info = archive.page_count_info(src)
            expected = int(info.get("pages") or 0) if info.get("ok") else 0
        if expected and got != expected:
            raise ValueError(
                f"{src.name}：读取到 {got} 帧，与可计页数 {expected} 帧不符；"
                "文件可能损坏或被截断，已停止输出"
            )

    def _image2pdf(self, t: Task, f: FileState, src: Path, out_dir: Path, stem: str) -> None:
        dpi = int(t.options.get("dpi", settings.DEFAULT_DPI))
        quality = int(t.options.get("jpeg_quality", settings.JPEG_QUALITY))
        # 输出格式（§6.0）：searchable = 双层 PDF（做 OCR）；pdf = 仅图像层（跳过 OCR）
        _fmt, need_ocr, _ext = _output_format(t.options)

        t0 = time.perf_counter()
        # AUD-05：完整转换必须读完所有帧，绝不能沿用 500 帧的有界预览截断
        frames = raster.read_frames(src, max_frames=None)
        decode_ms = (time.perf_counter() - t0) * 1000.0
        self._ensure_complete_frames(src, len(frames), f)
        f.pages = len(frames)
        metrics.add_pages(len(frames), "decode", decode_ms / max(len(frames), 1))
        f.stage_ms["decode"] = decode_ms

        # 方向：EXIF 已在 read_frames 处理；整页侧躺只影响「OCR 怎么读」，
        # 产物页面保持源方向，文字层由 degs 映射回原位。
        degs: list[int] = []
        for i, fr in enumerate(frames):
            fr2, deg = self._orient_frame(
                fr, t, f"{f.name} 第 {i + 1} 页 OCR"
            )
            frames[i] = fr2
            degs.append(deg)
        if any(degs):
            f.stage_ms["orient_pages"] = float(sum(1 for d in degs if d))

        page_lines: list = []
        boxes: list = []
        ocr_ms = 0.0
        if need_ocr:
            if t.cancelled:
                return
            lines_all, ocr_ms = self._ocr_frames(frames, degs, t)
            if t.cancelled or len(lines_all) != len(frames):
                return  # 中途取消：别拿「页数不齐」的结果去组装
            for i, lines in enumerate(lines_all):
                page_lines.append(lines)
                f.pages_done = i + 1
                for b in self._boxes_from_lines(lines, frames[i], degs[i]):
                    b["page"] = i
                    boxes.append(b)
            # 高亮框**不**留在 t.boxes：_finish_task 收尾会清空它（任务结束即释放），
            # /api/boxes 要能随时读到，所以统一落盘 sidecar（与分件/合并路径一致）
            f.stage_ms["ocr"] = ocr_ms
            if not t.ocr_fallback:
                t.engine_name = metrics.engine
        else:
            f.pages_done = len(frames)

        t0 = time.perf_counter()
        out = out_dir / f"{stem}.pdf"
        if need_ocr:
            searchable.build_searchable_pdf(
                frames, page_lines, dpi, quality, out,
                meta={"title": stem, "producer": "ov-pdf-convert"},
                rotations=degs,
                cancel_check=lambda: _raise_if_cancelled(t),
            )
        else:
            searchable.build_image_pdf(
                frames, dpi, quality, out,
                meta={"title": stem, "producer": "ov-pdf-convert"},
                cancel_check=lambda: _raise_if_cancelled(t),
            )
        assemble_ms = (time.perf_counter() - t0) * 1000.0
        metrics.add_pages(len(frames), "assemble", assemble_ms / max(len(frames), 1))
        f.stage_ms["assemble"] = assemble_ms
        f.outputs.append({"name": out.name, "path": str(out), "kind": "pdf"})
        if need_ocr:
            # 落盘「<产物目录>/_boxes/<产物名>.json」，/api/boxes 按需读盘
            _boxes_sidecar(out, boxes)

    def _pdf2images(self, t: Task, f: FileState, src: Path, out_dir: Path, stem: str, kind: str) -> None:
        dpi = int(t.options.get("dpi", settings.DEFAULT_DPI))
        t0 = time.perf_counter()
        frames, rstats = pdfrender.pdf_to_frames(src, dpi)
        ms = (time.perf_counter() - t0) * 1000.0
        f.pages = len(frames)
        f.pages_done = len(frames)
        metrics.add_pages(rstats["rendered"], "render", ms / max(rstats["rendered"], 1))
        f.stage_ms["render"] = ms
        f.stage_ms["fastpath_extracted"] = float(rstats["extracted"])

        if kind == "png":
            f.outputs.extend(self._save_pngs(frames, out_dir, stem, dpi,
                                             zip_output=_zip_output(t.options)))
        elif kind == "jpg":
            quality = int(t.options.get("jpeg_quality", settings.JPEG_QUALITY))
            f.outputs.extend(self._save_jpgs(frames, out_dir, stem, dpi, quality=quality,
                                             zip_output=_zip_output(t.options)))
        else:
            f.outputs.append(self._save_tiff(frames, out_dir, stem, dpi))

    def _frames2png(self, t: Task, f: FileState, src: Path, out_dir: Path, stem: str) -> None:
        dpi = int(t.options.get("dpi", settings.DEFAULT_DPI))
        t0 = time.perf_counter()
        frames = raster.read_frames(src, max_frames=None)
        decode_ms = (time.perf_counter() - t0) * 1000.0
        self._ensure_complete_frames(src, len(frames), f)
        f.pages = len(frames)
        f.pages_done = len(frames)
        metrics.add_pages(len(frames), "decode", decode_ms / max(len(frames), 1))
        f.stage_ms["decode"] = decode_ms
        f.outputs.extend(self._save_pngs(frames, out_dir, stem, dpi,
                                         zip_output=_zip_output(t.options)))

    def _frames2tiff(self, t: Task, f: FileState, src: Path, out_dir: Path, stem: str) -> None:
        dpi = int(t.options.get("dpi", settings.DEFAULT_DPI))
        t0 = time.perf_counter()
        frames = raster.read_frames(src, max_frames=None)
        decode_ms = (time.perf_counter() - t0) * 1000.0
        self._ensure_complete_frames(src, len(frames), f)
        f.pages = len(frames)
        f.pages_done = len(frames)
        metrics.add_pages(len(frames), "decode", decode_ms / max(len(frames), 1))
        f.stage_ms["decode"] = decode_ms
        f.outputs.append(self._save_tiff(frames, out_dir, stem, dpi))

    # ---------- 输出 ----------
    def _save_pngs(self, frames, out_dir: Path, stem: str, dpi: int,
                   zip_output: bool = False) -> list[dict]:
        """逐页落盘：默认 ``<stem>/p001.png``…；``zip_output`` 时多页打 ``<stem>.png.zip``。

        ``zip_output=True`` 且只有一页仍是一张 ``<stem>.png``（一张图没必要打包）。
        zip 内含 ``<stem>/p001.png``…：解压后与「不压缩」的目录结构一致，多个源文件
        的 zip 解到同一个文件夹也不会互相覆盖。
        """
        if not frames:
            return []
        if zip_output:
            if len(frames) == 1:
                out = out_dir / f"{stem}.png"
                raster.save_png(frames[0], out, dpi)
                return [{"name": out.name, "path": str(out), "kind": "png"}]
            base = out_dir / f"{stem}.png.zip"
            with zipfile.ZipFile(base, "w", zipfile.ZIP_DEFLATED) as zf:
                for i, fr in enumerate(frames, 1):
                    zf.writestr(f"{stem}/p{i:03d}.png", raster.png_bytes(fr, dpi))
            return [{"name": base.name, "path": str(base), "kind": "zip"}]
        sub = _page_dir(out_dir, stem)
        outs = []
        for i, fr in enumerate(frames, 1):
            out = sub / f"p{i:03d}.png"
            raster.save_png(fr, out, dpi)
            outs.append({"name": f"{stem}/p{i:03d}.png", "path": str(out), "kind": "png"})
        return outs

    def _save_jpgs(self, frames, out_dir: Path, stem: str, dpi: int,
                   quality: int | None = None, zip_output: bool = False) -> list[dict]:
        """逐页落盘：默认 ``<stem>/p001.jpg``…；``zip_output`` 时多页打 ``<stem>.jpg.zip``。"""
        quality = int(settings.JPEG_QUALITY if quality is None else quality)
        if not frames:
            return []
        if zip_output:
            if len(frames) == 1:
                out = out_dir / f"{stem}.jpg"
                raster.save_jpg(frames[0], out, quality)
                return [{"name": out.name, "path": str(out), "kind": "jpg"}]
            base = out_dir / f"{stem}.jpg.zip"
            with zipfile.ZipFile(base, "w", zipfile.ZIP_DEFLATED) as zf:
                for i, fr in enumerate(frames, 1):
                    zf.writestr(f"{stem}/p{i:03d}.jpg", raster.jpg_bytes(fr, quality, dpi))
            return [{"name": base.name, "path": str(base), "kind": "zip"}]
        sub = _page_dir(out_dir, stem)
        outs = []
        for i, fr in enumerate(frames, 1):
            out = sub / f"p{i:03d}.jpg"
            raster.save_jpg(fr, out, quality)
            outs.append({"name": f"{stem}/p{i:03d}.jpg", "path": str(out), "kind": "jpg"})
        return outs

    def _save_tiff(self, frames, out_dir: Path, stem: str, dpi: int) -> dict:
        out = out_dir / f"{stem}.tiff"
        raster.save_tiff(frames, out, dpi)
        return {"name": out.name, "path": str(out), "kind": "tiff"}


pipeline = Pipeline()
