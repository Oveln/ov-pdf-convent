"""命名与落盘规则验收（docs/对标与对齐/操作流对齐-云鼎兰台.md §6.1）。

规则一句话：**合并保留父级目录、末层文件夹名直接当文件名；通用转换保持源目录结构
与原文件名。**

用法（服务需另行启动，默认 8000，可用 OV_BASE 覆盖；本次验收用 8015）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\e2e_naming.py

覆盖 7 条用例：
1. direct_merge（keep_structure）→ out/项目01/001-002-0001.pdf（不再套同名文件夹）
2. direct_merge + prefix_folders + connect_char → out/项目01/项目01_001-002-0001.pdf
3. direct_merge + keep_structure=false → 两个 pdf 落输出根
4. preview 的 out_path 与真跑一致（三条都覆盖）
5. 通用转换 png2tiff（source_folder）→ out/项目01/001-002-0001/p01.tiff（保持目录+原名）
6. image2pdf + merge（source_folder）→ out/扫描A.pdf，17 页
7. 上传模式（无 source_folder）行为不变：产物落输出根、文件名 = stem
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import pymupdf as fitz
import requests

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
NAMING = ROOT / "data" / "naming"
SRC = NAMING / "扫描A"
SAMPLES = ROOT / "data" / "samples"
ARCHIVE = SAMPLES / "archive"

OUT1 = NAMING / "out1_keep"        # 用例1/4
OUT2 = NAMING / "out2_prefix"      # 用例2/4
OUT3 = NAMING / "out3_flat"        # 用例3/4
OUT5 = NAMING / "out5_convert"     # 用例5
OUT6 = NAMING / "out6_merge"       # 用例6
OUT7 = NAMING / "out7_upload"      # 用例7

CHECKS = 0
FAILS: list[str] = []


def check(ok: bool, label: str, detail: object = "") -> bool:
    global CHECKS
    CHECKS += 1
    if ok:
        print(f"  ok   {label}")
        return True
    FAILS.append(label)
    print(f"  FAIL {label}" + (f"  →  {detail}" if detail != "" else ""))
    return False


def section(title: str) -> None:
    print(f"\n== {title} ==")


# ---------------------------------------------------------------- 数据准备


def prepare_data() -> None:
    """扫描A/{项目01/{001-002-0001(10),001-002-0002(5)},散图(2)} —— 共 17 页。"""
    shutil.rmtree(NAMING, ignore_errors=True)
    srcs = sorted(ARCHIVE.glob("scan_*.png"), key=lambda p: p.name)
    if len(srcs) < 17:
        raise SystemExit(f"样张不足（{len(srcs)} 张），请先跑 scripts/e2e_split.py 生成 40 页样张")

    v1 = SRC / "项目01" / "001-002-0001"
    v2 = SRC / "项目01" / "001-002-0002"
    loose = SRC / "散图"
    for d in (v1, v2, loose):
        d.mkdir(parents=True, exist_ok=True)
    for i in range(1, 11):
        shutil.copy2(srcs[i - 1], v1 / f"p{i:02d}.png")
    for i in range(1, 6):
        shutil.copy2(srcs[10 + i - 1], v2 / f"p{i:02d}.png")
    for i in range(1, 3):
        shutil.copy2(srcs[15 + i - 1], loose / f"s{i:02d}.png")
    print(f"测试数据：{SRC}（项目01 两卷 10+5 页，散图 2 页，共 17 页）")


# ---------------------------------------------------------------- HTTP


def create_task(target: str, options: dict, source_folder: str | None = None) -> str:
    data = {"target": target, "options": json.dumps(options, ensure_ascii=False)}
    if source_folder:
        data["source_folder"] = source_folder
        data["recursive"] = "true"
    r = requests.post(f"{BASE}/api/tasks", data=data, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"建任务失败 {r.status_code}: {r.text[:300]}")
    return r.json()["task_id"]


def create_upload_task(target: str, options: dict, paths: list[Path]) -> str:
    handles = [(p.name, open(p, "rb"), "image/png") for p in paths]
    try:
        r = requests.post(
            f"{BASE}/api/tasks",
            data={"target": target, "options": json.dumps(options, ensure_ascii=False)},
            files=[("files", h) for h in handles],
            timeout=120,
        )
    finally:
        for _n, fh, _t in handles:
            fh.close()
    if r.status_code != 200:
        raise RuntimeError(f"上传建任务失败 {r.status_code}: {r.text[:300]}")
    return r.json()["task_id"]


def preview(target: str, options: dict, source_folder: str) -> dict:
    r = requests.post(
        f"{BASE}/api/tasks/preview",
        json={"target": target, "source_folder": source_folder, "options": options},
        timeout=120,
    )
    if r.status_code != 200:
        raise RuntimeError(f"预览失败 {r.status_code}: {r.text[:300]}")
    return r.json()


def wait_task(tid: str, timeout: float = 900.0) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = requests.get(f"{BASE}/api/tasks/{tid}", timeout=30)
        if r.status_code == 200:
            t = r.json()
            if t["status"] in ("done", "error", "cancelled"):
                return t
        time.sleep(0.5)
    raise TimeoutError(tid)


# ---------------------------------------------------------------- 辅助


def rel_files(root: Path, pattern: str = "*") -> list[str]:
    """输出根下的相对路径集合（用 / 分隔，便于比较）。"""
    if not root.exists():
        return []
    return sorted(p.relative_to(root).as_posix() for p in root.rglob(pattern) if p.is_file())


def preview_paths(prev: dict, root: Path) -> list[str]:
    out = []
    for g in prev["groups"]:
        try:
            out.append(Path(g["out_path"]).relative_to(root).as_posix())
        except ValueError:
            out.append(g["out_path"])
    return sorted(out)


def page_count(path: Path) -> int:
    doc = fitz.open(str(path))
    try:
        return doc.page_count
    finally:
        doc.close()


def page_text(path: Path, page: int = 0) -> str:
    doc = fitz.open(str(path))
    try:
        return re.sub(r"\s+", "", doc[page].get_text())
    finally:
        doc.close()


# ---------------------------------------------------------------- 用例


def opts_direct(output_dir: Path, **extra) -> dict:
    base = {
        "keep_structure": True,
        "prefix_folders": False,
        "connect_char": "_",
        "skip_existing": True,
        "overwrite": True,
        "export_meta": False,
        "dpi": 200,
        "jpeg_quality": 80,
        "output_dir": str(output_dir),
    }
    base.update(extra)
    return base


def case1_direct_keep() -> dict:
    section("用例1：direct_merge 保留父级、末层目录名当文件名")
    opts = opts_direct(OUT1)
    prev = preview("direct_merge", opts, str(SRC))
    check(prev["total_groups"] == 3, "3 组（两卷 + 散图）", [g["name"] for g in prev["groups"]])
    tid = create_task("direct_merge", opts, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])

    p1 = OUT1 / "项目01" / "001-002-0001.pdf"
    p2 = OUT1 / "项目01" / "001-002-0002.pdf"
    p3 = OUT1 / "散图.pdf"
    check(p1.is_file() and p2.is_file(), "out/项目01/001-002-0001.pdf、0002.pdf",
          rel_files(OUT1))
    check(p3.is_file(), "rel 只有一层 → out/散图.pdf", rel_files(OUT1))
    check(not (OUT1 / "项目01" / "001-002-0001" / "001-002-0001.pdf").exists(),
          "不再套一层同名文件夹", rel_files(OUT1))
    if p1.is_file() and p2.is_file():
        check(page_count(p1) == 10, "0001.pdf 10 页", page_count(p1))
        check(page_count(p2) == 5, "0002.pdf 5 页", page_count(p2))
        check("PAGE001" in page_text(p1, 0), "文本层可搜（PAGE001）", page_text(p1, 0)[:40])
    check([f["name"] for f in t["files"]] == ["散图", "001-002-0001", "001-002-0002"]
          or set(f["name"] for f in t["files"]) == {"散图", "001-002-0001", "001-002-0002"},
          "任务行名 = 末层目录名", [f["name"] for f in t["files"]])
    return {"opts": opts, "task": t, "prev": prev, "root": OUT1}


def case2_direct_prefix() -> dict:
    section("用例2：direct_merge + prefix_folders + connect_char")
    opts = opts_direct(OUT2, prefix_folders=True, connect_char="_")
    prev = preview("direct_merge", opts, str(SRC))
    names = [g["name"] for g in prev["groups"]]
    check("项目01_001-002-0001" in names, "前缀名 = 各级目录名用 _ 连接", names)
    tid = create_task("direct_merge", opts, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    p = OUT2 / "项目01" / "项目01_001-002-0001.pdf"
    check(p.is_file(), "out/项目01/项目01_001-002-0001.pdf", rel_files(OUT2))
    check((OUT2 / "散图.pdf").is_file(), "单层目录名不变 → out/散图.pdf", rel_files(OUT2))
    if p.is_file():
        check(page_count(p) == 10, "10 页", page_count(p))
    return {"opts": opts, "task": t, "prev": prev, "root": OUT2}


def case3_direct_flat() -> dict:
    section("用例3：direct_merge + keep_structure=false（平铺）")
    opts = opts_direct(OUT3, keep_structure=False)
    prev = preview("direct_merge", opts, str(SRC))
    tid = create_task("direct_merge", opts, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    check((OUT3 / "001-002-0001.pdf").is_file() and (OUT3 / "001-002-0002.pdf").is_file(),
          "两个 pdf 落输出根", rel_files(OUT3))
    check(not (OUT3 / "项目01").exists(), "不保留父级目录", rel_files(OUT3))
    return {"opts": opts, "task": t, "prev": prev, "root": OUT3}


def case4_preview_matches(cases: list[dict]) -> None:
    section("用例4：preview 的 out_path 与真跑一致")
    for i, c in enumerate(cases, 1):
        want = preview_paths(c["prev"], c["root"])
        got = rel_files(c["root"], "*.pdf")
        check(want == got, f"用例{i} 预览 {len(want)} 条 == 实盘 {len(got)} 条", (want, got))


def case5_convert_keeps_tree() -> dict:
    section("用例5：通用转换 png2tiff 保持源目录结构 + 原文件名")
    opts = {"dpi": 200, "output_dir": str(OUT5)}
    tid = create_task("png2tiff", opts, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    check(len(t["files"]) == 17, "17 个输入文件", len(t["files"]))
    files = rel_files(OUT5, "*.tiff")
    check(len(files) == 17, "17 份 tiff", len(files))
    check("项目01/001-002-0001/p01.tiff" in files, "out/项目01/001-002-0001/p01.tiff", files[:4])
    check("项目01/001-002-0001/p10.tiff" in files, "p10.tiff 同层级", files[-4:])
    check("项目01/001-002-0002/p05.tiff" in files, "第二卷 p05.tiff")
    check("散图/s01.tiff" in files, "out/散图/s01.tiff（一层目录也一样）")
    check(not (OUT5 / "扫描A").exists(), "输出根不再多套一层源目录名", rel_files(OUT5)[:3])
    return t


def case6_merge_named_by_folder() -> dict:
    section("用例6：image2pdf + merge → 文件名 = 源目录名")
    opts = {"dpi": 200, "jpeg_quality": 80, "merge": True, "output_dir": str(OUT6)}
    tid = create_task("image2pdf", opts, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    out = OUT6 / "扫描A.pdf"
    check(out.is_file(), "out/扫描A.pdf（源目录名）", rel_files(OUT6))
    check(not (OUT6 / "合并文档.pdf").exists(), "不再叫「合并文档」", rel_files(OUT6))
    if out.is_file():
        check(page_count(out) == 17, "17 页", page_count(out))
        check(all("PAGE" in page_text(out, i) for i in range(min(3, page_count(out)))),
              "前 3 页文本层可搜", page_text(out, 0)[:40])
    return t


def case7_upload_regression() -> dict:
    section("用例7：上传模式行为不变（产物落输出根、文件名 = stem）")
    opts = {"dpi": 200, "jpeg_quality": 80, "output_dir": str(OUT7)}
    tid = create_upload_task(
        "image2pdf", opts, [SAMPLES / "sample1.png", SAMPLES / "sample2.png"]
    )
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    check([f["name"] for f in t["files"]] == ["sample1.png", "sample2.png"],
          "任务行 = 上传文件名", [f["name"] for f in t["files"]])
    outs = sorted(o for f in t["files"] for o in f["outputs"])
    check(outs == ["sample1.pdf", "sample2.pdf"], "产物名仍是 stem", outs)
    check((OUT7 / "sample1.pdf").is_file() and (OUT7 / "sample2.pdf").is_file(),
          "落输出根（无 rel 子目录）", rel_files(OUT7))
    check(len(rel_files(OUT7, "*.pdf")) == 2, "只有两份，无多余目录", rel_files(OUT7))
    return t


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    print(f"BASE = {BASE}")
    try:
        info = requests.get(f"{BASE}/api/system", timeout=10).json()
    except Exception as e:
        print(f"服务未启动或不可达：{e}")
        return 2
    print(f"system = {json.dumps(info, ensure_ascii=False)}")

    prepare_data()
    c1 = case1_direct_keep()
    c2 = case2_direct_prefix()
    c3 = case3_direct_flat()
    case4_preview_matches([c1, c2, c3])
    case5_convert_keeps_tree()
    case6_merge_named_by_folder()
    case7_upload_regression()

    print(f"\n断言 {CHECKS} 项，失败 {len(FAILS)} 项")
    if FAILS:
        for name in FAILS:
            print(f"  ✗ {name}")
        print("E2E-NAMING: FAIL")
        return 1
    print("E2E-NAMING: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
