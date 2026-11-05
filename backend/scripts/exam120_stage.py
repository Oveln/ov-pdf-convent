# -*- coding: utf-8 -*-
"""集成考卷_衢宁120 的测试舞台搭建（一次性，可重复执行）。

做的事：
1. 读答案卷宗 ``_manifest.json``，用 ``src_rel`` 在 ``backend/data/exam120/src_tree``
   还原**真实归档目录结构**（多级中文目录 + 真实文件名），文件用硬链接，不占空间。
2. 打基线：120 份 PDF 的页数 / SHA1 / 大小（后面用来断言"源文件零改动"）。
3. 调 ``/api/scan`` 拿两种输入的页流顺序（平铺考卷、树状舞台），落盘。
4. 生成两份分件表：
   - ``tables/global_rows.json``：平铺考卷，页号全表连续（每件 10 页 / 每卷 5 件）
   - ``tables/volume_rows.json``：树状舞台，页号按卷从 1 起算（客户模板形态）
5. 写 ``stage.json``：所有期望值（文件数 / 页数 / 每卷页数 / 期望产物名），
   交给 ``e2e_exam120.py`` 做断言，避免测试脚本里手写魔法数字。

用法（服务需先启动，默认 8016）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\exam120_stage.py
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
from collections import Counter, OrderedDict
from pathlib import Path

import requests

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
STAGE = BACKEND / "data" / "exam120"
TREE = STAGE / "src_tree"
TABLES = STAGE / "tables"
EXAM = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120")
META = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120_考卷资料")

_BAD = re.compile(r'[<>:"\\|?*\x00-\x1f]')


def sanitize(seg: str) -> str:
    """单个路径段的安全化（Windows 非法字符 + 结尾点/空格）。"""
    s = _BAD.sub("_", seg).strip().rstrip(".")
    return s or "_"


def load_manifest() -> list[dict]:
    data = json.loads((META / "_manifest.json").read_text(encoding="utf-8"))
    return data["items"]


def sha1_of(path: Path, chunk: int = 1 << 22) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def build_tree(items: list[dict]) -> list[dict]:
    """按 ``src_rel`` 还原目录结构（硬链接）。返回舞台内相对路径映射。"""
    TREE.mkdir(parents=True, exist_ok=True)
    out: list[dict] = []
    for it in items:
        rel = Path(it["src_rel"])
        parts = [sanitize(p) for p in rel.parts]
        dst = TREE.joinpath(*parts)
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = EXAM / it["serial"]
        if dst.exists():
            if dst.stat().st_size == src.stat().st_size:
                pass
            else:
                dst.unlink()
        if not dst.exists():
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
        out.append({
            "serial": it["serial"],
            "src_rel": it["src_rel"],
            "stage_rel": dst.relative_to(TREE).as_posix(),
            "stage_vol": dst.parent.relative_to(TREE).as_posix(),
            "vol_dir": Path(it["vol"]).name,
        })
    return out


def scan(folder: Path | str, recursive: bool = True) -> dict:
    r = requests.post(f"{BASE}/api/scan", json={"folder": str(folder), "recursive": recursive}, timeout=300)
    if r.status_code != 200:
        raise SystemExit(f"扫描失败 {folder}: {r.status_code} {r.text[:200]}")
    return r.json()


def build_global_rows(flat_scan: dict) -> list[dict]:
    """平铺考卷 → 页号全表连续：每件 10 页、每卷 5 件（21 卷 / 102 件）。"""
    files = flat_scan["files"]
    total = flat_scan["total_pages"]
    rows: list[dict] = []
    cursor = 1
    item_no = 0
    vol_no = 0
    while cursor <= total:
        item_no += 1
        vol_no = (item_no - 1) // 5 + 1
        start = cursor
        end = min(cursor + 10 - 1, total)
        rows.append({
            "volume_no": f"QN-V{vol_no:03d}",
            "file_no": f"QN-V{vol_no:03d}-{item_no:04d}",
            "page_spec": f"{start}-{end}" if end > start else str(start),
            "title": f"考卷第{item_no}件（第{start}至{end}页）",
            "extra": "",
        })
        cursor = end + 1
    return rows


def build_volume_rows(tree_scan: dict) -> tuple[list[dict], list[dict]]:
    """树状舞台 → 页号按卷从 1 起算。

    页流顺序按 ``/api/scan`` 给出的自然排序；同一卷的文件在流里必须连续，
    因此这里只在「连续同卷」的边界处分卷（与 ``sheet.resolve_rows`` 的 volume
    模式判定一致）。返回 ``(rows, volumes)``。
    """
    vols: list[dict] = []
    for f in tree_scan["files"]:
        rel = Path(f["rel"])
        vol_key = rel.parent.as_posix()
        if not vols or vols[-1]["key"] != vol_key:
            vols.append({"key": vol_key, "name": rel.parent.name, "files": [], "pages": 0})
        vols[-1]["files"].append(f)
        vols[-1]["pages"] += int(f["pages"])

    rows: list[dict] = []
    cursor = 0
    for vi, vol in enumerate(vols, 1):
        vol_no = f"{vi:03d}-{vol['name']}"
        local = 1
        for f in vol["files"]:
            pages = int(f["pages"])
            rows.append({
                "volume_no": vol_no,
                "file_no": f"{vi:03d}-{len(rows) + 1:04d}",
                "page_spec": f"{local}-{local + pages - 1}" if pages > 1 else str(local),
                "title": Path(f["rel"]).stem,
                "extra": f["rel"],
            })
            local += pages
        cursor += vol["pages"]
        vol["volume_no"] = vol_no
        vol["start"] = cursor - vol["pages"] + 1
        vol["end"] = cursor
    return rows, vols


def main() -> int:
    t0 = time.time()
    print(f"服务：{BASE}")
    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    if not EXAM.is_dir():
        print(f"考卷目录不存在：{EXAM}")
        return 2

    STAGE.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)

    items = load_manifest()
    print(f"答案卷宗：{len(items)} 项")

    # ---- 1. 还原真实目录结构 ----
    mapping = build_tree(items)
    print(f"舞台目录：{TREE}（{len(mapping)} 份硬链接）")

    # ---- 2. 基线（页数 / SHA1）----
    base: list[dict] = []
    for it in items:
        src = EXAM / it["serial"]
        st = src.stat()
        base.append({
            "serial": it["serial"],
            "size": st.st_size,
            "mtime": int(st.st_mtime),
            "sha1": sha1_of(src),
        })
    print(f"基线：{len(base)} 份 SHA1 计算完成（{time.time() - t0:.1f}s）")

    # ---- 3. 页流顺序 ----
    flat_scan = scan(EXAM)
    tree_scan = scan(TREE)
    (STAGE / "scan_flat.json").write_text(json.dumps(flat_scan, ensure_ascii=False, indent=1), encoding="utf-8")
    (STAGE / "scan_tree.json").write_text(json.dumps(tree_scan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"页流：平铺 {len(flat_scan['files'])} 文件 / {flat_scan['total_pages']} 页；"
          f"树状 {len(tree_scan['files'])} 文件 / {tree_scan['total_pages']} 页 / "
          f"{len(tree_scan['folders'])} 个末层目录")

    # ---- 4. 分件表 ----
    global_rows = build_global_rows(flat_scan)
    volume_rows, vols = build_volume_rows(tree_scan)
    (TABLES / "global_rows.json").write_text(json.dumps(global_rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (TABLES / "volume_rows.json").write_text(json.dumps(volume_rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"分件表 global：{len(global_rows)} 件 / "
          f"{len({r['volume_no'] for r in global_rows})} 卷")
    print(f"分件表 volume：{len(volume_rows)} 件 / {len(vols)} 卷")

    # ---- 5. 校验：两份表的页数合计必须等于页流总页数 ----
    if sum(int(r["page_spec"].split("-")[-1]) - int(r["page_spec"].split("-")[0]) + 1
           for r in global_rows) != flat_scan["total_pages"]:
        print("!! global 表页数合计与页流不一致")
        return 1

    # ---- 6. 期望值 ----
    pages_of = {f["name"]: int(f["pages"]) for f in flat_scan["files"]}
    tree_pages = {f["rel"]: int(f["pages"]) for f in tree_scan["files"]}
    expect = {
        "base": base,
        "flat": {
            "folder": flat_scan["folder"],
            "files": len(flat_scan["files"]),
            "total_pages": flat_scan["total_pages"],
            "pages": pages_of,
            "order": [f["rel"] for f in flat_scan["files"]],
        },
        "tree": {
            "folder": tree_scan["folder"],
            "files": len(tree_scan["files"]),
            "total_pages": tree_scan["total_pages"],
            "pages": tree_pages,
            "folders": tree_scan["folders"],
            "volumes": [{k: v for k, v in vol.items() if k != "files"} | {"files": len(vol["files"])}
                        for vol in vols],
            "order": [f["rel"] for f in tree_scan["files"]],
        },
        "map": mapping,
        "tables": {"global": len(global_rows), "volume": len(volume_rows)},
        "stage_dir": str(STAGE),
        "tree_dir": str(TREE),
    }
    (STAGE / "stage.json").write_text(json.dumps(expect, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n阶段汇总")
    print(f"  考卷平铺 : {expect['flat']['files']} 文件 / {expect['flat']['total_pages']} 页")
    print(f"  真实树状 : {expect['tree']['files']} 文件 / {expect['tree']['total_pages']} 页 / "
          f"{len(tree_scan['folders'])} 组")
    print(f"  分件表   : global {len(global_rows)} 件 / volume {len(volume_rows)} 件 {len(vols)} 卷")
    print(f"  页数分布 : {Counter(pages_of.values()).most_common(6)}")
    print(f"  卷页数   : min {min(v['pages'] for v in vols)} / max {max(v['pages'] for v in vols)}")
    print(f"  用时 {time.time() - t0:.1f}s → {STAGE / 'stage.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
