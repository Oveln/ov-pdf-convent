"""分件表声明与目录绑定；纯内存规划，不打开源文件。"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import TypedDict


class DeclaredPlan(TypedDict):
    volumes: list[dict]
    ok: bool
    blocked: list[str]


def enabled() -> bool:
    return os.environ.get("OV_DECLARED_PLAN", "1") != "0"


def normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", str(value)).strip().casefold()


def _serial(value: str) -> str | None:
    match = re.search(r"(\d+)$", normalize(value))
    return str(int(match[1])) if match else None


def directories_for(entries, root) -> list[str]:
    if root is None:
        return []
    names = []
    for _name, path in entries:
        try:
            parts = Path(path).relative_to(root).parts
        except ValueError:
            return []
        if len(parts) < 2:
            return []
        if parts[0] not in names:
            names.append(parts[0])
    return names


def derive_declared_volumes(rows, directories, mode) -> DeclaredPlan:
    from .sheet import SheetRow, parse_page_spec

    dirs = [str(d.get("name") or d.get("path") or "") if isinstance(d, dict)
            else str(d) for d in directories]
    groups = []
    for raw in rows:
        row = SheetRow.from_dict(raw)
        if groups and groups[-1][0] == row.volume_no:
            groups[-1][1].append(row)
        else:
            groups.append((row.volume_no, [row]))
    output, blocked, used, seen = [], [], set(), set()
    # 先保留同名目录，防止推断抢占其它卷的精确绑定。
    exact_keys = {normalize(name) for name, _ in groups}
    serials = [_serial(name) for name, _ in groups]
    for name, items in groups:
        reason = ""
        key = normalize(name)
        matches = [d for d in dirs if normalize(d) == key]
        binding = "name"
        if not matches:
            serial = _serial(name)
            matches = [d for d in dirs if serial is not None and _serial(d) == serial
                       and normalize(d) not in exact_keys]
            if serials.count(serial) != 1:
                matches = []
            binding = "inferred"
        directory = matches[0] if len(matches) == 1 else ""
        if mode != "volume":
            reason = "当前不是按卷模式，无法按卷规划"
        elif not key or key in seen:
            reason = "卷号为空、重复或不连续"
        elif len(matches) != 1 or directory in used:
            reason = f"卷号 {name} 无法唯一绑定目录（目录名：{'、'.join(dirs)}）"
        seen.add(key)
        if directory:
            used.add(directory)
        parsed = [parse_page_spec(r.page_spec) for r in items]
        last_start, last_end = parsed[-1]
        pages = max((max(a or 0, b or 0) for a, b in parsed), default=0)
        if last_start is None or last_end is None:
            reason = reason or "末件页号未写成闭区间（例：12-18）"
        spans = []
        for i, (start, end) in enumerate(parsed):
            if end is None and i + 1 < len(parsed):
                nxt = parsed[i + 1][0]
                end = nxt - 1 if nxt is not None else None
            if start is None or end is None or start < 1 or end < start:
                reason = reason or "页号无效或终止页小于起始页"
            else:
                spans.append((start, end))
        cursor = 1
        for start, end in spans:
            if start != cursor:
                reason = reason or "声明页号存在空洞、重叠或乱序（应从第 1 页连续排到尾页）"
            cursor = end + 1
        if cursor != pages + 1:
            reason = reason or "声明页号未完整覆盖卷（末件应写到本卷最后一页）"
        item = {"name": name, "dir": directory, "declared_pages": pages if last_end is not None else None,
                "pages_in_sheet": pages, "binding": binding if directory else "",
                "page_basis": "declared", "actual_pages": None,
                "ok": not reason, "reason": reason}
        output.append(item)
        if reason:
            blocked.append(f"案卷 {name}：{reason}")
    if not groups:
        blocked.append("分件表为空")
    return {"volumes": output, "ok": not blocked, "blocked": blocked}
