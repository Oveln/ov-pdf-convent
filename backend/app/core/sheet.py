"""分件表核心逻辑：页号解析、行区间回填、覆盖校验与 xlsx 读写。

契约见 ``docs/设计/分件合并设计.md`` §1.1 / §1.3 / §1.4 / §1.6，字段名不得改动。
纯函数模块：不依赖 FastAPI / 全局配置 / 文件系统状态，可在路由、worker、脚本里
直接调用。

页号语义（两种坐标系）：

- **卷内页号** ``start`` / ``end``：用户表里看到的数字，本来就在每卷内从 1 起算。
- **全局页号** ``g_start`` / ``g_end``：该件在扫描页流中的实际起止页（1 基），
  各卷按表内出现顺序首尾相接。

``resolve_rows`` 的 ``mode``：

- ``"global"``：全表页号连续。单值页号 end = 下一条 start − 1，末条 = ``total_pages``。
- ``"volume"``：页号按案卷各自从 1 起算。按**连续相同 volume_no** 切组，逐卷推算
  「本卷页数」后组内解析，再换算全局页号。
- ``"auto"``：扫描各行起始页，出现 ``start < 上一行 start`` 判为 ``volume``，
  否则 ``global``。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------------- 问题码（§1.3）

ISSUE_START_LT_1 = "start_lt_1"
ISSUE_START_GT_TOTAL = "start_gt_total"
ISSUE_END_LT_START = "end_lt_start"
ISSUE_END_GT_TOTAL = "end_gt_total"
ISSUE_OVERLAP = "overlap"
ISSUE_DUP_FILE_NO = "dup_file_no"
ISSUE_EMPTY_TITLE = "empty_title"
ISSUE_PAGE_SPEC_UNPARSED = "page_spec_unparsed"
#: 按案卷目录分卷时，表里引用的页超出了本卷目录的实际页数（卷内页码越界）
ISSUE_VOLUME_PAGE_OUT = "volume_page_out"

ISSUE_CODES: tuple[str, ...] = (
    ISSUE_START_LT_1,
    ISSUE_START_GT_TOTAL,
    ISSUE_END_LT_START,
    ISSUE_END_GT_TOTAL,
    ISSUE_OVERLAP,
    ISSUE_DUP_FILE_NO,
    ISSUE_EMPTY_TITLE,
    ISSUE_PAGE_SPEC_UNPARSED,
    ISSUE_VOLUME_PAGE_OUT,
)

#: 阻塞项：影响页号对齐 / 唯一性 / 可解析性的问题，任一出现则 ``ok=False``。
BLOCKING_CODES: frozenset[str] = frozenset({
    ISSUE_START_LT_1,
    ISSUE_START_GT_TOTAL,
    ISSUE_END_LT_START,
    ISSUE_END_GT_TOTAL,
    ISSUE_OVERLAP,
    ISSUE_DUP_FILE_NO,
    ISSUE_PAGE_SPEC_UNPARSED,
    ISSUE_VOLUME_PAGE_OUT,
})

#: 提示项：纯元数据问题（如 ``empty_title``），不影响 ``ok``，只在行内提示。
ADVISORY_CODES: frozenset[str] = frozenset(ISSUE_CODES) - BLOCKING_CODES

#: 问题码 → 给用户看的中文（问题码本身是接口约定，不能直接出现在报错文案里）。
ISSUE_TEXT: dict[str, str] = {
    ISSUE_START_LT_1: "起始页小于 1",
    ISSUE_START_GT_TOTAL: "起始页超出总页数",
    ISSUE_END_LT_START: "终止页小于起始页",
    ISSUE_END_GT_TOTAL: "终止页超出总页数",
    ISSUE_OVERLAP: "页号与其它件重叠",
    ISSUE_DUP_FILE_NO: "文件级档号重复",
    ISSUE_EMPTY_TITLE: "题名为空",
    ISSUE_PAGE_SPEC_UNPARSED: "页号无法解析",
    ISSUE_VOLUME_PAGE_OUT: "页号超出本卷实际页数",
}


def issue_text(item: str) -> str:
    """把问题码翻成中文；已经是中文的原因（如绑定失败）原样返回。"""
    text = ISSUE_TEXT.get(str(item))
    return text or str(item)

#: 分件表列顺序（xlsx 无表头时按 A–E 位置映射）
POSITIONAL_FIELDS: tuple[str, ...] = ("volume_no", "file_no", "page_spec", "title", "extra")

#: 页号坐标系
MODE_GLOBAL = "global"
MODE_VOLUME = "volume"
MODE_AUTO = "auto"


class AmbiguousColumnsError(ValueError):
    """表头无法可靠映射到分件表字段。"""


# ---------------------------------------------------------------- 数据模型（§1.1）


@dataclass
class SheetRow:
    """分件表一行；``start`` / ``end`` / ``pages`` / ``issues`` / ``g_*`` 由 resolve 回填。

    页号无法解析时数字字段记 0（前端类型为 number）。
    """

    idx: int = 0
    volume_no: str = ""
    file_no: str = ""
    page_spec: str = ""
    title: str = ""
    extra: str = ""
    start: int = 0
    end: int = 0
    pages: int = 0
    issues: list[str] = field(default_factory=list)
    g_start: int = 0
    g_end: int = 0

    def to_dict(self) -> dict[str, Any]:
        """转 json 友好 dict（键名与设计文档严格一致）。"""
        return {
            "idx": int(self.idx),
            "volume_no": self.volume_no,
            "file_no": self.file_no,
            "page_spec": self.page_spec,
            "title": self.title,
            "extra": self.extra,
            "start": int(self.start),
            "end": int(self.end),
            "pages": int(self.pages),
            "issues": list(self.issues),
            "g_start": int(self.g_start),
            "g_end": int(self.g_end),
        }

    @classmethod
    def from_dict(cls, d: "SheetRow | Mapping[str, Any] | Any") -> "SheetRow":
        """从 dict（或已有 SheetRow）构造；缺字段取默认值，``g_*`` 缺失时视为等于 ``start``/``end``。"""
        if isinstance(d, SheetRow):
            src: Mapping[str, Any] = d.to_dict()
        elif isinstance(d, Mapping):
            src = d
        else:
            src = {}
        start = _as_int(src.get("start"))
        end = _as_int(src.get("end"))
        return cls(
            idx=_as_int(src.get("idx")),
            volume_no=_as_text(src.get("volume_no")),
            file_no=_as_text(src.get("file_no")),
            page_spec=_as_text(src.get("page_spec")),
            title=_as_text(src.get("title")),
            extra=_as_text(src.get("extra")),
            start=start,
            end=end,
            pages=_as_int(src.get("pages")),
            issues=[str(x) for x in _as_list(src.get("issues"))],
            g_start=_as_int(src.get("g_start"), start),
            g_end=_as_int(src.get("g_end"), end),
        )

    @property
    def valid_span(self) -> bool:
        """是否已回填出合法卷内区间（1 基、end ≥ start）。"""
        return self.start >= 1 and self.end >= self.start

    @property
    def valid_g_span(self) -> bool:
        """是否已回填出合法全局区间。"""
        return self.g_start >= 1 and self.g_end >= self.g_start


# ---------------------------------------------------------------- 基础转换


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


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _as_row(item: "SheetRow | Mapping[str, Any]") -> SheetRow:
    """确保拿到 SheetRow（dict 自动转换）。"""
    return item if isinstance(item, SheetRow) else SheetRow.from_dict(item)


# ---------------------------------------------------------------- 页号解析（§1.1）


#: 区间连接符：半角/全角连字符、短破折号、长破折号、波浪号、汉字「至/到」
_SPAN_SEP = re.compile(r"[-~～〜—－–至到]+")
_DECOR = re.compile(r"[第页頁共个個]")


def parse_page_spec(text: Any) -> tuple[int | None, int | None]:
    """解析页号文本 → ``(起始页, 终止页)``；单值时终止页为 ``None``。

    支持 ``4``、``4-10``、``4–10``、``4—10``、``4~10``、``4至10``、全角数字、
    首尾空格；无法解析返回 ``(None, None)``。
    """
    raw = "" if text is None else str(text)
    # NFKC 把全角数字/全角连字符/全角波浪号折成半角
    s = unicodedata.normalize("NFKC", raw).strip()
    if not s:
        return None, None
    s = _DECOR.sub("", s)
    s = re.sub(r"(?i)\bp(?=\s*\d)", "", s)  # "P4" / "p4"
    s = s.strip()
    if not s:
        return None, None

    tokens = [t for t in _SPAN_SEP.split(s) if t.strip()]
    if not tokens or len(tokens) > 2:
        return None, None
    nums: list[int] = []
    for token in tokens:
        t = token.strip().replace(" ", "")
        if not t.isdigit():
            return None, None
        nums.append(int(t))
    if len(nums) == 1:
        return nums[0], None
    return nums[0], nums[1]


def format_page_span(start: int, end: int, fallback: str = "") -> str:
    """把回填后的区间写回 ``页号`` 文本，始终输出闭区间（单页如 ``4-4``）。

    声明模式需要知道尾件页数；输出 ``4`` 会被旧式单值语义解释为待推导页数，
    因而无法闭合。输入端仍兼容用户已有单值页号。
    区间不合法时回退为 ``fallback``（通常是原始页号文本）。
    """
    if start >= 1 and end >= start:
        return f"{start}-{end}"
    return fallback


# ---------------------------------------------------------------- 区间工具


def _sweep(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """扫描线：把区间集合压成 ``(起, 止, 覆盖层数)`` 的极大连续段。"""
    events: dict[int, int] = {}
    for a, b in intervals:
        if b < a:
            continue
        events[a] = events.get(a, 0) + 1
        events[b + 1] = events.get(b + 1, 0) - 1
    depth = 0
    prev: int | None = None
    out: list[tuple[int, int, int]] = []
    for pos in sorted(events):
        if prev is not None and pos > prev and depth > 0:
            out.append((prev, pos - 1, depth))
        depth += events[pos]
        prev = pos
    return out


def _merge_adjacent(ranges: Iterable[tuple[int, int]]) -> list[list[int]]:
    """合并相邻/重叠区间（``1-3`` + ``4-10`` → ``1-10``）。"""
    out: list[list[int]] = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _gaps(base: tuple[int, int], covered: Sequence[Sequence[int]]) -> list[list[int]]:
    """``base`` 区间内未被 ``covered`` 覆盖的片断。"""
    lo, hi = base
    out: list[list[int]] = []
    cur = lo
    for item in covered:
        a, b = int(item[0]), int(item[1])
        if b < cur:
            continue
        if a > hi:
            break
        if a > cur:
            out.append([cur, min(a - 1, hi)])
        cur = max(cur, b + 1)
        if cur > hi:
            break
    if cur <= hi:
        out.append([cur, hi])
    return out


def _clamp(intervals: Iterable[tuple[int, int]], total: int) -> list[tuple[int, int]]:
    """按 ``[1, total]`` 裁剪区间（``total <= 0`` 时只裁下界）。"""
    out: list[tuple[int, int]] = []
    for a, b in intervals:
        if total > 0:
            a, b = max(a, 1), min(b, total)
        else:
            a = max(a, 1)
        if b >= a:
            out.append((a, b))
    return out


def _next_start(starts: Sequence[int | None], i: int) -> int | None:
    """第 i 行之后第一条可解析的起始页（不区分案卷）。"""
    for j in range(i + 1, len(starts)):
        if starts[j] is not None:
            return starts[j]
    return None


def _consecutive_groups(rows: Sequence[SheetRow]) -> list[tuple[int, int]]:
    """按**连续相同** volume_no 切组，返回 ``[(起下标, 止下标)]``（含两端）。"""
    groups: list[tuple[int, int]] = []
    if not rows:
        return groups
    begin = 0
    for i in range(1, len(rows)):
        if rows[i].volume_no != rows[begin].volume_no:
            groups.append((begin, i - 1))
            begin = i
    groups.append((begin, len(rows) - 1))
    return groups


def _detect_mode(starts: Sequence[int | None]) -> str:
    """auto 模式判定：出现起始页回退（卷内页码重排）即为 ``volume``。"""
    prev: int | None = None
    for start in starts:
        if start is None:
            continue
        if prev is not None and start < prev:
            return MODE_VOLUME
        prev = start
    return MODE_GLOBAL


def _allocate(remainder: int, needs: Sequence[int]) -> list[int]:
    """按「最小需求」比例分配余量（最大余数法），保证每卷不低于最小需求。"""
    base = [int(n) for n in needs]
    total_need = sum(base)
    if remainder <= total_need or total_need <= 0:
        return base
    shares = [remainder * n // total_need for n in base]
    leftover = remainder - sum(shares)
    order = sorted(range(len(base)), key=lambda i: (-(remainder * base[i] % total_need), i))
    for k in range(leftover):
        shares[order[k % len(order)]] += 1
    return [max(s, n) for s, n in zip(shares, base)]


# ---------------------------------------------------------------- 回填与校验（§1.3）


def _resolve_global(rows: Sequence[SheetRow], starts: Sequence[int | None], total: int) -> None:
    """全表连续页号：end = 下一条 start − 1，末条 = total_pages。"""
    for i, row in enumerate(rows):
        start = starts[i]
        if start is None:
            row.start = row.end = row.pages = 0
            continue
        given = parse_page_spec(row.page_spec)[1]
        if given is not None:
            end = given
        else:
            nxt = _next_start(starts, i)
            if nxt is not None:
                end = nxt - 1
            else:
                end = total if total > 0 else start
        row.start, row.end = start, end
        row.pages = end - start + 1 if end >= start else 0
        row.g_start, row.g_end = start, end


def _normalize_volume_spans(
    volumes: Sequence[Mapping[str, Any]] | None,
) -> dict[str, tuple[int, int]] | None:
    """``[{name, pages}]``（扁平页流顺序）→ ``{归一化目录名: (起始页 1 基, 页数)}``。

    约定：``volumes`` 的顺序 = 各案卷目录在**扁平页流**里的顺序（``fs.scan_folder``
    的自然排序），据此累加出每卷的起始页。返回 ``None`` 表示没有卷目录信息，
    调用方沿用旧的「按表推导卷页数」逻辑。
    """
    if not volumes:
        return None
    spans: dict[str, tuple[int, int]] = {}
    cursor = 1
    for item in volumes:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        pages = _as_int(item.get("pages"))
        if not name or pages < 0:
            continue
        key = name.casefold()
        if key in spans:  # 同名目录只认第一个
            continue
        spans[key] = (cursor, pages)
        cursor += pages
    return spans or None


def _span_of(
    spans: Mapping[str, tuple[int, int]] | None, name: str
) -> tuple[int, int] | None:
    """按目录名查 ``(起始页, 页数)``；大小写/首尾空白不敏感。"""
    if not spans:
        return None
    return spans.get(str(name or "").strip().casefold())


def _resolve_volume(
    rows: Sequence[SheetRow],
    starts: Sequence[int | None],
    total: int,
    spans: Mapping[str, tuple[int, int]] | None = None,
) -> tuple[list[bool], list[bool], list[dict[str, Any]]]:
    """卷内页号：组内解析后换算全局页号。

    ``spans`` 给定时（源是「根 / 案卷目录 / 图片」树）：每卷页数取**目录实际页数**、
    全局偏移取该目录在扁平页流里的起始页 —— 卷边界不再靠表末行区间猜。表里引用的
    页超过本卷目录页数时，该行标记 ``vol_out``（→ ``volume_page_out``）。

    返回 ``(overflow, vol_out, group_info)``：

    - ``overflow``：该行所在卷「页数被压缩到最小需求」而需补 ``start_gt_total``；
    - ``vol_out``：该行卷内页码超出本卷目录实际页数；
    - ``group_info``：逐卷 ``{volume_no, offset, pages, required}``（覆盖统计用）。
    """
    overflow = [False] * len(rows)
    vol_out = [False] * len(rows)
    groups = _consecutive_groups(rows)

    # 1) 每组本卷页数：有目录实际页数用实际页数；否则末行显式区间 → 已知；
    #    再否则记最小需求待分配（旧逻辑）
    pages_of: dict[int, int] = {}
    needs: dict[int, int] = {}
    group_span: dict[int, tuple[int, int]] = {}
    known_sum = 0
    for gi, (a, b) in enumerate(groups):
        span = _span_of(spans, rows[a].volume_no)
        if span is not None:
            pages_of[gi] = max(0, int(span[1]))
            group_span[gi] = span
            known_sum += pages_of[gi]
            continue
        last_start, last_end = parse_page_spec(rows[b].page_spec)
        explicit = [parse_page_spec(rows[k].page_spec)[1] for k in range(a, b + 1)]
        explicit_ends = [e for e in explicit if e is not None]
        if last_end is not None and last_start is not None:
            pages_of[gi] = last_end
            known_sum += last_end
            continue
        need = max(last_start or 0, len(range(a, b + 1)), max(explicit_ends, default=0), 1)
        needs[gi] = need

    # 2) 未知卷页数 = total_pages − 已知卷页数之和，按最小需求分配
    if needs:
        remain = (total - known_sum) if total > 0 else 0
        order = list(needs)
        if total <= 0:
            for gi in order:
                pages_of[gi] = needs[gi]
        elif len(order) == 1:
            gi = order[0]
            need = needs[gi]
            if remain < need:
                pages_of[gi] = need
                overflow[groups[gi][1]] = True  # 末行：页数被压缩到最小需求
            else:
                pages_of[gi] = remain
        else:
            need_list = [needs[gi] for gi in order]
            if remain < sum(need_list):
                # 余量不够任何一卷铺满：全部取最小需求
                for gi, need in zip(order, need_list):
                    pages_of[gi] = need
                    overflow[groups[gi][1]] = True
            else:
                for gi, share in zip(order, _allocate(remain, need_list)):
                    pages_of[gi] = share

    # 3) 组内解析 + 全局页号换算
    cursor = 1
    group_info: list[dict[str, Any]] = []
    for gi, (a, b) in enumerate(groups):
        span = group_span.get(gi)
        if span is not None:
            offset = int(span[0])
            vol_pages = max(0, int(pages_of.get(gi, 0)))
        else:
            offset = cursor
            vol_pages = max(1, pages_of.get(gi, 0))
        required = 0
        for i in range(a, b + 1):
            start = starts[i]
            if start is None:
                rows[i].start = rows[i].end = rows[i].pages = 0
                rows[i].g_start = rows[i].g_end = 0
                continue
            given = parse_page_spec(rows[i].page_spec)[1]
            if given is not None:
                end = given
            else:
                nxt = None
                for j in range(i + 1, b + 1):
                    if starts[j] is not None and starts[j] > start:
                        nxt = starts[j]
                        break
                end = (nxt - 1) if nxt is not None else vol_pages
            rows[i].start, rows[i].end = start, end
            rows[i].pages = end - start + 1 if end >= start else 0
            rows[i].g_start = offset + start - 1
            rows[i].g_end = offset + end - 1
            if end > required:
                required = end
            if span is not None and end > vol_pages:
                vol_out[i] = True
        group_info.append({
            "volume_no": rows[a].volume_no,
            "offset": offset,
            "pages": vol_pages,
            "required": required,
        })
        cursor = max(cursor, offset + vol_pages)
    return overflow, vol_out, group_info


def resolve_rows(
    raw_rows: Sequence["Mapping[str, Any] | SheetRow"],
    total_pages: int,
    mode: str = MODE_AUTO,
    volumes: Sequence[Mapping[str, Any]] | None = None,
    declared: Mapping[str, Any] | None = None,
    page_basis: str = "measured",
) -> dict[str, Any]:
    """回填 ``start`` / ``end`` / ``pages`` / ``g_start`` / ``g_end`` / ``issues`` 并统计覆盖。

    返回 ``{rows, total_pages, mode, covered_pages, uncovered, overlaps, volumes,
    warnings, ok, blocking_issues, advisories}``。

    - ``ok`` 只由阻塞项（``blocking_issues``：页号越界 / 空洞 / 重叠 / 卷页越界 /
      重复档号 / 页号无法解析等）决定；``advisories`` 是纯元数据提示（如
      ``empty_title``），出现在行级 ``issues`` 里但不影响 ``ok``。

    - ``mode="auto"``：起始页出现回退 → ``volume``，否则 ``global``。
    - ``mode="global"``：全表页号连续，单值 end = 下一条 start − 1，末条 = total_pages。
    - ``mode="volume"``：页号按卷从 1 起算；连续相同 ``volume_no`` 为一卷；``start``/
      ``end`` 保持卷内页码，``g_start``/``g_end`` 为全局扫描页号。
    - ``volumes``：可选，``[{name, pages}]``，顺序 = 各案卷目录在扁平页流里的顺序
      （``fs.scan_folder`` 的自然排序）。给出时（「根 / 案卷目录 / 图片」树）**以目录
      实际页数为权威**：每卷页数、全局偏移都按目录算；表里引用的页超出本卷目录页数
      报 ``volume_page_out``，覆盖统计按每卷「表引用到的页」逐卷核对（卷尾未纳入
      分件表的页不算空洞）。返回的 ``volumes`` 是逐卷对账明细。
    - ``covered_pages`` / ``uncovered`` / ``overlaps`` 一律用全局页号统计。
    """
    from .declared import enabled
    if enabled() and declared is not None:
        declared_volumes = declared.get("volumes", [])
        # 声明模式没有扫描到实测页数。不能把 ``declared_pages=None`` 变成 0
        # 传入按目录校验，否则未知尾页会被当成零页并触发越界/实测不足误报。
        # 以最小结构范围解析确定性问题（重复档号、显式重叠/空洞、无效页号），
        # 实测页数与目录绑定结论由 declared plan / 执行阶段负责。
        result = resolve_rows(raw_rows, 0, mode="volume", page_basis="pending")
        known_pages = [v.get("declared_pages") for v in declared_volumes]
        result["page_basis"] = "declared"
        result["declared_pages"] = (
            sum(int(p) for p in known_pages) if known_pages and all(p is not None for p in known_pages) else None
        )
        result["declared_total_pages"] = result["declared_pages"]
        result["total_pages"] = None
        result["volumes"] = list(declared_volumes)
        result["blocked"] = list(declared.get("blocked", []))
        result["warnings"].extend(result["blocked"])
        result["ok"] = (
            bool(result["rows"])
            and not result["blocking_issues"]
            and not result["uncovered"]
            and not result["overlaps"]
            and bool(declared.get("ok"))
        )
        result.update(provisional=True, verified=False, validation_basis="declared",
                      can_submit=result["ok"], advisory="待实测")
        for row in result["rows"]:
            row.update(page_basis="declared", advisory="待实测")
        return result
    pending_basis = enabled() and page_basis == "pending"
    rows = [_as_row(r) for r in (raw_rows or [])]
    total = max(0, _as_int(total_pages))
    for i, row in enumerate(rows):
        row.idx = i

    parsed = [parse_page_spec(row.page_spec) for row in rows]
    starts = [p[0] for p in parsed]

    want = str(mode or MODE_AUTO).strip().lower()
    if want not in (MODE_AUTO, MODE_GLOBAL, MODE_VOLUME):
        raise ValueError(f"分页模式只能是 auto（自动）/global（全库）/volume（按卷），收到：{mode!r}")
    resolved_mode = _detect_mode(starts) if want == MODE_AUTO else want

    # 待实测时没有可靠的目录偏移和实际页数，只核对表内结构。
    if pending_basis:
        total = 0
        volumes = None
    volume_spans = _normalize_volume_spans(volumes)
    overflow: list[bool] = [False] * len(rows)
    vol_out: list[bool] = [False] * len(rows)
    group_info: list[dict[str, Any]] = []
    if resolved_mode == MODE_VOLUME:
        overflow, vol_out, group_info = _resolve_volume(
            rows, starts, total, spans=volume_spans
        )
    else:
        _resolve_global(rows, starts, total)

    # 待实测只跳过未知页数的上界；页号解析、重叠与明确页段空洞仍要校验。
    open_tails = set()
    if pending_basis and rows:
        groups = _consecutive_groups(rows) if resolved_mode == MODE_VOLUME else [(0, len(rows) - 1)]
        for _, last in groups:
            if parsed[last][0] is not None and parsed[last][1] is None:
                open_tails.add(last)
                rows[last].end = rows[last].g_end = rows[last].pages = 0

    # ---- 问题码
    dup: dict[str, int] = {}
    for row in rows:
        if row.file_no:
            dup[row.file_no] = dup.get(row.file_no, 0) + 1

    for i, row in enumerate(rows):
        issues: list[str] = []
        start, given_end = parsed[i]
        if start is not None:
            if start < 1:
                issues.append(ISSUE_START_LT_1)
            if resolved_mode == MODE_GLOBAL:
                if not pending_basis and total >= 1 and start > total:
                    issues.append(ISSUE_START_GT_TOTAL)
            elif not pending_basis and (overflow[i] or (total >= 1 and row.g_start > total)):
                # 该卷页数被压缩到最小需求，或整行落到页流之外
                issues.append(ISSUE_START_GT_TOTAL)
            if (given_end is not None and given_end < start) or (i not in open_tails and row.end < row.start):
                issues.append(ISSUE_END_LT_START)
            if not pending_basis and total >= 1:
                # 终止页超出页流：global 看卷内 end，volume 看换算后的全局 g_end
                end_limit = row.end if resolved_mode == MODE_GLOBAL else row.g_end
                if end_limit > total:
                    issues.append(ISSUE_END_GT_TOTAL)
            if not pending_basis and vol_out[i]:
                # 按案卷目录分卷：卷内页码超过本卷目录的实际页数
                issues.append(ISSUE_VOLUME_PAGE_OUT)
        if row.file_no and dup.get(row.file_no, 0) > 1:
            issues.append(ISSUE_DUP_FILE_NO)
        if not row.title.strip():
            issues.append(ISSUE_EMPTY_TITLE)
        if start is None:
            issues.append(ISSUE_PAGE_SPEC_UNPARSED)
        row.issues = issues

    # ---- 覆盖统计（全局页号）
    if volume_spans is not None and resolved_mode == MODE_VOLUME and group_info:
        # 按案卷目录分卷：逐卷只核对「表引用到的那一段页」，卷尾未纳入分件表的页
        # 不算空洞（目录多出来的页是正常情况，汇总到 volumes[].extra_pages）
        intervals = [
            (row.g_start, row.g_end) for row in rows if row.valid_g_span
        ]
        uncovered = []
        overlaps = []
        covered_pages = 0
        for info in group_info:
            lo = int(info["offset"])
            pages = int(info["pages"])
            required = int(info["required"])
            usable = min(pages, required)
            if usable <= 0:
                continue
            hi = lo + usable - 1
            segments = _sweep(
                (max(a, lo), min(b, hi))
                for a, b in intervals
                if b >= lo and a <= hi
            )
            union = _merge_adjacent((a, b) for a, b, _d in segments)
            covered_pages += sum(b - a + 1 for a, b in union)
            uncovered += _gaps((lo, hi), union)
            overlaps += _merge_adjacent((a, b) for a, b, d in segments if d >= 2)
    else:
        intervals = _clamp(
            ((row.g_start, row.g_end) for row in rows if row.valid_g_span),
            total,
        )
        segments = _sweep(intervals)
        union = _merge_adjacent((a, b) for a, b, _d in segments)
        covered_pages = sum(b - a + 1 for a, b in union)
        uncovered = _gaps((1, total), union) if total > 0 else []
        overlaps = _merge_adjacent((a, b) for a, b, d in segments if d >= 2)

    for i, row in enumerate(rows):
        if not row.valid_g_span:
            continue
        for a, b in overlaps:
            if row.g_start <= b and row.g_end >= a:
                row.issues.append(ISSUE_OVERLAP)
                break

    # ---- 逐卷对账（仅按目录分卷时有意义）
    volumes_out: list[dict[str, Any]] = []
    if volume_spans is not None:
        rows_by_vol: dict[str, list[SheetRow]] = {}
        for row in rows:
            if not row.valid_span:
                continue
            rows_by_vol.setdefault(str(row.volume_no).strip().casefold(), []).append(row)
        for item in volumes or []:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("name") or "").strip()
            pages = max(0, _as_int(item.get("pages")))
            rws = rows_by_vol.pop(name.casefold(), [])
            required = max((r.end for r in rws), default=0)
            volumes_out.append({
                "name": name,
                "actual_pages": pages,
                "required_pages": required,
                "ok": pages >= required,
                "extra_pages": max(0, pages - required),
                "rows": len(rws),
                "used": bool(rws),
            })
        for rws in rows_by_vol.values():  # 表里有、根目录下没有对应目录
            required = max((r.end for r in rws), default=0)
            volumes_out.append({
                "name": rws[0].volume_no,
                "actual_pages": 0,
                "required_pages": required,
                "ok": False,
                "extra_pages": 0,
                "rows": len(rws),
                "used": True,
                "missing": True,
            })

    # 没加载页流（total=0）时「校验通过」是假绿：分件表页号无从核对。
    # 归档场景宁可提示不可用，也不能让用户以为已经对齐。
    all_codes = {code for row in rows for code in row.issues}
    blocking_issues = sorted(all_codes & BLOCKING_CODES)
    advisories = sorted(all_codes & ADVISORY_CODES)
    # ``ok`` 只由阻塞项决定；``empty_title`` 等纯元数据提示不阻塞校验
    # （题名为空不影响页号对齐，不应让用户在归档界面上无法点「开始」）。
    ok = (
        bool(rows)
        and total > 0
        and not blocking_issues
        and not uncovered
        and not overlaps
        and all(v.get("ok", True) for v in volumes_out if v.get("used"))
    )
    warnings: list[str] = []
    if rows and total <= 0 and not pending_basis:
        warnings.append("未加载页流（总页数为 0），无法校验页号是否对齐；请先扫描目录再校验。")
    for v in volumes_out:
        if v.get("missing"):
            warnings.append(
                f"案卷 {v['name']} 在根目录下没有同名目录（表里 {v['rows']} 行），"
                f"该卷不会参与切片；请让目录名与案卷级档号一致。"
            )
        elif v.get("used") and not v.get("ok"):
            warnings.append(
                f"案卷 {v['name']}：声明 {v['required_pages']} 页，实测 {v['actual_pages']} 页，"
                f"差 {int(v['required_pages']) - int(v['actual_pages'])} 页；该卷不能合并。"
                f"请补扫缺页或修正分件表页号。"
            )
    return {
        "rows": [{**row.to_dict(), **({"advisory": "待实测"} if pending_basis else {})} for row in rows],
        "page_basis": page_basis if enabled() else "measured",
        "declared_pages": None,
        "advisory": "待实测" if pending_basis else "",
        "total_pages": None if pending_basis else total,
        "mode": resolved_mode,
        "covered_pages": covered_pages,
        "uncovered": uncovered,
        "overlaps": overlaps,
        "volumes": volumes_out,
        "warnings": warnings,
        "ok": ok,
        # 阻塞项 / 提示项代码列表（去重排序）：行级 ``issues`` 语义不变，这两个
        # 字段只用于区分「校验不通过的阻塞项」与「仅提示的元数据问题」。
        "blocking_issues": blocking_issues,
        "advisories": advisories,
    }


def validation_problems(result: dict, source_rows: Sequence[Mapping[str, Any]]) -> list[dict]:
    """从已算出的校验结果生成定位信息，不再独立判断是否放行。"""
    declared = result.get("validation_basis") == "declared"
    if result["ok"]:
        return []
    problems = []

    def add(code, message, hint="", idx=None, volume="", source_number=None):
        raw = source_rows[idx] if idx is not None and idx < len(source_rows) else {}
        number = (raw.get("source_row") if isinstance(raw, Mapping) else None) or source_number
        volume = volume or (raw.get("volume_no") if isinstance(raw, Mapping) else "")
        place = []
        if volume:
            place.append(f"案卷 {volume}")
        if isinstance(number, int) and number > 0:
            place.append(f"Excel 第 {number} 行")
        elif idx is not None:
            place.append(f"分件表第 {idx + 1} 行")
        problems.append({"code": code, "severity": "error", "volume_no": volume,
                         "source_row": number, "idx": idx, "hint": hint,
                         "message": " · ".join([*place, message])})
    for vol in result.get("volumes", []):
        if vol.get("ok"):
            continue
        name = vol["name"]
        if vol.get("reason"):
            add(vol.get("problem_code", "volume_binding"), vol["reason"],
                idx=vol.get("problem_idx"), volume=name, source_number=vol.get("source_row"))
        elif vol.get("missing"):
            add("volume_missing", "未找到同名目录。", "请核对来源目录层级和案卷级档号。", volume=name)
        elif vol.get("used") and vol.get("actual_pages") is not None:
            actual, required = vol["actual_pages"], vol["required_pages"]
            add("volume_page_out", f"需要 {required} 页，实测 {actual} 页，缺少 {required - actual} 页。",
                "请补扫缺页或修正分件表页号。", volume=name)
    for idx, row in enumerate(result["rows"]):
        for code in row["issues"]:
            if code not in BLOCKING_CODES or code in (ISSUE_OVERLAP, ISSUE_VOLUME_PAGE_OUT):
                continue
            if code == ISSUE_DUP_FILE_NO:
                add(code, f"文件级档号重复（{row['file_no']}）。", "请为不同分件填写唯一档号。", idx)
            else:
                add(code, f"{issue_text(code)}（{row['page_spec'] or '空白'}）。",
                    "请核对起止页，单页可写成 4-4。", idx)
    if not declared:
        for code, label in (("uncovered", "没有分件覆盖"), ("overlaps", "被多个分件重复覆盖")):
            for start, end in result[code]:
                span = str(start) if start == end else f"{start}-{end}"
                add("overlap" if code == "overlaps" else code, f"全局第 {span} 页{label}。",
                    "请核对相邻件的起止页。")
    if not problems:
        for message in result.get("warnings", []):
            add("sheet_unverified", message)
    return problems


# ---------------------------------------------------------------- xlsx 读取（§1.4）


#: 表头关键字 → 字段（顺序即优先级：「页数」必须先于「页」被识别并忽略）
_TRAD_MAP = str.maketrans("頁檔題號個數備註級錄內", "页档题号个数备注级录内")
#: 真表头至少要能定位到这些字段之一（只有「题名/备注」的一行是数据，不是表头）
_HEADER_KEY_FIELDS = ("page_spec", "volume_no", "file_no")
_HEADER_NOISE = re.compile(r"[\s()（）\[\]【】<>《》{}:：,，.。_\-—/\\|]+")


def _match_field(header: str) -> str:
    """识别单个表头单元格属于哪个字段；识别不出返回空串。"""
    h = _HEADER_NOISE.sub("", str(header or "").translate(_TRAD_MAP))
    if not h:
        return ""
    if "案卷" in h:
        return "volume_no"
    if "文件级" in h or "件号" in h:
        return "file_no"
    if "页数" in h:
        return ""  # 导出附带的页数列，不作为页号
    if "页号" in h or "页码" in h or "起止页" in h or "页次" in h:
        return "page_spec"
    if "题名" in h or "标题" in h:
        return "title"
    if "自定义" in h or "备注" in h or "说明" in h:
        return "extra"
    if "页" in h:
        return "page_spec"
    return ""


def _cell_text(value: Any) -> str:
    """单元格 → 文本：数值去 ``.0``，日期转 ISO，None 变空串。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0, 0) else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _detect_header(grid: Sequence[Sequence[str]]) -> tuple[int, dict[str, int]]:
    """在前 12 行里找表头；返回 ``(表头行号, {字段: 列号})``，找不到行号记 -1。

    两处历史误判（P3）已在这里兜住：

    - 说明行在前 5 行之外时整表退化成位置映射（表头被当数据）→ 扫描窗口放宽到 12 行；
    - 首行数据里恰好出现「题名」「备注」字样时被当成表头 → 真表头必须能定位到
      页号/档号类字段（只有题名+备注的一行是数据，不是表头）。
    """
    positional = {fld: i for i, fld in enumerate(POSITIONAL_FIELDS)}
    for i, row in enumerate(grid[:12]):
        # 已遇到有页号的 A–E 数据行，后续关键词不能吞掉已读数据。
        if len(row) >= 3 and parse_page_spec(row[2])[0] is not None and (row[0] or row[1]):
            return -1, positional
        mapping: dict[str, int] = {}
        for col, cell in enumerate(row):
            fld = _match_field(cell)
            if fld and fld not in mapping:
                mapping[fld] = col
        if len(mapping) >= 2 and any(k in mapping for k in _HEADER_KEY_FIELDS):
            return i, mapping
    return -1, positional


def _normalize_columns(columns: Mapping[str, Any] | None) -> dict[str, int]:
    """``{字段: 1 基列号}`` → ``{字段: 0 基下标}``，字段名/列号非法的条目丢弃。

    对应参考软件 PDFOCR.ini 的 ``num1``..``num5``（列位置，不是表头识别）。
    """
    out: dict[str, int] = {}
    for key, value in (columns or {}).items():
        fld = str(key).strip()
        if fld not in POSITIONAL_FIELDS:
            continue
        try:
            idx = int(value)
        except (TypeError, ValueError):
            continue
        if idx >= 1:
            out[fld] = idx - 1
    return out


def _cell_at(grid: Sequence[Sequence[str]], row: int, col: int) -> str:
    """安全取格子文本（越界返回空串）。"""
    if row < 0 or row >= len(grid):
        return ""
    line = grid[row]
    return str(line[col]) if col < len(line) else ""


def _looks_like_header(grid: Sequence[Sequence[str]], mapping: Mapping[str, int]) -> bool:
    """按列号模式补判首行是否表头：页号格解析不了、下一行能解析 → 首行是表头。

    参考软件的列位置模式下表格未必有可识别表头（甚至表头是「列1..列5」），
    只靠关键字会漏判，把表头当数据行读进来。
    """
    col = mapping.get("page_spec")
    if col is None or not grid:
        return False
    first = _cell_at(grid, 0, col)
    second = _cell_at(grid, 1, col)
    return (
        bool(first.strip())
        and parse_page_spec(first)[0] is None
        and parse_page_spec(second)[0] is not None
    )


def _grid_to_rows(
    grid: Sequence[Sequence[str]],
    columns: Mapping[str, Any] | None = None,
    *, diagnostics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """二维文本网格 → 分件表行（未解析页号，数字字段为 0）。

    ``columns`` 给定时按 1 基列号覆盖表头识别结果（缺省/0 的字段仍走识别），
    用于参考软件的「列位置」输入；表头识别失败时再按页号格补判一次首行。
    """
    header_at, mapping = _detect_header(grid)
    mapping = dict(mapping)
    explicit_columns = _normalize_columns(columns)
    mapping.update(explicit_columns)
    if header_at < 0 and explicit_columns and _looks_like_header(grid, mapping):
        header_at = 0
    if header_at < 0 and not explicit_columns and grid:
        first_nonempty = next((row for row in grid if any(cell.strip() for cell in row)), [])
        generic_header = len(first_nonempty) >= 2 and all(
            not cell.strip() or re.fullmatch(r"(?:列|字段|column)\s*\d+", cell.strip(), re.IGNORECASE)
            for cell in first_nonempty
        ) and sum(bool(cell.strip()) for cell in first_nonempty) >= 2
        if generic_header:
            raise AmbiguousColumnsError("表头使用了通用列名，无法确定页号列。")
    if diagnostics is not None:
        if header_at >= 0 and "page_spec" not in mapping:
            raise AmbiguousColumnsError(f"第 {header_at + 1} 行表头未识别到页号列。")
        diagnostics.update(header_row=header_at + 1 if header_at >= 0 else None,
                           column_map={k: get_column_letter(v + 1) for k, v in mapping.items()})
    out: list[dict[str, Any]] = []
    for source_row, raw in enumerate(grid[header_at + 1 :], header_at + 2):
        rec = {fld: (raw[col] if col < len(raw) else "") for fld, col in mapping.items()}
        if not any(str(v).strip() for v in rec.values()):
            continue  # 跳过全空行
        out.append(
            SheetRow(
                idx=len(out),
                volume_no=rec.get("volume_no", ""),
                file_no=rec.get("file_no", ""),
                page_spec=rec.get("page_spec", ""),
                title=rec.get("title", ""),
                extra=rec.get("extra", ""),
            ).to_dict()
        )
        if diagnostics is not None:
            out[-1]["source_row"] = source_row
    return out


def read_sheet_xlsx(
    path: str | Path,
    columns: Mapping[str, Any] | None = None,
    *, diagnostics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """读第一个工作表 → 分件表行列表（未回填区间，交由 :func:`resolve_rows` 处理）。

    - 表头按关键字识别：案卷 → volume_no，「文件级」/「件号」→ file_no，
      「页号」（含「页」）→ page_spec，「题名」→ title，「自定义」/「备注」→ extra；
      「页数」列忽略。
    - 前 12 行内识别不到 ≥2 个字段时，退化为 A–E 位置映射，首行即数据。
    - ``columns={"volume_no": 1, ...}``（1 基列号）覆盖识别结果；缺省完全保持原行为。
    - 跳过全空行；数字单元格转文本时去掉 ``.0``。
    """
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"分件表不存在：{p}；本次没有读取任何行。请重新选择分件表文件。")
    wb = load_workbook(filename=str(p), data_only=True, read_only=True)
    try:
        if not wb.sheetnames:
            return []
        ws = wb[wb.sheetnames[0]]
        grid = [[_cell_text(v) for v in row] for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    return _grid_to_rows(grid, columns, diagnostics=diagnostics)


# ---------------------------------------------------------------- xlsx 写出（§1.4 / §1.6）


#: 每列：(取值键, 表头, 列宽, 类型) —— 类型 num/str
_SHEET_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("volume_no", "案卷级档号", 18, "str"),
    ("file_no", "文件级档号", 24, "str"),
    ("page_span", "页号", 12, "str"),
    ("title", "题名", 30, "str"),
    ("extra", "自定义", 16, "str"),
    ("pages", "页数", 8, "num"),
)

_CATALOG_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("seq", "序号", 6, "num"),
    ("volume_no", "案卷级档号", 18, "str"),
    ("file_no", "文件级档号", 24, "str"),
    ("title", "题名", 30, "str"),
    ("page_span", "页号", 12, "str"),
    ("pages", "页数", 8, "num"),
    ("extra", "备注", 16, "str"),
)

#: 件数页数汇总（任务 16）：Sheet 1「案卷汇总」
_SUMMARY_VOLUME_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("volume_label", "案卷题名", 28, "str"),
    ("files", "案卷件数", 10, "num"),
    ("pages", "案卷页数", 10, "num"),
)

#: 件数页数汇总（任务 16）：Sheet 2「文件页数」
_SUMMARY_FILE_COLUMNS: tuple[tuple[str, str, int, str], ...] = (
    ("file_no", "文件级档号", 24, "str"),
    ("pages", "页数", 12, "num"),
)

#: 汇总跳过行的原因文案（页号解析不出来时写进 Sheet 2，不写 0）
SUMMARY_UNPARSED_REASON = ISSUE_TEXT[ISSUE_PAGE_SPEC_UNPARSED]
SUMMARY_INVALID_SPAN_REASON = "页号区间无效"

_HEADER_FILL = PatternFill("solid", fgColor="EEF1F5")
_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEADER_FONT = Font(bold=True, size=11)
_CENTER = Alignment(horizontal="center", vertical="center")
_LEFT = Alignment(horizontal="left", vertical="center")


def _cell_value(key: str, row: SheetRow, seq: int) -> Any:
    if key == "seq":
        return seq
    if key == "page_span":
        # 契约：分件表 / 目录导出写「卷内」页号
        return format_page_span(row.start, row.end, row.page_spec)
    if key == "pages":
        return int(row.pages)
    return _as_text(getattr(row, key, ""))


def write_sheet_xlsx(
    rows: "Sequence[Mapping[str, Any] | SheetRow]",
    out_path: str | Path,
    total_pages: int | None = None,
    columns: str = "catalog",
    mode: str = MODE_AUTO,
) -> Path:
    """写出分件表 / 卷内目录 xlsx（表头加粗、冻结首行、列宽、边框）。

    - ``columns="sheet"``   → 案卷级档号 / 文件级档号 / 页号 / 题名 / 自定义 / 页数
    - ``columns="catalog"`` → 序号 / 案卷级档号 / 文件级档号 / 题名 / 页号 / 页数 / 备注
    - ``页号`` 回写为卷内区间文本（单页写 ``4-4``，多页写 ``4-10``）。
    - 传 ``total_pages`` 时先按契约回填区间再写出（因此也接受未解析的原始行）。
    """
    out_mode = str(columns or "catalog").strip().lower()
    if out_mode not in ("sheet", "catalog"):
        raise ValueError(f"columns 只能是 sheet 或 catalog，收到：{columns!r}")
    specs = _CATALOG_COLUMNS if out_mode == "catalog" else _SHEET_COLUMNS

    # 复制一份，避免回填时改写调用方对象
    items = [SheetRow.from_dict(_as_row(r)) for r in (rows or [])]
    total = _as_int(total_pages)
    if total_pages is not None and total > 0:
        items = [SheetRow.from_dict(r) for r in resolve_rows(items, total, mode)["rows"]]

    wb = Workbook()
    ws = wb.active
    ws.title = "卷内目录" if out_mode == "catalog" else "分件表"

    for col, (_key, header, width, _kind) in enumerate(specs, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws.column_dimensions[get_column_letter(col)].width = width

    for i, row in enumerate(items, start=1):
        for col, (key, _header, _width, kind) in enumerate(specs, start=1):
            cell = ws.cell(row=i + 1, column=col, value=_cell_value(key, row, i))
            cell.border = _BORDER
            cell.alignment = _CENTER if kind == "num" else _LEFT

    ws.freeze_panes = "A2"
    ws.sheet_view.zoomScale = 100

    out = Path(out_path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    wb.close()
    return out


# ---------------------------------------------------------------- 件数页数汇总（任务 16）


def _volume_label(row: SheetRow) -> str:
    """Sheet 1 第一列取哪一列：**案卷级档号**（客户口径可能改成案卷题名，只改这里）。"""
    return _as_text(row.volume_no)


def _summary_row_blank(row: SheetRow) -> bool:
    """整行没有任何业务信息（前端表尾没填的空白行）→ 汇总表不占一行、也不计跳过。"""
    return not any(
        _as_text(getattr(row, name, ""))
        for name in ("volume_no", "file_no", "page_spec", "title", "extra")
    )


def _summary_pages(row: SheetRow) -> int:
    """有效行页数：resolve 之后的 ``end - start + 1``。"""
    return int(row.pages) if row.pages > 0 else 0


def _summary_skip_reason(row: SheetRow) -> str:
    """无效行在 Sheet 2 页数列写出的明确原因（不写 0）。"""
    if ISSUE_PAGE_SPEC_UNPARSED in row.issues:
        return SUMMARY_UNPARSED_REASON
    if row.start < 1:
        return ISSUE_TEXT[ISSUE_START_LT_1]
    return SUMMARY_INVALID_SPAN_REASON


def _summary_valid(row: SheetRow) -> bool:
    """Sheet 1 统计口径：页号能解析且回填出 1 基、end ≥ start 的区间。"""
    return (
        ISSUE_PAGE_SPEC_UNPARSED not in row.issues
        and row.start >= 1
        and row.pages > 0
    )


def write_summary_xlsx(
    rows: "Sequence[Mapping[str, Any] | SheetRow]",
    out_path: str | Path,
    total_pages: int = 0,
    mode: str = MODE_AUTO,
    volumes: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    """写出两工作表统计：Sheet 1「案卷汇总」、Sheet 2「文件页数」。

    Sheet 1：``案卷题名``（当前取案卷级档号，见 :func:`_volume_label`）/
    ``案卷件数`` / ``案卷页数``；顺序 = 分件表里案卷首次出现的顺序；只统计有效行
    （页号解析成功且回填出合法区间），末尾有跳过行时追加一行中文说明。

    Sheet 2：``文件级档号`` / ``页数``；顺序 = 分件表行序；有效行写整数页数，
    无效行在页数列写明确原因（如「页号无法解析」），**不写 0**。

    纯计算 + 只写 ``out_path``：不扫描源目录、不打开源图像、不读 DATA_DIR。
    传入 ``volumes`` 时仅用于 :func:`resolve_rows` 的卷内页号换算。
    """
    items = [SheetRow.from_dict(_as_row(r)) for r in (rows or [])]
    resolved = [
        SheetRow.from_dict(r)
        for r in resolve_rows(items, _as_int(total_pages), mode, volumes=volumes)["rows"]
    ]

    volume_order: list[str] = []
    volume_stats: dict[str, list[int]] = {}
    file_lines: list[tuple[str, Any]] = []
    skipped = 0
    for row in resolved:
        if _summary_row_blank(row):
            continue
        label = _volume_label(row)
        if label not in volume_stats:
            volume_order.append(label)
            volume_stats[label] = [0, 0]
        if _summary_valid(row):
            volume_stats[label][0] += 1
            volume_stats[label][1] += _summary_pages(row)
            file_lines.append((row.file_no, _summary_pages(row)))
        else:
            skipped += 1
            file_lines.append((row.file_no, _summary_skip_reason(row)))

    wb = Workbook()
    ws = wb.active
    ws.title = "案卷汇总"
    for col, (_key, header, width, _kind) in enumerate(_SUMMARY_VOLUME_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws.column_dimensions[get_column_letter(col)].width = width
    for i, label in enumerate(volume_order, start=2):
        files, pages = volume_stats[label]
        for col, value, kind in (
            (1, label, "str"),
            (2, int(files), "num"),
            (3, int(pages), "num"),
        ):
            cell = ws.cell(row=i, column=col, value=value)
            cell.border = _BORDER
            cell.alignment = _CENTER if kind == "num" else _LEFT
            if kind == "num":
                cell.number_format = "0"
    if skipped:
        cell = ws.cell(
            row=len(volume_order) + 2,
            column=1,
            value=f"另有 {skipped} 行因页号无法解析被跳过",
        )
        cell.alignment = _LEFT
    ws.freeze_panes = "A2"
    ws.sheet_view.zoomScale = 100

    ws2 = wb.create_sheet("文件页数")
    for col, (_key, header, width, _kind) in enumerate(_SUMMARY_FILE_COLUMNS, start=1):
        cell = ws2.cell(row=1, column=col, value=header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws2.column_dimensions[get_column_letter(col)].width = width
    for i, (file_no, pages) in enumerate(file_lines, start=2):
        c1 = ws2.cell(row=i, column=1, value=file_no)
        c1.border = _BORDER
        c1.alignment = _LEFT
        c2 = ws2.cell(row=i, column=2, value=pages)
        c2.border = _BORDER
        if isinstance(pages, int):
            c2.alignment = _CENTER
            c2.number_format = "0"
        else:
            c2.alignment = _LEFT
    ws2.freeze_panes = "A2"
    ws2.sheet_view.zoomScale = 100

    out = Path(out_path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    wb.close()
