"""文件清单报表：把「文件名 → 页数」导出成可直接交付客户的 xlsx。

两个入口都落在这一个纯函数上（见 ``api/routes.py``）：

- **页流清单**（``/api/scan/export``）：按扫描顺序累加页数，给出每份扫描件在页流
  中的起止页 —— 第 k 个文件 ``start = 前面页数之和 + 1``、``end = start + pages - 1``；
- **任务清单**（``/api/tasks/{tid}/export``）：逐文件给出页数、中文状态与输出文件名。

样式约定与 ``core/sheet.py`` 保持一致：表头加粗 + 灰底 + 细边框 + 冻结首行，
末尾追加一行合计，列宽按内容给足。模块不依赖 FastAPI / 全局配置，可单独调用。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

#: 每列：(取值键, 表头, 列宽, 对齐) —— 顺序即导出列顺序，改列要同步前端按钮文案
COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("seq", "序号", 6, "center"),
    ("name", "文件名", 40, "left"),
    ("kind", "类型", 10, "center"),
    ("pages", "页数", 8, "center"),
    ("start", "起始页", 9, "center"),
    ("end", "结束页", 9, "center"),
    ("size", "大小(KB)", 11, "center"),
    ("status", "状态", 9, "center"),
    ("outputs", "输出文件", 34, "left"),
    # 失败件直接在清单里给出原因与下一步（省得用户回软件里逐行找）
    ("error", "失败原因", 40, "left"),
    ("hint", "处理建议", 34, "left"),
)

_HEADER_FILL = PatternFill("solid", fgColor="EEF1F5")
_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEADER_FONT = Font(bold=True, size=11)
_TOTAL_FONT = Font(bold=True, size=11)
_CENTER = Alignment(horizontal="center", vertical="center")
_LEFT = Alignment(horizontal="left", vertical="center")

#: 空值占位：xlsx 里留空格容易被当成漏填，起止页/合计统一写「—」
_EMPTY = "—"
#: 工作表名不允许的字符（Excel 硬限制）
_BAD_TITLE = re.compile(r"[\\/*?:\[\]]")


# ---------------------------------------------------------------- 宽松取值


def _as_int(value: Any, default: int = 0) -> int:
    """宽松转 int：浮点截断、数字文本解析、失败取默认值。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == value and value not in (float("inf"), float("-inf")) else default
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        if not s:
            return default
        try:
            return int(float(s))
        except ValueError:
            return default
    return default


def _as_text(value: Any) -> str:
    """宽松转 str 并去首尾空白；None → 空串，整数值浮点去掉 ``.0``。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _outputs_text(value: Any) -> str:
    """输出文件名：列表用 ``、`` 连接（一个文件多份输出时表里一行可读）。"""
    if isinstance(value, (list, tuple, set)):
        return "、".join(t for t in (_as_text(v) for v in value) if t)
    return _as_text(value)


def _kb(size: Any) -> float:
    """字节 → KB（保留 1 位小数）。"""
    return round(max(0, _as_int(size)) / 1024, 1)


def _span(start: Any, end: Any) -> tuple[int | str, int | str]:
    """起止页：区间不合法（空文件 / 任务清单未定义页流）时统一写占位符。"""
    a, b = _as_int(start), _as_int(end)
    return (a, b) if a >= 1 and b >= a else (_EMPTY, _EMPTY)


def _sheet_title(title: str) -> str:
    """工作表名：去掉 xlsx 非法字符并截到 31 字，空标题回退「文件清单」。"""
    name = _BAD_TITLE.sub("_", str(title or "").strip())[:31].strip()
    return name or "文件清单"


# ---------------------------------------------------------------- 写出


def _put(ws, row: int, col: int, value: Any, *, align: str, bold: bool = False) -> None:
    """写一个单元格并套上边框 / 对齐 / 数字格式。"""
    cell = ws.cell(row=row, column=col, value=value)
    cell.border = _BORDER
    cell.alignment = _CENTER if align == "center" else _LEFT
    if bold:
        cell.font = _TOTAL_FONT
    if isinstance(value, int) and not isinstance(value, bool):
        cell.number_format = "0"
    elif isinstance(value, float):
        cell.number_format = "0.0"


def write_files_xlsx(
    rows: Sequence[Mapping[str, Any]],
    out_path: str | Path,
    *,
    title: str = "文件清单",
) -> Path:
    """写出「文件名 → 页数」清单 xlsx，返回落盘路径。

    ``rows`` 每项支持 ``name / kind / pages / start / end / size / status / outputs``，
    缺失键按空值处理（容错，调用方不必补全）；``size`` 单位是**字节**，写表时换算成
    KB 并保留 1 位小数；``outputs`` 是列表时用 ``、`` 连接。

    末尾追加合计行：总页数 = 各文件页数之和，总大小 = 各文件字节之和 / 1024；行数
    恒为 ``len(rows) + 2``（表头 + 数据 + 合计）。``title`` 同时作为工作表名。
    """
    items: list[dict[str, Any]] = [dict(r) for r in (rows or []) if isinstance(r, Mapping)]

    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(title)

    for col, (_key, header, width, _align) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[1].height = 20

    for i, item in enumerate(items):
        r = i + 2
        start, end = _span(item.get("start"), item.get("end"))
        values: dict[str, Any] = {
            "seq": i + 1,
            "name": _as_text(item.get("name")),
            "kind": _as_text(item.get("kind")),
            "pages": max(0, _as_int(item.get("pages"))),
            "start": start,
            "end": end,
            "size": _kb(item.get("size")),
            "status": _as_text(item.get("status")),
            "outputs": _outputs_text(item.get("outputs")),
            "error": _as_text(item.get("error")),
            "hint": _as_text(item.get("hint")),
        }
        for col, (key, _header, _width, align) in enumerate(COLUMNS, start=1):
            _put(ws, r, col, values[key], align=align)

    total_r = len(items) + 2
    total_pages = sum(max(0, _as_int(item.get("pages"))) for item in items)
    total_kb = round(sum(max(0, _as_int(item.get("size"))) for item in items) / 1024, 1)
    total_values: dict[str, Any] = {
        "seq": "合计",
        "name": _EMPTY,
        "kind": _EMPTY,
        "pages": total_pages,
        "start": "",
        "end": "",
        "size": total_kb,
        "status": "",
        "outputs": "",
        "error": "",
        "hint": "",
    }
    for col, (key, _header, _width, align) in enumerate(COLUMNS, start=1):
        _put(ws, total_r, col, total_values[key], align=align, bold=True)

    ws.freeze_panes = "A2"
    ws.sheet_view.zoomScale = 100

    out = Path(out_path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    wb.close()
    return out


#: 失败卷汇总列：与设计稿 §2.3 对齐（问题/声明/实测/涉及件数/处理建议）
FAILURE_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("volume", "案卷", 26, "left"),
    ("reason", "问题", 46, "left"),
    ("declared", "声明页数", 10, "center"),
    ("actual", "实测页数", 10, "center"),
    ("items", "涉及件数", 10, "center"),
    ("files", "涉及文件", 46, "left"),
    ("advice", "处理建议", 40, "left"),
)

_VOLUME_KIND_ADVICE = {
    "short": "核对分件表声明页数与扫描件，补齐缺页后重做该卷",
    "extra": "核对是否多扫或错拼了文件，修正声明或源文件后重做该卷",
    "corrupt": "检查源文件能否正常打开，替换损坏文件后重做该卷",
    "source_changed": "源文件在校验后发生变化，确认文件已冻结后重新扫描并重做该卷",
    "binding": "按目录名重新绑定案卷，确认分件表与目录一致后重做该卷",
    "execution_error": "查看任务日志定位失败件，修复后重做该卷",
}


def write_volume_failures_xlsx(
    failures: Sequence[Mapping[str, Any]],
    out_path: str | Path,
    *,
    title: str = "失败卷汇总",
) -> Path:
    """失败卷汇总（案卷/问题/声明/实测/涉及件数/文件/建议），返回落盘路径。

    一行一卷；``affected_item_ids`` 与 ``files`` 去重后合并展示，``kind`` 决定处理建议。
    """
    items = [dict(f) for f in (failures or []) if isinstance(f, Mapping)]
    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(title)
    for col, (_key, header, width, _align) in enumerate(FAILURE_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[1].height = 20

    for i, item in enumerate(items):
        r = i + 2
        affected: list[str] = []
        for raw in item.get("affected_item_ids") or []:
            text = _as_text(raw)
            if text and text not in affected:
                affected.append(text)
        files: list[str] = []
        for raw in item.get("files") or []:
            text = _as_text(raw)
            if text and text not in files:
                files.append(text)
        if not files:
            files = list(affected)
        declared = item.get("declared_pages")
        actual = item.get("actual_pages")
        values = {
            "volume": _as_text(item.get("volume")) or f"卷{i + 1}",
            "reason": _as_text(item.get("reason")) or "未知原因",
            "declared": declared if declared is not None else _EMPTY,
            "actual": actual if actual is not None else _EMPTY,
            "items": len(affected),
            "files": "、".join(files),
            "advice": (_as_text(item.get("hint"))
                       or _VOLUME_KIND_ADVICE.get(str(item.get("kind") or ""), "查看任务日志定位原因后重做该卷")),
        }
        for col, (key, _header, _width, align) in enumerate(FAILURE_COLUMNS, start=1):
            _put(ws, r, col, values[key], align=align)
    ws.freeze_panes = "A2"
    ws.sheet_view.zoomScale = 100

    out = Path(out_path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    wb.close()
    return out


#: 元数据导出列（扫描完成即可导出，不必等转换）：案卷分组 + 卷内起止页
META_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("seq", "序号", 6, "center"),
    ("volume", "案卷", 26, "left"),
    ("name", "文件名", 40, "left"),
    ("kind", "类型", 10, "center"),
    ("pages", "页数", 8, "center"),
    ("start", "卷内起始页", 11, "center"),
    ("end", "卷内结束页", 11, "center"),
    ("size", "大小(KB)", 11, "center"),
)

#: 分件表附表列（导入分件表时追加「分件表」工作表）
SHEET_META_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("seq", "序号", 6, "center"),
    ("volume_no", "案卷级档号", 26, "left"),
    ("file_no", "文件级档号", 30, "left"),
    ("title", "题名", 40, "left"),
    ("page_spec", "页号", 14, "center"),
    ("pages", "页数", 8, "center"),
    ("status", "状态", 12, "center"),
)


def _first_segment(rel: str) -> str:
    """相对路径的一级目录名（案卷目录）；文件直接在根下时为空串。"""
    text = str(rel or "").replace("\\", "/").strip("/")
    return text.split("/", 1)[0] if "/" in text else ""


def write_meta_xlsx(
    files: Sequence[Mapping[str, Any]],
    out_path: str | Path,
    *,
    rows: Sequence[Mapping[str, Any]] | None = None,
    title: str = "元数据",
) -> Path:
    """扫描完成即可导出的元数据（不转换、不读文件内容）。

    ``files``：前端扫描结果（``name / rel / pages / size / kind``），``rel`` 是相对
    原图根目录的路径 —— 其一级目录即案卷目录，卷内起止页在该案卷内累加。

    ``rows`` 给定时（分件表已导入）追加第二个工作表「分件表」：文件级档号 / 题名 /
    页号 / 页数，状态列为「待转换」（导出时尚未转换）。
    """
    items: list[dict[str, Any]] = [dict(f) for f in (files or []) if isinstance(f, Mapping)]

    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_title(title)

    for col, (_key, header, width, _align) in enumerate(META_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[1].height = 20

    # 按案卷分组（保持页流顺序），卷内页号在各卷内累加
    order: list[str] = []
    buckets: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        vol = _first_segment(_as_text(item.get("rel")) or _as_text(item.get("name")))
        if vol not in buckets:
            buckets[vol] = []
            order.append(vol)
        buckets[vol].append(item)

    r = 2
    seq = 1
    total_pages = 0
    total_kb = 0.0
    for vol in order:
        cursor = 0
        for item in buckets[vol]:
            pages = max(0, _as_int(item.get("pages")))
            size_kb = _kb(item.get("size"))
            start, end = (cursor + 1, cursor + pages) if pages > 0 else (_EMPTY, _EMPTY)
            cursor += pages
            total_pages += pages
            total_kb += size_kb
            values: dict[str, Any] = {
                "seq": seq,
                "volume": vol,
                "name": _as_text(item.get("name")),
                "kind": _as_text(item.get("kind")),
                "pages": pages,
                "start": start,
                "end": end,
                "size": size_kb,
            }
            for col, (key, _header, _width, align) in enumerate(META_COLUMNS, start=1):
                _put(ws, r, col, values[key], align=align)
            r += 1
            seq += 1

    total_values: dict[str, Any] = {
        "seq": "合计",
        "volume": f"{len(order)} 卷" if len(order) > 1 else "",
        "name": _EMPTY,
        "kind": _EMPTY,
        "pages": total_pages,
        "start": "",
        "end": "",
        "size": round(total_kb, 1),
    }
    for col, (key, _header, _width, align) in enumerate(META_COLUMNS, start=1):
        _put(ws, r, col, total_values[key], align=align, bold=True)
    ws.freeze_panes = "A2"

    if rows:
        ws2 = wb.create_sheet("分件表")
        for col, (_key, header, width, _align) in enumerate(SHEET_META_COLUMNS, start=1):
            cell = ws2.cell(row=1, column=col, value=header)
            cell.font = _HEADER_FONT
            cell.fill = _HEADER_FILL
            cell.alignment = _CENTER
            cell.border = _BORDER
            ws2.column_dimensions[get_column_letter(col)].width = width
        ws2.row_dimensions[1].height = 20
        rr = 2
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping):
                continue
            values = {
                "seq": i + 1,
                "volume_no": _as_text(row.get("volume_no")),
                "file_no": _as_text(row.get("file_no")),
                "title": _as_text(row.get("title")),
                "page_spec": _as_text(row.get("page_spec")),
                "pages": max(0, _as_int(row.get("pages"))),
                "status": "待转换",
            }
            for col, (key, _header, _width, align) in enumerate(SHEET_META_COLUMNS, start=1):
                _put(ws2, rr, col, values[key], align=align)
            rr += 1
        ws2.freeze_panes = "A2"

    out = Path(out_path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    wb.close()
    return out
