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
    source_numbers = []
    for raw in rows:
        source_numbers.append(raw.get("source_row") if isinstance(raw, dict) else None)
        row = SheetRow.from_dict(raw)
        if groups and groups[-1][0] == row.volume_no:
            groups[-1][1].append(row)
        else:
            groups.append((row.volume_no, [row]))
    output, blocked, used, seen = [], [], set(), set()
    # 先保留同名目录，防止推断抢占其它卷的精确绑定。
    exact_keys = {normalize(name) for name, _ in groups}
    serials = [_serial(name) for name, _ in groups]
    first = 0
    for name, items in groups:
        reason = ""
        code = "volume_binding"
        problem_idx = first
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
            sample = '、'.join((matches or dirs)[:4]) or '无'
            reason = f"卷号 {name} 无法唯一绑定目录（目录名示例：{sample}），请检查来源层级和目录名"
        seen.add(key)
        if directory:
            used.add(directory)
        parsed = [parse_page_spec(r.page_spec) for r in items]
        last_start, last_end = parsed[-1]
        pages = max((max(a or 0, b or 0) for a, b in parsed), default=0)
        # 末行单值只声明起点；不能猜它恰好是一页。先报更早出现的空洞/重叠，
        # 若前段连续，再指向尾件并给出闭区间写法。
        tail_missing = not reason and last_start is not None and last_start > 0 and last_end is None
        cursor = 1
        for i, (start, end) in enumerate(parsed):
            if reason:
                break
            if start is None or start < 1:
                code, problem_idx = "invalid_page_spec", first + i
                reason = f"档号 {items[i].file_no or '未填'} 的页号无效，请核对起止页"
                break
            if end is None:
                if i == len(parsed) - 1:
                    break
                nxt = parsed[i + 1][0]
                if nxt is None:
                    code, problem_idx = "invalid_page_spec", first + i + 1
                    reason = f"档号 {items[i + 1].file_no or '未填'} 的页号无法确定，请核对起始页"
                    break
                end = nxt - 1
            if end < start:
                code, problem_idx = "invalid_page_spec", first + i
                reason = f"档号 {items[i].file_no or '未填'} 的页号无效，请核对起止页"
                break
            if start > cursor:
                gap = str(cursor) if start == cursor + 1 else f"{cursor}-{start - 1}"
                code, problem_idx = "uncovered", first + i
                reason = f"第 {gap} 页没有分件覆盖（空洞），请核对相邻件的起止页"
                break
            if start < cursor:
                code, problem_idx = "overlap", first + i
                reason = f"第 {start} 页起存在重叠或乱序，请核对档号 {items[i].file_no or '未填'} 和上一件"
                break
            cursor = end + 1
        if not reason and tail_missing:
            code, problem_idx = "declaration_incomplete", first + len(items) - 1
            reason = (
                f"末件页号未写成闭区间（档号 {items[-1].file_no or '未填'}）。"
                f"请补上终止页，单页请填 {last_start}-{last_start}。"
            )
        item = {"name": name, "dir": directory, "declared_pages": pages if last_end is not None else None,
                "pages_in_sheet": pages if last_end is not None else None, "binding": binding if directory else "",
                "page_basis": "declared", "actual_pages": None,
                "ok": not reason, "reason": reason}
        first += len(items)
        if reason:
            source_row = source_numbers[problem_idx] if 0 <= problem_idx < len(source_numbers) else None
            item.update(problem_idx=problem_idx, problem_code=code, source_row=source_row)
        output.append(item)
        if reason:
            blocked.append(f"案卷 {name}：{reason}")
    if not groups:
        blocked.append("分件表为空")
    return {"volumes": output, "ok": not blocked, "blocked": blocked}
