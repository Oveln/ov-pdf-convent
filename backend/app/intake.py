"""页流登记（Intake）：一次上传、多次复用。

分件合并场景下，用户先上传扫描件得到总页数，再在界面上排分件表、实时校验，
最后提交任务 —— 若没有 intake，前端得把同一批文件再传一遍（几百 MB 扫描件很痛）。
"""
from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import settings
from .core import archive

MAX_AGE = 6 * 3600  # 6 小时后未使用自动回收


@dataclass
class Intake:
    id: str
    dir: Path
    paths: list[Path]
    counts: list[int] = field(default_factory=list)
    created: float = field(default_factory=time.time)

    @property
    def total_pages(self) -> int:
        return sum(self.counts)

    def files(self) -> list[dict]:
        out = []
        for p, n in zip(self.paths, self.counts):
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            try:
                rel = p.relative_to(self.dir).as_posix()
            except ValueError:
                rel = p.name
            out.append({
                "name": p.name,
                "rel": rel,
                "pages": n,
                "size": size,
                "kind": archive.kind_of(p),
            })
        return out

    def summary(self) -> dict:
        return {
            "intake_id": self.id,
            "total_pages": self.total_pages,
            "files": self.files(),
        }

    def saved(self) -> list[tuple[str, Path]]:
        """转成 pipeline.create_task 需要的 (name, path) 列表，同名自动去重。"""
        seen: dict[str, int] = {}
        out: list[tuple[str, Path]] = []
        for p in self.paths:
            name = p.name
            if name in seen:
                seen[name] += 1
                name = f"{Path(name).stem}_{seen[name]}{Path(name).suffix}"
            else:
                seen[name] = 1
            out.append((name, p))
        return out


class IntakeStore:
    def __init__(self) -> None:
        self._items: dict[str, Intake] = {}

    def create(
        self,
        paths: list[Path],
        sort: bool = False,
        root: Path | None = None,
    ) -> Intake:
        """登记一条页流。

        ``sort=False``（默认）**保留调用方给的顺序** —— 前端允许拖动调整扫描件顺序，
        上传顺序即页码顺序；后端再按文件名排一次会把人工顺序覆盖掉。

        ``root``：这批文件的根目录（浏览器上传带 ``rels`` 时是落盘目录）。用于
        ``files()`` 里计算相对路径 ``rel``；不给时退化为首个文件的父目录（旧行为）。
        """
        items = [Path(p) for p in paths]
        ordered = archive.sort_paths(items) if sort else items
        iid = uuid.uuid4().hex[:12]
        it = Intake(
            id=iid,
            dir=root if root is not None else (ordered[0].parent if ordered else settings.DATA_DIR),
            paths=ordered,
            counts=[archive.page_count(p) for p in ordered],
        )
        self._items[iid] = it
        self.gc()
        return it

    def get(self, iid: str) -> Intake | None:
        return self._items.get(iid)

    def drop(self, iid: str, remove_files: bool = False) -> bool:
        it = self._items.pop(iid, None)
        if it is None:
            return False
        if remove_files:
            # 只删 data/incoming/<时间戳> 这一层，绝不碰用户目录
            d = it.dir
            if d.parent.name == "incoming":
                shutil.rmtree(d, ignore_errors=True)
        return True

    def gc(self) -> int:
        now = time.time()
        dead = [k for k, v in self._items.items() if now - v.created > MAX_AGE]
        for k in dead:
            self.drop(k)
        return len(dead)


intakes = IntakeStore()
