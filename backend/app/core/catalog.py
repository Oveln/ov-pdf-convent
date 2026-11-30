"""案卷命名与分卷：文件名渲染、安全化、按案卷归组（纯函数，无框架依赖）。

契约见 ``docs/设计/分件合并设计.md`` §1.5（命名、布局）与 §1.6（目录导出）。
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

from .sheet import SheetRow

#: Windows 文件名非法字符（含控制字符）
_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
#: 命名模板占位符 ``{file_no}`` / ``{title}`` ……
_PLACEHOLDER_RE = re.compile(r"\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}")
#: Windows 保留设备名
_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{i}" for i in range(1, 10)]
    + [f"LPT{i}" for i in range(1, 10)]
)

#: 单段文件名长度上限（留出扩展名与路径余量）
DEFAULT_MAX_LEN = 120
#: 全部字段为空时的兜底名
DEFAULT_FALLBACK = "未命名"

#: 缺省命名模板（与设计文档 §1.5 一致）：只用件号；件号为空时
#: 渲染结果为空串，由 ``safe_filename()`` 兜底为「未命名」
DEFAULT_NAME_PATTERN = "{file_no}"


def _as_row(item: "SheetRow | Mapping[str, Any] | Any") -> SheetRow:
    """确保拿到 SheetRow（dict 自动转换）。"""
    return item if isinstance(item, SheetRow) else SheetRow.from_dict(item)


def safe_filename(
    name: Any,
    max_len: int = DEFAULT_MAX_LEN,
    fallback: str = DEFAULT_FALLBACK,
) -> str:
    """文件名安全化：非法字符 → ``_``，折叠多余下划线，去首尾空格与点，空结果兜底。"""
    text = "" if name is None else str(name)
    text = text.replace("\u3000", " ")  # 全角空格
    text = _ILLEGAL_RE.sub("_", text)
    text = re.sub(r"\s*_\s*", "_", text)  # 下划线两侧空白并入下划线
    text = re.sub(r"_{2,}", "_", text)  # 折叠连续下划线
    text = re.sub(r"\s{2,}", " ", text)  # 折叠连续空白
    text = text.strip(" ._")
    if max_len > 0 and len(text) > max_len:
        text = text[:max_len].strip(" ._")
    if not text:
        return fallback
    stem = text.split(".")[0].strip().upper()
    if stem in _RESERVED_NAMES:  # CON / NUL / COM1 … 不能作为文件名
        text = "_" + text
    return text


def render_name(pattern: str, row: "SheetRow | Mapping[str, Any]") -> str:
    """按模板渲染输出文件名。

    支持 ``{idx}`` ``{volume_no}`` ``{file_no}`` ``{title}`` ``{extra}``
    ``{start}`` ``{end}`` ``{pages}`` ``{g_start}`` ``{g_end}``；未知占位符或空字段
    渲染为空串，随后整体做文件名安全化（``\\/:*?"<>|`` → ``_``，折叠下划线，
    空结果兜底 ``未命名``）。
    """
    r = _as_row(row)
    values: dict[str, str] = {
        "idx": str(r.idx),
        "volume_no": r.volume_no,
        "file_no": r.file_no,
        "title": r.title,
        "extra": r.extra,
        "start": str(r.start) if r.start else "",
        "end": str(r.end) if r.end else "",
        "pages": str(r.pages) if r.pages else "",
        "g_start": str(r.g_start) if r.g_start else "",
        "g_end": str(r.g_end) if r.g_end else "",
    }
    text = _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), ""), str(pattern or ""))
    return safe_filename(text)


def split_by_volume(
    rows: "Sequence[Mapping[str, Any] | SheetRow] | Iterable[Mapping[str, Any] | SheetRow]",
) -> dict[str, list[SheetRow]]:
    """按案卷级档号归组，保持表内顺序；空档号归到 ``""`` 键。

    非连续的同卷行也会合到一组（用于 ``by_volume`` 布局）。若需要与
    :func:`app.core.sheet.resolve_rows` 的 ``volume`` 模式完全一致的**连续**分组，
    用 :func:`consecutive_volumes`。
    """
    groups: dict[str, list[SheetRow]] = {}
    for item in rows or []:
        r = _as_row(item)
        groups.setdefault(r.volume_no, []).append(r)
    return groups


def consecutive_volumes(
    rows: "Sequence[Mapping[str, Any] | SheetRow] | Iterable[Mapping[str, Any] | SheetRow]",
) -> list[tuple[str, list[SheetRow]]]:
    """按规定顺序切「连续相同案卷」分组，返回 ``[(档号, 行列表)]``。

    卷序 = 表内首次出现顺序，与 ``resolve_rows(mode="volume")`` 的全局页号换算一致。
    """
    groups: list[tuple[str, list[SheetRow]]] = []
    for item in rows or []:
        r = _as_row(item)
        if groups and groups[-1][0] == r.volume_no:
            groups[-1][1].append(r)
        else:
            groups.append((r.volume_no, [r]))
    return groups
