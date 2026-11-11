"""路径式输入：把本机目录扫成页流（不复制、不上传）。

契约见 ``docs/对标与对齐/操作流对齐-云鼎兰台.md`` §3.1。扫描件动辄几百 MB，走路径直接读盘；
本模块只做目录枚举 + 页数统计（``archive.page_count`` 只读元数据，不解码像素）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from . import archive

#: 可处理的后缀（图像 + PDF）
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".pdf"}

#: 单次扫描文件数上限：防止误选 C:\ 把整盘塞进页流
MAX_FILES = 20000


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


def scan_folder(folder: str | Path, recursive: bool = True) -> dict:
    """扫描目录 → 页流描述（见契约 §3.1）。

    - 只收 ``IMAGE_EXTS`` 里的后缀，按**相对路径自然排序**（目录名也参与排序）；
    - ``files[*].pages`` 用 :func:`archive.page_count` 只数页，不解码像素；
    - ``folders`` 是按「文件所在目录」聚合的组（直接合并按这个分组落盘）；
    - 目录不存在抛 ``FileNotFoundError``，路径不是目录抛 ``NotADirectoryError``
      （路由层统一转 400）。
    """
    root = Path(folder).expanduser()
    if not root.exists():
        raise FileNotFoundError(f"目录不存在：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"不是目录：{root}")
    root = root.resolve()

    walker: Iterable[Path] = root.rglob("*") if recursive else root.iterdir()
    found: list[tuple[str, Path]] = []
    for p in walker:
        try:
            if not p.is_file():
                continue
        except OSError:
            continue
        if p.suffix.lower() not in IMAGE_EXTS or _skip_name(p.name):
            continue
        found.append((relative_of(p, root), p))
        if len(found) >= MAX_FILES:
            break

    found.sort(key=lambda item: _sort_key(item[0]))

    files: list[dict[str, Any]] = []
    for rel, p in found:
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        files.append({
            "path": str(p),
            "name": p.name,
            "rel": rel,
            "pages": archive.page_count(p),
            "size": size,
            "kind": archive.kind_of(p),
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
