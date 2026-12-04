"""分件合并底层操作：页流随机访问、逐件双层 PDF、按案卷合并（带书签）。

设计要点（与 docs/设计/分件合并设计.md 对应）：
- `PageStream` 按**全局页号**随机取帧，内部只缓存当前文件的句柄，
  一次只驻留一页像素 —— 200 页 A4/300dpi 也不会把内存打爆（整批载入约 5GB）。
- 逐件生成双层 PDF 复用 `searchable.build_searchable_pdf`，与既有 image2pdf 同栈。
- 案卷合并用 PyMuPDF 的 `insert_pdf` + `set_toc`，书签即卷内件列表。
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from pathlib import Path

import pymupdf as fitz
from PIL import Image

from . import orient
from .ocr.base import Line
from .render import page_to_pil
from .searchable import build_searchable_pdf

PDF_EXT = {".pdf"}


def natural_key(name: str) -> list:
    """文件名自然排序：1,2,10 不会变成 1,10,2。"""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def sort_paths(paths: list[Path]) -> list[Path]:
    return sorted(paths, key=lambda p: natural_key(p.name))


def kind_of(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    return ext or "bin"


class ArchiveError(ValueError):
    """源文件无法可靠计页。"""


def page_count_info(path: Path) -> dict:
    """严格读取页数；失败保持未知，绝不用一页替代损坏文件。"""
    path = Path(path)
    try:
        if path.suffix.lower() in PDF_EXT:
            with fitz.open(str(path)) as doc:
                if doc.needs_pass:
                    raise ArchiveError("PDF 已加密，无法读取")
                if doc.is_repaired:
                    raise ArchiveError("PDF 结构不完整或已损坏")
                pages = doc.page_count
        elif path.suffix.lower() in (".tif", ".tiff"):
            with Image.open(path) as img:
                pages = int(getattr(img, "n_frames", 1))
        else:
            pages = 1
        if pages < 1:
            raise ArchiveError("文件没有可读取的页面")
        return {"pages": pages, "ok": True, "reason": ""}
    except Exception as exc:
        return {"pages": None, "ok": False, "reason": str(exc)}


def page_count(path: Path) -> int:
    info = page_count_info(path)
    if not info["ok"]:
        raise ArchiveError(f"无法统计页数：{path}：{info['reason']}")
    return info["pages"]


class PageStream:
    """把若干文件当成一条连续页流，按 1 基全局页号取帧。"""

    def __init__(self, paths: list[Path], dpi: int = 300,
                 counts: Sequence[int] | Mapping[str, int] | None = None,
                 *, strict_counts: bool = False) -> None:
        self.strict_counts = strict_counts  # C 阶段启用严格映射契约
        self.paths = list(paths)
        self.dpi = dpi
        # counts 由调用方共享：件级并行时每个 worker 各持一个 PageStream，
        # 复用主线程数好的页数，不再把全部文件重复开一遍。
        # 两种形态：与 paths 对齐的页数列表；或任务快照映射（绝对路径文本 → 页数，
        # 缺项/为 0 的文件现场数页保持旧 fallback）。
        if counts is None:
            self._counts = [page_count(p) for p in self.paths]
        elif isinstance(counts, Mapping):
            self._counts = [counts.get(str(p)) or page_count(p) for p in self.paths]
        else:
            self._counts = list(counts)
        self._offsets: list[int] = []
        acc = 0
        for c in self._counts:
            self._offsets.append(acc)
            acc += c
        self.total = acc
        self._doc: fitz.Document | None = None
        self._doc_i = -1
        self._img: Image.Image | None = None
        self._img_i = -1

    # ---- 位置换算 ----
    def file_of(self, index0: int) -> tuple[int, int]:
        """全局下标(0基) → (文件下标, 文件内页下标)。

        ``_offsets`` 递增（每文件至少 1 页），二分定位：10000 文件的批量里
        逐页线性扫描是 O(文件数×页数) 的热路径开销，二分降到 O(log 文件数)。
        """
        if index0 < 0 or index0 >= self.total:
            raise IndexError(f"页号越界：{index0 + 1} / 共 {self.total} 页")
        k = bisect_right(self._offsets, index0) - 1
        return k, index0 - self._offsets[k]

    def spans(self) -> list[tuple[Path, int, int]]:
        """每个文件在页流中的 (路径, 起始页1基, 结束页1基)。"""
        out = []
        for k, p in enumerate(self.paths):
            start = self._offsets[k] + 1
            out.append((p, start, start + self._counts[k] - 1))
        return out

    # ---- 取帧 ----
    def frame(self, index0: int) -> Image.Image:
        k, local = self.file_of(index0)
        p = self.paths[k]
        if p.suffix.lower() in PDF_EXT:
            if self._doc_i != k:
                self._close_pdf()
                self._doc = fitz.open(str(p))
                self._doc_i = k
            assert self._doc is not None
            return page_to_pil(self._doc[local], self.dpi)
        if self._img_i != k:
            self._close_img()
            self._img = Image.open(p)
            self._img_i = k
        assert self._img is not None
        try:
            self._img.seek(local)
        except (EOFError, AttributeError, OSError):
            pass
        # 多帧 TIFF / JPEG 可能带 Orientation 标签，按标签转正（不改变内容方向）
        img = orient.exif_transposed(self._img)[0]
        img.load()
        return img

    def frames(self, start1: int, end1: int) -> list[Image.Image]:
        """取 [start1, end1] 闭区间的帧。"""
        return [self.frame(i - 1) for i in range(start1, end1 + 1)]

    def close(self) -> None:
        self._close_pdf()
        self._close_img()

    def _close_pdf(self) -> None:
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
        self._doc = None
        self._doc_i = -1

    def _close_img(self) -> None:
        if self._img is not None:
            try:
                self._img.close()
            except Exception:
                pass
        self._img = None
        self._img_i = -1

    def __enter__(self) -> PageStream:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ---------------- 产物组装 ----------------

def build_item_pdf(
    frames: list[Image.Image],
    page_lines: list[list[Line]],
    dpi: int,
    quality: int,
    out_path: Path,
    title: str = "",
    rotations: list[int] | None = None,
) -> None:
    """一件一份双层 PDF（图像层 + 不可见 OCR 文本层）。

    ``rotations`` 逐页给出 OCR 时转正过的角度；文字层会按它旋转并映射回原位，
    页面图像本身保持源方向（需求：产物与原件一致，但文字要认得对、位置要准）。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    build_searchable_pdf(
        frames,
        page_lines,
        dpi,
        quality,
        out_path,
        meta={"title": title or out_path.stem, "producer": "ov-pdf-convert"},
        rotations=rotations,
    )


def merge_volume_pdfs(
    items: list[tuple[str, Path]],
    out_path: Path,
    title: str = "",
) -> None:
    """把同一案卷的若干件 PDF 合成一份，并写入书签（件名 → 起始页）。"""
    if not items:
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out = fitz.open()
    toc: list[list] = []
    try:
        for item_title, p in items:
            src = fitz.open(str(p))
            try:
                start_page = out.page_count + 1
                out.insert_pdf(src)
            finally:
                src.close()
            toc.append([1, item_title or Path(p).stem, start_page])
        if title:
            out.set_metadata({"title": title, "producer": "ov-pdf-convert"})
        if toc:
            out.set_toc(toc)
        out.save(str(out_path), deflate=True, garbage=3)
    finally:
        out.close()


def unique_path(path: Path) -> Path:
    """同名输出自动加 _2/_3 后缀，绝不覆盖既有文件。"""
    if not path.exists():
        return path
    stem, suffix, parent = path.stem, path.suffix, path.parent
    for i in range(2, 1000):
        cand = parent / f"{stem}_{i}{suffix}"
        if not cand.exists():
            return cand
    return parent / f"{stem}_{len(list(parent.iterdir()))}{suffix}"
