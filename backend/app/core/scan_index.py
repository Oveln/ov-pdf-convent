"""Process-local handles to private, immutable, disk-backed direct-merge scans."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import uuid
from contextlib import closing
from pathlib import Path

from . import archive, fs

MAX_FILES = 250_000
PAGE = 200
BATCH = 512
_lock = threading.Lock()
_scans: dict[str, Scan] = {}


def sort_key(rel: str) -> bytes:
    """Encode fs._sort_key in SQLite BLOB order, retaining equal-key insertion order."""
    key = bytearray()
    for part in fs._sort_key(rel):
        if isinstance(part, int):
            digits = str(part).encode()
            key.extend(len(digits).to_bytes(4, "big"))
            key.extend(digits)
        else:
            key.extend(part.encode())
            key.append(0)  # NUL cannot occur in a path
    return bytes(key)


class Cancelled(Exception):
    pass


def walk(root: Path, db: sqlite3.Connection, stop: threading.Event):
    # Queue even directory names on disk. Never materialize a flat directory.
    db.execute("CREATE TABLE queue(dir TEXT)")
    db.execute("INSERT INTO queue VALUES ('')")
    pos = 1
    while row := db.execute("SELECT dir FROM queue WHERE rowid=?", (pos,)).fetchone():
        pos += 1
        parent = row[0]
        with os.scandir(root / parent) as entries:
            for entry in entries:
                if stop.is_set():
                    raise Cancelled
                rel = os.path.join(parent, entry.name) if parent else entry.name
                if entry.is_dir(follow_symlinks=False):
                    if not entry.is_symlink() and not getattr(os.path, "isjunction", lambda _: False)(entry.path):
                        db.execute("INSERT INTO queue VALUES (?)", (rel,))
                elif (not fs._skip_name(entry.name) and fs._suffix(entry.name) in fs.IMAGE_EXTS
                      and entry.is_file()):
                    st = entry.stat()
                    pages = 1
                    if fs._suffix(entry.name) in fs._PAGE_EXTS:
                        pages = archive.page_count(Path(entry.path))
                        after = entry_stat(Path(entry.path))
                        if pages < 1 or after != (st.st_size, st.st_mtime_ns):
                            raise ValueError(f"文件计页失败或已变化：{rel}")
                    yield rel, parent, st.st_size, st.st_mtime_ns, pages


def entry_stat(path: Path):
    st = path.stat()
    return st.st_size, st.st_mtime_ns


class Scan:
    def __init__(self, root: Path):
        self.id = uuid.uuid4().hex
        self.root = root.resolve(strict=True)
        self.temp = tempfile.TemporaryDirectory(prefix="ov-scan-")
        self.path = Path(self.temp.name) / "index.db"
        self.stop = threading.Event()
        self.state = "scanning"
        self.error = ""
        self.count = self.pages = self.groups = 0
        self.max_batch = 0

    def connect(self):
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA cache_size=-4096")
        db.execute("PRAGMA temp_store=FILE")
        return db

    def build(self):
        try:
            with closing(self.connect()) as db:
                db.set_progress_handler(lambda: int(self.stop.is_set()), 5000)
                db.executescript("""
                    CREATE TABLE raw(rel TEXT, parent TEXT, size INTEGER, ns INTEGER,
                                     pages INTEGER, k BLOB);
                    CREATE TABLE files(rel TEXT, parent TEXT, size INTEGER, ns INTEGER,
                                       pages INTEGER);
                    CREATE TABLE folders(parent TEXT, n INTEGER, pages INTEGER, first INTEGER);
                """)
                batch = []
                truncated = False
                for rel, parent, size, ns, pages in walk(self.root, db, self.stop):
                    if self.stop.is_set():
                        raise Cancelled
                    if self.count == MAX_FILES:
                        truncated = True
                        break
                    batch.append((rel, parent, size, ns, pages, sort_key(rel)))
                    self.count += 1
                    self.pages += pages
                    if len(batch) == BATCH:
                        self._flush(db, batch)
                self._flush(db, batch)
                self.state = "sorting"
                db.execute("INSERT INTO files SELECT rel,parent,size,ns,pages FROM raw ORDER BY k,rowid")
                db.execute("DROP TABLE raw")
                db.execute("CREATE INDEX by_parent ON files(parent)")
                db.create_function("group_key", 1, lambda d: sort_key(
                    f"{d}/{os.path.basename(d) if d else self.root.name}"))
                db.execute("""INSERT INTO folders SELECT parent,count(*),sum(pages),min(rowid)
                              FROM files GROUP BY parent ORDER BY group_key(parent),min(rowid)""")
                self.groups = db.execute("SELECT count(*) FROM folders").fetchone()[0]
                db.commit()
                if self.stop.is_set():
                    raise Cancelled
                self.state = "truncated" if truncated else "ready"
        except Exception as exc:
            self.error = str(exc)
            self.state = "cancelled" if self.stop.is_set() else "error"
            # A partial database is never readable. Keep only the terminal
            # diagnostics in the registry, even when SQLite ran out of space.
            self.temp.cleanup()

    def _flush(self, db, batch):
        self.max_batch = max(self.max_batch, len(batch))
        db.executemany("INSERT INTO raw VALUES (?,?,?,?,?,?)", batch)
        batch.clear()

    def page(self, offset=0, kind="folders"):
        state = "cancelled" if self.stop.is_set() else self.state
        result = dict(scan_id=self.id, folder=str(self.root), state=state, error=self.error,
                      total_files=self.count, total_folders=self.groups, total_pages=self.pages,
                      truncated=state == "truncated", complete=state == "ready", files=[], folders=[],
                      offset=offset, page_size=PAGE, view=kind)
        if state not in ("ready", "truncated"):
            return result
        with closing(self.connect()) as db:
            if kind == "files":
                for rel, size, ns, pages in db.execute(
                    "SELECT rel,size,ns,pages FROM files WHERE rowid>? ORDER BY rowid LIMIT ?",
                    (offset, PAGE),
                ):
                    result["files"].append(dict(rel=rel, name=os.path.basename(rel),
                        path=str(self.root / rel), size=size, mtime=ns / 1e9, pages=pages,
                        kind=fs._suffix(rel)[1:], page_basis="measured"))
            else:
                for parent, n, pages in db.execute(
                    "SELECT parent,n,pages FROM folders WHERE rowid>? ORDER BY rowid LIMIT ?",
                    (offset, PAGE),
                ):
                    path = self.root / parent
                    result["folders"].append(dict(path=str(path), name=path.name, rel=parent,
                                                  files=n, pages=pages))
        return result

    def check(self, rel, size, ns):
        path = self.root / rel
        if entry_stat(path) != (size, ns):
            raise ValueError(f"源文件已变化，请重新扫描：{rel}")
        return path

    def verify(self, db, cancelled):
        for rel, size, ns in db.execute("SELECT rel,size,ns FROM files"):
            if cancelled():
                return False
            self.check(rel, size, ns)
        return True

    def rows(self, db, parent):
        return db.execute("SELECT rel,size,ns,pages FROM files WHERE parent=? ORDER BY rowid", (parent,))


class IndexedStream:
    """Sequential PageStream interface used by the direct merge assembler."""
    def __init__(self, index, rows, dpi, pages):
        self.index, self.rows, self.dpi, self.total = index, rows, dpi, pages
        self.start = self.end = 0
        self.current = None

    def frame(self, pos):
        if pos == self.end:
            self.close()
            rel, size, ns, pages = next(self.rows)
            path = self.index.check(rel, size, ns)
            self.current = archive.PageStream([path], self.dpi, counts=[pages])
            self.start, self.end = pos, pos + pages
        return self.current.frame(pos - self.start)

    def close(self):
        if self.current is not None:
            self.current.close()
            self.current = None


def write_list(path, rows, cancelled, title="页流清单"):
    """Stream XLSX rows, including the relative path to disambiguate repeated names."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from .report import COLUMNS

    wb = Workbook(write_only=True)
    sheet = wb.create_sheet(title)
    sheet.append([col[1] for col in COLUMNS] + ["相对路径"])
    total = size_sum = 0
    for i, (rel, size, _, pages) in enumerate(rows, 1):
        if cancelled():
            break
        name = WriteOnlyCell(sheet, value=os.path.basename(rel))
        relative = WriteOnlyCell(sheet, value=rel)
        name.data_type = relative.data_type = "s"
        sheet.append([i, name, fs._suffix(rel)[1:], pages, total + 1, total + pages,
                      round(size / 1024, 1), "", "", "", "", relative])
        total += pages
        size_sum += size
    sheet.append(["合计", "", "", total, "", "", round(size_sum / 1024, 1)])
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{uuid.uuid4().hex}.part")
    try:
        wb.save(part)
        if not cancelled():
            part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def start(root: Path):
    with _lock:
        if len(_scans) >= 4:
            old = next((k for k, v in _scans.items() if v.state in ("cancelled", "error")), None)
            if old is None:
                old = next((k for k, v in _scans.items() if v.state not in ("scanning", "sorting")), None)
            if not old:
                raise ValueError("已有四个扫描正在进行，请先取消一个扫描。")
            # An executing task holds its own reference until completion.
            del _scans[old]
        scan = Scan(root)
        _scans[scan.id] = scan
        threading.Thread(target=scan.build, daemon=True, name="ov-scan-index").start()
        return scan


def get(key: str):
    with _lock:
        return _scans.get(key)
