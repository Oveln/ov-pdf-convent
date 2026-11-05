#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""exam120_oracle.py — 集成考卷_衢宁120 独立对账口径（ORACLE）。

设计约束（硬性）：
  * 不 import app.*：被测代码一律不碰，全部用 pymupdf + 标准库独立重算。
  * 只读：不修改 backend\\app\\**、不写 backend\\data\\exam120\\out\\**。
  * 不调用 /api/tasks、不触发任何转换任务（主控正在同一服务跑测试）。
  * 唯一产物：backend\\data\\exam120\\oracle\\expected.json

独立算出的口径：
  1. 120 份源 PDF 逐份页数（pymupdf doc.page_count）+ 合计；
  2. 按 vol 分组的案卷数 / 每卷文件数 / 每卷页数（卷页数 = 卷内文件页数之和）；
  3. 直接合并期望产物集合：<输出根>/<父级相对路径>/<末层目录名>.pdf；
  4. 分件合并 global 表期望：逐行 page_spec 区间长度、合计、件数、卷数、每卷件数/页数；
  5. 分件合并 volume 表期望：逐行页数、合计、件数、卷数、每卷件数/页数 + 卷内页号语义
     （每卷从 1 起算、逐件首尾相接、g_start = 卷内前面所有行页数之和 + 1）。

对账对象：
  * stage.json 的 flat.pages / tree.pages / tree.folders / tree.volumes / map / tables；
  * results\\e2e_exam120.json 中 cases.*.checks 的失败项；
  * 磁盘上已产出的 PDF（out\\**），逐份核页数。

用法：
  backend\\.venv\\Scripts\\python.exe backend\\scripts\\exam120_oracle.py
  ... --sha1        额外核对源文件 sha1（较慢，默认关闭）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve()
BACKEND = HERE.parents[1]
PROJECT = BACKEND.parent
DEFAULT_DATA = BACKEND / "data" / "exam120"
DEFAULT_EXAM = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120")
DEFAULT_MANIFEST = Path(
    r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120_考卷资料\_manifest.json"
)

# 主控 e2e_exam120.py 的用例全集（用于判定"尚未覆盖"）
CASE_IDS = [
    "A1",
    "B1", "B2", "B3", "B4", "B5", "B6",
    "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10",
    "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10", "D11", "D12", "D13",
    "E1", "E2", "E3", "E4",
]

SPEC_RE = re.compile(r"^\s*(\d+)\s*(?:[-–—~]\s*(\d+))?\s*$")
TITLE_RANGE_RE = re.compile(r"第\s*(\d+)\s*至\s*(\d+)\s*页")
TITLE_NO_RE = re.compile(r"第\s*(\d+)\s*件")
FILE_NO_TAIL_RE = re.compile(r"(\d+)\s*$")

_pages_cache: dict[str, tuple[int | None, str | None, bool]] = {}


# ---------------------------------------------------------------- 基础工具
def norm(p) -> str:
    return str(p).replace("\\", "/")


def to_fs(rel: str) -> str:
    return str(rel).replace("/", os.sep)


def parse_spec(spec) -> tuple[int, int, int]:
    m = SPEC_RE.match(str(spec))
    if not m:
        raise ValueError(f"page_spec 无法解析: {spec!r}")
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) is not None else a
    if b < a:
        raise ValueError(f"page_spec 区间倒置: {spec!r}")
    return a, b, b - a + 1


def pdf_pages(path: Path) -> tuple[int | None, str | None, bool]:
    """返回 (页数, 错误, 是否加密)。用 pymupdf 直接取 page_count。"""
    key = norm(path)
    if key in _pages_cache:
        return _pages_cache[key]
    try:
        with pymupdf.open(str(path)) as doc:
            enc = bool(doc.needs_pass)
            n = int(doc.page_count)
        res = (n, None, enc)
    except Exception as e:  # noqa: BLE001
        res = (None, f"{type(e).__name__}: {e}", False)
    _pages_cache[key] = res
    return res


def sha1_of(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception:  # noqa: BLE001
        return default


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="exam120 独立对账 ORACLE")
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--exam", default=str(DEFAULT_EXAM))
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--out", default="", help="默认 <data>/oracle/expected.json")
    ap.add_argument("--sha1", action="store_true", help="额外核对源文件 sha1")
    args = ap.parse_args()

    data = Path(args.data)
    exam = Path(args.exam)
    manifest_path = Path(args.manifest)
    out_json = Path(args.out) if args.out else data / "oracle" / "expected.json"

    t_start = time.time()
    problems: list[str] = []      # 汇总可疑点（中文、带实测数字）
    info: list[str] = []          # 中性事实

    # ============================================================ 0. 答案卷宗
    manifest = load_json(manifest_path)
    if not manifest:
        print(f"[FATAL] 读不到 manifest: {manifest_path}")
        return 2
    items = manifest["items"]
    serials = [it["serial"] for it in items]
    if len(set(serials)) != len(serials):
        problems.append(f"manifest serial 有重复：{len(serials)} 条 / 去重后 {len(set(serials))} 条")

    # ============================================================ 1. 120 份源 PDF 页数
    flat_dir_files = sorted(p.name for p in exam.glob("*.pdf")) if exam.is_dir() else []
    flat_pages: dict[str, int | None] = {}
    flat_errors: dict[str, str] = {}
    flat_encrypted: list[str] = []
    for s in sorted(serials):
        p = exam / s
        if not p.is_file():
            flat_pages[s] = None
            flat_errors[s] = "文件不存在"
            continue
        n, err, enc = pdf_pages(p)
        flat_pages[s] = n
        if err:
            flat_errors[s] = err
        if enc:
            flat_encrypted.append(s)
    flat_total = sum(v for v in flat_pages.values() if v is not None)
    flat_ok_files = sum(1 for v in flat_pages.values() if v is not None)

    if sorted(flat_dir_files) != sorted(serials):
        only_disk = sorted(set(flat_dir_files) - set(serials))
        only_man = sorted(set(serials) - set(flat_dir_files))
        problems.append(
            f"考卷目录与 manifest 的 serial 不一致：目录 {len(flat_dir_files)} 份 / manifest {len(serials)} 份；"
            f"仅在目录 {only_disk[:5]} 仅在 manifest {only_man[:5]}"
        )

    page_hist = Counter(v for v in flat_pages.values() if v is not None)
    one_page = sum(c for n, c in page_hist.items() if n == 1)
    pmin = min(page_hist) if page_hist else None
    pmax = max(page_hist) if page_hist else None
    max_serial = max(((v, k) for k, v in flat_pages.items() if v is not None), default=(None, None))

    # ============================================================ 2. 树状舞台：逐份页数 + 按 vol 分组
    tree_root = data / "src_tree"
    map_items = []          # serial / src_rel / vol / flat 页 / tree 页
    for it in items:
        s = it["serial"]
        src_rel = it["src_rel"]
        vol = it["vol"]
        tp = tree_root / to_fs(src_rel)
        tn, terr, tenc = pdf_pages(tp) if tp.is_file() else (None, "文件不存在", False)
        if tenc:
            flat_encrypted.append(f"tree:{src_rel}")
        map_items.append(
            {
                "serial": s,
                "src_rel": norm(src_rel),
                "vol": norm(vol),
                "vol_dir": vol.rsplit("/", 1)[-1],
                "flat_pages": flat_pages.get(s),
                "tree_pages": tn,
                "tree_exists": tp.is_file(),
                "tree_error": terr,
                "same_pages": (tn is not None and tn == flat_pages.get(s)),
            }
        )

    tree_bad = [m for m in map_items if not m["same_pages"]]
    if tree_bad:
        problems.append(
            f"舞台硬链接文件与考卷页数不一致 {len(tree_bad)} 份，例如 "
            + "; ".join(
                f"{m['serial']} flat={m['flat_pages']} tree={m['tree_pages']}" for m in tree_bad[:5]
            )
        )
    tree_total = sum(m["tree_pages"] for m in map_items if m["tree_pages"] is not None)
    tree_missing = [m["serial"] for m in map_items if not m["tree_exists"]]
    if tree_missing:
        problems.append(f"src_tree 缺失 {len(tree_missing)} 份源文件：{tree_missing[:10]}")

    # 独立从磁盘枚举末层目录（含 pdf 的目录），与 manifest 的 vol 集合比对
    fs_leaf: dict[str, dict] = {}
    if tree_root.is_dir():
        for root, _dirs, files in os.walk(tree_root):
            pdfs = [f for f in files if f.lower().endswith(".pdf")]
            if not pdfs:
                continue
            rel_dir = norm(Path(root).relative_to(tree_root))
            if rel_dir == ".":
                rel_dir = ""
            pages = 0
            okn = 0
            for f in sorted(pdfs):
                n, _e, _enc = pdf_pages(Path(root) / f)
                if n is not None:
                    pages += n
                    okn += 1
            fs_leaf[rel_dir] = {"files": len(pdfs), "pages": pages, "readable": okn}

    # manifest 口径的卷分组（独立算：只依赖 manifest 的 vol 字段 + pymupdf 页数）
    vol_order: list[str] = []
    vols: dict[str, dict] = {}
    for m in map_items:
        k = m["vol"]
        if k not in vols:
            vols[k] = {"key": k, "name": m["vol_dir"], "files": 0, "pages": 0, "serials": [], "pages_list": []}
            vol_order.append(k)
        v = vols[k]
        v["files"] += 1
        v["pages"] += m["tree_pages"] or 0
        v["serials"].append(m["serial"])
        v["pages_list"].append(m["tree_pages"])

    if set(vols) != set(fs_leaf):
        only_m = sorted(set(vols) - set(fs_leaf))
        only_f = sorted(set(fs_leaf) - set(vols))
        problems.append(
            f"manifest 卷集合与 src_tree 磁盘末层目录集合不一致：manifest {len(vols)} 卷 / 磁盘 {len(fs_leaf)} 个；"
            f"仅 manifest {only_m[:5]} 仅磁盘 {only_f[:5]}"
        )
    else:
        diff = []
        for k in sorted(vols):
            if vols[k]["files"] != fs_leaf[k]["files"] or vols[k]["pages"] != fs_leaf[k]["pages"]:
                diff.append(f"{k} manifest {vols[k]['files']}件/{vols[k]['pages']}页 vs 磁盘 {fs_leaf[k]['files']}件/{fs_leaf[k]['pages']}页")
        if diff:
            problems.append(f"卷内文件数/页数 与磁盘枚举不一致 {len(diff)} 卷：" + "; ".join(diff[:5]))

    vol_pages_list = [v["pages"] for v in vols.values()]
    vol_files_list = [v["files"] for v in vols.values()]
    vols_sorted = [vols[k] for k in vol_order]

    # 全局页序（独立复算：按 manifest 中卷首次出现顺序，卷页首尾相接）
    cur = 1
    for v in vols_sorted:
        v["start"] = cur
        v["end"] = cur + v["pages"] - 1
        cur = v["end"] + 1
    global_end = cur - 1

    # ============================================================ 3. 直接合并期望产物集合
    expected_outputs: dict[str, dict] = {}
    leaf_counter = Counter(v["name"] for v in vols_sorted)
    dup_leaf = {k: c for k, c in leaf_counter.items() if c > 1}
    for v in vols_sorted:
        parent = v["key"].rsplit("/", 1)[0] if "/" in v["key"] else ""
        rel = f"{parent}/{v['name']}.pdf" if parent else f"{v['name']}.pdf"
        if rel in expected_outputs:
            problems.append(f"直接合并产物路径冲突：{rel}（同名末层目录被合并到同一路径）")
        expected_outputs[rel] = {"vol_key": v["key"], "name": v["name"], "pages": v["pages"], "files": v["files"]}

    if dup_leaf:
        problems.append(
            f"末层目录名重复 {len(dup_leaf)} 个（结构模式不冲突，但 keep_structure=false 全平铺时会重名）：{dict(list(dup_leaf.items())[:5])}"
        )

    # ============================================================ 4. 分件合并 global 表
    g_rows = load_json(data / "tables" / "global_rows.json", [])
    g_parsed = []
    g_errors = []
    for i, r in enumerate(g_rows, 1):
        try:
            a, b, n = parse_spec(r.get("page_spec"))
        except ValueError as e:
            g_errors.append(f"第{i}行 {e}")
            continue
        g_parsed.append({"i": i, "volume_no": r.get("volume_no"), "file_no": r.get("file_no"),
                         "title": r.get("title", ""), "start": a, "end": b, "pages": n})
    g_total = sum(x["pages"] for x in g_parsed)
    g_vol_order = []
    g_vols: dict[str, dict] = {}
    for x in g_parsed:
        k = x["volume_no"]
        if k not in g_vols:
            g_vols[k] = {"volume_no": k, "files": 0, "pages": 0, "start": x["start"], "end": x["end"], "rows": []}
            g_vol_order.append(k)
        v = g_vols[k]
        v["files"] += 1
        v["pages"] += x["pages"]
        v["end"] = x["end"]
        v["rows"].append(x["i"])

    g_continuity = []          # 全局页号是否 1..1015 连续
    expect_next = 1
    for x in g_parsed:
        if x["start"] != expect_next:
            g_continuity.append(f"第{x['i']}行 start={x['start']} 期望 {expect_next}")
        expect_next = x["end"] + 1

    g_titles_bad = []
    g_fileno_bad = []
    for x in g_parsed:
        m = TITLE_RANGE_RE.search(x["title"])
        if m and (int(m.group(1)) != x["start"] or int(m.group(2)) != x["end"]):
            g_titles_bad.append(f"{x['file_no']} title={x['title']} page_spec={x['start']}-{x['end']}")
        mn = TITLE_NO_RE.search(x["title"])
        if mn and int(mn.group(1)) != x["i"]:
            g_titles_bad.append(f"{x['file_no']} title 件序={mn.group(1)} 实际行序={x['i']}")
    for x in g_parsed:
        tail = FILE_NO_TAIL_RE.search(str(x["file_no"] or "").strip())
        if not tail or int(tail.group(1)) != x["i"]:
            g_fileno_bad.append(f"第{x['i']}行 file_no={x['file_no']}")
    if g_errors:
        problems.append(f"global 表 page_spec 解析失败 {len(g_errors)} 行：{g_errors[:5]}")
    if g_total != 1015:
        problems.append(f"global 表页数合计 {g_total} != 1015")
    if g_continuity:
        problems.append(f"global 表页号不连续 {len(g_continuity)} 处：{g_continuity[:5]}")
    if g_titles_bad:
        problems.append(f"global 表 title 与 page_spec/件序不符 {len(g_titles_bad)} 处：{g_titles_bad[:5]}")
    if g_fileno_bad:
        problems.append(f"global 表 file_no 序号不连续 {len(g_fileno_bad)} 处：{g_fileno_bad[:5]}")

    # ============================================================ 5. 分件合并 volume 表
    v_rows = load_json(data / "tables" / "volume_rows.json", [])
    v_parsed = []
    v_errors = []
    for i, r in enumerate(v_rows, 1):
        try:
            a, b, n = parse_spec(r.get("page_spec"))
        except ValueError as e:
            v_errors.append(f"第{i}行 {e}")
            continue
        v_parsed.append({"i": i, "volume_no": r.get("volume_no"), "file_no": r.get("file_no"),
                         "title": r.get("title", ""), "extra": norm(r.get("extra", "")),
                         "start": a, "end": b, "pages": n})
    v_total = sum(x["pages"] for x in v_parsed)
    v_vol_order = []
    v_vols: dict[str, dict] = {}
    for x in v_parsed:
        k = x["volume_no"]
        if k not in v_vols:
            v_vols[k] = {"volume_no": k, "files": 0, "pages": 0, "rows": [], "extras": []}
            v_vol_order.append(k)
        vv = v_vols[k]
        vv["files"] += 1
        vv["pages"] += x["pages"]
        vv["rows"].append(x["i"])
        vv["extras"].append(x["extra"])

    # 卷内语义：每卷从 1 起算 / 逐件首尾相接 / g_start = 卷内前面所有行页数之和 + 1
    v_sem_bad = []
    for k in v_vol_order:
        rows = [x for x in v_parsed if x["volume_no"] == k]
        acc = 0
        for j, x in enumerate(rows):
            if j == 0 and x["start"] != 1:
                v_sem_bad.append(f"{k} 首件 start={x['start']} != 1")
            if j > 0:
                prev = rows[j - 1]
                if x["start"] != prev["end"] + 1:
                    v_sem_bad.append(f"{k} 第{j+1}件 start={x['start']} != 上一件 end+1 ({prev['end']+1})")
            if x["start"] != acc + 1:
                v_sem_bad.append(f"{k} 第{j+1}件 start={x['start']} != 卷内前序页数和+1 ({acc+1})")
            acc += x["pages"]
    # 另一读法（整表累加）：只有第一卷应成立
    acc = 0
    global_read_ok = 0
    for x in v_parsed:
        if x["start"] == acc + 1:
            global_read_ok += 1
        acc += x["pages"]

    v_fileno_bad = []
    for x in v_parsed:
        tail = FILE_NO_TAIL_RE.search(str(x["file_no"] or "").strip())
        if not tail or int(tail.group(1)) != x["i"]:
            v_fileno_bad.append(f"第{x['i']}行 file_no={x['file_no']}")

    # volume 表 与 独立实测 交叉核对：卷号序号 / 每卷件数 / 每卷页数 / extra 路径与页数
    v_cross = []
    vols_by_leaf = {v["name"]: v for v in vols_sorted}
    v_by_leaf: dict[str, dict] = {}
    for k in v_vol_order:
        parts = str(k).split("-", 1)
        num = None
        leaf = k
        if len(parts) == 2 and parts[0].isdigit():
            num = int(parts[0])
            leaf = parts[1]
        v_by_leaf.setdefault(leaf, v_vols[k])
        v_vols[k]["leaf"] = leaf
        v_vols[k]["num"] = num
        if num is None:
            v_cross.append(f"卷号 '{k}' 不符合 <序号>-<末层目录名> 格式")
        elif num != v_vol_order.index(k) + 1:
            v_cross.append(f"卷号 '{k}' 序号 {num} != 表内第 {v_vol_order.index(k)+1} 卷")
        if leaf not in vols_by_leaf:
            v_cross.append(f"volume 表卷 '{k}' 的末层目录名在实测卷集合中不存在")
    missing_leaf = sorted(set(vols_by_leaf) - set(v_by_leaf))
    if missing_leaf:
        v_cross.append(f"volume 表缺少实测卷 {len(missing_leaf)} 卷：{missing_leaf[:5]}")
    for leaf, vv in v_by_leaf.items():
        mine = vols_by_leaf.get(leaf)
        if mine is None:
            continue
        if vv["files"] != mine["files"]:
            v_cross.append(f"{leaf} volume表 {vv['files']}件 vs 实测 {mine['files']}件")
        if vv["pages"] != mine["pages"]:
            v_cross.append(f"{leaf} volume表 {vv['pages']}页 vs 实测 {mine['pages']}页")
    for x in v_parsed:
        if not x["extra"]:
            v_cross.append(f"第{x['i']}行 extra 为空")
            continue
        p = tree_root / to_fs(x["extra"])
        n, err, _enc = pdf_pages(p) if p.is_file() else (None, "文件不存在", False)
        if n is None:
            v_cross.append(f"第{x['i']}行 extra 源文件不可用：{x['extra']} ({err})")
        elif n != x["pages"]:
            v_cross.append(f"第{x['i']}行 {x['extra']} 表 {x['pages']}页 vs 实测 {n}页")

    # volume 表行序 vs stage 文件顺序
    stage_path_tmp = data / "stage.json"
    stage_now = load_json(stage_path_tmp, {}) or {}
    stage_order_norm = [norm(x) for x in (stage_now.get("tree", {}) or {}).get("order", [])]
    v_order_bad = []
    for leaf, vv in v_by_leaf.items():
        seq_stage = [x for x in stage_order_norm if x in vv["extras"]]
        seq_stage = sorted(seq_stage, key=lambda s: stage_order_norm.index(s)) if seq_stage else []
        seq_tab = vv["extras"]
        if seq_stage and [x for x in seq_stage] != [x for x in seq_tab if x in set(seq_stage)]:
            v_order_bad.append(f"{leaf} 件序不一致：table {[Path(p).name for p in seq_tab][:3]} vs stage {[Path(p).name for p in seq_stage][:3]}")

    if v_errors:
        problems.append(f"volume 表 page_spec 解析失败 {len(v_errors)} 行：{v_errors[:5]}")
    if v_total != 1015:
        problems.append(f"volume 表页数合计 {v_total} != 1015")
    if len(v_parsed) != 120:
        problems.append(f"volume 表件数 {len(v_parsed)} != 120")
    if len(v_vols) != 102:
        problems.append(f"volume 表卷数 {len(v_vols)} != 102")
    if v_sem_bad:
        problems.append(f"volume 表卷内页号语义不成立 {len(v_sem_bad)} 处：{v_sem_bad[:5]}")
    if v_fileno_bad:
        problems.append(f"volume 表 file_no 全局序号不连续 {len(v_fileno_bad)} 处：{v_fileno_bad[:5]}")
    if v_cross:
        problems.append(f"volume 表与实测源文件交叉核对不符 {len(v_cross)} 处：{v_cross[:5]}")
    if v_order_bad:
        problems.append(f"volume 表件序与 stage order 不一致 {len(v_order_bad)} 卷：{v_order_bad[:5]}")

    # ============================================================ 6. 与 stage.json 对账
    stage = stage_now
    stage_cmp = {"flat_pages": [], "tree_pages": [], "tree_files": [], "tree_folders": [],
                 "tree_volumes": [], "tree_order": [], "map": [], "tables": [], "base": [], "totals": []}
    if not stage:
        problems.append(f"读不到 stage.json：{stage_path_tmp}")
    else:
        st_flat = (stage.get("flat") or {}).get("pages") or {}
        for s in sorted(set(st_flat) | set(flat_pages)):
            a = st_flat.get(s)
            b = flat_pages.get(s)
            if a != b:
                stage_cmp["flat_pages"].append({"file": s, "stage": a, "oracle": b})
        for key, got, exp in (
            ("flat.files", (stage.get("flat") or {}).get("files"), flat_ok_files),
            ("flat.total_pages", (stage.get("flat") or {}).get("total_pages"), flat_total),
        ):
            if got != exp:
                stage_cmp["totals"].append({"field": key, "stage": got, "oracle": exp})

        st_tree = (stage.get("tree") or {}).get("pages") or {}
        my_tree = {m["src_rel"]: m["tree_pages"] for m in map_items}
        for k in sorted(set(norm(x) for x in st_tree) | set(my_tree)):
            a = st_tree.get(k, st_tree.get(to_fs(k)))
            if a is None:
                a = st_tree.get(k.replace("/", "\\"))
            b = my_tree.get(k)
            if a != b:
                stage_cmp["tree_pages"].append({"file": k, "stage": a, "oracle": b})
        for key, got, exp in (
            ("tree.files", (stage.get("tree") or {}).get("files"), flat_ok_files),
            ("tree.total_pages", (stage.get("tree") or {}).get("total_pages"), tree_total),
        ):
            if got != exp:
                stage_cmp["totals"].append({"field": key, "stage": got, "oracle": exp})

        # tree.folders
        st_folders = {norm(f.get("rel")): f for f in (stage.get("tree") or {}).get("folders", [])}
        for k in sorted(set(st_folders) | set(vols)):
            f = st_folders.get(k)
            mine = vols.get(k)
            if f is None:
                stage_cmp["tree_folders"].append({"rel": k, "stage": None,
                                                  "oracle": {"files": mine["files"], "pages": mine["pages"]}})
                continue
            if mine is None:
                stage_cmp["tree_folders"].append({"rel": k, "stage": {"files": f.get("files"), "pages": f.get("pages")},
                                                  "oracle": None})
                continue
            if f.get("files") != mine["files"] or f.get("pages") != mine["pages"] or f.get("name") != mine["name"]:
                stage_cmp["tree_folders"].append({
                    "rel": k,
                    "stage": {"name": f.get("name"), "files": f.get("files"), "pages": f.get("pages")},
                    "oracle": {"name": mine["name"], "files": mine["files"], "pages": mine["pages"]},
                })

        # tree.volumes：按 key 比 files/pages/name，并按 start 排序核 volume_no 与 start/end 链
        st_vols = {v.get("key"): v for v in (stage.get("tree") or {}).get("volumes", [])}
        for k in sorted(set(st_vols) | set(vols)):
            s = st_vols.get(k)
            mine = vols.get(k)
            if s is None or mine is None:
                stage_cmp["tree_volumes"].append({"key": k, "stage": s and {kk: s.get(kk) for kk in ("name", "files", "pages")},
                                                  "oracle": mine and {"name": mine["name"], "files": mine["files"], "pages": mine["pages"]}})
                continue
            d = {}
            for f in ("name", "files", "pages"):
                if s.get(f) != mine[f]:
                    d[f] = {"stage": s.get(f), "oracle": mine[f]}
            if d:
                stage_cmp["tree_volumes"].append({"key": k, "diff": d})
        # start/end/volume_no 独立复算（按 stage 的 start 顺序）
        st_sorted = sorted(((v.get("start") or 0, v.get("key"), v) for v in (stage.get("tree") or {}).get("volumes", [])))
        acc = 1
        for idx, (_st, k, v) in enumerate(st_sorted, 1):
            exp_vno = f"{idx:03d}-{v.get('name')}"
            if v.get("start") != acc or v.get("end") != acc + (v.get("pages") or 0) - 1:
                stage_cmp["tree_volumes"].append({"key": k, "diff": {
                    "start_end": {"stage": [v.get("start"), v.get("end")],
                                  "oracle": [acc, acc + (v.get("pages") or 0) - 1]}}})
            if v.get("volume_no") != exp_vno:
                stage_cmp["tree_volumes"].append({"key": k, "diff": {
                    "volume_no": {"stage": v.get("volume_no"), "oracle": exp_vno}}})
            acc += (v.get("pages") or 0)
        if acc - 1 != tree_total:
            stage_cmp["totals"].append({"field": "tree.volumes 页数链末端", "stage": acc - 1, "oracle": tree_total})

        # tree.order
        st_order = [norm(x) for x in (stage.get("tree") or {}).get("order", [])]
        if sorted(st_order) != sorted(my_tree):
            stage_cmp["tree_order"].append({
                "only_stage": sorted(set(st_order) - set(my_tree))[:5],
                "only_oracle": sorted(set(my_tree) - set(st_order))[:5],
                "stage_n": len(st_order), "oracle_n": len(my_tree)})

        # map
        st_map = stage.get("map") or []
        man = {it["serial"]: it for it in items}
        if len(st_map) != len(items):
            stage_cmp["map"].append({"len": {"stage": len(st_map), "oracle": len(items)}})
        for e in st_map:
            s = e.get("serial")
            it = man.get(s)
            if not it:
                stage_cmp["map"].append({"serial": s, "why": "manifest 无此 serial"})
                continue
            if norm(e.get("src_rel")) != norm(it["src_rel"]) or norm(e.get("stage_rel")) != norm(it["src_rel"]) \
                    or norm(e.get("stage_vol")) != norm(it["vol"]) or e.get("vol_dir") != it["vol"].rsplit("/", 1)[-1]:
                stage_cmp["map"].append({"serial": s, "stage": e, "oracle": it["src_rel"]})

        # tables 计数
        for name, rows, mine in (("global", (stage.get("tables") or {}).get("global"), len(g_rows)),
                                 ("volume", (stage.get("tables") or {}).get("volume"), len(v_rows))):
            if rows != mine:
                stage_cmp["tables"].append({"table": name, "stage": rows, "oracle": mine})

        # base（serial/size；--sha1 时核 sha1）
        st_base = stage.get("base") or []
        st_base_by = {b.get("serial"): b for b in st_base}
        if len(st_base) != len(serials):
            stage_cmp["base"].append({"len": {"stage": len(st_base), "oracle": len(serials)}})
        for s in sorted(serials):
            b = st_base_by.get(s)
            p = exam / s
            if not b or not p.is_file():
                stage_cmp["base"].append({"serial": s, "why": "stage 无此项或磁盘无此文件"})
                continue
            if b.get("size") != p.stat().st_size:
                stage_cmp["base"].append({"serial": s, "size": {"stage": b.get("size"), "oracle": p.stat().st_size}})
            if args.sha1:
                h = sha1_of(p)
                if h != b.get("sha1"):
                    stage_cmp["base"].append({"serial": s, "sha1": {"stage": b.get("sha1"), "oracle": h}})

        for k, bad in stage_cmp.items():
            if bad:
                problems.append(f"stage.json 与独立口径不一致：{k} 共 {len(bad)} 处：{json.dumps(bad[:3], ensure_ascii=False)}")

    # ============================================================ 7. 主控结果文件对账
    # 主控脚本复跑时会把整份文档再包进 cases（cases.generated/base/dpi/cases 嵌套），
    # 这里递归展开，把所有形如 {id,title,checks,...} 的记录都取出来，并记录嵌套深度。
    results_path = data / "results" / "e2e_exam120.json"
    results_raw = load_json(results_path, None)
    results_cmp = {"exists": results_raw is not None, "generated": None, "cases_present": [],
                   "cases_missing": [], "failures": [], "check_total": 0, "check_fail": 0,
                   "nesting": [], "case_records": {}}

    def walk_cases(node, path=""):
        if not isinstance(node, dict):
            return
        if isinstance(node.get("checks"), list) and ("id" in node or "title" in node):
            cid = str(node.get("id") or path.rsplit("/", 1)[-1])
            results_cmp["case_records"].setdefault(cid, []).append({"path": path, "rec": node})
            return
        for k, v in node.items():
            if isinstance(v, dict):
                walk_cases(v, f"{path}/{k}")

    if results_raw:
        results_cmp["generated"] = results_raw.get("generated")
        walk_cases(results_raw.get("cases") or {}, "cases")
        for cid, recs in results_cmp["case_records"].items():
            for item in recs:
                if item["path"] != f"cases/{cid}":
                    results_cmp["nesting"].append({"case": cid, "path": item["path"]})
        for cid in CASE_IDS:
            (results_cmp["cases_present"] if cid in results_cmp["case_records"]
             else results_cmp["cases_missing"]).append(cid)
        for cid, recs in results_cmp["case_records"].items():
            for item in recs:
                rec = item["rec"]
                for ch in (rec.get("checks") or []):
                    results_cmp["check_total"] += 1
                    if not ch.get("ok"):
                        results_cmp["check_fail"] += 1
                        results_cmp["failures"].append({"case": cid, "label": ch.get("label"),
                                                        "detail": ch.get("detail"),
                                                        "elapsed": rec.get("elapsed"),
                                                        "at": item["path"]})
        if results_cmp["nesting"]:
            problems.append(
                "results/e2e_exam120.json 结构异常：cases 内出现嵌套（主控脚本复跑时把整份文档又包进 "
                f"cases），嵌套记录 {len(results_cmp['nesting'])} 条，例如 "
                + "; ".join(f"{n['case']}@{n['path']}" for n in results_cmp["nesting"][:3])
            )
        results_cmp.pop("case_records")

    # ============================================================ 8. 磁盘产物抽查（只读）
    out_root = data / "out"
    disk = {"snapshot": time.strftime("%Y-%m-%d %H:%M:%S"), "dirs": {}, "mismatches": [], "unresolved": []}
    leaf_pages: dict[str, int] = {}
    leaf_dup_count = Counter(v["name"] for v in vols_sorted)
    for v in vols_sorted:
        leaf_pages.setdefault(v["name"], v["pages"])
    flat_single_pages = flat_total

    expected_prefixed = set()
    for rel in expected_outputs:
        parent, name = rel.rsplit("/", 1) if "/" in rel else ("", rel)
        expected_prefixed.add((parent.replace("/", "-") + "-" + name) if parent else name)
    leaf_order = sorted(leaf_pages, key=len, reverse=True)
    global_rows_by_no = {r["file_no"]: r for r in g_parsed}
    volume_rows_by_no = {r["file_no"]: r for r in v_parsed}
    split_meta: dict[str, dict] = {}

    def resolve(rel_posix: str, stem: str) -> tuple[str, int | None, dict | None]:
        if rel_posix in expected_outputs:
            return "structured", expected_outputs[rel_posix]["pages"], None
        if leaf_dup_count.get(stem) == 1 and stem in leaf_pages:
            return "leaf", leaf_pages[stem], None
        m = re.match(r"^(.*)_\d+$", stem)
        if m and leaf_dup_count.get(m.group(1)) == 1 and m.group(1) in leaf_pages:
            return "leaf_suffix", leaf_pages[m.group(1)], None
        for leaf in leaf_order:          # 前缀命名变体：<父级路径用 - 连接>-<末层目录名>
            if stem.endswith("-" + leaf):
                return "prefixed", leaf_pages[leaf], None
        if stem == exam.name:
            return "flat_single", flat_single_pages, None
        # 分件产物：<volume_no>/<file_no>_<title>.pdf  → 用分件表的 page_spec 长度核页数
        m = re.match(r"^(QN-V\d{3}-\d{4})_?(.*)$", stem)
        if m and m.group(1) in global_rows_by_no:
            row = global_rows_by_no[m.group(1)]
            return "split_global", row["pages"], {"kind": "global", "file_no": m.group(1),
                                                  "rest": m.group(2), "title": row["title"]}
        m = re.match(r"^(\d{3}-\d{4})_?(.*)$", stem)
        if m and m.group(1) in volume_rows_by_no:
            row = volume_rows_by_no[m.group(1)]
            return "split_volume", row["pages"], {"kind": "volume", "file_no": m.group(1),
                                                  "rest": m.group(2), "title": row["title"]}
        return "unresolved", None, None

    if out_root.is_dir():
        for d in sorted(p for p in out_root.iterdir() if p.is_dir()):
            pdfs = []
            xlsx = []
            for root, _dirs, files in os.walk(d):
                for f in files:
                    fp = Path(root) / f
                    rel = norm(fp.relative_to(d))
                    if f.lower().endswith(".pdf"):
                        pdfs.append((rel, fp))
                    elif f.lower().endswith(".xlsx"):
                        xlsx.append(rel)
            entry = {"pdf": len(pdfs), "xlsx": len(xlsx),
                     "pages_total": 0, "expected_total": 0,
                     "matched": 0, "unresolved": [], "read_errors": [],
                     "structured_ok": 0, "leaf_ok": 0, "flat_ok": 0, "prefixed_ok": 0}
            newest = 0.0
            for rel, fp in sorted(pdfs):
                n, err, _enc = pdf_pages(fp)
                try:
                    newest = max(newest, fp.stat().st_mtime)
                except OSError:
                    pass
                if n is None:
                    entry["read_errors"].append({"file": rel, "error": err})
                    continue
                entry["pages_total"] += n
                how, exp, meta = resolve(rel, Path(rel).stem)
                if exp is None:
                    entry["unresolved"].append(rel)
                    disk["unresolved"].append({"dir": d.name, "file": rel, "pages": n})
                    continue
                entry["matched"] += 1
                entry["expected_total"] += exp
                if how == "structured":
                    entry["structured_ok"] += 1
                elif how == "prefixed":
                    entry["prefixed_ok"] += 1
                elif how.startswith("leaf"):
                    entry["leaf_ok"] += 1
                elif how.startswith("split"):
                    entry.setdefault(how + "_ok", 0)
                    entry[how + "_ok"] += 1
                    entry.setdefault("split_" + meta["kind"] + "_nos", set()).add(meta["file_no"])
                    if meta["rest"] and meta["rest"] != meta["title"]:
                        entry.setdefault("title_diff_n", 0)
                        entry["title_diff_n"] += 1
                        if len(entry.setdefault("title_diff", [])) < 5:
                            entry["title_diff"].append({"file": rel, "name_part": meta["rest"], "table_title": meta["title"]})
                else:
                    entry["flat_ok"] += 1
                if n != exp:
                    disk["mismatches"].append({"dir": d.name, "file": rel, "expected": exp, "actual": n,
                                               "likely_vol_pages": leaf_pages.get(Path(rel).stem)})
            # 结构化用例：还差多少份 / 多出哪些（不重名时也给出平铺模式的缺/多）
            present = {rel for rel, _fp in pdfs}
            if entry["structured_ok"]:
                missing = sorted(set(expected_outputs) - present)
                entry["missing_structured_n"] = len(missing)
                entry["missing_structured"] = missing[:10]
                extra = sorted(present - set(expected_outputs))
                entry["extra_n"] = len(extra)
                entry["extra"] = extra[:10]
            elif entry["prefixed_ok"]:
                got_names = {Path(r).name for r in present}
                entry["missing_prefixed_n"] = len(expected_prefixed - got_names)
                entry["extra_prefixed_n"] = len(got_names - expected_prefixed)
            elif entry["leaf_ok"]:
                exp_names = {Path(r).name for r in expected_outputs}
                got_names = {Path(r).name for r in present}
                entry["missing_flat_n"] = len(exp_names - got_names)
                entry["extra_flat_n"] = len(got_names - exp_names)
            for kind, key in (("global", "split_global_nos"), ("volume", "split_volume_nos")):
                if key in entry:
                    got = entry[key]
                    all_nos = set(global_rows_by_no) if kind == "global" else set(volume_rows_by_no)
                    entry[f"missing_{kind}_n"] = len(all_nos - got)
                    entry[f"extra_{kind}_n"] = len(got - all_nos)
                    entry[key] = sorted(got)
            entry["newest_mtime"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(newest)) if newest else None
            entry["stale_seconds"] = int(time.time() - newest) if newest else None
            disk["dirs"][d.name] = entry
    else:
        disk["dirs"] = {}

    if disk["mismatches"]:
        problems.append(
            f"磁盘产物页数与期望不符 {len(disk['mismatches'])} 份："
            + "; ".join(f"{m['dir']}/{m['file']} 期望{m['expected']} 实际{m['actual']}" for m in disk["mismatches"][:5])
        )
    for dname, e in disk["dirs"].items():
        if e.get("missing_structured_n"):
            info.append(f"{dname} 结构化产物还缺 {e['missing_structured_n']} 份（快照 {disk['snapshot']}，可能仍在写入）")
        if e.get("extra_n"):
            problems.append(f"{dname} 出现 {e['extra_n']} 份不在期望集合内的 PDF：{e['extra'][:5]}")

    # ============================================================ 9. 汇总输出
    report = {
        "meta": {
            "role": "oracle（独立口径 / 不 import app.*）",
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "elapsed_s": None,
            "data_dir": str(data),
            "exam_dir": str(exam),
            "manifest": str(manifest_path),
            "pymupdf": getattr(pymupdf, "__version__", "?"),
            "sha1_checked": bool(args.sha1),
        },
        "source": {
            "files": flat_ok_files,
            "files_expected": len(serials),
            "pages_total": flat_total,
            "pages_min": pmin,
            "pages_max": pmax,
            "max_pages_file": max_serial[1],
            "one_page_files": one_page,
            "page_hist": {str(k): v for k, v in sorted(page_hist.items())},
            "encrypted": flat_encrypted,
            "read_errors": flat_errors,
            "per_serial": flat_pages,
        },
        "tree": {
            "files": len(map_items),
            "pages_total": tree_total,
            "mismatch_vs_flat": tree_bad,
            "missing": tree_missing,
            "volumes": len(vols),
            "vol_files_min": min(vol_files_list) if vol_files_list else None,
            "vol_files_max": max(vol_files_list) if vol_files_list else None,
            "vol_pages_min": min(vol_pages_list) if vol_pages_list else None,
            "vol_pages_max": max(vol_pages_list) if vol_pages_list else None,
            "global_page_span": [1, global_end],
            "per_serial": map_items,
            "volume_detail": [
                {"key": v["key"], "name": v["name"], "files": v["files"], "pages": v["pages"],
                 "start": v["start"], "end": v["end"], "serials": v["serials"]}
                for v in vols_sorted
            ],
        },
        "direct_merge": {
            "expected_outputs": len(expected_outputs),
            "pages_total": sum(v["pages"] for v in expected_outputs.values()),
            "duplicate_leaf_names": dup_leaf,
            "outputs": expected_outputs,
        },
        "split_global": {
            "rows": len(g_rows),
            "parsed": len(g_parsed),
            "files": len(g_parsed),
            "volumes": len(g_vols),
            "pages_total": g_total,
            "page_span": [g_parsed[0]["start"], g_parsed[-1]["end"]] if g_parsed else None,
            "continuity_errors": g_continuity,
            "title_errors": g_titles_bad,
            "file_no_errors": g_fileno_bad,
            "volume_detail": [
                {"volume_no": k, "files": g_vols[k]["files"], "pages": g_vols[k]["pages"],
                 "start": g_vols[k]["start"], "end": g_vols[k]["end"]}
                for k in g_vol_order
            ],
        },
        "split_volume": {
            "rows": len(v_rows),
            "parsed": len(v_parsed),
            "files": len(v_parsed),
            "volumes": len(v_vols),
            "pages_total": v_total,
            "semantics_errors": v_sem_bad,
            "table_cumulative_read_ok_rows": global_read_ok,
            "file_no_errors": v_fileno_bad,
            "cross_check_errors": v_cross,
            "order_errors": v_order_bad,
            "volume_detail": [
                {"volume_no": k, "files": v_vols[k]["files"], "pages": v_vols[k]["pages"],
                 "leaf": v_vols[k].get("leaf")}
                for k in v_vol_order
            ],
        },
        "stage_compare": {
            "diffs": {k: v for k, v in stage_cmp.items() if v},
            "diff_counts": {k: len(v) for k, v in stage_cmp.items()},
            "clean": all(not v for v in stage_cmp.values()),
        },
        "results_compare": results_cmp,
        "disk_check": disk,
        "problems": problems,
        "info": info,
    }
    report["meta"]["elapsed_s"] = round(time.time() - t_start, 1)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    # ------------------------------------------------------------ 控制台摘要
    W = sys.stdout.write
    W("=" * 78 + "\n")
    W("exam120 独立对账（ORACLE）\n")
    W("=" * 78 + "\n")
    W(f"源 PDF：{flat_ok_files}/{len(serials)} 份可读，合计 {flat_total} 页；"
      f"单份页数 {pmin}~{pmax}（最多 {max_serial[1]}={max_serial[0]} 页）；1 页文件 {one_page} 份"
      f"；加密 {len(flat_encrypted)} 份\n")
    W(f"树状舞台：{len(map_items)} 份 / {tree_total} 页；与考卷页数不一致 {len(tree_bad)} 份；"
      f"末层目录 {len(vols)} 个\n")
    W(f"卷结构：文件数 {min(vol_files_list) if vol_files_list else 0}~{max(vol_files_list) if vol_files_list else 0}，"
      f"页数 {min(vol_pages_list) if vol_pages_list else 0}~{max(vol_pages_list) if vol_pages_list else 0}，"
      f"卷页数合计 {sum(vol_pages_list)}，全局页号 1~{global_end}\n")
    W(f"直接合并期望：{len(expected_outputs)} 份 PDF，页数合计 {sum(v['pages'] for v in expected_outputs.values())}"
      f"；末层重名 {len(dup_leaf)} 个\n")
    W(f"分件 global 表：{len(g_parsed)} 件 / {len(g_vols)} 卷 / {g_total} 页；"
      f"页号连续={not g_continuity}；title 异常 {len(g_titles_bad)} 处；file_no 异常 {len(g_fileno_bad)} 处\n")
    W(f"分件 volume 表：{len(v_parsed)} 件 / {len(v_vols)} 卷 / {v_total} 页；"
      f"卷内语义异常 {len(v_sem_bad)} 处；交叉核对异常 {len(v_cross)} 处；件序异常 {len(v_order_bad)} 处\n")
    W(f"stage.json：{'完全一致' if report['stage_compare']['clean'] else '存在差异'}"
      f" -> {report['stage_compare']['diff_counts']}\n")
    W(f"主控结果：present={len(results_cmp['cases_present'])}/34，missing={results_cmp['cases_missing']}，"
      f"失败 {results_cmp['check_fail']}/{results_cmp['check_total']} 项\n")
    for dname, e in disk["dirs"].items():
        extra_bits = ""
        if e["structured_ok"]:
            extra_bits = (f"；路径完全匹配 {e['structured_ok']} 份；缺 {e.get('missing_structured_n', 0)} 份"
                          f"；多 {e.get('extra_n', 0)} 份")
        elif e["leaf_ok"]:
            extra_bits = (f"；按卷名匹配（平铺）{e['leaf_ok']} 份；缺 {e.get('missing_flat_n', 0)} 份"
                          f"；多 {e.get('extra_flat_n', 0)} 份")
        elif e["prefixed_ok"]:
            extra_bits = (f"；按卷名匹配（前缀命名变体）{e['prefixed_ok']} 份；"
                          f"缺 {e.get('missing_prefixed_n', 0)} 份；多 {e.get('extra_prefixed_n', 0)} 份")
        elif e["flat_ok"]:
            extra_bits = f"；单卷整卷 {e['flat_ok']} 份"
        elif e.get("split_global_ok") or e.get("split_volume_ok"):
            parts = []
            if e.get("split_global_ok"):
                parts.append(f"global 件 {e['split_global_ok']} 份（缺 {e.get('missing_global_n', 0)} 份）")
            if e.get("split_volume_ok"):
                parts.append(f"volume 件 {e['split_volume_ok']} 份（缺 {e.get('missing_volume_n', 0)} 份）")
            extra_bits = "；按分件表匹配：" + "，".join(parts) + f"；标题差异 {e.get('title_diff_n', 0)} 份"
        W(f"  磁盘[{dname}] PDF {e['pdf']} 份 / 实测 {e['pages_total']} 页 / 期望 {e['expected_total']} 页"
          f"；已核对 {e['matched']} 份{extra_bits}；读失败 {len(e['read_errors'])}；未映射 {len(e['unresolved'])}"
          f"；xlsx {e['xlsx']}；最新写入 {e['newest_mtime']}（{e['stale_seconds']}s 前）\n")
    if disk["mismatches"]:
        W(f"  磁盘页数不符 {len(disk['mismatches'])} 份：\n")
        for m in disk["mismatches"][:10]:
            W(f"    - {m['dir']}/{m['file']} 期望 {m['expected']} 实际 {m['actual']}\n")
    if results_cmp["failures"]:
        W("主控失败项：\n")
        for f in results_cmp["failures"][:20]:
            W(f"  - {f['case']}｜{f['label']}｜{f['detail']}\n")
    W(f"可疑点 {len(problems)} 条：\n")
    for p in problems:
        W(f"  * {p}\n")
    W(f"\n结果文件：{out_json}\n")
    W(f"用时 {report['meta']['elapsed_s']}s\n")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
