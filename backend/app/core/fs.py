"""路径式输入：把本机目录扫成页流（不复制、不上传）。

契约见 ``docs/对标与对齐/操作流对齐-云鼎兰台.md`` §3.1。扫描件动辄几百 MB，走路径直接读盘；
本模块只做目录枚举 + 页数统计（``archive.page_count`` 只读元数据，不解码像素）。

性能注记：目录枚举用**单遍 ``os.scandir`` 手写栈遍历**（每目录恰好一次系统调用；
条目的类型与大小直接取自 ``DirEntry``，Windows 下 FindFirstFile 已带回、零额外
stat），替代旧 ``rglob`` + 逐项 ``is_file()`` + ``stat()`` 的多次系统调用——HDD+杀软
环境里逐文件 stat 的开销会被显著放大。遍历顺序与 ``rglob("*")`` 逐目录对齐，
``MAX_FILES`` 截断保留的文件集合不变。PDF/TIFF 数页需要打开文件（IO 密集）：
先串行探测实测单文件耗时，慢盘（冷缓存/杀软）才把剩余部分交给**有界线程池**
（≤ :data:`_PAGE_WORKERS`）；纯图像后缀不打开文件，页数恒为 1。
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import archive

#: 可处理的后缀（图像 + PDF）
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".pdf"}

#: 单次扫描文件数上限：防止误选 C:\ 把整盘塞进页流
MAX_FILES = 20000

#: 需要打开文件才能数页的后缀（与 :func:`archive.page_count` 的分支一致）；其余后缀恒 1 页
_PAGE_EXTS = frozenset({".pdf", ".tif", ".tiff"})

#: 数页并发的线程上限（有界，绝不无界并发）
_PAGE_WORKERS = 8

#: 先串行探测的文件数：用**实测**单文件耗时决定剩余部分是否并发
_PAGE_PROBE_N = 16

#: 单文件平均耗时达到该值（秒）视为慢 IO（冷盘/杀软实时扫描），启用并发；
#: 热缓存的 NVMe 实测约 0.3~0.5ms/个，并发反而是纯开销（GIL + fitz 内部锁竞争），
#: 故 2ms 门槛把它们挡在池外。
_PAGE_PROBE_SLOW_S = 0.002


def is_supported(path: str | Path) -> bool:
    """后缀是否落在可处理集合内。"""
    return Path(path).suffix.lower() in IMAGE_EXTS


def _skip_name(name: str) -> bool:
    """跳过隐藏文件与 Office 临时文件（``~$xxx.xlsx``）。"""
    return name.startswith(".") or name.startswith("~$")


def relative_of(path: str | Path, root: str | Path | None) -> str:
    """相对 ``root`` 的路径文本（Windows 下是反斜杠）；不在 root 下时返回文件名。"""
    p = Path(path)
    if root is None:
        return p.name
    try:
        rel = p.relative_to(Path(root))
    except ValueError:
        return p.name
    text = str(rel)
    return "" if text == "." else text


def _sort_key(rel: str) -> list:
    """自然排序键：目录与文件名都按数字段切分（1,2,10 不会排成 1,10,2）。"""
    return archive.natural_key(rel.replace("\\", "/"))


def _suffix(name: str) -> str:
    """文件名的后缀（小写、带点）。与 ``Path(name).suffix`` 同规则（``i <= 0`` → 空串）。"""
    i = name.rfind(".")
    return name[i:].lower() if i > 0 else ""


def _walk_entries(
    root: Path,
    recursive: bool,
    progress: Callable[[int, int], None] | None = None,
) -> list[tuple[str, str, str, int]]:
    """单遍扫描：``os.scandir`` 遍历，一次枚举拿全 类型/大小/相对路径。

    返回 ``(rel, path, name, size)`` 元组列表。语义与旧 ``rglob`` 版逐项对齐
    （以本项目运行时 Python 3.12 的 ``pathlib`` 实现为准）：

    - 只收 ``IMAGE_EXTS`` 且非 ``_skip_name`` 的**普通文件**；隐藏目录照样下钻
      （旧实现如此），符号链接目录不下钻（``Path.walk(follow_symlinks=False)`` 默认）；
    - 目录访问顺序与 ``rglob("*")`` 完全一致（见 :func:`_iterate_dirs`），因此
      ``MAX_FILES`` 截断保留的文件集合与旧实现相同；
    - 递归模式下任一目录 scandir 失败（含 ``PermissionError``）静默跳过——同
      ``rglob`` 的容错；非递归模式沿用旧 ``iterdir()`` 语义、错误直抛。
      条目 ``is_file`` 出错跳过、``stat`` 出错大小记 0（同旧行为）。
    """
    found: list[tuple[str, str, str, int]] = []
    cache: dict[str, list[os.DirEntry]] = {}
    dirs_done = 0
    if not recursive:
        # 旧实现 root.iterdir()：任何 OSError 直抛（路由层转 400）
        with os.scandir(str(root)) as it:
            entries = list(it)
        _collect_files(entries, "", found)
        return found

    for dirpath, rel_dir in _iterate_dirs(root, True, cache):
        entries = cache.get(dirpath, _MISS)
        if entries is _MISS:
            entries = cache[dirpath] = _scandir_entries(dirpath)
        if _collect_files(entries, rel_dir, found):
            break
        dirs_done += 1
        if progress is not None:
            progress(len(found), dirs_done)
    return found


#: :func:`_scandir_entries` 失败时的哨兵（区分「扫过但为空」与「还没扫」）
_MISS = object()


def _scandir_entries(dirpath: str) -> list[os.DirEntry]:
    """scandir 一次并物化条目；目录不可读等 OSError 静默返回空（同 rglob 的容错）。"""
    try:
        with os.scandir(dirpath) as it:
            return list(it)
    except OSError:
        return []


def _iterate_dirs(
    root: Path,
    recursive: bool,
    cache: dict[str, list[os.DirEntry]],
):
    """按 ``rglob("*")`` 的目录展开顺序交出 ``(目录绝对路径, 相对目录名)``。

    与运行时（Python 3.12）``pathlib`` 的 ``_RecursiveWildcardSelector.
    _iterate_directories`` 同序：root 先行；随后按 ``Path.walk``（LIFO 栈、
    子目录倒序压栈 → 先序）逐目录交出其**子目录**。scandir 结果缓存在
    ``cache`` 供文件筛选复用，每目录恰好一次系统调用。
    """
    sep = os.sep
    root_str = str(root)
    yield root_str, ""
    if not recursive:
        return
    stack: list[tuple[str, str]] = [(root_str, "")]
    while stack:
        dirpath, rel_dir = stack.pop()
        entries = cache.get(dirpath, _MISS)
        if entries is _MISS:
            entries = cache[dirpath] = _scandir_entries(dirpath)
        children: list[tuple[str, str]] = []
        for entry in entries:
            try:
                is_dir = entry.is_dir() and not entry.is_symlink()
            except OSError:
                is_dir = False
            if is_dir:
                child_rel = f"{rel_dir}{sep}{entry.name}" if rel_dir else entry.name
                children.append((entry.path, child_rel))
        stack.extend(reversed(children))
        yield from children


def _collect_files(
    entries: Sequence[os.DirEntry],
    rel_dir: str,
    found: list[tuple[str, str, str, int]],
) -> bool:
    """单目录条目筛选（后缀/隐藏/普通文件）并带上大小，追加到 ``found``。

    返回是否已达 :data:`MAX_FILES`（调用方据此停止遍历，同旧实现的截断点）。
    """
    sep = os.sep
    for entry in entries:
        name = entry.name
        if _suffix(name) not in IMAGE_EXTS or _skip_name(name):
            continue
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        try:
            size = entry.stat().st_size
        except OSError:
            size = 0
        rel = f"{rel_dir}{sep}{name}" if rel_dir else name
        found.append((rel, entry.path, name, size))
        if len(found) >= MAX_FILES:
            return True
    return False


def _count_pages(paths: Sequence[Path]) -> list[int]:
    """数页：先串行探测，慢 IO 时把剩余部分交给有界线程池（≤ :data:`_PAGE_WORKERS`）。

    纯图像后缀不会走到这里（在 :func:`scan_folder` 内联为 1，不开文件）。
    实测热缓存 NVMe 下并发数页反而慢（PDF 130→160ms、TIFF 70→147ms：GIL 与
    fitz/PIL 内部锁竞争），而真正的收益场景是 HDD+杀软的冷缓存打开（IO 等待
    可重叠）——因此不预设并发，用前 :data:`_PAGE_PROBE_N` 个文件的**实测平均
    耗时**（≥ :data:`_PAGE_PROBE_SLOW_S` 视为慢盘）决定剩余部分走不走池。

    ``archive.page_count`` 自带 try/except：单文件任何异常都按 1 页记；
    ``executor.map`` 按输入顺序返回，串行/并发两条路径的**结果完全一致**。
    """
    if not paths:
        return []
    probe_n = min(_PAGE_PROBE_N, len(paths))
    t0 = time.perf_counter()
    head = [archive.page_count(p) for p in paths[:probe_n]]
    per_file = (time.perf_counter() - t0) / probe_n
    rest = paths[probe_n:]
    if rest and per_file >= _PAGE_PROBE_SLOW_S:
        workers = max(1, min(_PAGE_WORKERS, len(rest)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="scan-pagecount") as pool:
            tail = list(pool.map(archive.page_count, rest))
    else:
        tail = [archive.page_count(p) for p in rest]
    return head + tail


def scan_folder(
    folder: str | Path,
    recursive: bool = True,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """扫描目录 → 页流描述（见契约 §3.1）。

    - 只收 ``IMAGE_EXTS`` 里的后缀，按**相对路径自然排序**（目录名也参与排序）；
    - ``files[*].pages`` 用 :func:`archive.page_count` 只数页，不解码像素
      （PDF/TIFF 需打开文件，内部有界并发 ≤8；纯图像不开文件，恒 1 页）；
    - ``folders`` 是按「文件所在目录」聚合的组（直接合并按这个分组落盘）；
    - 目录不存在抛 ``FileNotFoundError``，路径不是目录抛 ``NotADirectoryError``
      （路由层统一转 400）。

    ``progress``（**仅限内部使用**，契约随时可能调整）：每扫完一个目录回调一次
    ``progress(已找到文件数, 已扫目录数)``；不传则零开销。现有调用方无需感知。
    """
    root = Path(folder).expanduser()
    if not root.exists():
        raise FileNotFoundError(f"目录不存在：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"不是目录：{root}")
    root = root.resolve()

    found = _walk_entries(root, recursive, progress)
    found.sort(key=lambda item: _sort_key(item[0]))

    # 数页：只有 PDF/TIFF 需要打开文件（旧实现同样走 archive.page_count，语义不变）；
    # 纯图像后缀的 page_count 恒返回 1（不开文件），直接内联，1 万+ 图片不白进线程池。
    counts = iter(_count_pages([Path(p) for _, p, name, _ in found
                                if _suffix(name) in _PAGE_EXTS]))
    files: list[dict[str, Any]] = []
    for rel, path_str, name, size in found:
        pages = next(counts) if _suffix(name) in _PAGE_EXTS else 1
        files.append({
            "path": path_str,
            "name": name,
            "rel": rel,
            "pages": pages,
            "size": size,
            "kind": _suffix(name).lstrip(".") or "bin",
        })

    return {
        "folder": str(root),
        "files": files,
        "total_pages": sum(int(f["pages"]) for f in files),
        "folders": group_by_dir(files, root),
    }


def group_by_dir(
    files: Sequence[Mapping[str, Any]],
    root: str | Path | None = None,
) -> list[dict]:
    """按「文件所在目录」聚合 → ``[{path,name,files,pages,rel}]``（组按自然顺序）。"""
    buckets: dict[str, dict] = {}
    for f in files:
        p = Path(str(f.get("path") or ""))
        d = p.parent
        key = str(d)
        item = buckets.get(key)
        if item is None:
            item = {
                "path": key,
                "name": d.name or key,
                "files": 0,
                "pages": 0,
                "rel": relative_of(d, root) if root is not None else "",
            }
            buckets[key] = item
        item["files"] = int(item["files"]) + 1
        item["pages"] = int(item["pages"]) + int(f.get("pages") or 0)
    return sorted(buckets.values(), key=lambda g: _sort_key(f"{g['rel']}/{g['name']}"))
