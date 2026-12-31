"""按案卷目录分卷：把「根目录 / 案卷目录 / 若干图片」的扫描件组织成逐卷页流。

客户真实数据形态与分件表含义（2026-11-13 确认）：

- 根目录下的一级子目录 = 一个案卷；分件表「案卷级档号」就是该目录名，
  用来**定位**这个案卷的图片目录；
- 分件表「页号」是该案卷目录内第几张图片到第几张图片（卷内页码）；
- 分件表「文件级档号」不参与切片，只在生成产物文件名时用到。

因此 split_merge 不能把整棵树拍平成一条页流再按表推导卷边界（任何一卷页数偏差
都会让后面所有卷错位，且校验发现不了）。本模块负责：

1. ``build_volume_streams``：把扫描条目按一级子目录分组，得到逐卷页流；
2. ``bind_volumes``：把分件表的卷（按表内顺序）绑定到目录（先按目录名精确匹配，
   匹配不到再按顺序兜底并 warn），逐卷对账「目录实际页数 vs 表引用最大页」。

全局页号 ``g_start/g_end`` 由 ``sheet._normalize_volume_spans`` 按各卷页数累加得出，
本模块只负责给出逐卷页数。

纯逻辑模块：只数页（``archive.page_count`` 只读元数据），不解码像素。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

from . import archive
from . import fs as fsmod


@dataclass
class VolumeStream:
    """一个案卷目录 = 一条独立页流。"""

    #: 磁盘上的一级子目录名（相对根目录的第一段）
    name: str
    #: 相对根目录的路径文本（通常等于 name；多级时保留第一段）
    rel: str
    #: 卷内文件（任务内文件名, 绝对路径），按相对路径自然排序
    entries: list[tuple[str, Path]] = field(default_factory=list)
    #: 卷内总页数（多页 PDF/TIFF 按实际页数）
    pages: int = 0

    @property
    def paths(self) -> list[Path]:
        return [p for _n, p in self.entries]


def _first_segment(rel: str) -> str:
    """相对路径的第一段目录名；没有分隔符返回空串（文件直接在根目录）。"""
    text = (rel or "").replace("\\", "/").strip("/")
    if "/" not in text:
        return ""
    return text.split("/", 1)[0]


def build_volume_streams(
    entries: Sequence[tuple[str, Path]],
    source_root: str | Path | None,
    counts: Mapping[str, int] | None = None,
    *, count_missing: bool = True,
) -> list[VolumeStream] | None:
    """扫描条目 → 逐卷页流（按目录自然顺序）。

    仅当**每个文件都位于根目录下的一级子目录里**时返回卷列表；否则返回 ``None``，
    调用方沿用旧的「整棵树一条扁平页流」逻辑（例如 120 考卷那种根目录直接放 PDF、
    或上传时没有目录信息的情况）。

    目录名取自相对路径的第一段；卷内文件按相对路径自然排序（1,2,10 不会排成
    1,10,2），与 ``fs.scan_folder`` 的页流顺序一致。

    ``counts``：可选任务快照（绝对路径文本 → 页数）；给了就复用页数不再读盘，
    缺项的文件才现场数页（保持旧 fallback）。
    """
    if source_root is None:
        return None
    root = Path(source_root)
    rows: list[tuple[str, Path, str]] = []
    for name, path in entries:
        rel = fsmod.relative_of(path, root)
        if not rel or rel == name and Path(path).parent == Path(root) and "/" not in rel:
            # 文件就在根目录下（rel 为空/等于文件名）→ 不是「根/卷/图」结构
            return None
        top = _first_segment(rel)
        if not top:
            return None
        rows.append((name, path, rel))
    if not rows:
        return None
    rows.sort(key=lambda item: archive.natural_key(item[2].replace("\\", "/")))

    streams: dict[str, VolumeStream] = {}
    for name, path, rel in rows:
        top = _first_segment(rel)
        stream = streams.get(top)
        if stream is None:
            stream = VolumeStream(name=top, rel=top)
            streams[top] = stream
        stream.entries.append((name, path))
    for stream in streams.values():
        pages = 0
        for _n, p in stream.entries:
            v = counts.get(str(p)) if counts is not None else None
            pages += v if v is not None else (archive.page_count(p) if count_missing else 0)
        stream.pages = pages
    return list(streams.values())


def _norm(name: str) -> str:
    """目录名/档号归一化：去空白、大小写不敏感（Windows 路径语义）。"""
    return str(name or "").strip().casefold()


@dataclass
class VolumeBinding:
    """分件表的一卷 ↔ 一个目录。"""

    volume_no: str
    stream: VolumeStream
    required_pages: int = 0
    rows: int = 0
    matched_by: str = "name"  # name | order


@dataclass
class VolumePlan:
    """分卷结果 + 对账信息（预览/任务/校验共用）。"""

    streams: list[VolumeStream]
    bindings: dict[str, VolumeBinding]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: 分件表卷序里的对账行（含未绑定的卷 / 未使用的目录）
    volumes: list[dict] = field(default_factory=list)
    total_pages: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


def bind_volumes(
    volume_groups: Sequence[tuple[str, int, int]],
    streams: Sequence[VolumeStream],
) -> VolumePlan:
    """分件表的卷（表内顺序）绑定到目录，并逐卷对账。

    ``volume_groups``：``[(案卷级档号, 表引用最大页, 行数)]``，按表内连续分组顺序。
    绑定规则：

    1. 目录名与档号归一化后必须唯一且完全相同 → 直接绑定（``matched_by="name"``）；
    2. 缺少同名目录或同名目录重复 → error（fail-closed），绝不按目录顺序代绑，
       避免来源目录顺序变化后静默错切；
    3. 没有目录可绑 → error（fail-closed）。

    对账：目录实际页数 < 表引用最大页 → error（该卷的件切不出来）；
    目录多出的页（卷尾未纳入分件表的页）只记 info，不阻塞。
    """
    by_name: dict[str, list[VolumeStream]] = {}
    for stream in streams:
        by_name.setdefault(_norm(stream.name), []).append(stream)
    used: set[str] = set()
    bindings: dict[str, VolumeBinding] = {}
    rows_out: list[dict] = []
    errors: list[str] = []
    warnings: list[str] = []

    for volume_no, required, row_count in volume_groups:
        key = _norm(volume_no)
        stream = None
        matched_by = "name"
        if not key:
            errors.append(
                f"分件表有 {row_count} 行的案卷级档号为空，这些行无法定位案卷目录、不会参与切片。"
                f"请补填案卷级档号后重新校验。"
            )
            rows_out.append({
                "name": volume_no, "actual_pages": 0, "required_pages": required,
                "sheet_pages": required, "ok": False, "extra_pages": 0,
                "rows": row_count, "used": False, "dir": "", "matched_by": "",
            })
            continue
        candidates = by_name.get(key, [])
        if len(candidates) == 1 and candidates[0].name not in used:
            stream = candidates[0]
        elif len(candidates) > 1:
            labels = "、".join(item.name for item in candidates)
            errors.append(f"案卷 {volume_no} 匹配到多个同名目录（{labels}），无法确定来源，请先整理目录。")
            rows_out.append({"name": volume_no, "actual_pages": 0, "required_pages": required,
                "sheet_pages": required, "ok": False, "extra_pages": 0, "rows": row_count,
                "used": False, "dir": labels, "matched_by": ""})
            continue
        elif candidates:
            errors.append(f"案卷 {volume_no} 的目录 {candidates[0].name} 已被其它案卷绑定，无法重复使用；请核对档号。")
            rows_out.append({"name": volume_no, "actual_pages": 0, "required_pages": required,
                "sheet_pages": required, "ok": False, "extra_pages": 0,
                "rows": row_count, "used": False, "dir": candidates[0].name, "matched_by": "name"})
            continue
        else:
            errors.append(
                f"案卷 {volume_no} 找不到唯一同名目录；不会按目录顺序代绑，避免切到错误案卷。"
                f"请将目录名改为与案卷级档号一致后重新扫描。"
            )
            rows_out.append({"name": volume_no, "actual_pages": 0, "required_pages": required,
                "sheet_pages": required, "ok": False, "extra_pages": 0,
                "rows": row_count, "used": False, "dir": "", "matched_by": ""})
            continue
        if stream is None:
            errors.append(
                f"案卷 {volume_no} 找不到对应的目录（根目录下共 {len(streams)} 个目录），"
                f"该卷不能合并。请确认目录名与案卷级档号一致后重新扫描。"
            )
            rows_out.append({
                "name": volume_no, "actual_pages": 0, "required_pages": required,
                "sheet_pages": required, "ok": False, "extra_pages": 0,
                "rows": row_count, "used": False, "dir": "", "matched_by": "",
            })
            continue
        used.add(stream.name)
        binding = VolumeBinding(
            volume_no=volume_no, stream=stream, required_pages=required,
            rows=row_count, matched_by=matched_by,
        )
        bindings.setdefault(volume_no, binding)
        actual = stream.pages
        ok = actual >= required
        if not ok:
            errors.append(
                f"案卷 {volume_no}（目录 {stream.name}）：声明 {required} 页，实测 {actual} 页，"
                f"差 {required - actual} 页；该卷不能合并。请补扫缺页或修正分件表页号后重新扫描。"
            )
        if actual > required:
            warnings.append(
                f"案卷 {volume_no} 卷尾有 {actual - required} 页未纳入分件表"
                f"（第 {required + 1}-{actual} 页，不参与切片）；如需保留请补进分件表。"
            )
        rows_out.append({
            "name": volume_no,
            "dir": stream.name,
            "actual_pages": actual,
            "required_pages": required,
            "sheet_pages": required,
            "ok": ok,
            "extra_pages": max(0, actual - required),
            "rows": row_count,
            "used": True,
            "matched_by": matched_by,
        })

    for stream in streams:
        if stream.name not in used:
            warnings.append(
                f"目录 {stream.name}（{stream.pages} 页）没有出现在分件表中，已忽略、不参与切片；"
                f"如需处理请把它的件补进分件表。"
            )
            rows_out.append({
                "name": stream.name,
                "dir": stream.name,
                "actual_pages": stream.pages,
                "required_pages": 0,
                "sheet_pages": 0,
                "ok": True,
                "extra_pages": stream.pages,
                "rows": 0,
                "used": False,
                "matched_by": "",
            })

    total = sum(s.pages for s in streams)
    return VolumePlan(
        streams=list(streams),
        bindings=bindings,
        errors=errors,
        warnings=warnings,
        volumes=rows_out,
        total_pages=total,
    )
