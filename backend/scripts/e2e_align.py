"""路径式批量合并端到端验收（docs/对标与对齐/操作流对齐-云鼎兰台.md §3 / §6.0）。

用法（服务需另行启动，默认 8000，可用 OV_BASE 覆盖）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\e2e_align.py

覆盖以下用例（原用例 5「89数码」已按客户要求删除）：
1. /api/scan 递归扫 data/align/A → total_pages=15、folders 2 组、自然排序
2. direct_merge + keep_structure + skip_existing → 2 份 PDF（10 页 / 5 页），文本层可搜
3. 同参数重跑 → 全部 skipped（不发 OCR）
4. overwrite=true 重跑 → 覆盖，skipped=0
6. split_merge + columns 列号（列序打乱的 xlsx）→ 结果与自动识别一致
7a/7b. /api/tasks/preview 与真跑一致，且不产生输出目录
8. /api/tasks/{tid}/log → 200 text/plain，行数 ≥ 分组数
9. split_merge + output_format=pdf → 无文本层，明显快于 searchable
10. split_merge + output_format=tif → .tif，n_frames = 该件页数
11. direct_merge + output_format=tif → 每组一个 .tif；重跑 skip_existing → skipped
补充：options.excel 路径不存在 → 任务失败且日志明确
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
from openpyxl import Workbook
from PIL import Image

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
ALIGN = ROOT / "data" / "align"
SAMPLES = ROOT / "data" / "samples" / "archive"
OUT_DIRECT = ALIGN / "out_direct"
OUT_SPLIT = ALIGN / "out_split"
OUT_DIRECT_TIF = ALIGN / "out_direct_tif"
SHEET_DIR = ALIGN / "sheet"

#: 分件表列号模式（1 基），对应列序打乱的 xlsx：
#: 列1=题名 列2=页号 列3=(案卷级)档号 列4=自定义 列5=(文件级)档号
COLUMNS_MAP = {"title": 1, "page_spec": 2, "volume_no": 3, "extra": 4, "file_no": 5}
SHEET_ROWS = [
    ("001-002-0001", "001-002-0001-001", "1-5", "题名A", ""),
    ("001-002-0001", "001-002-0001-002", "6-10", "题名B", ""),
    ("001-002-0001", "001-002-0001-003", "11-15", "题名C", ""),
]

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
    """造 data/align：A = 两卷（10 + 5 页）+ 两份分件表（正常列序 / 列序打乱）。"""
    shutil.rmtree(ALIGN, ignore_errors=True)
    srcs = sorted(SAMPLES.glob("scan_*.png"), key=lambda p: p.name)
    if len(srcs) < 15:
        raise SystemExit(f"样张不足（{len(srcs)} 张），请先跑 scripts/e2e_split.py 生成 40 页样张")

    v1 = ALIGN / "A" / "001-002-0001"
    v2 = ALIGN / "A" / "001-002-0002"
    v1.mkdir(parents=True, exist_ok=True)
    v2.mkdir(parents=True, exist_ok=True)
    for i in range(1, 11):
        shutil.copy2(srcs[i - 1], v1 / f"p{i:02d}.png")
    for i in range(1, 6):
        shutil.copy2(srcs[10 + i - 1], v2 / f"p{i:02d}.png")

    SHEET_DIR.mkdir(parents=True, exist_ok=True)
    write_xlsx(
        SHEET_DIR / "正常列序.xlsx",
        ["(案卷级)档号", "(文件级)档号", "页号", "题名", "自定义"],
        SHEET_ROWS,
    )
    write_xlsx(
        SHEET_DIR / "列序打乱.xlsx",
        ["列1", "列2", "列3", "列4", "列5"],
        [(t, p, v, e, f) for (v, f, p, t, e) in SHEET_ROWS],
    )
    print(f"测试数据：{ALIGN}（A 15 页 / 分件表 2 份）")


def write_xlsx(path: Path, headers: list[str], rows: list[tuple]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(list(r))
    wb.save(str(path))
    wb.close()


# ---------------------------------------------------------------- HTTP 封装


def create_task(target: str, options: dict, source_folder: str, recursive: bool = True) -> str:
    r = requests.post(
        f"{BASE}/api/tasks",
        data={
            "target": target,
            "source_folder": source_folder,
            "recursive": "true" if recursive else "false",
            "options": json.dumps(options, ensure_ascii=False),
        },
        timeout=120,
    )
    if r.status_code != 200:
        raise RuntimeError(f"建任务失败 {r.status_code}: {r.text[:300]}")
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
        if r.status_code != 200:
            time.sleep(0.3)
            continue
        t = r.json()
        if t["status"] in ("done", "error", "cancelled"):
            return t
        time.sleep(0.5)
    raise TimeoutError(f"任务超时：{tid}")


def page_text(path: Path, page: int = 0) -> str:
    doc = fitz.open(str(path))
    try:
        return re.sub(r"\s+", "", doc[page].get_text())
    finally:
        doc.close()


def pdf_texts(path: Path) -> list[str]:
    """逐页取文本层（去空白）；仅图像 PDF 应全为空串。"""
    doc = fitz.open(str(path))
    try:
        return [doc[i].get_text().strip() for i in range(doc.page_count)]
    finally:
        doc.close()


def tif_frames(path: Path) -> int:
    """多页 TIFF 的帧数（PIL n_frames）。"""
    img = Image.open(path)
    try:
        return int(getattr(img, "n_frames", 1))
    finally:
        img.close()


def page_count(path: Path) -> int:
    doc = fitz.open(str(path))
    try:
        return doc.page_count
    finally:
        doc.close()


# ---------------------------------------------------------------- 用例


def case1_scan() -> None:
    section("用例1：/api/scan 递归扫描")
    r = requests.post(
        f"{BASE}/api/scan", json={"folder": str(ALIGN / "A"), "recursive": True}, timeout=120
    )
    check(r.status_code == 200, "200", r.status_code)
    scan = r.json()
    check(scan["total_pages"] == 15, "total_pages == 15", scan["total_pages"])
    check(len(scan["files"]) == 15, "files == 15", len(scan["files"]))
    check(len(scan["folders"]) == 2, "folders == 2 组", scan["folders"])
    names = {f["name"] for f in scan["folders"]}
    check(names == {"001-002-0001", "001-002-0002"}, "分组名 = 末层目录名", names)
    pages = {f["name"]: f["pages"] for f in scan["folders"]}
    check(pages.get("001-002-0001") == 10 and pages.get("001-002-0002") == 5, "每组页数 10 / 5", pages)
    check(
        [f["name"] for f in scan["files"][:10]] == [f"p{i:02d}.png" for i in range(1, 11)],
        "自然排序 p01..p10（不是 p1,p10,p2）",
        [f["name"] for f in scan["files"][:10]],
    )
    check(scan["files"][0]["rel"] == "001-002-0001\\p01.png", "rel = 相对路径", scan["files"][0]["rel"])
    bad = requests.post(f"{BASE}/api/scan", json={"folder": str(ALIGN / "nope")}, timeout=30)
    check(bad.status_code == 400, "目录不存在 → 400", bad.status_code)
    empty = requests.post(f"{BASE}/api/scan", json={"folder": str(SHEET_DIR)}, timeout=30)
    check(empty.status_code == 200 and empty.json()["files"] == [], "无图像目录 → files=[]",
          empty.text[:120])


DEFECT_OPTS = {
    "keep_structure": True,
    "prefix_folders": False,
    "connect_char": "_",
    "skip_existing": True,
    "overwrite": False,
    "export_meta": False,
    "dpi": 200,
    "jpeg_quality": 80,
    "output_dir": str(OUT_DIRECT),
}


def case7a_preview_direct() -> dict:
    section("用例7a：preview（direct_merge，不写盘）")
    prev = preview("direct_merge", DEFECT_OPTS, str(ALIGN / "A"))
    check(prev["total_groups"] == 2, "total_groups == 2", prev["total_groups"])
    check(prev["total_pages"] == 15, "total_pages == 15", prev["total_pages"])
    check([g["status"] for g in prev["groups"]] == ["new", "new"], "初始状态 new/new",
          [g["status"] for g in prev["groups"]])
    check(len(prev["groups"][0]["files"]) if False else prev["groups"][0]["files"] == 10,
          "组内文件数 10", prev["groups"][0]["files"])
    check(prev["groups"][0]["out_path"].endswith("out_direct\\001-002-0001.pdf"),
          "out_path = 输出根 / 末层目录名.pdf（不再套同名文件夹）", prev["groups"][0]["out_path"])
    check(not OUT_DIRECT.exists(), "预览不产生输出目录", OUT_DIRECT)
    return prev


def case2_direct_merge() -> dict:
    section("用例2：direct_merge 真跑（双层 PDF）")
    tid = create_task("direct_merge", DEFECT_OPTS, str(ALIGN / "A"))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    pdf1 = OUT_DIRECT / "001-002-0001.pdf"
    pdf2 = OUT_DIRECT / "001-002-0002.pdf"
    check(pdf1.is_file() and pdf2.is_file(), "两份 PDF 落盘（按结构分目录）", (str(pdf1), str(pdf2)))
    if pdf1.is_file() and pdf2.is_file():
        check(page_count(pdf1) == 10, "卷1 10 页", page_count(pdf1))
        check(page_count(pdf2) == 5, "卷2 5 页", page_count(pdf2))
        check("PAGE001" in page_text(pdf1, 0), "卷1 首页文本层含 PAGE001", page_text(pdf1, 0)[:60])
        check("PAGE010" in page_text(pdf1, 9), "卷1 末页文本层含 PAGE010", page_text(pdf1, 9)[:60])
        check("PAGE011" in page_text(pdf2, 0), "卷2 首页是页流第 11 页", page_text(pdf2, 0)[:60])
    stat = t.get("archive") or {}
    check(stat.get("items") == 2 and stat.get("pages") == 15, "archive items=2 pages=15", stat)
    check(len(t["files"]) == 2, "任务行 = 组数 2（一组一行，不是一文件一行）",
          [f["name"] for f in t["files"]])
    check([f["name"] for f in t["files"]] == ["001-002-0001", "001-002-0002"],
          "name = 档号（末层目录名）", [f["name"] for f in t["files"]])
    check([f["pages"] for f in t["files"]] == [10, 5], "pages = 组内总页数",
          [f["pages"] for f in t["files"]])
    check(t["files"][0]["outputs"] == ["001-002-0001.pdf"], "outputs = 该组 PDF",
          t["files"][0]["outputs"])
    return t


def case3_skip_existing() -> dict:
    section("用例3：同参数重跑 → 全部 skipped")
    t0 = time.time()
    tid = create_task("direct_merge", DEFECT_OPTS, str(ALIGN / "A"))
    t = wait_task(tid)
    elapsed = time.time() - t0
    check(t["status"] == "done", "任务 done（跳过不算失败）", t["status"])
    check(all(f["status"] == "skipped" for f in t["files"]), "全部文件 skipped",
          [(f["name"], f["status"]) for f in t["files"][:3]])
    check((t.get("archive") or {}).get("skipped") == 2, "archive.skipped == 2", t.get("archive"))
    check(all(not f["outputs"] for f in t["files"]), "跳过时不重复产出")
    check(elapsed < 120, f"跳过不发 OCR（{elapsed:.1f}s < 120s）", elapsed)
    check(len(list(OUT_DIRECT.rglob("*.pdf"))) == 2, "输出目录仍是 2 份 PDF",
          len(list(OUT_DIRECT.rglob("*.pdf"))))
    return t


def case4_overwrite() -> dict:
    section("用例4：overwrite=true 重跑 → 覆盖")
    opts = dict(DEFECT_OPTS)
    opts["overwrite"] = True
    tid = create_task("direct_merge", opts, str(ALIGN / "A"))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    check((t.get("archive") or {}).get("skipped") == 0, "skipped == 0", t.get("archive"))
    check(all(f["status"] == "done" for f in t["files"]), "全部重新处理",
          [(f["name"], f["status"]) for f in t["files"][:3]])
    check(len(list(OUT_DIRECT.rglob("*.pdf"))) == 2, "没有产生 _2 副本",
          sorted(p.name for p in OUT_DIRECT.rglob("*.pdf")))
    return t


def case6_columns() -> dict:
    section("用例6：split_merge + columns（列序打乱）")
    base_opts = {
        "dpi": 200,
        "jpeg_quality": 80,
        "skip_existing": True,
        "overwrite": True,
        "output_dir": str(OUT_SPLIT / "columns"),
    }
    prev_auto = preview(
        "split_merge",
        {**base_opts, "excel": str(SHEET_DIR / "正常列序.xlsx")},
        str(ALIGN / "A"),
    )
    prev_cols = preview(
        "split_merge",
        {**base_opts, "excel": str(SHEET_DIR / "列序打乱.xlsx"), "columns": COLUMNS_MAP},
        str(ALIGN / "A"),
    )
    auto_sig = [(g["name"], g["pages"]) for g in prev_auto["groups"]]
    cols_sig = [(g["name"], g["pages"]) for g in prev_cols["groups"]]
    check(len(auto_sig) == 3, "自动识别 3 件", auto_sig)
    check(auto_sig == cols_sig, "columns 结果与自动识别一致", (auto_sig, cols_sig))
    check(
        [g["name"] for g in prev_cols["groups"]]
        == ["001-002-0001-001_题名A", "001-002-0001-002_题名B", "001-002-0001-003_题名C"],
        "按列号取到正确档号/题名",
        [g["name"] for g in prev_cols["groups"]],
    )

    # 契约：rows 非空时以 rows 为准（浏览器/行内编辑），excel 只作兜底
    prev_rows = preview(
        "split_merge",
        {
            **base_opts,
            "excel": str(SHEET_DIR / "正常列序.xlsx"),
            "rows": [{"volume_no": "V9", "file_no": "V9-001", "page_spec": "1-5",
                      "title": "行内编辑", "extra": ""}],
        },
        str(ALIGN / "A"),
    )
    check(
        len(prev_rows["groups"]) == 1
        and prev_rows["groups"][0]["name"] == "V9-001_行内编辑",
        "rows 非空时以 rows 为准（忽略 excel）",
        [(g["name"], g["pages"]) for g in prev_rows["groups"]],
    )

    tid = create_task(
        "split_merge",
        {**base_opts, "excel": str(SHEET_DIR / "列序打乱.xlsx"), "columns": COLUMNS_MAP},
        str(ALIGN / "A"),
    )
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    outs = sorted(o for f in t["files"] for o in f["outputs"])
    check(len(outs) == 3, "产出 3 份 PDF", outs)
    check(
        outs == [f"{g['name']}.pdf" for g in prev_cols["groups"]],
        "真跑输出与预览一致",
        outs,
    )
    check(all(f["pages"] == 5 for f in t["files"]), "每件 5 页", [f["pages"] for f in t["files"]])
    d = OUT_SPLIT / "columns" / "001-002-0001"
    first = d / outs[0] if outs else d / "x.pdf"
    if first.is_file():
        check("PAGE001" in page_text(first, 0), "第 1 件首页 = PAGE001", page_text(first, 0)[:40])
    return t


def case9_split_pdf_format() -> None:
    """输出格式 pdf：仅图像 PDF，无文本层，且明显快于 searchable。"""
    section("用例9：split_merge + output_format=pdf（仅图像，无文本层）")
    base = {
        "dpi": 200,
        "jpeg_quality": 80,
        "skip_existing": True,
        "overwrite": True,
        "excel": str(SHEET_DIR / "正常列序.xlsx"),
    }
    prev = preview("split_merge", {**base, "output_format": "pdf",
                                   "output_dir": str(OUT_SPLIT / "fmt_pdf")}, str(ALIGN / "A"))
    check(all(g["out_path"].endswith(".pdf") for g in prev["groups"]),
          "预览 out_path 为 .pdf", [g["out_path"] for g in prev["groups"]])

    t0 = time.time()
    tid_s = create_task("split_merge", {**base, "output_format": "searchable",
                                        "output_dir": str(OUT_SPLIT / "fmt_searchable")},
                        str(ALIGN / "A"))
    wait_task(tid_s)
    searchable_s = time.time() - t0

    t0 = time.time()
    tid = create_task("split_merge", {**base, "output_format": "pdf",
                                      "output_dir": str(OUT_SPLIT / "fmt_pdf")},
                      str(ALIGN / "A"))
    t = wait_task(tid)
    plain_s = time.time() - t0
    print(f"  耗时对比：searchable {searchable_s:.1f}s / pdf(仅图像) {plain_s:.1f}s"
          f"（快 {searchable_s / max(plain_s, 1e-6):.1f}×）")

    check(t["status"] == "done", "任务 done", t["status"])
    check(all(f["stage_ms"].get("ocr") is None for f in t["files"]),
          "stage_ms 无 ocr 键（未做 OCR）",
          [f["stage_ms"] for f in t["files"]])
    d = OUT_SPLIT / "fmt_pdf" / "001-002-0001"
    pdfs = sorted(d.glob("*.pdf"))
    check(len(pdfs) == 3, "产出 3 份 .pdf", [p.name for p in pdfs])
    if pdfs:
        check(all(page_count(p) == 5 for p in pdfs), "每件 5 页", [page_count(p) for p in pdfs])
        texts = pdf_texts(pdfs[0])
        check(all(x == "" for x in texts), "逐页无文本层（get_text 全空）", texts[:2])
    names = sorted(o for f in t["files"] for o in f["outputs"])
    check(all(n.endswith(".pdf") for n in names), "outputs 均为 .pdf", names)


def case10_split_tif_format() -> None:
    """输出格式 tif：多页 TIF，n_frames = 该件页数。"""
    section("用例10：split_merge + output_format=tif")
    opts = {
        "dpi": 200,
        "jpeg_quality": 80,
        "skip_existing": True,
        "overwrite": True,
        "excel": str(SHEET_DIR / "正常列序.xlsx"),
        "output_format": "tif",
        "output_dir": str(OUT_SPLIT / "fmt_tif"),
    }
    prev = preview("split_merge", opts, str(ALIGN / "A"))
    check(all(g["out_path"].endswith(".tif") for g in prev["groups"]),
          "预览 out_path 为 .tif", [g["out_path"] for g in prev["groups"]])
    tid = create_task("split_merge", opts, str(ALIGN / "A"))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    check(all(f["stage_ms"].get("ocr") is None for f in t["files"]), "未做 OCR",
          [f["stage_ms"] for f in t["files"]])
    d = OUT_SPLIT / "fmt_tif" / "001-002-0001"
    tifs = sorted(d.glob("*.tif"))
    check(len(tifs) == 3, "产出 3 份 .tif", [p.name for p in tifs])
    if tifs:
        check(all(tif_frames(p) == 5 for p in tifs), "每份 tif 5 帧（= 该件页数）",
              [tif_frames(p) for p in tifs])
        img = Image.open(tifs[0])
        try:
            check(img.format == "TIFF", "确为 TIFF", img.format)
        finally:
            img.close()
    names = sorted(o for f in t["files"] for o in f["outputs"])
    check(all(n.endswith(".tif") for n in names), "outputs 均为 .tif", names)
    check(all(f["pages"] == 5 for f in t["files"]), "件页数仍统计为 5",
          [f["pages"] for f in t["files"]])


def case11_direct_tif_format() -> None:
    """输出格式 tif（直接合并）：每组一个 .tif；重跑 skip_existing → skipped。"""
    section("用例11：direct_merge + output_format=tif")
    opts = {
        "keep_structure": True,
        "prefix_folders": False,
        "connect_char": "_",
        "skip_existing": True,
        "overwrite": False,
        "export_meta": False,
        "dpi": 200,
        "jpeg_quality": 80,
        "output_format": "tif",
        "output_dir": str(OUT_DIRECT_TIF),
    }
    prev = preview("direct_merge", opts, str(ALIGN / "A"))
    check(all(g["out_path"].endswith(".tif") for g in prev["groups"]),
          "预览 out_path 为 .tif", [g["out_path"] for g in prev["groups"]])
    tid = create_task("direct_merge", opts, str(ALIGN / "A"))
    t = wait_task(tid)
    check(t["status"] == "done", "任务 done", t["status"])
    tif1 = OUT_DIRECT_TIF / "001-002-0001.tif"
    tif2 = OUT_DIRECT_TIF / "001-002-0002.tif"
    check(tif1.is_file() and tif2.is_file(), "两份 .tif 落盘", (tif1.is_file(), tif2.is_file()))
    if tif1.is_file() and tif2.is_file():
        check(tif_frames(tif1) == 10, "卷1 10 帧", tif_frames(tif1))
        check(tif_frames(tif2) == 5, "卷2 5 帧", tif_frames(tif2))
    check(all(f["stage_ms"].get("ocr") is None for f in t["files"]), "未做 OCR",
          [f["stage_ms"] for f in t["files"]])
    check([f["name"] for f in t["files"]] == ["001-002-0001", "001-002-0002"],
          "任务行 = 档号", [f["name"] for f in t["files"]])

    tid2 = create_task("direct_merge", opts, str(ALIGN / "A"))
    t2 = wait_task(tid2)
    check(t2["status"] == "done" and all(f["status"] == "skipped" for f in t2["files"]),
          "重跑 skip_existing → 全部 skipped",
          [(f["name"], f["status"]) for f in t2["files"]])
    check((t2.get("archive") or {}).get("skipped") == 2, "archive.skipped == 2", t2.get("archive"))


def case7b_preview_matches(prev: dict, task: dict) -> None:
    section("用例7b：preview 与真跑一致")
    check(prev["total_pages"] == task["pages_total"], "页数一致",
          (prev["total_pages"], task["pages_total"]))
    done = (task.get("archive") or {})
    check(prev["total_groups"] == (done.get("items", 0) + done.get("skipped", 0)),
          "分组数一致", (prev["total_groups"], done))
    now = preview("direct_merge", DEFECT_OPTS, str(ALIGN / "A"))
    check([g["status"] for g in now["groups"]] == ["skip", "skip"], "跑完后再预览 = skip/skip",
          [g["status"] for g in now["groups"]])
    check(now["skipped"] == 2, "skipped == 2", now["skipped"])


def case8_log(task: dict) -> None:
    section("用例8：/api/tasks/{tid}/log")
    r = requests.get(f"{BASE}/api/tasks/{task['id']}/log", timeout=30)
    check(r.status_code == 200, "200", r.status_code)
    check(r.headers.get("content-type", "").startswith("text/plain"), "text/plain",
          r.headers.get("content-type"))
    lines = [ln for ln in r.text.splitlines() if ln.strip()]
    check(len(lines) >= 2, f"行数 {len(lines)} ≥ 分组数 2", len(lines))
    check(all(re.match(r"^\d{2}:\d{2}:\d{2}\s+[A-Z]+\s", ln) for ln in lines),
          "每行「时间 级别 消息」", lines[:2])
    check("001-002-0001" in r.text, "日志含分组名", r.text[:200])
    check(requests.get(f"{BASE}/api/tasks/none/log", timeout=30).status_code == 404,
          "任务不存在 → 404")
    check("logs" in task and isinstance(task["logs"], int), "summary 只暴露日志条数",
          task.get("logs"))


def case_extra_excel_missing() -> None:
    """补充契约：excel 路径不存在 → 任务失败（不 500 崩），日志里有明确错误。"""
    section("补充：options.excel 路径不存在")
    tid = create_task(
        "split_merge",
        {"excel": str(SHEET_DIR / "不存在.xlsx"), "output_dir": str(OUT_SPLIT / "missing")},
        str(ALIGN / "A"),
    )
    t = wait_task(tid)
    check(t["status"] == "error", "任务状态 error（创建时不 500）", t["status"])
    check("分件表不存在" in (t.get("error") or ""), "summary.error 写明原因", t.get("error"))
    r = requests.get(f"{BASE}/api/tasks/{tid}/log", timeout=30)
    check("分件表不存在" in r.text, "Task.logs 写明「分件表不存在」", r.text[:160])
    check(any("错误" in ln or "ERROR" in ln or "异常" in ln for ln in r.text.splitlines()),
          "日志含错误级别行", r.text[:160])

    # 89数码模式已移除：缺 rows 且缺 excel 直接报「分件表为空」
    bad = requests.post(
        f"{BASE}/api/tasks",
        data={"target": "split_merge", "source_folder": str(ALIGN / "A"), "options": "{}"},
        timeout=30,
    )
    check(bad.status_code == 400 and "分件表为空" in bad.text,
          "缺 rows 且缺 excel → 400「分件表为空」", (bad.status_code, bad.text[:120]))


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    print(f"BASE = {BASE}")
    try:
        sysinfo = requests.get(f"{BASE}/api/system", timeout=10).json()
    except Exception as e:
        print(f"服务未启动或不可达：{e}")
        return 2
    print(f"system = {json.dumps(sysinfo, ensure_ascii=False)}")

    prepare_data()
    case1_scan()
    prev = case7a_preview_direct()
    t2 = case2_direct_merge()
    case3_skip_existing()
    case4_overwrite()
    case6_columns()
    case9_split_pdf_format()
    case10_split_tif_format()
    case11_direct_tif_format()
    case7b_preview_matches(prev, t2)
    case8_log(t2)
    case_extra_excel_missing()

    print(f"\n断言 {CHECKS} 项，失败 {len(FAILS)} 项")
    if FAILS:
        for name in FAILS:
            print(f"  ✗ {name}")
        print("E2E-ALIGN: FAIL")
        return 1
    print("E2E-ALIGN: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
